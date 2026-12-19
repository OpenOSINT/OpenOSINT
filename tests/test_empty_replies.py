"""An empty reply with status 200 is not "nothing found"."""

from __future__ import annotations

import sys
import types

import pytest

from openosint.checks_report import Check, checks_from_text, finalize
from openosint.outcome import Outcome, classify, not_checked_parts
from openosint.tools import search_abuseipdb, search_breach, search_github, search_ip2location, search_shodan, search_virustotal


class Reply:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _answer(monkeypatch, module, body, status=200):
    monkeypatch.setattr(module.requests, "get", lambda *a, **k: Reply(body, status))


@pytest.mark.parametrize("body", [{}, [], None, {"message": "ok"}])
async def test_breach_search_says_the_reply_was_empty(monkeypatch, body):
    _answer(monkeypatch, search_breach, body)
    out = await search_breach.run_breach_osint("commercial@openosint.tech", api_key="x")
    assert classify(out) is Outcome.NOT_CHECKED and "empty or unexpected reply" in out


async def test_breach_search_still_reports_none_found_and_found(monkeypatch):
    _answer(monkeypatch, search_breach, None, 404)
    assert classify(await search_breach.run_breach_osint("a@example.com", api_key="x")) is Outcome.NOT_FOUND
    _answer(monkeypatch, search_breach, [{"Name": "Adobe"}])
    assert "Adobe" in await search_breach.run_breach_osint("a@example.com", api_key="x")


@pytest.mark.parametrize("target", ["openosint.tech", "192.0.2.1", "a" * 64])
@pytest.mark.parametrize("body", [{}, None, [], {"data": {}}, {"data": None}, {"data": {"attributes": {}}}])
async def test_virustotal_says_the_reply_was_empty(monkeypatch, target, body):
    _answer(monkeypatch, search_virustotal, body)
    out = await search_virustotal.run_virustotal_osint(target, api_key="x")
    assert classify(out) is Outcome.NOT_CHECKED and "empty reply" in out and "Malicious: 0" not in out


async def test_virustotal_without_scan_counts_supports_no_claim(monkeypatch):
    _answer(monkeypatch, search_virustotal, {"data": {"attributes": {"registrar": "X"}}})
    out = await search_virustotal.run_virustotal_osint("openosint.tech", api_key="x")
    assert "Registrar: X" in out and "[not checked] scan results" in out and "Malicious" not in out
    claim = "The domain is not malicious."
    first = finalize(claim, [Check("search_virustotal", "openosint.tech", out)])
    assert claim not in first and claim not in finalize(claim, checks_from_text(first))


async def test_virustotal_with_counts_is_unchanged(monkeypatch):
    stats = {"malicious": 0, "suspicious": 1, "harmless": 60, "undetected": 9}
    _answer(monkeypatch, search_virustotal, {"data": {"attributes": {"last_analysis_stats": stats}}})
    out = await search_virustotal.run_virustotal_osint("openosint.tech", api_key="x")
    assert "Malicious: 0" in out and "Suspicious: 1" in out and "[not checked]" not in out


# -- AbuseIPDB, GitHub, Shodan ---------------------------------------------------

EMPTY = [{}, None, []]


def _is_failed(out):
    return classify(out) is Outcome.NOT_CHECKED and "empty or unexpected reply" in out


@pytest.mark.parametrize("body", [*EMPTY, {"data": {}}, {"data": None}, {"data": {"ipAddress": "192.0.2.1"}}])
async def test_abuseipdb_says_the_reply_was_empty(monkeypatch, body):
    async def fetch(*args):
        return body

    monkeypatch.setattr(search_abuseipdb, "_fetch_abuseipdb_data", fetch)
    out = await search_abuseipdb.run_abuseipdb_osint("192.0.2.1", api_key="x")
    assert _is_failed(out) and "0%" not in out


async def test_abuseipdb_with_a_score_of_zero_is_an_answer(monkeypatch):
    async def fetch(*args):
        return {"data": {"ipAddress": "192.0.2.1", "abuseConfidenceScore": 0, "totalReports": 0, "lastReportedAt": None}}

    monkeypatch.setattr(search_abuseipdb, "_fetch_abuseipdb_data", fetch)
    out = await search_abuseipdb.run_abuseipdb_osint("192.0.2.1", api_key="x")
    assert "Score: 0%" in out and "Total Reports: 0" in out and "Last Reported: Never" in out


