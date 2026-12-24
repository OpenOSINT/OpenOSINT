"""A check that failed or did not run is never reported as "nothing found"."""

from __future__ import annotations

import json

import dns.exception
import dns.resolver
import pytest

from openosint import cli, mcp_server
from openosint.json_output import format_tool_result
from openosint.outcome import Outcome, classify
from openosint.playbooks import runner
from openosint.tools import search_censys, search_dns, search_domain, search_email, search_github, search_paste
from openosint.tools import search_username, search_whois
from openosint.utils import SubprocessResult

ABSENCE = ("No SPF", "No DMARC", "spoof", "No DKIM", "not found", "No subdomains", "No pastes", "No accounts")


def _no_absence(text: str) -> None:
    assert not [a for a in ABSENCE if a in text], text


# --- classify ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[+] Registrar: X", Outcome.FOUND),
        ("No breaches found for 'a@b.c'.", Outcome.NOT_FOUND),
        ("[GitHub] No users found for query: 'x'.", Outcome.NOT_FOUND),
        ("Domain 'x.test' does not exist.", Outcome.NOT_FOUND),
        ("Scan error: timed out", Outcome.NOT_CHECKED),
        ("Internal error: boom", Outcome.NOT_CHECKED),
        ("Error: query cannot be empty.", Outcome.NOT_CHECKED),
        ("Invalid IP address format.", Outcome.NOT_CHECKED),
        ("domain cannot be empty.", Outcome.NOT_CHECKED),
        ("Tool call limit reached (3 calls for this request).", Outcome.NOT_CHECKED),
        ('{"status": "disabled_in_passive_mode", "tool": "x"}', Outcome.NOT_CHECKED),
        ("", Outcome.NOT_CHECKED),
    ],
)
def test_classify(text, expected):
    assert classify(text) is expected


# --- DNS --------------------------------------------------------------------


def _resolver(monkeypatch, answer):
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", lambda self, name, rtype="A", *a, **k: answer(str(name), rtype))


def _fail(*_):
    raise dns.resolver.NoNameservers()


@pytest.mark.parametrize("exc", [dns.resolver.NoNameservers, dns.exception.Timeout, OSError])
async def test_dns_with_no_network_says_the_lookup_failed(monkeypatch, exc):
    def boom(*_):
        raise exc()

    _resolver(monkeypatch, boom)
    out = await search_dns.run_dns_osint("example.com")
    assert out.startswith("Scan error:")
    _no_absence(out)


async def test_dns_partial_failure_names_the_failed_lookup_and_claims_nothing_about_it(monkeypatch):
    def answer(name, rtype):
        if rtype == "TXT":
            raise dns.exception.Timeout()
        if rtype == "A":
            return ["192.0.2.1"]
        raise dns.resolver.NoAnswer()

    _resolver(monkeypatch, answer)
    out = await search_dns.run_dns_osint("example.com")
    assert "192.0.2.1" in out
    _no_absence(out)
    for name in ("SPF", "DMARC"):
        assert any(line.startswith("[not checked]") and name in line for line in out.splitlines())


async def test_dns_reports_a_real_absence(monkeypatch):
    def answer(name, rtype):
        if rtype == "A":
            return ["192.0.2.1"]
        raise dns.resolver.NoAnswer()

    _resolver(monkeypatch, answer)
    out = await search_dns.run_dns_osint("example.com")
    assert "No SPF record found" in out and "No DMARC policy found" in out


def test_email_grade_is_withheld_when_a_lookup_failed():
    rs = search_dns.RecordSet([], [], [], [], [], [], [], [], [], failed=("TXT",))
    grade, issues = search_dns.compute_email_security_grade(rs, [], [])
    assert grade == search_dns.GRADE_UNKNOWN
    _no_absence(" ".join(issues))


# --- wrapped programs -------------------------------------------------------


def _process(monkeypatch, module, stdout="", stderr="", code=0):
    async def fake(**kwargs):
        return SubprocessResult(stdout=stdout, stderr=stderr, return_code=code)

    monkeypatch.setattr(module, "run_subprocess", fake)


async def test_sherlock_that_failed_is_an_error(monkeypatch):
    _process(monkeypatch, search_username, stdout="ERROR:  Problem while attempting to access data file", code=1)
    out = await search_username.run_username_osint("someone")
    assert classify(out) is Outcome.NOT_CHECKED


