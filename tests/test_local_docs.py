"""/docs/ of the local server: styled pages with working links, and an honest answer when they are missing."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import openosint.web_server as ws

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["/docs/", "/docs/defence/", "/docs/law-enforcement/", "/docs/docs/install/", "/docs/tools/"]


@pytest.fixture
def client():
    return TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")


@pytest.mark.parametrize("page", PAGES)
def test_every_local_link_and_resource_of_a_page_works(client, page):
    text = client.get(page).text
    paths = {u.split("#")[0].split("?")[0] for u in re.findall(r'(?:href|src|poster)="(/[^"]*)"', text)}
    assert paths and all(p.startswith("/docs/") for p in paths), sorted(p for p in paths if not p.startswith("/docs/"))
    broken = [p for p in paths if client.get(p).status_code != 200]
    assert broken == []


def test_the_stylesheet_is_css_and_its_fonts_load(client):
    css = client.get("/docs/style.css")
    assert css.headers["content-type"].startswith("text/css")
    for url in re.findall(r"url\([\"']?(/[^)\"']+)", css.text):
        assert client.get(url).status_code == 200, url


def test_without_the_pages_the_server_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(ws, "_ROOT", tmp_path)
    answer = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost").get("/docs/install/")
    assert answer.status_code == 404 and "not part of this install" in answer.text


def test_the_docker_image_gets_the_pages_but_not_the_videos():
    rules = [r for r in (ROOT / ".dockerignore").read_text().splitlines() if r and not r.startswith("#")]
    assert "docs" not in rules and "docs/" not in rules
    shipped = [
        f for f in (ROOT / "docs").rglob("*")
        if f.is_file() and not any(fnmatch.fnmatch(str(f.relative_to(ROOT)), r.replace("**/", "*")) for r in rules if r.startswith("docs"))
    ]
    assert sum(f.stat().st_size for f in shipped) < 10_000_000
