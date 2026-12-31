"""Unit tests for openosint-username-recon: validation, coverage and billing.

Scans are always mocked here; see test_scanner.py for the real sherlock library.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.main import (
    _CHUNK_SIZE,
    EVENT_USERNAME_SCANNED,
    MAX_USERNAMES_PER_RUN,
    build_status,
    chunk_site_data,
    generate_control_username,
    load_site_catalog,
    main,
    scan_chunks,
    summarize,
    validate_usernames,
)
from src.scanner import SKIP_REASONS, ChunkResult

ACTOR_CONFIG = Path(__file__).parent.parent / ".actor"


class TestValidateUsernames:
    def test_accepts_well_formed_usernames(self):
        valid, rejected = validate_usernames(["johndoe", "octo-cat", "user.name_1"])
        assert valid == ["johndoe", "octo-cat", "user.name_1"]
        assert rejected == []

    def test_rejects_malformed_usernames(self):
        valid, rejected = validate_usernames(["ok_user", "has space", "semi;colon", ""])
        assert valid == ["ok_user"]
        assert "has space" in rejected
        assert "semi;colon" in rejected

    def test_rejects_a_leading_dot_or_hyphen(self):
        assert validate_usernames(["-rf", ".hidden"]) == ([], ["-rf", ".hidden"])

    def test_dedupes_preserving_first_occurrence_order(self):
        valid, rejected = validate_usernames(["alice", "bob", "alice", " bob "])
        assert valid == ["alice", "bob"]
        assert rejected == []

    def test_coerces_non_string_items(self):
        valid, rejected = validate_usernames([12345])
        assert valid == ["12345"]
        assert rejected == []


class TestChunkSiteData:
    def test_splits_into_chunks_of_requested_size(self):
        site_data = {f"site{i}": {} for i in range(10)}
        chunks = chunk_site_data(site_data, size=4)
        assert [len(c) for c in chunks] == [4, 4, 2]

    def test_preserves_all_sites_across_chunks(self):
        site_data = {f"site{i}": {"info": i} for i in range(9)}
        chunks = chunk_site_data(site_data, size=4)
        merged = {}
        for c in chunks:
            merged.update(c)
        assert merged == site_data

    def test_empty_site_data_returns_no_chunks(self):
        assert chunk_site_data({}, size=40) == []

    def test_default_chunk_size_matches_constant(self):
        site_data = {f"site{i}": {} for i in range(_CHUNK_SIZE + 1)}
        chunks = chunk_site_data(site_data)
        assert len(chunks) == 2


class TestGenerateControlUsername:
    def test_looks_like_a_plausible_short_username(self):
        username = generate_control_username()
        assert re.fullmatch(r"[0-9a-f]{12}", username)

    def test_is_not_constant_across_calls(self):
        usernames = {generate_control_username() for _ in range(5)}
        assert len(usernames) > 1


def hit(platform: str, username: str = "alice") -> dict:
    return {"username": username, "platform": platform, "url": f"https://{platform}/x", "checkedAt": "2026-12-30"}


def test_dmoj_is_never_queried():
    with patch("src.main.build_sherlock_site_data", return_value={"DMOJ": {}, "GitHub": {}}):
        assert load_site_catalog() == {"GitHub": {}}


async def test_chunks_past_the_run_deadline_are_not_attempted():
    with patch("src.main.scan_chunk", new=AsyncMock()) as scan:
        results = [r async for r in scan_chunks("alice", [{"a": {}}, {"b": {}}], time.monotonic() - 1)]
    scan.assert_not_called()
    assert [r.skipped for r in results] == [{"a": "notAttempted"}, {"b": "notAttempted"}]


class TestSummarize:
    def test_skipped_sites_are_counted_apart_from_not_found(self):
        results = [
            ChunkResult(hits=(hit("GitHub"), hit("Noisy")), not_found=3, not_applicable=1),
            ChunkResult(not_found=2, skipped={"Big": "tooLarge", "Slow": "timeout", "Slow2": "timeout"}),
        ]
        summary = summarize(results, frozenset({"Noisy"}))
        assert summary["accountsFound"] == 1
        assert summary["sitesNotFound"] == 5
        assert summary["sitesSkipped"] == 3
        assert summary["skippedByReason"] == {**dict.fromkeys(SKIP_REASONS, 0), "tooLarge": 1, "timeout": 2}
        assert summary["skippedSites"] == {"Big": "tooLarge", "Slow": "timeout", "Slow2": "timeout"}
        counts = ("accountsFound", "sitesNotFound", "sitesSkipped", "sitesNotApplicable", "sitesUnreliable")
        assert sum(summary[key] for key in counts) == summary["sitesTotal"] == 11

    def test_username_no_site_answered_for_is_failed(self):
        assert summarize([ChunkResult(not_applicable=2, skipped={"a": "error"})], frozenset())["status"] == "failed"

    def test_hits_on_unreliable_sites_alone_are_not_an_answer(self):
        assert summarize([ChunkResult(hits=(hit("F3.cool"),))], frozenset({"F3.cool"}))["status"] == "failed"


def test_status_message_says_why_usernames_were_not_scanned():
    summaries = {"a": {"status": "scanned", "accountsFound": 2, "sitesSkipped": 1}, "b": {"status": "not_scanned"}}
    assert "1 username(s) not scanned (charge limit reached)" in build_status(summaries, limit_reached=True)
    assert "1 username(s) not scanned (run time budget spent)" in build_status(summaries, limit_reached=False)


def test_max_usernames_per_run_matches_spec():
    assert MAX_USERNAMES_PER_RUN == 20


def test_dataset_schema_matches_the_rows_pushed():
    schema = json.loads((ACTOR_CONFIG / "dataset_schema.json").read_text())
    fields = list(hit("GitHub"))
    assert list(schema["fields"]["properties"]) == schema["fields"]["required"] == fields
    assert schema["views"]["overview"]["transformation"]["fields"] == fields


@pytest.fixture
def run_actor():
    """Run main() with a mocked Actor. `scans` maps a username to its result; others find nothing."""

    async def _run(
        usernames, scans=None, limit_checks=None, push_error=None, saved_summary=None, sites=1, seconds_per_chunk=0
    ):
        calls = []
        clock = MagicMock()
        clock.monotonic.return_value = 0
        actor = _run.actor = MagicMock()
        actor.__aenter__ = AsyncMock(return_value=actor)
        actor.__aexit__ = AsyncMock(return_value=False)
        actor.get_input = AsyncMock(return_value={"usernames": usernames})
        actor.get_value = AsyncMock(return_value=saved_summary)
        actor.fail = AsyncMock()
        actor.set_status_message = AsyncMock()
        actor.push_data = AsyncMock(side_effect=push_error or (lambda rows: calls.append(("push", rows))))
        actor.set_value = AsyncMock(side_effect=lambda _key, value: calls.append(("summary", value)))
        actor.charge = AsyncMock(side_effect=lambda event: calls.append(("charge", event)))
        manager = MagicMock()
        manager.is_event_charge_limit_reached = MagicMock(side_effect=limit_checks or (lambda _event: False))
        actor.get_charging_manager = MagicMock(return_value=manager)

        async def scan(username, _chunk):
            clock.monotonic.return_value += seconds_per_chunk
            return (scans or {}).get(username, ChunkResult(not_found=1))

        with (
            patch("src.main.Actor", actor),
            patch("src.main.build_sherlock_site_data", return_value={f"site{i}": {} for i in range(sites)}),
            patch("src.main.scan_chunk", new=scan),
            patch("src.main.time", clock),
        ):
            await main()
        return actor, calls

    return _run


class TestBilling:
    async def test_restarted_run_does_not_scan_or_charge_a_username_twice(self, run_actor):
        done = summarize([ChunkResult(not_found=1)], frozenset())
        actor, calls = await run_actor(["alice", "bob"], saved_summary={"alice": done, "bob": {"status": "not_scanned"}})
        assert actor.charge.call_count == 1
        assert calls[-2][1]["alice"] == done
        assert calls[-2][1]["bob"]["status"] == "scanned"

    async def test_charges_once_per_username_after_its_rows_and_summary(self, run_actor):
        _, calls = await run_actor(["alice"], {"alice": ChunkResult(hits=(hit("GitHub"),))})
        assert [name for name, _ in calls] == ["summary", "push", "summary", "charge"]
        assert calls[1][1] == [hit("GitHub")]
        assert calls[2][1]["alice"]["accountsFound"] == 1
        assert calls[3][1] == EVENT_USERNAME_SCANNED == "username-scanned"

    async def test_username_without_accounts_is_delivered_in_summary_then_charged(self, run_actor):
        actor, calls = await run_actor(["alice"])
        actor.push_data.assert_not_called()
        assert calls[-2][1]["alice"]["status"] == "scanned"
        assert calls[-1][0] == "charge"

    async def test_stops_before_scanning_once_limit_reached(self, run_actor):
        actor, calls = await run_actor(["alice", "bob", "carol"], limit_checks=[False, True])
        assert actor.charge.call_count == 1
        assert [s["status"] for s in calls[-2][1].values()] == ["scanned", "not_scanned", "not_scanned"]
        actor.fail.assert_not_called()

    async def test_does_not_charge_a_username_whose_scan_failed_entirely(self, run_actor):
        actor, _ = await run_actor(["alice", "bob"], {"alice": ChunkResult(skipped={"GitHub": "timeout"})})
        assert actor.charge.call_count == 1
        actor.fail.assert_not_called()

    async def test_username_cut_short_by_the_time_budget_is_delivered_as_partial_and_not_charged(self, run_actor):
        # Two chunks per scan: the control scan ends at 1000 s, alice at 2000 s, and
        # the 2400 s budget runs out between bob's two chunks.
        actor, calls = await run_actor(
            ["alice", "bob", "carol"],
            {"bob": ChunkResult(hits=(hit("GitHub", "bob"),))},
            sites=_CHUNK_SIZE + 1,
            seconds_per_chunk=500,
        )
        summary = [value for name, value in calls if name == "summary"][-1]
        assert [entry["status"] for entry in summary.values()] == ["scanned", "partial", "not_scanned"]
        assert summary["bob"]["accountsFound"] == 1
        assert summary["bob"]["skippedByReason"]["notAttempted"] == 1
        assert ("push", [hit("GitHub", "bob")]) in calls
        assert actor.charge.call_count == 1
        actor.fail.assert_not_called()
        assert "1 partial, not charged (run time budget spent): bob" in actor.set_status_message.call_args.args[0]

    async def test_run_with_only_a_partial_username_succeeds_without_a_charge(self, run_actor):
        actor, _ = await run_actor(["alice"], sites=_CHUNK_SIZE + 1, seconds_per_chunk=1000)
        actor.charge.assert_not_called()
        actor.fail.assert_not_called()

    async def test_restarted_run_keeps_a_partial_username_as_delivered(self, run_actor):
        partial = summarize([ChunkResult(not_found=1, skipped={"a": "notAttempted"})], frozenset())
        actor, calls = await run_actor(["alice"], saved_summary={"alice": partial})
        actor.charge.assert_not_called()
        assert calls[-1][1]["alice"] == partial

    async def test_failed_run_charges_nothing(self, run_actor):
        actor, _ = await run_actor(["alice"], {"alice": ChunkResult(skipped={"GitHub": "tooLarge"})})
        actor.charge.assert_not_called()
        actor.fail.assert_called_once()

    async def test_username_is_not_charged_if_its_rows_could_not_be_pushed(self, run_actor):
        with pytest.raises(RuntimeError):
            await run_actor(["alice"], {"alice": ChunkResult(hits=(hit("GitHub"),))}, push_error=RuntimeError("down"))
        run_actor.actor.charge.assert_not_called()

    async def test_too_many_usernames_fail_with_a_clear_message_before_any_scan(self, run_actor):
        actor, calls = await run_actor([f"user{i}" for i in range(21)])
        assert calls == []
        assert "limit is 20 per run" in actor.fail.call_args.kwargs["status_message"]
