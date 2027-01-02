"""The checks list that comes before every model-written answer, and a filter for its absence claims.

The list is written from the tool calls that really happened: found, nothing found, failed, not run.
It is the authoritative part, and it depends on the recorded tool runs only: never on whether the model
answered, failed or returned nothing. Every interface and saved file gets it from ``section``.

The filter works sentence by sentence on patterns and lets many sentences through (measured: 10 of 25 in
English, 14 in Italian, 20 in Spanish; of 20 that only hint at a missing record, 16 when the SPF lookup failed,
17 when DMARC failed, 15 when both did), so nothing may rely on it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from openosint.model_errors import CUT_OFF
from openosint.outcome import NOT_CHECKED_LINE, Outcome, classify, not_checked_parts
from openosint.tool_policy import TOOL_POLICY, ToolBudget, is_tool_enabled

# What a reader expects this source to say about an address; a missing one is reported by name.
IP2LOCATION_FIELDS = ("is_proxy", "is_vpn", "is_tor", "is_data_center", "threat")

HEADING = "## Checks"
_NOT_COMPLETED = "Not completed"  # a line of its own, only when there is such a check
_NOTE = "*Written by OpenOSINT, not by the model. A check that failed or did not run says nothing about the target.*"
NONE_RUN = "**No checks were run.**"
_EARLIER = "Earlier checks in this conversation are listed above."
NO_NEW = f"**No new checks were run for this message.** {_EARLIER}"
# The page writes this when the connection broke before it heard of any check (web/index.html, _remember).
LIST_LOST = "**The connection broke before the list of checks was ready.**"
NO_TEXT = "**The AI model returned no text.**"
ALL_REMOVED = "**The AI model's text is not shown: every sentence claimed an absence that no check supports.**"
IN_PROGRESS = "*Checks in progress.*"
_LABEL_START = "*The text below was written by an AI model and can be wrong."
_LABEL = f"{_LABEL_START} The checks list above is the authoritative part.*"
_LABEL_NO_LIST = f"{_LABEL_START}*"
# Not lookups of a target, so never listed as "not run".
_NOT_LOOKUPS = frozenset({
    "generate_dorks", "graph_export", "graph_neighbors", "graph_review_candidates", "investigate_graph",
    "investigate_multi", "search_virustotal_url",
})


@dataclass(frozen=True)
class Check:
    tool: str
    target: str
    result: str = ""
    known_outcome: Outcome | None = None  # set when read back from an earlier answer
    is_lost: bool = False  # it started, and its result never came back

    @property
    def outcome(self) -> Outcome:
        return self.known_outcome or classify(self.result)

    @property
    def failed_parts(self) -> list[str]:
        """What a check that did complete could not look up."""
        return [] if self.outcome is Outcome.NOT_CHECKED else not_checked_parts(self.result)


# The record's name, and its name inside DNS, where "_" or a digit stops \b from matching.
_SPF = r"\bspf\b|v=spf1"
_DMARC = r"\bdmarc\b|_dmarc|v=dmarc1"
# What a sentence is about, and the tools whose answer can support "there is none".
_TOPICS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), frozenset(tools))
    for pattern, tools in (
        (r"breach|\bleak|compromis|\bpwned|violazion|datenleck|fuites? de donn|filtraci",
         {"search_breach", "search_leakcheck"}),
        (r"\bpastes?\b|pastebin", {"search_paste"}),
        (r"subdomain|sottodomin", {"search_domain"}),
        (r"\b(social|online|registered|user|linked|associated) (media |network )?(accounts?|profiles?|presence)\b|account registrat",
         {"search_username", "search_email", "search_github", "search_footprint", "search_dorks_live"}),
        (r"open ports?|exposed (services?|ports?)|vulnerabilit", {"search_shodan", "search_censys"}),
        (r"malware|malicious|blacklist|blocklist|\babus|threat|\bspam\b",
         {"search_virustotal", "search_abuseipdb", "search_ip2location:threat"}),
        (r"\bproxy\b", {"search_ip2location:is_proxy"}),
        (r"\bvpn\b", {"search_ip2location:is_vpn"}),
        (r"\btor\b", {"search_ip2location:is_tor"}),
        (_SPF, {"search_dns:spf"}),
        (_DMARC, {"search_dns:dmarc"}),
        (r"\bdkim\b", {"search_dns:dkim"}),
        (r"dns records?", {"search_dns"}),
        (r"\bmx\b", {"search_dns:mx"}),
        (r"whois|registrar|registration (data|record)", {"search_whois", "search_rdap"}),
        (r"news|media coverage|press", {"search_gdelt_geo", "search_dorks_live", "search_footprint"}),
        (r"certificat", {"search_censys"}),
        (r"github|repositor", {"search_github"}),
        (r"search[- ]engine|web mentions?|google results?", {"search_dorks_live", "search_footprint"}),
        (r"phone|carrier", {"search_phone"}),
    )
)
_ABSENCE_RE = re.compile(
    r"\b(no|not|none|never|nothing|zero|without|clean|absent|absence|lacks?|n/a|free (of|from)|cannot|unable to find|unaffected"
    r"|\w+n['’]t|nessun[aoe]?|non|keine?|aucune?|ning[uú]n\w*)\b",
    re.IGNORECASE,
)
# The sentence itself says that the check did not happen: that is what we want to read.
_SAYS_NOT_CHECKED_RE = re.compile(
    r"\bnot? (yet )?(be |been |being )?(checked|run|executed|queried|performed|searched|verified|assessed|configured|enabled|completed|available to)"
    r"|(could|can|did|was|were)( not|n['’]t) (be )?(checked|check|run|query|quer\w+|verif\w+|complete\w*|reach\w*|perform\w*|search\w*)"
    r"|unable to (check|run|query|verify|complete|reach|search)|\b(failed|skipped|disabled|timed out|rate limit)",
    re.IGNORECASE,
)
# These names are the same in every language, so when their lookup failed every sentence with one goes.
_MAIL_AUTH = r"|sender policy framework|\bspoof|e-?mail (authentication|security)"
_LOOKUP_NAMES = {
    "spf": re.compile(_SPF + _MAIL_AUTH, re.IGNORECASE),
    "dmarc": re.compile(_DMARC + _MAIL_AUTH, re.IGNORECASE),
}
_OWN_STARTS = (CUT_OFF, "⚠ Tool call limit reached (")  # judged as a whole line, see is_own_line
_HEADING_RE = re.compile(r"\s{0,3}(#{1,6})\s+(.*)")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")


def _answered(checks: Iterable[Check]) -> set[str]:
    done: set[str] = set()
    for check in checks:
        if check.outcome is Outcome.NOT_CHECKED:
            continue
        failed = " ".join(check.failed_parts).lower()
        if check.tool == "search_virustotal" and failed:
            continue  # no scan counts, so it says nothing about malware
        done.add(check.tool)
        if check.tool == "search_ip2location":
            done |= {f"search_ip2location:{f}" for f in IP2LOCATION_FIELDS if not re.search(rf"\b{f}\b", failed)}
        if check.tool == "search_dns":
            done |= {f"search_dns:{part}" for part in ("spf", "dmarc", "mx") if not re.search(rf"\b{part}\b", failed)}
            # A list read back from text does not say whether DKIM was probed.
            if check.known_outcome is None and check.result and "DKIM not checked" not in check.result and "dkim" not in failed:
                done.add("search_dns:dkim")
    return done


def _failed_names(checks: Iterable[Check]) -> list[re.Pattern[str]]:
    """SPF and DMARC, when a lookup of them was tried and gave no answer."""
    dns = [c for c in checks if c.tool == "search_dns"]
    return [p for name, p in _LOOKUP_NAMES.items() if any(f"search_dns:{name}" not in _answered([c]) for c in dns)]


def is_own_line(line: str) -> bool:
    """A line that code adds after the model's text: the answer was cut off, or the tool call limit was reached."""
    line = line.strip()
    limit = re.match(r"⚠ Tool call limit reached \((\d{1,9}) calls", line)
    return line == CUT_OFF or (bool(limit) and line == f"⚠ {ToolBudget(limit=int(limit[1])).message()}")