def _github(monkeypatch, replies):
    """*replies*: part of the address → body; None is GitHub's 404."""

    async def get(session, url, params=None):
        return next(body for part, body in replies.items() if part in url)

    monkeypatch.setattr(search_github, "_get", get)


@pytest.mark.parametrize("body", [{}, [], {"message": "ok"}])
async def test_github_says_the_profile_reply_was_empty(monkeypatch, body):
    _github(monkeypatch, {"/users/": body, "/search/": {"items": []}})
    assert _is_failed(await search_github.run_github_osint("SonoTommy"))


@pytest.mark.parametrize("body", [*EMPTY, {"total_count": 0}, {"items": None}])
async def test_github_says_the_search_reply_was_empty(monkeypatch, body):
    _github(monkeypatch, {"/search/": body, "/users/": None})
    assert _is_failed(await search_github.run_github_osint("SonoTommy"))


async def test_github_without_a_match_is_nothing_found(monkeypatch):
    _github(monkeypatch, {"/search/": {"total_count": 0, "items": []}, "/users/": None})
    assert classify(await search_github.run_github_osint("SonoTommy")) is Outcome.NOT_FOUND


async def test_github_names_the_parts_that_gave_no_answer(monkeypatch):
    _github(monkeypatch, {"/users/SonoTommy/repos": {}, "/users/": {"login": "SonoTommy"}})
    assert "[not checked] repositories" in await search_github.run_github_osint("SonoTommy")
    _github(monkeypatch, {"/users/SonoTommy/repos": [{"name": "a"}], "/repos/": {}, "/users/": {"login": "SonoTommy"}})
    assert "[not checked] commit e-mails: 1 of 1" in await search_github.run_github_osint("SonoTommy")


def _shodan(monkeypatch, body):
    class Api:
        def __init__(self, key, proxies=None):
            pass

        def host(self, ip):
            return body

        def search(self, query, limit):
            return body

    monkeypatch.setitem(sys.modules, "shodan", types.SimpleNamespace(Shodan=Api, APIError=type("APIError", (Exception,), {})))


@pytest.mark.parametrize("query", ["192.0.2.1", "nginx"])
@pytest.mark.parametrize("body", [*EMPTY, {"total": 0}, {"data": None, "matches": None}])
async def test_shodan_says_the_reply_was_empty(monkeypatch, query, body):
    _shodan(monkeypatch, body)
    assert _is_failed(await search_shodan.run_shodan_osint(query, api_key="x"))


async def test_shodan_answers_are_unchanged(monkeypatch):
    _shodan(monkeypatch, {"total": 0, "matches": []})
    assert classify(await search_shodan.run_shodan_osint("nginx", api_key="x")) is Outcome.NOT_FOUND
    _shodan(monkeypatch, {"ip_str": "192.0.2.1", "data": [{"port": 443}]})
    assert "Open ports: 443" in await search_shodan.run_shodan_osint("192.0.2.1", api_key="x")


# -- a reply that says it is not complete ------------------------------------------


@pytest.mark.parametrize("body", [{"total_count": 0, "incomplete_results": True, "items": []}, {"total_count": 3, "items": []}])
async def test_github_search_that_did_not_finish_is_not_nothing_found(monkeypatch, body):
    _github(monkeypatch, {"/search/": body, "/users/": None})
    out = await search_github.run_github_osint("SonoTommy")
    assert classify(out) is Outcome.NOT_CHECKED and "did not finish" in out and "No users" not in out


async def test_github_search_that_did_not_finish_shows_what_it_has(monkeypatch):
    body = {"total_count": 1, "incomplete_results": True, "items": [{"login": "SonoTommy"}]}
    _github(monkeypatch, {"/search/": body, "/users/": None})
    out = await search_github.run_github_osint("SonoTommy")
    assert classify(out) is Outcome.FOUND and "SonoTommy" in out and not_checked_parts(out)


def test_shodan_matches_that_were_not_sent_are_not_nothing_found():
    with pytest.raises(search_shodan.OSINTError):
        search_shodan._format_search({"total": 7, "matches": []}, "x")


@pytest.mark.parametrize("stats", [{"harmless": 60}, {"malicious": 0, "suspicious": 0, "harmless": 0, "undetected": 0}])
async def test_virustotal_incomplete_counts_are_not_zero_detections(monkeypatch, stats):
    _answer(monkeypatch, search_virustotal, {"data": {"attributes": {"last_analysis_stats": stats}}})
    out = await search_virustotal.run_virustotal_osint("openosint.tech", api_key="x")
    assert "[not checked] scan results" in out and "Malicious" not in out