async def test_sherlock_counts_sites_that_gave_no_answer(monkeypatch):
    _process(monkeypatch, search_username, stdout=(
        "[*] Checking username someone on:\n[+] GitHub: https://github.com/someone\n"
        "[-] GitLab: Not Found!\n[-] Medium: Error Connecting \n[-] Patreon: Blocked by bot detection (proxy may help)"
    ))
    out = await search_username.run_username_osint("someone")
    assert "[+] GitHub: https://github.com/someone" in out
    assert "[not checked] 2 of 4 sites" in out and "GitLab" not in out


async def test_sherlock_with_no_site_answering_is_not_no_accounts(monkeypatch):
    _process(monkeypatch, search_username, stdout="[-] GitHub: Error Connecting \n[-] GitLab: Timeout Error ")
    out = await search_username.run_username_osint("someone")
    assert classify(out) is Outcome.NOT_CHECKED
    _no_absence(out)


async def test_sherlock_with_every_site_saying_no_is_not_found(monkeypatch):
    _process(monkeypatch, search_username, stdout="[-] GitHub: Not Found!\n[-] GitLab: Not Found!")
    assert classify(await search_username.run_username_osint("someone")) is Outcome.NOT_FOUND


HOLEHE_LEGEND = "\n[+] Email used, [-] Email not used, [x] Rate limit\n3 websites checked in 1 seconds"


async def test_holehe_with_every_site_refusing_is_not_no_accounts(monkeypatch):
    _process(monkeypatch, search_email, stdout="[x] a.com\n[x] b.com\n[x] c.com" + HOLEHE_LEGEND)
    out = await search_email.run_email_osint("a@example.com")
    assert classify(out) is Outcome.NOT_CHECKED
    _no_absence(out)


async def test_holehe_says_how_many_sites_answered(monkeypatch):
    _process(monkeypatch, search_email, stdout="[-] a.com\n[-] b.com\n[x] c.com" + HOLEHE_LEGEND)
    out = await search_email.run_email_osint("a@example.com")
    assert classify(out) is Outcome.NOT_FOUND
    assert "2 sites that answered" in out and "[not checked] 1 of 3 sites" in out
    assert "Rate limit" not in out


async def test_holehe_lists_used_sites_without_the_legend(monkeypatch):
    _process(monkeypatch, search_email, stdout="[+] used.org\n[-] unused.org" + HOLEHE_LEGEND)
    out = await search_email.run_email_osint("a@example.com")
    assert "[+] used.org" in out and "Email used" not in out and "unused.org" not in out


async def test_sublist3r_empty_output_is_not_an_absence(monkeypatch):
    _process(monkeypatch, search_domain, stdout="[-] Enumerating subdomains now for example.com")
    out = await search_domain.run_domain_osint("example.com")
    assert classify(out) is Outcome.NOT_CHECKED
    _no_absence(out)


async def test_sublist3r_names_blocked_sources(monkeypatch):
    _process(monkeypatch, search_domain, stdout=(
        "[!] Error: Virustotal probably now is blocking our requests\n[!] Error: Google probably now is blocking our requests\n"
        "www.example.com"
    ))
    out = await search_domain.run_domain_osint("example.com")
    assert "[+] www.example.com" in out
    assert "[not checked]" in out and "Virustotal" in out and "Google" in out


# --- HTTP sources -----------------------------------------------------------


class _Response:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.mark.parametrize("payload", [[], {"error": "down"}, ValueError("html")])
async def test_paste_unexpected_answer_is_an_error(monkeypatch, payload):
    monkeypatch.setattr(search_paste.requests, "get", lambda *a, **k: _Response(payload))
    out = await search_paste.run_paste_osint("a@example.com")
    assert classify(out) is Outcome.NOT_CHECKED
    _no_absence(out)


async def test_paste_empty_list_is_not_found(monkeypatch):
    monkeypatch.setattr(search_paste.requests, "get", lambda *a, **k: _Response({"data": []}))
    assert classify(await search_paste.run_paste_osint("a@example.com")) is Outcome.NOT_FOUND


