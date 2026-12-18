"""An empty reply with status 200 is not "nothing found"."""

from __future__ import annotations

import pytest

from openosint.checks_report import Check, checks_from_text, finalize
from openosint.outcome import Outcome, classify
from openosint.tools import search_breach, search_virustotal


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
