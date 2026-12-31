"""Scanner tests: the real sherlock library against a local server."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
import requests
from src import scanner
from src.scanner import scan_chunk


async def test_reports_found_and_not_found_sites(site):
    result = await scan_chunk("alice", {"A": site("found"), "B": site("missing"), "C": site("zipped")})
    assert [hit["platform"] for hit in result.hits] == ["A", "C"]
    assert result.not_found == 1
    assert result.skipped == {}


async def test_hit_has_no_category_and_carries_the_time_of_its_own_check(site):
    before = datetime.now(timezone.utc)
    result = await scan_chunk("alice", {"A": site("found")})
    [hit] = result.hits
    assert set(hit) == {"username", "platform", "url", "checkedAt"}
    assert before <= datetime.fromisoformat(hit["checkedAt"]) <= datetime.now(timezone.utc)


@pytest.mark.parametrize("route", ["bomb", "redirect-bomb", "big"])
async def test_oversized_body_is_skipped_not_found_or_missing(site, route):
    result = await scan_chunk("alice", {"Huge": site(route), "A": site("found")})
    assert result.skipped == {"Huge": "tooLarge"}
    assert [hit["platform"] for hit in result.hits] == ["A"]
    assert result.not_found == 0


async def test_size_cap_counts_decompressed_bytes_while_streaming(site, monkeypatch):
    """The bomb is ~1 MB on the wire and 1 GB unpacked: reading must stop just past the cap."""
    seen = []
    original = scanner._too_large

    def spy(size):
        seen.append(size)
        return original(size)

    monkeypatch.setattr(scanner, "_too_large", spy)
    await scan_chunk("alice", {"Huge": site("bomb")})
    assert scanner.MAX_BODY_BYTES < max(seen) <= scanner.MAX_BODY_BYTES + scanner.READ_BYTES


async def test_body_under_the_cap_is_read_whole(site):
    result = await scan_chunk("alice", {"A": site("4mb")})
    assert [hit["platform"] for hit in result.hits] == ["A"]


async def test_slow_drip_is_cut_off_by_the_body_deadline(site, monkeypatch):
    monkeypatch.setattr(scanner, "MAX_BODY_SECONDS", 0.5)
    result = await scan_chunk("alice", {"Slow": site("drip")})
    assert result.skipped == {"Slow": "timeout"}


async def test_dropped_connection_is_an_error_not_a_missing_account(site):
    result = await scan_chunk("alice", {"Gone": site("drop"), "B": site("missing")})
    assert result.skipped == {"Gone": "error"}
    assert result.not_found == 1


@pytest.mark.parametrize("status, is_skipped", [("404", False), ("429", True), ("403", True), ("503", True)])
async def test_refused_status_check_is_blocked_not_missing(site, status, is_skipped):
    result = await scan_chunk("alice", {"S": site(status, "status_code")})
    assert result.skipped == ({"S": "blocked"} if is_skipped else {})
    assert result.not_found == (0 if is_skipped else 1)


async def test_username_a_site_does_not_allow_is_not_applicable(site):
    result = await scan_chunk("alice", {"R": {**site("found"), "regexCheck": "^[0-9]+$"}, "B": site("missing")})
    assert (result.not_applicable, result.not_found, result.skipped) == (1, 1, {})


@pytest.mark.parametrize("route", ["drip", "drip-headers"])
async def test_one_hanging_site_does_not_cost_the_answers_of_the_others(site, monkeypatch, route):
    monkeypatch.setattr(scanner, "CHUNK_SECONDS", 1)
    started = time.monotonic()
    result = await scan_chunk("alice", {"Slow": site(route), "A": site("found"), "B": site("missing")})
    assert time.monotonic() - started < 5
    assert result.skipped == {"Slow": "timeout"}
    assert [hit["platform"] for hit in result.hits] == ["A"]
    assert result.not_found == 1


async def test_chunk_that_fails_is_reported_as_skipped():
    result = await scan_chunk("alice", {"Broken": {}, "B": {}})
    assert result.skipped == {"Broken": "error", "B": "error"}


def test_redirect_bodies_are_not_kept():
    response = requests.Response()
    response.status_code, response.headers["Location"], response.raw = 302, "/x", MagicMock()
    scanner._limit_body(response)
    assert response.content == b""
    response.raw.read1.assert_not_called()


async def test_scan_releases_threads_and_leaves_the_catalog_untouched(site):
    """The leak: sherlock stored each response in the shared catalog, which kept 20 threads per chunk alive."""
    chunk = {f"S{i}": site("drop" if i % 4 == 0 else "found") for i in range(20)}
    before = {name: dict(info) for name, info in chunk.items()}
    await scan_chunk("alice", chunk)
    baseline = threading.active_count()
    for _ in range(5):
        await scan_chunk("alice", chunk)
    assert threading.active_count() <= baseline + 20  # leaked: +100
    assert chunk == before