async def test_whois_with_no_fields_is_an_error(monkeypatch):
    monkeypatch.setattr(search_whois, "fetch_whois_data", lambda domain: object())
    assert classify(await search_whois.run_whois_osint("example.com")) is Outcome.NOT_CHECKED


async def test_whois_domain_without_a_record_is_not_found(monkeypatch):
    whois = pytest.importorskip("whois")
    from whois.exceptions import WhoisDomainNotFoundError

    def missing(_domain):
        raise WhoisDomainNotFoundError("No match for")

    monkeypatch.setattr(whois, "whois", missing)
    assert classify(await search_whois.run_whois_osint("example.com")) is Outcome.NOT_FOUND


async def test_github_commit_lookup_failures_are_named(monkeypatch):
    async def get(session, url, params=None):
        if url.endswith("/commits"):
            raise RuntimeError("rate limited")
        if url.endswith("/repos"):
            return [{"name": "one"}, {"name": "two"}]
        return {"login": "someone"}

    monkeypatch.setattr(search_github, "_get", get)
    out = await search_github.run_github_osint("someone")
    assert "[not checked] commit e-mails: 2 of 2" in out


@pytest.mark.parametrize(
    ("message", "expected"),
    [("429 rate limit", Outcome.NOT_CHECKED), ("401 unauthorized", Outcome.NOT_CHECKED),
     ("host not found: search.censys.io", Outcome.NOT_CHECKED)],
)
def test_censys_failures_are_never_no_data(message, expected):
    assert classify(search_censys.describe_failure(RuntimeError(message))) is expected


def test_censys_not_found_is_judged_by_type():
    class CensysNotFoundException(Exception):
        pass

    assert classify(search_censys.describe_failure(CensysNotFoundException("404"))) is Outcome.NOT_FOUND


# --- reports and interfaces -------------------------------------------------


def test_json_output_puts_a_failure_in_error():
    failed = format_tool_result("search_dns", "x", "Scan error: DNS lookup failed")
    assert failed["outcome"] == "not_checked" and "DNS lookup failed" in failed["error"]
    empty = format_tool_result("search_breach", "x", "No breaches found for 'x'.")
    assert empty["outcome"] == "not_found" and empty["error"] is None


async def test_mcp_marks_a_failure_as_an_error(monkeypatch):
    async def failed(domain):
        return "Scan error: DNS lookup failed"

    monkeypatch.setitem(mcp_server._HANDLERS, "search_dns", (lambda a: failed(a["domain"]), lambda a: a["domain"]))
    result = await mcp_server.call_tool("search_dns", {"domain": "example.com"})
    assert result.isError


def test_playbook_footprint_shows_a_failed_query_as_failed():
    text = runner._format_step_output("search_footprint", (
        '[Footprint] x  |  type: domain  |  2 queries\n\n[+] Query 1/2: "x"\n    (error: HTTP 500)\n\n'
        '[+] Query 2/2: "x" pdf\n    (no organic results)\n'
    ))
    assert "HTTP 500" in text and text.count("*No results.*") == 1


async def test_playbook_report_offline_makes_no_claim(monkeypatch, tmp_path):
    from openosint.playbooks.loader import load_recipe

    for key in ("BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE"):
        monkeypatch.delenv(key, raising=False)  # a developer's .env must not turn this into a live request
    _resolver(monkeypatch, _fail)

    async def failed(*a, **k):
        return "Scan error: offline"

    monkeypatch.setitem(runner.TOOL_MAP, "search_whois", failed)
    monkeypatch.setitem(runner.TOOL_MAP, "search_domain", failed)
    path = await runner.run_playbook(load_recipe("domain"), "example.com", is_pdf_disabled=True, reports_dir=tmp_path)
    text = path.read_text(encoding="utf-8")
    _no_absence(text)
    assert "## Checks" in text and "search_dns" in text.split("## Checks")[1]


def test_empty_tool_output_is_not_no_results():
    text = runner._build_report("L", "r", "domain", "x", "d", [("s", "search_dns", runner.StepState.EMPTY, "")], "", "",
                                {"s": ("DNS", "search_dns")})
    assert "No results found" not in text


