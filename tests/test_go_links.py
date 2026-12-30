"""data/go_links.json must point every go.openosint.tech slug at the exact sponsor, partner or deploy URL."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import requests

ROOT = Path(__file__).parent.parent
_SLUG_TO_SPONSOR = {"ip2location": "IP2Location.io", "testmu": "TestMu AI", "leakcheck": "LeakCheck"}
# An integration partner, not a sponsor, so not in sponsors.json. All its slugs stay: published READMEs link to them.
_PARTNER_URLS = {"IP2Location.io": "https://www.ip2location.io/?utm_source=openosint&utm_medium=readme&utm_campaign=ip2location"}
_PLACEMENTS = {"readme-badge", "readme-card", "site-block", "sponsors-page"}
_DEPLOY_SLUGS = {"deploy-railway/readme", "deploy-railway/docs"}
_RAILWAY_URL = (
    "https://railway.com/deploy/openosint"
    "?referralCode=Zk3zLF&utm_medium=integration&utm_source=template&utm_campaign=generic"
)


def _load_check_module():
    spec = importlib.util.spec_from_file_location("check_go_links", ROOT / "scripts" / "check_go_links.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cgl = _load_check_module()


def _table() -> dict[str, str]:
    return json.loads((ROOT / "data" / "go_links.json").read_text(encoding="utf-8"))


def test_go_links_cover_every_sponsor_and_placement():
    assert set(_table()) == {f"{s}/{p}" for s in _SLUG_TO_SPONSOR for p in _PLACEMENTS} | _DEPLOY_SLUGS


def test_every_slug_has_two_parts():
    """The redirect service rejects its whole table if one slug is bare."""
    assert [s for s in _table() if not re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", s)] == []


def test_deploy_links_go_to_one_railway_template_and_are_used():
    table = _table()
    assert {table[slug] for slug in _DEPLOY_SLUGS} == {_RAILWAY_URL}
    for slug, page in (("readme", "README.md"), ("docs", "docs/docs/web-ui/index.html")):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert text.count(f"https://go.openosint.tech/deploy-railway/{slug}\"") == 1
        assert "at no extra cost to you" in text


def test_go_link_targets_match_sponsors_json_exactly():
    sponsors = json.loads((ROOT / "openosint" / "sponsors.json").read_text(encoding="utf-8"))
    sponsor_urls = {**_PARTNER_URLS, **{s["name"]: s["url"] for s in sponsors}}
    wrong = {
        slug: target
        for slug, target in _table().items()
        if slug not in _DEPLOY_SLUGS
        and target != sponsor_urls[_SLUG_TO_SPONSOR[slug.split("/")[0]]]
    }
    assert not wrong, f"go link targets differ from sponsors.json: {wrong}"


class _Resp:
    def __init__(self, status_code, location):
        self.status_code = status_code
        self.headers = {"Location": location}


def test_check_link_passes_on_exact_302_without_following(monkeypatch):
    calls = []

    def _get(url, headers, allow_redirects, timeout):
        calls.append((url, headers["User-Agent"], allow_redirects))
        return _Resp(302, "https://x.test/?a=1")

    monkeypatch.setattr(cgl.requests, "get", _get)
    assert cgl.check_link("x/readme-badge", "https://x.test/?a=1") is None
    url, user_agent, follow = calls[0]
    assert url == "https://go.openosint.tech/x/readme-badge"
    assert "bot" in user_agent
    assert follow is False


def test_check_link_flags_wrong_status_wrong_location_and_errors(monkeypatch):
    monkeypatch.setattr(cgl.requests, "get", lambda *a, **k: _Resp(301, "https://x.test/?a=1"))
    assert "got 301" in cgl.check_link("x/p", "https://x.test/?a=1")

    monkeypatch.setattr(cgl.requests, "get", lambda *a, **k: _Resp(302, "https://x.test/?a=2"))
    assert "a=2" in cgl.check_link("x/p", "https://x.test/?a=1")

    def _unreachable(*a, **k):
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(cgl.requests, "get", _unreachable)
    assert "request failed" in cgl.check_link("x/p", "https://x.test/?a=1")


def test_renderer_links_sponsors_through_go_links_with_direct_fallback():
    spec = importlib.util.spec_from_file_location("render_sponsors", ROOT / "scripts" / "render_sponsors.py")
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)
    table = _table()

    assert render._href(table["testmu/readme-card"], "readme-card") == "https://go.openosint.tech/testmu/readme-card"
    assert render._href(table["ip2location/sponsors-page"], "sponsors-page") == (
        "https://go.openosint.tech/ip2location/sponsors-page"
    )
    assert render._href("https://new-sponsor.test/", "readme-card") == "https://new-sponsor.test/"