class ClaimFilter:
    """Feed text in pieces of any size; each sentence comes back when complete, unless it is an unsupported claim."""

    def __init__(self, checks: list[Check]) -> None:
        self._checks = checks  # shared with the caller, which appends as tools finish
        self._buffer = ""
        self._heading = ""
        self._held: list[str] = []  # a heading (and blank lines) waiting for a line that survives
        self._section_lost_text = False
        self._in_forged_section = False
        self._mid_line = False  # the start of the current line was already judged
        self._line_has_text = False
        self._lost_subject = False  # the last sentence removed was about a failed lookup; "It has none." may follow

    def feed(self, text: str) -> str:
        self._buffer += text
        *lines, self._buffer = self._buffer.split("\n")
        done = "".join(self._line(line, "\n") for line in lines)
        return done + self._complete_sentences()

    def flush(self) -> str:
        rest, self._buffer = self._buffer, ""
        return self._line(rest, "") if rest else ""

    def finish(self) -> str:
        tail = self.flush()
        held = "" if self._section_lost_text else "".join(self._held)
        self._held = []
        return tail + held

    def _complete_sentences(self) -> str:
        """The finished sentences of a line that is still arriving."""
        starts_special = not self._mid_line and self._buffer.lstrip()[:1] in ("", "#", "|")
        ends = [m.end() for m in _SENTENCE_END_RE.finditer(self._buffer)]
        if not ends or self._in_forged_section or starts_special or self._buffer.startswith(_OWN_STARTS):
            return ""
        part, self._buffer = self._buffer[: ends[-1]], self._buffer[ends[-1] :]
        kept = self._without_claims(part)
        self._mid_line = True
        if not kept.strip(" -*•|\t"):
            return ""
        self._line_has_text = True
        held, self._held, self._section_lost_text = "".join(self._held), [], False
        return held + kept

    def _line(self, line: str, end: str) -> str:
        if not self._mid_line and is_own_line(line):
            held = "" if self._section_lost_text else "".join(self._held)
            self._held, self._section_lost_text, self._in_forged_section = [], False, False
            return held + line + end
        if self._mid_line:
            kept = self._without_claims(line)
            had_text, self._mid_line, self._line_has_text = self._line_has_text, False, False
            if had_text:
                return kept + end
            line = kept
            if not line.strip(" -*•|\t"):
                self._section_lost_text = True
                return ""
        heading = _HEADING_RE.match(line)
        if heading:
            self._in_forged_section = heading.group(2).strip().lower() == "checks"
            if self._in_forged_section:
                return ""
            # A heading whose only text was removed goes too; an intact one is passed on.
            kept = "" if self._section_lost_text else "".join(self._held)
            self._section_lost_text, self._heading, self._lost_subject = False, heading.group(2), False
            self._held = [] if self._names_failed_lookup(self._heading) else [line + end]
            return kept
        if self._in_forged_section:
            if not line.strip() or line.lstrip().startswith(("-", "*")):
                return ""
            self._in_forged_section = False
        if not line.strip():
            self._lost_subject = False
            if self._held:
                self._held.append(line + end)
                return ""
            return line + end
        kept_line = self._without_claims(line)
        if not kept_line.strip(" -*•|\t"):
            self._section_lost_text = True
            return ""
        held, self._held, self._section_lost_text = "".join(self._held), [], False
        return held + kept_line + end

    def _without_claims(self, line: str) -> str:
        sentences = _SENTENCE_END_RE.split(line)
        kept = [s for s in sentences if not self._is_unsupported(s)]
        if len(kept) == len(sentences):
            return line
        return " ".join(kept)

    def _names_failed_lookup(self, text: str) -> bool:
        return any(name.search(text) for name in _failed_names(self._checks))

    def _is_unsupported(self, sentence: str) -> bool:
        if not sentence.strip():
            return False
        if self._names_failed_lookup(sentence) or self._names_failed_lookup(self._heading):
            self._lost_subject = True
            return True
        if self._lost_subject and _ABSENCE_RE.search(sentence) and not any(p.search(sentence) for p, _ in _TOPICS):
            return True
        if not _ABSENCE_RE.search(sentence) or _SAYS_NOT_CHECKED_RE.search(sentence):
            return False
        topics = [tools for pattern, tools in _TOPICS if pattern.search(sentence)]
        if not topics:  # "None." under "## Data Breaches"
            is_bare = len(sentence.split()) <= 6
            topics = [tools for pattern, tools in _TOPICS if is_bare and pattern.search(self._heading)]
        answered = _answered(self._checks)
        return any(not (tools & answered) for tools in topics)


