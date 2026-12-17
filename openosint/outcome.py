"""The three cases a check can end in: found, not found, not checked.

Tools return text. A failure, a missing key, a refused input or a disabled tool is "not checked",
and must never be shown as "nothing found". Every interface and report asks this module.

A result can be found or not found and still be incomplete: the parts that gave no answer are named
on lines that start with ``NOT_CHECKED_LINE``.
"""

from __future__ import annotations

from enum import Enum

NOT_CHECKED_LINE = "[not checked]"


class Outcome(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    NOT_CHECKED = "not_checked"


_NOT_CHECKED_PREFIXES = (
    "scan error", "internal error", "network error", "connection error", "tool error", "tool call",
    "error:", "unknown tool", "invalid ", "domain cannot be empty", NOT_CHECKED_LINE,
)
_NOT_CHECKED_MARKERS = ("[key_required]", '"disabled_in_passive_mode"')
_NOT_FOUND_PREFIXES = ("no ", "[github] no users found")


def classify(result: str | None) -> Outcome:
    text = (result or "").strip()
    lowered = text.lower()
    if not text or lowered.startswith(_NOT_CHECKED_PREFIXES) or any(m in text for m in _NOT_CHECKED_MARKERS):
        return Outcome.NOT_CHECKED
    first = lowered.split("\n", 1)[0]
    if lowered.startswith(_NOT_FOUND_PREFIXES) or (first.startswith("domain '") and first.endswith("does not exist.")):
        return Outcome.NOT_FOUND
    return Outcome.FOUND


def failure_text(result: str | None) -> str:
    """One line saying why a check did not complete."""
    text = (result or "").strip()
    return text.split("\n", 1)[0].removeprefix("Scan error: ") if text else "the tool returned no output"
