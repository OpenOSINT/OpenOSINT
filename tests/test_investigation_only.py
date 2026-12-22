"""OPENOSINT_INVESTIGATION_ONLY: off by default; when on, nothing that is not part of an investigation."""

from __future__ import annotations

import json
import os
import sys

import pytest
from httpx import ASGITransport, AsyncClient

import openosint.web_server as ws
from openosint import board_invite, brightdata, investigation_only, repl, settings_catalog
from openosint.tools import search_email, search_username
from openosint.tools.exceptions import ToolExecutionError
from openosint.utils import SubprocessResult

# Stand-ins for the two tools: each "update check" leaves a marker file instead of using the network.
FAKE_HOLEHE = """
import sys
def check_update(): open({marker!r}, "w").close()
def main():
    check_update()
def import_submodules(package): return {{}}
async def spotify(email, client, out):
    out.append({{"domain": "spotify.com", "rateLimit": False, "exists": True}})
def get_functions(modules): return [spotify]
"""
FAKE_SHERLOCK = """
import sys
forge_api_latest_release = "https://api.github.com/latest"
def main():
    try:
        if not forge_api_latest_release: raise ValueError("Invalid URL")
        open({marker!r}, "w").close()
    except Exception as error:
        print(f"A problem occurred while checking for an update: {{error}}")
    print("[+] Example: https://example.com/ " + " ".join(sys.argv[1:]))
"""