def _entry(check: Check) -> str:
    return f"{check.tool} ({check.target})" if check.target else check.tool


def list_lines(groups: dict[str, list[str]]) -> list[str]:
    """The groups as Markdown, one line each, without repeated entries."""
    return [f"- **{name}:** {'; '.join(dict.fromkeys(entries)) or 'none'}" for name, entries in groups.items()]


def group_check(entry: str, outcome: Outcome, failed_parts: list[str]) -> dict[str, list[str]]:
    """Where one check belongs. Its failed parts are failures, also when the rest gave an answer."""
    name = {Outcome.FOUND: "Found", Outcome.NOT_FOUND: "Nothing found", Outcome.NOT_CHECKED: "Failed"}[outcome]
    if not failed_parts:
        return {name: [entry]}
    # Dropped, not escaped: checks_from_text reads this list back, and the web chat would show a backslash.
    plain = [" ".join(re.sub(r"[<>\[\]`\\]", " ", part).split()) for part in failed_parts]
    reasons = ", ".join(part.replace(";", ",").rstrip(".") for part in plain)
    return {name: [f"{entry}, incomplete"], "Failed": [f"{entry}: {reasons}"]}


def lost(tool: str, tool_input: object) -> Check:
    """A check that started and gave no result, because the connection or the stream broke."""
    return Check(tool, target_of(tool_input, tool), known_outcome=Outcome.NOT_CHECKED, is_lost=True)


