"""The address a lookup requests stays on the endpoint it is meant for, whatever the input."""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import requests
from yarl import URL

from openosint.tools import search_breach, search_github, search_ip, search_paste, search_rdap, search_virustotal

ESCAPES = [
    "../user",
    "x/../../user",
    "%2e%2e/user",
    "..%2fuser",
    "%2e%2e%2fuser",
    "..",
    ".",
    "%2e%2e",
    "a?b=c",
    "a#b",
    "a/b",
]


@pytest.fixture
def sent(monkeypatch):
    """Final request paths, as the installed requests / yarl versions would put them on the wire."""
    paths = []

    def get(url, params=None, **_):
        paths.append(urlsplit(requests.Request("GET", url).prepare().url))
        return SimpleNamespace(status_code=404, json=lambda: {})

    monkeypatch.setattr(requests, "get", get)
    return paths


@pytest.fixture
def github(monkeypatch):
    """Requested GitHub paths; every user exists and has one repository."""
    paths = []

    async def get(_session, url, params=None):
        path = URL(url).raw_path
        paths.append(path)
        if path == "/search/users":
            return {"items": [], "total_count": 0}
        if path.endswith("/commits"):
            return []
        return [{"name": "repo"}] if path.endswith("/repos") else {"login": "found"}

    monkeypatch.setattr(search_github, "_get", get)
    return paths


@pytest.mark.parametrize("value", [*ESCAPES, "name@example.com", "two words"])
async def test_github_treats_anything_but_a_login_as_a_search(value, github):
    await search_github.run_github_osint(value)
    assert github == ["/search/users"]


@pytest.mark.parametrize("login", ["octocat", "a-b", "name_corp", "dependabot[bot]", "9", "old-"])
async def test_github_logins_are_looked_up(login, github):
    assert "[GitHub] Login: found" in await search_github.run_github_osint(login)
    assert [URL(p, encoded=True).parts[1:3] for p in github] == [("users", login), ("users", login), ("repos", login)]


@pytest.mark.parametrize("value", ESCAPES)
async def test_virustotal(value, sent):
    await search_virustotal.run_virustotal_osint(value, api_key="k")
    assert all(u.path.startswith("/api/v3/domains/") and u.path.count("/") == 4 and not u.query for u in sent)


async def test_virustotal_domain_is_looked_up(sent):
    await search_virustotal.run_virustotal_osint("example.com", api_key="k")
    assert [u.path for u in sent] == ["/api/v3/domains/example.com"]


@pytest.mark.parametrize("value", [*ESCAPES, "a/../../x@example.com", "a?b@example.com"])
async def test_breach_accepts_only_an_address(value, sent):
    assert "Invalid email" in await search_breach.run_breach_osint(value, api_key="k")
    assert sent == []


async def test_breach_encodes_the_address(sent):
    await search_breach.run_breach_osint("first+tag@example.com", api_key="k")
    assert [u.path for u in sent] == ["/api/v3/breachedaccount/first%2Btag%40example.com"]


@pytest.mark.parametrize("value", ESCAPES)
async def test_paste(value, sent):
    await search_paste.run_paste_osint(value)
    assert all(u.path.startswith("/api/search/") and u.path.count("/") == 3 and not u.query for u in sent)


@pytest.mark.parametrize("value", ["name@example.com", "two words"])
async def test_paste_still_takes_an_address_or_words(value, sent):
    await search_paste.run_paste_osint(value)
    assert len(sent) == 1


async def test_ip_scope_id_cannot_cut_the_path(sent):
    await search_ip.run_ip_osint("fe80::1%x?y#z")
    assert all(u.path.endswith("/json") and not u.query and not u.fragment for u in sent)


def test_rdap_encodes_the_name(sent):
    with pytest.raises(search_rdap.OSINTError):
        search_rdap.fetch_rdap_data("a/../b.com", {"com": ["https://rdap.example/v1/"]})
    assert [u.path for u in sent] == ["/v1/domain/a%2F..%2Fb.com"]