@pytest.mark.parametrize(("result", "code"), [("Scan error: down", 1), ("No breaches found for 'x'.", 0), ("[+] ok", 0)])
def test_cli_exit_code_follows_the_outcome(monkeypatch, capsys, result, code):
    async def fake(**kwargs):
        return result

    monkeypatch.setattr(cli, "run_dns_osint", fake)
    monkeypatch.setattr("sys.argv", ["openosint", "--json", "dns", "example.com"])
    if code:
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
        assert exit_info.value.code == code
    else:
        cli.main()
    assert json.loads(capsys.readouterr().out)["tool"] == "search_dns"


async def test_sherlock_format_mismatches_are_not_answers(monkeypatch):
    """Offline, sites whose name format does not fit still get a verdict without any request."""
    _process(monkeypatch, search_username, stdout=(
        "[-] GitHub: Illegal Username Format For This Site!\n[-] GitLab: Error Connecting "
    ))
    assert classify(await search_username.run_username_osint("someone")) is Outcome.NOT_CHECKED


SUBLIST3R_OFFLINE = (
    "[-] Enumerating subdomains now for example.com\n"
    "HTTPSConnectionPool(host='www.example.com', port=443): Max retries exceeded (NameResolutionError: Failed to resolve)\n"
    "Error: could not reach api.example.com\n"
)


@pytest.mark.parametrize("raw,names", [
    (SUBLIST3R_OFFLINE, []),
    (SUBLIST3R_OFFLINE + "www.example.com\na.example.com<BR>b.example.com\nexample.com.evil.org\nnotexample.com\n",
     ["www.example.com", "a.example.com", "b.example.com"]),
])
async def test_sublist3r_error_text_is_never_a_subdomain(monkeypatch, raw, names):
    from openosint.tools import search_domain

    async def fake(domain, timeout_seconds):
        return raw

    monkeypatch.setattr(search_domain, "_run_sublist3r", fake)
    monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "1")
    out = await search_domain.run_domain_osint("example.com")
    assert [ln[4:] for ln in out.splitlines() if ln.startswith("[+] ")] == names
    assert out.startswith("Scan error") is (not names)


def _exposure_report(*statuses):
    from openosint.exposure.models import CheckResult, ExposureReport

    checks = tuple(CheckResult(name, status, "passive") for name, status in statuses)
    return ExposureReport(
        domain="example.com",
        registrable_domain="example.com",
        checked_at="2026-01-01T00:00:00+00:00",
        duration_ms=1,
        checks=checks,
        score=None,
        grade=None,
        score_is_partial=False,
        grade_capped_by_critical=False,
        excluded_checks=tuple(name for name, status in statuses if status != "ok"),
        findings=(),
    )


@pytest.mark.parametrize(
    ("statuses", "code"),
    [
        ((("email", "error"), ("registration", "error"), ("tls", "skipped"), ("http_headers", "error")), 1),
        ((("email", "ok"), ("registration", "error"), ("tls", "error"), ("http_headers", "error")), 0),
    ],
)
def test_exposure_exit_code_is_1_only_when_no_check_completed(monkeypatch, capsys, statuses, code):
    from openosint import exposure

    async def fake(*args, **kwargs):
        return _exposure_report(*statuses)

    monkeypatch.setattr(exposure, "run_exposure", fake)
    monkeypatch.setattr(cli, "_may_contact", lambda domain: False)
    monkeypatch.setattr("sys.argv", ["openosint", "--json", "exposure", "example.com"])
    if code:
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
        assert exit_info.value.code == code
    else:
        cli.main()
    assert json.loads(capsys.readouterr().out)["domain"] == "example.com"


@pytest.mark.parametrize(("tool_result", "code"), [("Scan error: offline", 1), ("[+] found something", 0)])
def test_playbook_exit_code_follows_completed_steps(monkeypatch, capsys, tmp_path, tool_result, code):
    async def step(*args, **kwargs):
        return tool_result

    for name in ("search_whois", "search_dns", "generate_dorks", "search_domain", "search_footprint"):
        monkeypatch.setitem(runner.TOOL_MAP, name, step)
    monkeypatch.setattr(runner, "_missing_requirements", lambda tool: ([], None))
    monkeypatch.setattr(runner, "is_tool_enabled", lambda tool: True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["openosint", "--no-pdf", "playbook", "domain", "example.com"])
    if code:
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
        assert exit_info.value.code == code
    else:
        cli.main()
    assert (tmp_path / "reports").is_dir()