def section(checks: list[Check], earlier: list[Check] | tuple[Check, ...] = ()) -> str:
    """What code knows about the checks of one message, or one line when there were none.

    *earlier*: checks of earlier messages, which the reader has already seen. A saved file has no "above",
    so it passes every check of the conversation as *checks*.
    """
    if not checks:
        return NO_NEW if earlier else NONE_RUN
    placed = [group_check(_entry(c), c.outcome, c.failed_parts) for c in checks if not c.is_lost]
    groups = {name: [e for p in placed for e in p.get(name, [])] for name in ("Found", "Nothing found", "Failed")}
    if any(c.is_lost for c in checks):
        groups[_NOT_COMPLETED] = [_entry(c) for c in checks if c.is_lost]
    ran = {c.tool for c in (*earlier, *checks)}
    idle = [t for t in TOOL_POLICY if t not in ran and t not in _NOT_LOOKUPS]
    not_run = [t if is_tool_enabled(t) else f"{t} (off in passive mode)" for t in idle]
    lines = [HEADING, _NOTE, "", *list_lines({**groups, "Not run": not_run})]
    return "\n".join([*lines, "", f"*{_EARLIER}*"] if earlier else lines)


def preamble(
    checks: list[Check], earlier: list[Check] | tuple[Check, ...] = (), *, in_progress: bool = False, has_text: bool = True
) -> str:
    """Everything that goes before the model's text: the list, then who wrote the rest.

    *in_progress*: a tool is running, or may still run. Only a finished turn can say that nothing ran.
    """
    if in_progress:
        return f"{IN_PROGRESS}\n\n{_LABEL_NO_LIST}\n\n"
    label = f"{_LABEL if checks or earlier else _LABEL_NO_LIST}\n\n" if has_text else ""
    return f"{section(checks, earlier)}\n\n{label}"


def failure_line(error: str) -> str:
    """The first line of *error*, which must already be a text of our own (see model_errors)."""
    return f"**The AI model failed:** {error.strip().splitlines()[0].removeprefix('[ERROR] ')}"


def filtered(content: str, checks: list[Check]) -> str:
    claims = ClaimFilter(checks)
    return (claims.feed(content) + claims.finish()).strip()


def finalize(content: str, checks: list[Check], earlier: list[Check] | tuple[Check, ...] = (), error: str = "") -> str:
    """The code-written list, then the label and the filtered text, or one line saying why there is no text."""
    kept = "" if error else filtered(content, [*earlier, *checks])
    if kept:
        return preamble(checks, earlier) + kept
    missing = failure_line(error) if error else ALL_REMOVED if content.strip() else NO_TEXT
    return preamble(checks, earlier, has_text=False) + missing


_LEADING_SECTION_RE = re.compile(
    rf"(?:{re.escape(HEADING)}\n{re.escape(_NOTE)}\n\n(?:- \*\*.*(?:\n|$))+(?:\n\*{re.escape(_EARLIER)}\*)?"
    rf"|{re.escape(NONE_RUN)}|{re.escape(NO_NEW)}|{re.escape(LIST_LOST)})\s*"
)