@pytest.fixture(autouse=True)
def _unset(monkeypatch):
    monkeypatch.delenv(investigation_only.ENV, raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(investigation_only.ENV, "1")


@pytest.fixture
def fake_tools(tmp_path, monkeypatch):
    """Console scripts for both tools; returns the marker an update check would leave."""
    marker = tmp_path / "update-check-ran"
    lib, bin_dir = tmp_path / "lib", tmp_path / "bin"
    bin_dir.mkdir()
    for tool, package, module, source in (
        ("holehe", "holehe", "core", FAKE_HOLEHE),
        ("sherlock", "sherlock_project", "sherlock", FAKE_SHERLOCK),
    ):
        (lib / package).mkdir(parents=True)
        (lib / package / "__init__.py").write_text("")
        (lib / package / f"{module}.py").write_text(source.format(marker=str(marker)))
        script = bin_dir / tool
        script.write_text(f"#!{sys.executable}\nfrom {package}.{module} import main\nmain()\n")
        script.chmod(0o755)
    monkeypatch.setenv("PYTHONPATH", str(lib))
    real = investigation_only.find_binary
    fake = lambda name: str(bin_dir / name) if name in ("holehe", "sherlock") else real(name)  # noqa: E731
    monkeypatch.setattr(investigation_only, "find_binary", fake)
    monkeypatch.setattr("openosint.utils.find_binary", fake)
    monkeypatch.setattr(search_email, "find_binary", fake)
    return marker


async def _get(path: str):
    async with AsyncClient(transport=ASGITransport(app=ws.create_app(host="127.0.0.1")), base_url="http://localhost") as c:
        return await c.get(path)


def test_off_by_default_and_commands_are_unchanged():
    assert not investigation_only.is_on()
    assert investigation_only.command("sherlock", ["someone"]) == ("sherlock", ["someone"])
    assert board_invite.is_enabled()
    assert brightdata.links_enabled()
    assert "utm_" in settings_catalog._key_url(settings_catalog.setting("IP2LOCATION_API_KEY"))
    assert repl._featured_integrations_line()


def test_hides_invite_referrals_sponsors_and_campaign_parameters(on, capsys):
    assert not board_invite.is_enabled()
    assert brightdata.referral_link() == "https://brightdata.com"
    assert brightdata.disclosure() == ""
    assert not [entry["url"] for entry in settings_catalog.public_catalog() if "utm_" in entry["url"] or "sid1" in entry["url"]]
    assert "IP2Location.io" in repl._featured_integrations_line()
    repl._print_banner("ollama", "m")
    assert "star it" not in capsys.readouterr().err


@pytest.mark.parametrize("url", ["https://a.example/p?utm_source=x&id=3&utm_campaign=y", "https://a.example/p?id=3&sid1=z"])
def test_plain_url_drops_only_tracking(url):
    assert investigation_only.plain_url(url) == "https://a.example/p?id=3"


@pytest.mark.parametrize(
    "url,plain",
    [
        ("https://leakcheck.io/?from=gh_openosint", "https://leakcheck.io/"),
        ("https://docs.leakcheck.io/x?from=y&id=3", "https://docs.leakcheck.io/x?id=3"),
        ("https://a.example/p?from=2024", "https://a.example/p?from=2024"),
        ("https://notleakcheck.io/?from=x", "https://notleakcheck.io/?from=x"),
        ("https://leakcheck.io.a.example/?from=x", "https://leakcheck.io.a.example/?from=x"),
    ],
)
def test_plain_url_drops_from_on_leakcheck_links_only(url, plain):
    assert investigation_only.plain_url(url) == plain


def test_the_leakcheck_key_link_has_no_referral_parameter(on):
    urls = [entry["url"] for entry in settings_catalog.public_catalog() if entry["key"] == "LEAKCHECK_API_KEY"]
    assert urls == ["https://leakcheck.io/"]


def test_sponsors_command_keeps_names_and_drops_tracking(on, capsys):
    from openosint.cli import _handle_sponsors

    _handle_sponsors()
    out = capsys.readouterr().out
    assert "IP2Location.io" in out and "TestMu AI" in out
    assert "utm_" not in out and "from=" not in out and "go.openosint.tech" not in out


def test_sponsor_data_is_unchanged_when_off():
    from openosint.sponsors import _SPONSORS_FILE, load_sponsors

    assert load_sponsors() == json.loads(_SPONSORS_FILE.read_text(encoding="utf-8"))


async def test_web_hides_the_star_prompt(on):
    assert (await _get("/api/health")).json()["investigation_only"] is True
    page = (await _get("/")).text
    prompt = page[: page.index('title="Star on GitHub"')]
    assert 'x-show="!investigationOnly"' in prompt[prompt.rindex("<a "):]


async def test_enter_sends_in_the_web_chat():
    page = (await _get("/")).text
    assert "keydown.enter.exact" not in page  # Alpine has no .exact: the handler would never run


async def test_web_keeps_sponsor_names_with_plain_links_and_fetches_no_tiles(on, monkeypatch):
    monkeypatch.setattr(ws, "_fetch_tile", lambda url: pytest.fail(f"requested {url}"))
    sponsors = (await _get("/api/sponsors")).json()["sponsors"]
    assert [x["name"] for x in sponsors] == ["IP2Location.io", "TestMu AI", "LeakCheck"]
    assert not [x["url"] for x in sponsors if "utm_" in x["url"] or "from=" in x["url"]]
    assert (await _get("/api/health")).json()["board_invite"] is None
    tile = await _get("/api/tiles/1/0/0")
    assert (tile.status_code, tile.content) == (200, ws._BLANK_TILE)


@pytest.mark.skipif(os.name == "nt", reason="needs a #! console script")
@pytest.mark.parametrize("mode", ["", "1"])
async def test_holehe_never_runs_its_update_check(mode, fake_tools, monkeypatch):
    monkeypatch.setenv(investigation_only.ENV, mode)
    assert "[+] spotify.com: registered" in await search_email.run_email_osint("a@example.com")
    assert not fake_tools.exists()


@pytest.mark.skipif(os.name == "nt", reason="needs a #! console script")
async def test_sherlock_runs_without_its_update_check_and_with_local_data(on, fake_tools):
    result = await search_username.run_username_osint("someone")
    assert "[+] Example" in result and "--local" in result
    assert "checking for an update" not in result
    assert not fake_tools.exists()


@pytest.mark.skipif(os.name == "nt", reason="needs a #! console script")
async def test_switch_unset_runs_sherlock_as_before(fake_tools):
    assert "--local" in await search_username.run_username_osint("someone")  # the site list is never downloaded
    assert fake_tools.exists()


async def test_refuses_when_the_update_check_cannot_be_skipped(on, tmp_path, monkeypatch):
    launcher = tmp_path / "sherlock.exe"
    launcher.write_bytes(b"MZ\x00")
    monkeypatch.setattr(investigation_only, "find_binary", lambda name: str(launcher))
    with pytest.raises(ToolExecutionError, match="cannot be skipped"):
        investigation_only.command("sherlock", [])
    assert "cannot be skipped" in await search_username.run_username_osint("someone")


async def test_a_failed_sherlock_run_is_an_error_not_an_empty_result(on, monkeypatch):
    async def failed(**kwargs):
        return SubprocessResult(stdout="", stderr="AttributeError: forge_api_latest_release", return_code=1)

    monkeypatch.setattr(investigation_only, "find_binary", lambda name: None)
    monkeypatch.setattr(search_username, "run_subprocess", failed)
    assert "Scan error: sherlock exited with code 1" in await search_username.run_username_osint("someone")
