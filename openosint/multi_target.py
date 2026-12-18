# openosint/multi_target.py
"""
Multi-target investigation support.

Runs independent OSINT investigations for multiple targets in parallel
via asyncio.gather().  Each target gets its own timestamped report file.
A consolidated summary report is generated after all targets complete.

Maximum 10 targets per run.
"""

from __future__ import annotations

import asyncio
import logging
import warnings
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from openosint.agent import AgentResponse
from openosint.checks_report import narrative_of, preamble, section
from openosint.tool_policy import ENV_MAX_CALLS, ENV_MAX_CALLS_MULTI, ToolBudget, max_tool_calls_multi

logger = logging.getLogger(__name__)

MAX_TARGETS = 10


class AllTargetsFailed(RuntimeError):
    """No target was investigated; the text is the summary with each reason."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def parse_targets(source: str) -> list[str]:
    """
    Parse a target list from *source*.

    If *source* is the path of an existing file, read one target per line.
    Otherwise treat *source* as comma-separated inline targets. Raises ValueError when it
    looks like a path and there is no such file: a path must not be sent out as a target.
    """
    p = Path(source)
    if p.exists() and p.is_file():
        lines = p.read_text(encoding="utf-8").splitlines()
        return [ln.strip() for ln in lines if ln.strip()]
    if "," not in source and "://" not in source and ("/" in source or p.suffix.lower() in (".txt", ".csv", ".list")):
        raise ValueError(f"No such file: {source}")
    return [t.strip() for t in source.split(",") if t.strip()]


async def _investigate_one(
    target: str,
    make_agent: Callable[[], Any],
    reports_dir: Path,
    date_prefix: str,
    budget: ToolBudget,
) -> tuple[str, AgentResponse]:
    """Run one investigation and persist its report."""
    agent = make_agent()
    logger.info("Multi-target: investigating %s", target)
    response = await agent.run(prompt=f"Investigate: {target}", budget=budget)

    if response.content and "##" in (narrative := narrative_of(response.content)) and len(narrative) > 300:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in target)
        path = reports_dir / f"{date_prefix}_{safe}_report.md"
        path.write_text(response.content, encoding="utf-8")
        logger.info("Saved: %s", path)

    return target, response


def _build_summary(results: list[tuple[str, AgentResponse]], date_prefix: str) -> str:
    lines = [
        "# OpenOSINT Multi-Target Investigation Summary",
        "",
        f"**Date:** {date_prefix}  ",
        f"**Targets investigated:** {len(results)}",
        "",
        "---",
        "",
    ]
    for target, response in results:
        lines.append(f"## {target}")
        lines.append("")
        if response.error:
            lines += [response.checks or section([]), "", f"**Error:** {response.error}"]
        elif response.content:
            content = narrative_of(response.content)
            head = response.content.removesuffix(content) if content != response.content else preamble([])
            lines += [head.strip(), ""]
            summary_start = content.find("## Summary")
            conclusion_start = content.find("## Conclusion")
            if summary_start != -1:
                end = conclusion_start if conclusion_start != -1 else len(content)
                lines.append(content[summary_start:end].strip())
            else:
                excerpt = content[:500].strip()
                if len(content) > 500:
                    excerpt += "…"
                lines.append(excerpt)
        else:
            lines += [response.checks or section([]), "", "**Error:** the model returned no text, so there is no result for this target."]
        lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _default_agent(api_key: str | None) -> Callable[[], Any]:
    """The agent for callers that do not choose one. OPENOSINT_PROVIDER wins over an Anthropic key."""
    from openosint import providers

    if api_key:
        warnings.warn(
            "run_multi_target(api_key=...) is deprecated: pass make_agent, see openosint.providers.",
            DeprecationWarning,
            stacklevel=3,
        )
    name = providers.from_env() or (providers.ANTHROPIC if api_key else providers.resolve(None))
    return lambda: providers.make_agent(name, api_key=api_key)


async def run_multi_target(
    targets: list[str],
    api_key: str | None = None,
    is_pdf_disabled: bool = False,
    *,
    make_agent: Callable[[], Any] | None = None,
) -> str:
    """
    Investigate targets in parallel using asyncio.gather().

    Parameters
    ----------
    targets:
        List of OSINT targets (emails, usernames, domains, IPs, names).
        Maximum ``MAX_TARGETS`` entries.
    api_key:
        Deprecated. An Anthropic API key, used when *make_agent* is not given and OPENOSINT_PROVIDER
        does not name another provider.
    is_pdf_disabled:
        When True, skip PDF generation for the summary report.
    make_agent:
        Builds one agent per target (see openosint.providers). Called once before anything runs,
        so a missing provider stops the whole run. Without it, the configured provider is used.

    Returns
    -------
    str
        Markdown summary report (also written to ``reports/``).

    Raises
    ------
    ValueError
        If more than ``MAX_TARGETS`` targets are supplied, or no AI provider can be used.
    AllTargetsFailed
        If no target was investigated; its text is the summary.
    """
    if len(targets) > MAX_TARGETS:
        raise ValueError(
            f"Multi-target investigation supports at most {MAX_TARGETS} targets; "
            f"got {len(targets)}. Split into smaller batches."
        )
    if not targets:
        return "No targets provided."

    make_agent = make_agent or _default_agent(api_key)
    make_agent()
    reports_dir = Path("reports")
    reports_dir.mkdir(exist_ok=True)
    date_prefix = datetime.now().strftime("%Y-%m-%d")

    # One budget for the whole run: N targets must not mean N x OPENOSINT_MAX_TOOL_CALLS.
    budget = ToolBudget(limit=max_tool_calls_multi())
    tasks = [_investigate_one(target, make_agent, reports_dir, date_prefix, budget) for target in targets]
    results: list[tuple[str, AgentResponse]] = await asyncio.gather(*tasks)

    summary = _build_summary(results, date_prefix)
    if budget.denied:
        summary = f"> ⚠ {budget.message().replace(ENV_MAX_CALLS, ENV_MAX_CALLS_MULTI)}\n\n" + summary

    summary_path = reports_dir / f"{date_prefix}_summary.md"
    summary_path.write_text(summary, encoding="utf-8")
    logger.info("Summary report: %s", summary_path)

    if not is_pdf_disabled:
        try:
            from openosint.pdf_report import generate_pdf_report

            await generate_pdf_report(summary_path)
        except Exception:
            logger.debug("PDF skipped for summary.", exc_info=True)

    if all(response.error or not response.content for _, response in results):
        raise AllTargetsFailed(summary)
    return summary