def narrative_of(text: str) -> str:
    """The answer without what code wrote before it."""
    _, label, rest = text.partition(_LABEL_START)
    if label:
        return rest.partition("\n")[2].strip()
    section_found = _LEADING_SECTION_RE.match(text)
    return text[section_found.end():].strip() if section_found else text


_ENTRY_RE = re.compile(r"(\w+) \(([^()]*)\)(?:, incomplete|: (.+))?")


def _read_entry(entry: str, outcome: Outcome, failures: dict[tuple[str, str], str]) -> Check | None:
    match = _ENTRY_RE.fullmatch(entry.strip())
    if not match or match[1] not in TOOL_POLICY:
        return None
    reason = failures.get((match[1], match[2]), "") if outcome is not Outcome.NOT_CHECKED else ""
    return Check(match[1], match[2], f"{NOT_CHECKED_LINE} {reason}" if reason else "", known_outcome=outcome)


def checks_from_text(text: str) -> list[Check]:
    """The checks listed in an earlier answer (the web chat only gets the conversation back as text)."""
    # What ran is not known, so a later message cannot say that nothing did.
    found: list[Check] = [lost("", "")] if text.startswith(LIST_LOST) else []
    for part in text.split(HEADING)[1:]:
        lines = {name: re.search(rf"^- \*\*{name}:\*\* (.*)$", part, re.MULTILINE) for name in ("Found", "Nothing found", "Failed", _NOT_COMPLETED)}
        entries = {name: match[1].split("; ") if match else [] for name, match in lines.items()}
        partial = [m for e in entries["Failed"] if (m := _ENTRY_RE.fullmatch(e.strip())) and m[3]]
        failures = {(m[1], m[2]): m[3] for m in partial}
        whole = [e for e in entries["Failed"] if e not in {m[0] for m in partial}]
        for names, outcome in ((entries["Found"], Outcome.FOUND), (entries["Nothing found"], Outcome.NOT_FOUND), (whole, Outcome.NOT_CHECKED)):
            found += [c for e in names if (c := _read_entry(e, outcome, failures))]
        found += [replace(c, is_lost=True) for e in entries[_NOT_COMPLETED] if (c := _read_entry(e, Outcome.NOT_CHECKED, {}))]
    return found


_TOOL_TARGET_ARG: dict[str, str] = {
    "search_email": "email",
    "search_username": "username",
    "search_leakcheck": "query",
    "search_breach": "email",
    "search_whois": "domain",
    "search_ip": "ip",
    "search_domain": "domain",
    "generate_dorks": "target",
    "search_paste": "query",
    "search_phone": "phone",
    "search_shodan": "query",
    "search_virustotal": "target",
    "search_censys": "target",
    "search_ip2location": "ip",
    "search_abuseipdb": "ip",
    "search_github": "query",
    "search_rdap": "domain",
    "search_dns": "domain",
    "search_gdelt_geo": "query",
    "search_dorks_live": "target",
    "scrape_url": "url",
    "search_footprint": "target",
}

_FALLBACK_TARGET_KEYS: tuple[str, ...] = (
    "target",
    "query",
    "domain",
    "ip",
    "email",
    "username",
    "url",
    "phone",
)


def target_of(tool_input: object, tool: str = "") -> str:
    """The text a tool was asked about, for the list."""
    first = ""
    if isinstance(tool_input, dict):
        named_key = _TOOL_TARGET_ARG.get(tool)
        if named_key and isinstance(tool_input.get(named_key), str) and tool_input[named_key].strip():
            first = tool_input[named_key]
        else:
            for key in _FALLBACK_TARGET_KEYS:
                value = tool_input.get(key)
                if isinstance(value, str) and value.strip():
                    first = value
                    break
            else:
                # search_type says what the target is; it is never the target.
                values = [v for k, v in tool_input.items() if k != "search_type"]
                first = next((v for v in values if isinstance(v, str) and v.strip()), "")
    elif isinstance(tool_input, str) and tool_input.strip():
        first = tool_input
    return re.sub(r"[\s()*,;#<>`]+", " ", first).strip()[:80]
