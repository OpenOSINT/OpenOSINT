# openosint/json_output.py
"""
JSON export utility for OpenOSINT tool results.

Provides a consistent schema for structured output across the CLI and MCP server.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from openosint.outcome import Outcome, classify


def format_tool_result(
    tool: str,
    target: str,
    result: str,
    error: str | None = None,
) -> dict:
    """
    Build a structured dict representing one tool's output.

    Schema
    ------
    {
        "tool":      str,        # tool name
        "target":    str,        # target passed to the tool
        "timestamp": str,        # ISO-8601 UTC timestamp
        "outcome":   str,        # "found", "not_found" or "not_checked"
        "results":   list[str],  # non-empty output lines
        "error":     str | null  # why the check did not complete; the same text stays in "results",
                                 # which the hosted service reads to tell an error from an answer
    }
    """
    lines = [ln for ln in result.splitlines() if ln.strip()] if result else []
    outcome = Outcome.NOT_CHECKED if error else classify(result)
    if outcome is Outcome.NOT_CHECKED and not error:
        error = "\n".join(lines) or "the tool returned no output"
    return {
        "tool": tool,
        "target": target,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "outcome": outcome.value,
        "results": lines,
        "error": error,
    }


def to_json(
    tool: str,
    target: str,
    result: str,
    error: str | None = None,
) -> str:
    """Return a pretty-printed JSON string of the tool result."""
    return json.dumps(format_tool_result(tool, target, result, error), indent=2)
