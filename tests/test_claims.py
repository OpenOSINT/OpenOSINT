"""Claims that a test or a tester showed to be too strong do not come back."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
PUBLIC = [ROOT / "README.md", ROOT / "llms.txt", ROOT / "docs/llms.txt", ROOT / "publiccode.yml",
          *(ROOT / "site/content/docs").glob("*.md"), *(ROOT / "site/content/pages").glob("*.html"),
          *(ROOT / "site/content/partials").glob("*.html"), *(ROOT / "site/layouts").glob("*.html"),
          ROOT / "scripts/render_social_card.py",
          *(ROOT / "site/data").glob("*.yaml"), *(ROOT / "docs").glob("*.md"), *(ROOT / "docs/integrations").glob("*.md")]
TOO_STRONG = [
    r"every finding (cites|shown)", r"never as .{0,3}nothing found", r"every sentence that names that record",
    r"can never enable (active tools|them)", r"never (sends|transmits) it anywhere", r"Threat: clean", r"Proxy: No\b",
    r"which call produced (each|every)",
]


@pytest.mark.parametrize("pattern", TOO_STRONG)
def test_a_claim_that_was_too_strong_stays_out(pattern):
    allowed = "site/content/docs/agent-skill.md"  # quotes the skill's rule as a rule
    found = [str(p.relative_to(ROOT)) for p in PUBLIC if re.search(pattern, p.read_text(encoding="utf-8"), re.I)]
    assert [p for p in found if p != allowed] == []


def test_search_descriptions_and_link_previews_do_not_claim_it_either():
    """They are in the built pages' <meta> tags, which a reader of the page does not see."""
    tags = {str(p.relative_to(ROOT)): re.findall(r"<meta [^>]*>", p.read_text(encoding="utf-8")) for p in (ROOT / "docs").rglob("*.html")}
    assert any('name="description"' in t for t in tags["docs/index.html"])
    assert [(p, t) for p, found in tags.items() for t in found if any(re.search(x, t, re.I) for x in TOO_STRONG)] == []


@pytest.mark.parametrize("name", ["site/content/docs/safety.md", "docs/self-hosting-for-public-bodies.md", "CHANGELOG.md"])
def test_the_limits_of_the_filter_are_stated_with_their_numbers(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    numbers = text[text.index("20 in Spanish") - 200:] if "20 in Spanish" in text else text[text.index("20 of 25 in Spanish") - 200:]
    for number in ("16", "17", "15"):
        assert re.search(rf"\b{number}\b", numbers[:1500]), number


@pytest.mark.parametrize("post", ["ip-intelligence-guide", "ip-reputation-osint", "claude-code-osint", "osint-ai-agents", "ollama-osint"])
def test_dated_posts_carry_a_correction(post):
    assert "Correction, 18 December 2026." in (ROOT / f"site/content/blog/{post}.html").read_text(encoding="utf-8")


def test_the_visible_home_page_says_what_the_list_does():
    for page in ("site/layouts/home.html", "docs/index.html"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert "which call produced" not in text and "lists which checks ran, failed or did not run" in text
    built = [p for p in (ROOT / "docs").rglob("*.html") if re.search(r"which call produced (each|every)", p.read_text(encoding="utf-8"), re.I)]
    assert built == []
