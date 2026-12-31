"""OpenOSINT Username Recon — Apify Actor.

Given one or more usernames, uses sherlock (NSFW sites excluded) to discover
which platforms they are registered on. Monetized via Apify pay-per-event: one
`username-scanned` charge per username that at least one site gave an answer
for, not per account found, so the cost is known up front. A username no site
answered for, or whose scan the run time budget cut short, is never charged.

Sherlock's catalog is scanned in small chunks, and the accounts found are pushed
after each one. Every site that gave no answer is counted and named, with the
reason, in the `SUMMARY` key-value-store record: "skipped" never looks like
"not found".
"""

from __future__ import annotations

import re
import secrets
import time
from collections import Counter
from collections.abc import AsyncIterator
from datetime import datetime, timezone

from apify import Actor

from openosint.tools.search_username import build_sherlock_site_data

from .scanner import NOT_ATTEMPTED, SKIP_REASONS, ChunkResult, scan_chunk, skip_all

# Event name — this MUST match exactly what you configure in the Apify
# Console under Publication > Monetization.
EVENT_USERNAME_SCANNED = "username-scanned"

# One record with the coverage of each username; linked in output_schema.json.
SUMMARY_KV_KEY = "SUMMARY"

MAX_USERNAMES_PER_RUN = 20
# Typical platform username charset. openosint refuses a leading "." or "-".
_USERNAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,38}")

# sherlock runs at most 20 requests at a time whatever the chunk size, but holds
# every response of the chunk until it ends: this is what bounds memory.
_CHUNK_SIZE = 40
# Wall-clock budget, checked between chunks. 20 usernames plus the control scan
# take about 33 minutes at 1 GB (94 s per scan measured on live sites).
_MAX_RUN_SECONDS = 2400

# Never queried: dmoj.ca answers sherlock with a 1 GB gzip bomb.
_EXCLUDED_SITES = frozenset({"DMOJ"})
# Sites known (from manual testing) to report "claimed" for usernames that don't
# exist anywhere, on top of whatever the control scan of each run finds.
_KNOWN_NOISY_SITES = frozenset({"F3.cool", "Code Snippet Wiki"})

STATUS_SCANNED = "scanned"
STATUS_PARTIAL = "partial"  # the run time budget ended mid-scan: delivered, not charged
STATUS_FAILED = "failed"
STATUS_NOT_SCANNED = "not_scanned"
_DELIVERED = frozenset({STATUS_SCANNED, STATUS_PARTIAL})


def validate_usernames(raw: list) -> tuple[list[str], list[str]]:
    """Dedupe and split raw input into (valid, rejected) usernames."""
    names = [name for name in dict.fromkeys(str(item).strip() for item in raw) if name]
    valid = [name for name in names if _USERNAME_RE.fullmatch(name)]
    rejected = [name for name in names if not _USERNAME_RE.fullmatch(name)]
    return valid, rejected


def load_site_catalog() -> dict:
    return {name: info for name, info in build_sherlock_site_data().items() if name not in _EXCLUDED_SITES}


def chunk_site_data(site_data: dict, size: int = _CHUNK_SIZE) -> list[dict]:
    """Split a sherlock site-data dict into a list of smaller dicts of at most `size` sites."""
    items = list(site_data.items())
    return [dict(items[i : i + size]) for i in range(0, len(items), size)]


def generate_control_username() -> str:
    """
    A random username, virtually guaranteed to be unregistered everywhere.

    Scanned once per run to detect sites that report a false "claimed" result
    (e.g. a wildcard or parked-domain response). Kept short (12 hex chars) so
    sites with tight username-length limits still accept it.
    """
    return secrets.token_hex(6)


async def scan_chunks(username: str, chunks: list[dict], run_deadline: float) -> AsyncIterator[ChunkResult]:
    """Yield one result per chunk. Chunks past the run deadline come back as not attempted."""
    for chunk in chunks:
        if time.monotonic() > run_deadline:
            yield skip_all(chunk, NOT_ATTEMPTED)
        else:
            yield await scan_chunk(username, chunk)


async def find_noisy_platforms(chunks: list[dict], run_deadline: float) -> frozenset[str]:
    """Sites that claim a username nobody registered: their hits mean nothing in this run."""
    results = [result async for result in scan_chunks(generate_control_username(), chunks, run_deadline)]
    if not any(result.hits or result.not_found for result in results):
        Actor.log.warning("Control scan for false positives failed entirely; proceeding without it.")
    flagged = frozenset(hit["platform"] for result in results for hit in result.hits) - _KNOWN_NOISY_SITES
    if flagged:
        Actor.log.info(f"Control scan flagged {len(flagged)} noisy site(s) this run: {sorted(flagged)}")
    return flagged | _KNOWN_NOISY_SITES


def scan_status(has_answer: bool, was_cut_short: bool) -> str:
    if not has_answer:
        return STATUS_FAILED
    return STATUS_PARTIAL if was_cut_short else STATUS_SCANNED


def summarize(results: list[ChunkResult], noisy: frozenset[str]) -> dict:
    """Coverage of one username. The five site counts add up to sitesTotal."""
    platforms = [hit["platform"] for result in results for hit in result.hits]
    skipped = {name: reason for result in results for name, reason in result.skipped.items()}
    by_reason = Counter(skipped.values())
    not_found = sum(result.not_found for result in results)
    not_applicable = sum(result.not_applicable for result in results)
    accounts_found = sum(platform not in noisy for platform in platforms)
    return {
        "status": scan_status(bool(accounts_found or not_found), by_reason[NOT_ATTEMPTED] > 0),
        "accountsFound": accounts_found,
        "sitesNotFound": not_found,
        "sitesSkipped": len(skipped),
        "sitesNotApplicable": not_applicable,
        "sitesUnreliable": sum(platform in noisy for platform in platforms),
        "sitesTotal": len(platforms) + not_found + len(skipped) + not_applicable,
        "skippedByReason": {reason: by_reason[reason] for reason in SKIP_REASONS},
        "skippedSites": skipped,
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }


