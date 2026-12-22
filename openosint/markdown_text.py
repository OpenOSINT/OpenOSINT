"""Put text from outside (targets, page titles, record values) into a Markdown report as text."""

from __future__ import annotations

import re
from urllib.parse import quote

_SPECIAL = re.compile(r"[\\`~<>\[\]|]")
_NOT_IN_A_LINK = re.compile(r"[\s()<>\\|\[\]`]")


def inline(value: str) -> str:
    """One line of plain text: no HTML, image, link, code or table cell can start or end in it."""
    return _SPECIAL.sub(r"\\\g<0>", " ".join(value.split()))


def _fence_for(text: str, shortest: int) -> str:
    """More backticks than *text* has in a row, so it cannot close the code."""
    return "`" * max(shortest, *(len(run) + 1 for run in re.findall("`+", text)), 0)


def code(value: str) -> str:
    """An inline code span. A table cell needs its "|" escaped, also inside code."""
    text = " ".join(value.split()).replace("|", r"\|")
    ticks = _fence_for(text, 1)
    pad = " " if "`" in text else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def block(text: str) -> str:
    """A fenced code block."""
    ticks = _fence_for(text, 3)
    return f"{ticks}\n{text.strip()}\n{ticks}"


def link(text: str, url: str) -> str:
    """A link to a web page; only the text when *url* is not a web address."""
    if not url.startswith(("http://", "https://")):
        return inline(text)
    return f"[{inline(text)}]({_NOT_IN_A_LINK.sub(lambda m: quote(m[0]), url)})"
