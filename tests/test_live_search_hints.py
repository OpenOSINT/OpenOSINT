"""Bright Data hints where people are now: after `dorks`, in the README Quickstart, in the uvx form."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from openosint import brightdata, cli
from openosint.brightdata import SETUP_COMMAND, dorks_hint, setup_steps

ROOT = Path(__file__).resolve().parent.parent
BD_SETTINGS = ("BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in (*BD_SETTINGS, brightdata.OPT_OUT_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(brightdata, "_surface", "cli")


class TestDorksHint:
    def test_a_new_user_gets_the_setup_command_and_a_disclosed_signup_link(self):
        hint = dorks_hint("example.com", configured=False)
        assert SETUP_COMMAND in hint
        assert "https://get.brightdata.com/openosint-signup?sid1=cli&sid2=setup&sid3=dorks" in hint
        assert brightdata.REFERRAL_DISCLOSURE in hint
        assert "\n" not in hint

    def test_opt_out_gives_a_plain_link_without_commission(self, monkeypatch):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")
        hint = dorks_hint("example.com", configured=False)
        assert "https://brightdata.com" in hint
        assert "get.brightdata.com" not in hint and "commission" not in hint

    def test_a_configured_user_gets_the_uvx_live_command_for_the_real_target(self):
        hint = dorks_hint("example.com", configured=True)
        assert "uvx openosint search-dorks-live example.com" in hint and "http" not in hint

    def test_the_target_is_shell_quoted(self):
        hint = dorks_hint("Acme Corp; echo hi", configured=True)
        assert "search-dorks-live 'Acme Corp; echo hi'" in hint


def _run_dorks(capsys, json_output: bool):
    asyncio.run(cli._handle_keyless("dorks", "example.com", 30, json_output=json_output))
    return capsys.readouterr()


class TestCliDorks:
    def test_the_hint_is_printed_once_on_stderr(self, capsys):
        out = _run_dorks(capsys, json_output=False)
        hints = [line for line in out.err.splitlines() if "Live Google results" in line]
        assert len(hints) == 1
        assert brightdata.REFERRAL_DISCLOSURE in hints[0]
        assert "get.brightdata.com" not in out.out

    def test_json_output_stays_clean(self, capsys):
        out = _run_dorks(capsys, json_output=True)
        assert json.loads(out.out)["tool"] == "generate_dorks"
        assert "Live Google results" in out.err

    def test_configured_users_see_no_signup_link(self, capsys, monkeypatch):
        monkeypatch.setenv("BRIGHTDATA_API_KEY", "token")
        monkeypatch.setenv("BRIGHTDATA_SERP_ZONE", "serp")
        out = _run_dorks(capsys, json_output=False)
        assert "uvx openosint search-dorks-live example.com" in out.err
        assert "get.brightdata.com" not in out.err


def test_the_guided_hint_uses_uvx():
    [*_, hint] = setup_steps(["BRIGHTDATA_API_KEY"])
    assert f"`{SETUP_COMMAND}`" in hint and SETUP_COMMAND.startswith("uvx ")


class TestReadmeQuickstart:
    def _quickstart(self) -> str:
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        return text.split("## Quickstart", 1)[1].split("### Not a developer?", 1)[0]

    def test_an_optional_live_search_step_follows_the_first_commands(self):
        quickstart = self._quickstart()
        step = next(line for line in quickstart.splitlines() if "live search results" in line)
        assert quickstart.index("uvx openosint web") < quickstart.index(step)
        assert SETUP_COMMAND in step
        assert "https://get.brightdata.com/openosint-signup?sid1=readme&sid2=setup&" in step
        assert ")¹" in step  # the README footnote carries the referral disclosure

    def test_the_footnote_discloses_the_referral(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        assert "¹ Bright Data links in this README are affiliate/referral links" in text


@pytest.mark.parametrize(
    "path", ["site/content/docs/bright-data.md", "site/content/docs/configuration.md"]
)
def test_docs_name_the_uvx_command(path):
    assert SETUP_COMMAND in (ROOT / path).read_text(encoding="utf-8")


def test_zone_steps_link_to_create_an_api():
    from openosint.brightdata import ZONE_CREATE_URL

    [*_, serp_step, _hint] = setup_steps(["BRIGHTDATA_SERP_ZONE"])
    assert f"({ZONE_CREATE_URL})" in serp_step and ZONE_CREATE_URL.endswith("/cp/web_access/new")
