"""The "Checks" section of a model-written answer, and the removal of absence claims no check supports.

The section is written from the tool calls that really happened: found, nothing found, failed, not run.
It is the reliable part. The removal works sentence by sentence on patterns (mainly English), so an
unusual wording can pass; the section still shows that the check did not run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from openosint.outcome import Outcome, classify
from openosint.tool_policy import TOOL_POLICY, is_tool_enabled

HEADING = "## Checks"
_NOTE = "*Written by OpenOSINT, not by the model. A check that failed or did not run says nothing about the target.*"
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

    @property
    def outcome(self) -> Outcome:
        return self.known_outcome or classify(self.result)


# What a sentence is about, and the tools whose answer can support "there is none".
_TOPICS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), frozenset(tools))
    for pattern, tools in (
        (r"breach|\bleak|compromis|\bpwned|violazion|datenleck|fuites? de donn|filtraci", {"search_breach"}),
        (r"\bpastes?\b|pastebin", {"search_paste"}),
        (r"subdomain|sottodomin", {"search_domain"}),
        (r"\b(social|online|registered|user|linked|associated) (media |network )?(accounts?|profiles?|presence)\b|account registrat",
         {"search_username", "search_email", "search_github", "search_footprint", "search_dorks_live"}),
        (r"open ports?|exposed (services?|ports?)|vulnerabilit", {"search_shodan", "search_censys"}),
        (r"malware|malicious|blacklist|blocklist|\babus|threat|\bspam\b",
         {"search_virustotal", "search_abuseipdb", "search_ip2location"}),
        (r"\bproxy\b|\bvpn\b|\btor\b", {"search_ip2location"}),
        (r"\bspf\b|\bdmarc\b", {"search_dns"}),
        (r"\bdkim\b", {"search_dns:dkim"}),
        (r"dns records?|\bmx\b", {"search_dns"}),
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
_HEADING_RE = re.compile(r"\s{0,3}(#{1,6})\s+(.*)")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")


def _answered(checks: Iterable[Check]) -> set[str]:
    done: set[str] = set()
    for check in checks:
        if check.outcome is Outcome.NOT_CHECKED:
            continue
        done.add(check.tool)
        if check.tool == "search_dns" and "DKIM not checked" not in check.result and check.result:
            done.add("search_dns:dkim")
    return done


class ClaimFilter:
    """Feed text in pieces of any size; complete lines come back without unsupported absence claims."""

    def __init__(self, checks: list[Check]) -> None:
        self._checks = checks  # shared with the caller, which appends as tools finish
        self._buffer = ""
        self._heading = ""
        self._held: list[str] = []  # a heading (and blank lines) waiting for a line that survives
        self._section_lost_text = False
        self._in_forged_section = False
        self.removed = 0

    def feed(self, text: str) -> str:
        self._buffer += text
        *lines, self._buffer = self._buffer.split("\n")
        return "".join(self._line(line, "\n") for line in lines)

    def flush(self) -> str:
        rest, self._buffer = self._buffer, ""
        return self._line(rest, "") if rest else ""

    def finish(self) -> str:
        tail = self.flush()
        held = "" if self._section_lost_text else "".join(self._held)
        self._held = []
        return tail + held

    def _line(self, line: str, end: str) -> str:
        heading = _HEADING_RE.match(line)
        if heading:
            self._in_forged_section = heading.group(2).strip().lower() == "checks"
            if self._in_forged_section:
                return ""
            # A heading whose only text was removed goes too; an intact one is passed on.
            kept = "" if self._section_lost_text else "".join(self._held)
            self._held, self._section_lost_text, self._heading = [line + end], False, heading.group(2)
            return kept
        if self._in_forged_section:
            return ""
        if not line.strip():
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
        self.removed += len(sentences) - len(kept)
        return " ".join(kept)

    def _is_unsupported(self, sentence: str) -> bool:
        if not _ABSENCE_RE.search(sentence) or _SAYS_NOT_CHECKED_RE.search(sentence):
            return False
        topics = [tools for pattern, tools in _TOPICS if pattern.search(sentence)]
        if not topics:  # "None." under "## Data Breaches"
            is_bare = len(sentence.split()) <= 6
            topics = [tools for pattern, tools in _TOPICS if is_bare and pattern.search(self._heading)]
        answered = _answered(self._checks)
        return any(not (tools & answered) for tools in topics)


def section(checks: list[Check]) -> str:
    groups: dict[str, list[str]] = {"Found": [], "Nothing found": [], "Failed": []}
    label = {Outcome.FOUND: "Found", Outcome.NOT_FOUND: "Nothing found", Outcome.NOT_CHECKED: "Failed"}
    for check in checks:
        entry = f"{check.tool} ({check.target})" if check.target else check.tool
        group = groups[label[check.outcome]]
        if entry not in group:
            group.append(entry)
    ran = {c.tool for c in checks}
    idle = [t for t in TOOL_POLICY if t not in ran and t not in _NOT_LOOKUPS]
    groups["Not run"] = [t if is_tool_enabled(t) else f"{t} (off in passive mode)" for t in idle]
    lines = [f"- **{name}:** {', '.join(entries) or 'none'}" for name, entries in groups.items()]
    return "\n".join([HEADING, _NOTE, "", *lines])


def needs_section(content: str, checks: list[Check], claims: ClaimFilter) -> bool:
    """Plain conversation gets no list. A report does, even (above all) when no tool ran."""
    return bool(checks or claims.removed or re.search(r"^#{1,3} ", content, re.MULTILINE))


def finalize(content: str, checks: list[Check]) -> str:
    """The model's text without unsupported absence claims, plus the code-written section."""
    claims = ClaimFilter(checks)
    text = (claims.feed(content) + claims.finish()).rstrip()
    if not needs_section(content, checks, claims):
        return content
    return f"{text}\n\n{section(checks)}".lstrip()


_ENTRY_RE = re.compile(r"(\w+) \(([^()]*)\)")


def checks_from_text(text: str) -> list[Check]:
    """The checks listed in an earlier answer (the web chat only gets the conversation back as text)."""
    found: list[Check] = []
    for part in text.split(HEADING)[1:]:
        for name, outcome in (("Found", Outcome.FOUND), ("Nothing found", Outcome.NOT_FOUND)):
            match = re.search(rf"^- \*\*{name}:\*\* (.*)$", part, re.MULTILINE)
            entries = _ENTRY_RE.findall(match.group(1)) if match else []
            found += [Check(tool, target, known_outcome=outcome) for tool, target in entries if tool in TOOL_POLICY]
    return found


def target_of(tool_input: object) -> str:
    """The text a tool was asked about, for the list."""
    values = tool_input.values() if isinstance(tool_input, dict) else [tool_input]
    first = next((v for v in values if isinstance(v, str) and v.strip()), "")
    return re.sub(r"[\s()*,]+", " ", first).strip()[:80]