COUNTS = {"malicious": 2, "suspicious": 1, "harmless": 60, "undetected": 9}


@pytest.mark.parametrize("target", ["openosint.tech", "192.0.2.1", "a" * 64, "https://openosint.tech"])
@pytest.mark.parametrize("gap", [{}, {"x": None}], ids=["missing", "null"])
@pytest.mark.parametrize("name", COUNTS)
async def test_virustotal_a_count_that_was_not_sent_is_never_zero(monkeypatch, target, gap, name):
    stats = {k: v for k, v in COUNTS.items() if k != name} | ({name: None} if gap else {})
    body = {"data": {"id": "x", "attributes": {"status": "completed", "last_analysis_stats": stats}}}
    _answer(monkeypatch, search_virustotal, body)
    monkeypatch.setattr(search_virustotal.requests, "post", lambda *a, **k: Reply(body))
    monkeypatch.setattr(search_virustotal, "_POLL_DELAY", 0)
    out = await search_virustotal.run_virustotal_osint(target, api_key="x")
    assert f"{name.capitalize()}:" not in out and f"[not checked] scan results ({name})" in out
    assert all(f"[VirusTotal] {k.capitalize()}: {v}\n" in out for k, v in COUNTS.items() if k != name)
    assert ("FLAGGED" in out) is (name != "malicious")


def test_virustotal_analysis_still_running_is_not_a_result():
    stats = {"malicious": 0, "suspicious": 0, "harmless": 3, "undetected": 0}
    running = {"data": {"attributes": {"status": "in-progress", "stats": stats}}}
    done = {"data": {"attributes": {"status": "completed", "stats": stats}}}
    assert not_checked_parts(search_virustotal._format_url_analysis(running, "https://openosint.tech"))
    assert "Malicious: 0" in search_virustotal._format_url_analysis(done, "https://openosint.tech")


@pytest.mark.parametrize("body", [{}, [], None])
async def test_ip2location_says_the_reply_was_empty(monkeypatch, body):
    monkeypatch.setattr(search_ip2location, "_fetch_ip2location_data", lambda *a: body)
    assert _is_failed(await search_ip2location.run_ip2location_osint("192.0.2.1", api_key="x"))


@pytest.mark.parametrize("body", [{"matches": []}, {"matches": [], "total": None}])
async def test_shodan_empty_list_without_a_total_is_not_nothing_found(monkeypatch, body):
    _shodan(monkeypatch, body)
    out = await search_shodan.run_shodan_osint("nginx", api_key="x")
    assert classify(out) is Outcome.NOT_CHECKED and "No Shodan results" not in out


@pytest.mark.parametrize("total, shown", [({}, "(total not sent, showing 1)"), ({"total": None}, "(total not sent, showing 1)"), ({"total": 7}, "(7 total, showing 1)")])
async def test_shodan_shows_a_total_only_when_it_was_sent(monkeypatch, total, shown):
    _shodan(monkeypatch, {"matches": [{"ip_str": "192.0.2.1", "port": 80}], **total})
    out = await search_shodan.run_shodan_osint("nginx", api_key="x")
    assert shown in out and "192.0.2.1:80" in out and classify(out) is Outcome.FOUND


@pytest.mark.parametrize("body, code", [
    ({"error": {"error_code": 10001, "error_message": "Invalid API key MARKERkey."}}, "(code 10001)"),
    ({"error_code": "10002", "error_message": "MARKERkey"}, "(code 10002)"),
    ({"error": "MARKERkey", "ip": "192.0.2.1"}, "an error."),
    ({"error": {"error_code": "MARKERkey"}}, "an error."),
])
async def test_ip2location_error_with_status_200_is_a_failed_check(monkeypatch, body, code):
    _answer(monkeypatch, search_ip2location, body)
    out = await search_ip2location.run_ip2location_osint("192.0.2.1", api_key="x")
    assert classify(out) is Outcome.NOT_CHECKED and code in out and "MARKER" not in out


async def test_ip2location_answer_is_unchanged(monkeypatch):
    _answer(monkeypatch, search_ip2location, {"ip": "192.0.2.1", "country_name": "X", "is_proxy": False})
    out = await search_ip2location.run_ip2location_osint("192.0.2.1", api_key="x")
    assert classify(out) is Outcome.FOUND and "Country: X" in out and "is_proxy: false" in out