async def scan_and_push(username: str, chunks: list[dict], run_deadline: float, noisy: frozenset[str]) -> dict:
    """Scan one username, pushing accounts as each chunk completes. Returns its summary."""
    results: list[ChunkResult] = []
    async for result in scan_chunks(username, chunks, run_deadline):
        rows = [hit for hit in result.hits if hit["platform"] not in noisy]
        if rows:
            await Actor.push_data(rows)
        results = [*results, result]
    return summarize(results, noisy)


async def load_summaries(usernames: list[str]) -> dict[str, dict]:
    """Start from the saved record: if Apify restarts the run, nothing is scanned or charged twice."""
    saved = await Actor.get_value(SUMMARY_KV_KEY) or {}
    done = {name: entry for name, entry in saved.items() if entry.get("status") in _DELIVERED}
    return {username: done.get(username, {"status": STATUS_NOT_SCANNED}) for username in usernames}


async def scan_all(usernames: list[str], chunks: list[dict]) -> tuple[dict[str, dict], bool]:
    """Scan, deliver and charge each username. Returns (summaries, charge limit reached)."""
    charging_manager = Actor.get_charging_manager()
    run_deadline = time.monotonic() + _MAX_RUN_SECONDS
    summaries = await load_summaries(usernames)
    await Actor.set_value(SUMMARY_KV_KEY, summaries)
    noisy = await find_noisy_platforms(chunks, run_deadline)

    for username in usernames:
        if summaries[username]["status"] in _DELIVERED:
            continue
        if time.monotonic() > run_deadline:
            Actor.log.warning(f"Run time budget spent: stopping before '{username}'.")
            break
        if charging_manager.is_event_charge_limit_reached(EVENT_USERNAME_SCANNED):
            Actor.log.info(f"Charge limit reached: stopping before '{username}'.")
            return summaries, True

        summary = await scan_and_push(username, chunks, run_deadline, noisy)
        summaries = {**summaries, username: summary}
        # Saved before charging: a username without accounts has no dataset row,
        # so this record is what is delivered for it.
        await Actor.set_value(SUMMARY_KV_KEY, summaries)
        if summary["status"] == STATUS_SCANNED:
            await Actor.charge(EVENT_USERNAME_SCANNED)
        Actor.log.info(
            f"{username}: {summary['accountsFound']} account(s) found, {summary['sitesNotFound']} site(s) without one, "
            f"{summary['sitesSkipped']} skipped"
        )
    return summaries, False


def build_status(summaries: dict[str, dict], limit_reached: bool) -> str:
    def named(status: str) -> list[str]:
        return [username for username, summary in summaries.items() if summary["status"] == status]

    scanned, partial = named(STATUS_SCANNED), named(STATUS_PARTIAL)
    delivered = [summaries[username] for username in [*scanned, *partial]]
    failed, not_scanned = named(STATUS_FAILED), named(STATUS_NOT_SCANNED)
    skipped = sum(summary["sitesSkipped"] for summary in delivered)
    parts = [
        f"{sum(summary['accountsFound'] for summary in delivered)} account(s) found for "
        f"{len(scanned)}/{len(summaries)} username(s) scanned"
    ]
    if skipped:
        parts = [*parts, f"{skipped} site check(s) skipped, result unknown (see {SUMMARY_KV_KEY})"]
    if partial:
        parts = [*parts, f"{len(partial)} partial, not charged (run time budget spent): {', '.join(partial)}"]
    if failed:
        parts = [*parts, f"{len(failed)} failed: {', '.join(failed)}"]
    if not_scanned:
        reason = "charge limit reached" if limit_reached else "run time budget spent"
        parts = [*parts, f"{len(not_scanned)} username(s) not scanned ({reason})"]
    return "; ".join(parts)


def input_error(valid: list[str], rejected: list[str]) -> str | None:
    """The message to fail the run with, or None if the input can be scanned."""
    if not valid and not rejected:
        return "No usernames provided in input."
    if not valid:
        return "No valid usernames left after validation."
    if len(valid) > MAX_USERNAMES_PER_RUN:
        return (
            f"{len(valid)} valid username(s) provided, but the limit is "
            f"{MAX_USERNAMES_PER_RUN} per run. Split this into multiple runs."
        )
    return None


async def main() -> None:
    async with Actor:
        actor_input = await Actor.get_input() or {}
        usernames, rejected = validate_usernames(actor_input.get("usernames") or [])
        if rejected:
            Actor.log.warning(f"Skipping {len(rejected)} malformed username(s): {', '.join(rejected)}")
        if error := input_error(usernames, rejected):
            await Actor.fail(status_message=error)
            return

        try:
            site_data = load_site_catalog()
        except Exception as exc:
            await Actor.fail(status_message=f"Could not load sherlock site catalog: {exc}")
            return

        chunks = chunk_site_data(site_data)
        Actor.log.info(
            f"Scanning {len(usernames)} username(s) across {len(site_data)} site(s) in {len(chunks)} chunk(s)."
        )
        summaries, limit_reached = await scan_all(usernames, chunks)

        status = build_status(summaries, limit_reached)
        if not any(summary["status"] in _DELIVERED for summary in summaries.values()) and not limit_reached:
            await Actor.fail(status_message=f"No results produced. {status}")
            return
        Actor.log.info(status)
        await Actor.set_status_message(status, is_terminal=True)
