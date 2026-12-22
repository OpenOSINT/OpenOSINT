"""The hosted Board invite: once after a successful investigation, never on errors, pipes, opt-out or local models."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from openosint import board_invite, cli, repl
from openosint.agent import AgentResponse, ToolCall
from openosint.settings_catalog import SHOW_USER_TAG

INDEX = Path(repl.__file__).parent / "web" / "index.html"
FOUND = "[WHOIS] Registrar: Test"


class TestWording:
    def test_every_interface_has_its_own_ref(self):
        assert {board_invite.link(p) for p in board_invite.PLACEMENTS} == {
            "https://app.openosint.tech/?ref=oss-webui",
            "https://app.openosint.tech/?ref=oss-repl",
            "https://app.openosint.tech/?ref=oss-cli",
            "https://app.openosint.tech/?ref=oss-mcp",
        }

    def test_two_lines_labelled_no_price_no_urgency(self):
        text = board_invite.body("cli")
        assert len(text.splitlines()) == 2
        assert text.splitlines()[1] == "First case free: https://app.openosint.tech/?ref=oss-cli"
        line = board_invite.one_line("cli")
        assert line.startswith("From the maker of OpenOSINT: Need this as a case file?")
        for word in ("$", "€", "sponsored", "now", "today", "limited"):
            assert word not in line.lower()

    @pytest.mark.parametrize(
        ("result", "expected"),
        [
            (FOUND, True),
            ("", False),
            ("Scan error: timed out", False),
            ("No breaches found for 'a@b.c'.", False),
            ("Scan error: x cannot run\n[key_required] SHODAN_API_KEY", False),
        ],
    )
    def test_only_results_that_found_something_count(self, result, expected):
        assert board_invite.is_finding(result) is expected


class TestGate:
    def test_once_per_process(self):
        assert board_invite.take("repl") is True
        assert board_invite.take("repl") is False

    def test_off_switch(self, monkeypatch):
        monkeypatch.setenv(board_invite.OPT_OUT_ENV, "1")
        assert board_invite.take("cli") is False
        assert board_invite.web_config() is None

    def test_off_with_ollama(self):
        assert board_invite.take("repl", "ollama") is False

    @pytest.mark.parametrize(
        "base_url",
        [
            "http://localhost:4000/v1",
            "http://127.0.0.1:8000/v1",
            "http://[::1]:8000/v1",
            "http://10.0.0.5:8000/v1",
            "http://192.168.1.20/v1",
            "http://llm.local/v1",
            "https://llm.corp.internal/v1",
        ],
    )
    def test_openai_compatible_off_on_a_local_address(self, base_url):
        assert board_invite.take("repl", "openai", base_url) is False

    @pytest.mark.parametrize(
        "base_url",
        [
            "https://llm.example-agency.gov/v1",
            "https://api.openai.com.evil.example/v1",
            "https://openai.azure.com/v1",
            "",
            None,
            "not a url",
        ],
    )
    def test_openai_compatible_off_on_an_unknown_host(self, base_url):
        assert board_invite.take("repl", "openai", base_url) is False

    @pytest.mark.parametrize(
        "base_url", ["https://api.openai.com/v1", "https://openrouter.ai/api/v1", "https://API.GROQ.COM/openai/v1"]
    )
    def test_openai_compatible_on_with_a_hosted_api(self, base_url):
        assert board_invite.take("repl", "openai", base_url) is True

    def test_config_env_key_turns_it_off(self, monkeypatch, tmp_path):
        from openosint import config_store, env

        config_store.write_config({board_invite.OPT_OUT_ENV: "1"})
        monkeypatch.setattr(env, "_load_attempted", False)
        (tmp_path / "empty.env").touch()
        monkeypatch.setenv("OPENOSINT_ENV_FILE", str(tmp_path / "empty.env"))  # not the .env found upward from here
        env.load_env_or_exit()
        assert board_invite.is_enabled() is False


class TestRepl:
    def _run(self, monkeypatch, response, provider="anthropic", base_url="http://localhost:4000/v1"):
        shown: list[bool] = []
        monkeypatch.setattr(repl, "_print_board_invite", lambda: shown.append(True))
        monkeypatch.setattr(repl, "_print_result", lambda content: None)
        monkeypatch.setattr(repl, "_print_error", lambda message: None)
        session = repl.OpenOSINTRepl.__new__(repl.OpenOSINTRepl)
        session.__dict__.update(
            _agent=SimpleNamespace(run=AsyncMock(return_value=response)),
            _provider=provider,
            _openai_base_url=base_url,
            _session_prompts=[],
            _session_tools=[],
            _session_targets=[],
            _key_prompted=set(),
            _last_response="",
            _session_report_path="",
            _is_pdf_disabled=True,
        )
        asyncio.run(session._run_investigation("whois example.com"))
        asyncio.run(session._run_investigation("again"))
        return shown

    def _ok(self):
        return AgentResponse(
            content="Short answer.",
            tool_calls=[ToolCall(name="search_whois", input={"domain": "example.com"}, result=FOUND)],
        )

    def test_shown_once_after_a_successful_run(self, monkeypatch):
        assert self._run(monkeypatch, self._ok()) == [True]

    def test_not_shown_on_error(self, monkeypatch):
        assert self._run(monkeypatch, AgentResponse(content="", error="boom")) == []

    def test_not_shown_on_empty_results(self, monkeypatch):
        empty = AgentResponse(
            content="Nothing found.",
            tool_calls=[ToolCall(name="search_breach", input={}, result="No breaches found for 'x'.")],
        )
        assert self._run(monkeypatch, empty) == []

    def test_not_shown_with_a_local_model(self, monkeypatch):
        assert self._run(monkeypatch, self._ok(), provider="ollama") == []
        assert self._run(monkeypatch, self._ok(), provider="openai") == []  # default localhost:4000

    def test_shown_with_a_hosted_openai_compatible_api(self, monkeypatch):
        ok = self._run(monkeypatch, self._ok(), provider="openai", base_url="https://api.openai.com/v1")
        assert ok == [True]

    def test_panel_carries_label_text_and_link(self, monkeypatch):
        printed = []
        monkeypatch.setattr(repl.console, "print", lambda *a, **k: printed.extend(a))
        repl._print_board_invite()
        panel = printed[0]
        assert panel.title == board_invite.LABEL
        assert "?ref=oss-repl" in panel.renderable.plain


class TestCli:
    def _run(self, capsys, argv, output=FOUND, tty=True):
        with (
            patch.object(cli, "run_whois_osint", AsyncMock(return_value=output)),
            patch.object(sys, "argv", ["openosint", *argv]),
            patch.object(sys.stdout, "isatty", return_value=tty),
            patch.object(cli, "_result_findings", []),
        ):
            cli.main()
        return capsys.readouterr().out

    def test_one_line_after_the_output_in_a_terminal(self, capsys):
        out = self._run(capsys, ["whois", "example.com"])
        assert out.rstrip().splitlines()[-1] == f"[*] {board_invite.one_line('cli')}"
        assert out.index(FOUND) < out.index("ref=oss-cli")

    def test_not_shown_when_piped(self, capsys):
        assert "app.openosint.tech" not in self._run(capsys, ["whois", "example.com"], tty=False)

    def test_not_shown_with_json(self, capsys):
        assert "app.openosint.tech" not in self._run(capsys, ["--json", "whois", "example.com"])

    def test_not_shown_on_error(self, capsys):
        with pytest.raises(SystemExit):  # a failed lookup also ends with exit code 1
            self._run(capsys, ["whois", "x.com"], output="Scan error: timed out")
        assert "app.openosint.tech" not in "".join(capsys.readouterr())

    def test_not_shown_when_disabled(self, capsys, monkeypatch):
        monkeypatch.setenv(board_invite.OPT_OUT_ENV, "1")
        assert "app.openosint.tech" not in self._run(capsys, ["whois", "example.com"])

    def test_not_shown_with_a_local_model(self, capsys):
        assert "app.openosint.tech" not in self._run(capsys, ["--provider", "ollama", "whois", "example.com"])
        local = ["--provider", "openai", "--openai-base-url", "http://192.168.1.20/v1", "whois", "example.com"]
        assert "app.openosint.tech" not in self._run(capsys, local)

    def test_shown_with_a_hosted_openai_compatible_api(self, capsys):
        hosted = ["--provider", "openai", "--openai-base-url", "https://api.openai.com/v1", "whois", "example.com"]
        assert "ref=oss-cli" in self._run(capsys, hosted)


class TestMcp:
    def _call(self, arguments, output=FOUND):
        from openosint import mcp_server

        with patch.dict(mcp_server._HANDLERS, {"search_whois": (AsyncMock(return_value=output), lambda a: "example.com")}):
            return asyncio.run(mcp_server.call_tool("search_whois", arguments))

    def test_separate_block_once_per_process_and_the_data_is_untouched(self):
        first = self._call({"domain": "example.com"})
        second = self._call({"domain": "example.com"})

        assert first.content[0].text == FOUND  # the tool data, unchanged
        assert first.content[1].text.startswith(SHOW_USER_TAG)
        assert "?ref=oss-mcp" in first.content[1].text
        assert [c.text for c in second.content] == [FOUND]

    def test_not_in_json_output(self):
        result = self._call({"domain": "example.com", "json_output": True})
        assert len(result.content) == 1 and SHOW_USER_TAG not in result.content[0].text

    def test_not_on_error_or_when_disabled(self, monkeypatch):
        assert len(self._call({"domain": "x"}, output="Scan error: boom").content) == 1
        monkeypatch.setenv(board_invite.OPT_OUT_ENV, "1")
        assert len(self._call({"domain": "example.com"}).content) == 1


class TestWebUi:
    def test_health_carries_the_card_and_honours_the_off_switch(self, monkeypatch):
        from fastapi.testclient import TestClient

        from openosint import web_server

        monkeypatch.setattr(web_server, "_get_ai_backend", lambda: ("claude", None, None))
        client = TestClient(web_server.create_app("127.0.0.1", 8080), base_url="http://127.0.0.1:8080")
        card = client.get("/api/health").json()["board_invite"]
        assert card["url"] == "https://app.openosint.tech/?ref=oss-webui"
        assert card["label"] == board_invite.LABEL
        assert card["local_providers"] == ["ollama"]
        assert "api.openai.com" in card["hosted_hosts"]

        monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:4000/v1")
        assert client.get("/api/health").json()["board_invite"]["server_openai_hosted"] is False
        monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        assert client.get("/api/health").json()["board_invite"]["server_openai_hosted"] is True

        monkeypatch.setenv(board_invite.OPT_OUT_ENV, "1")
        assert client.get("/api/health").json()["board_invite"] is None

    def test_page_shows_it_once_and_remembers_dismissal(self):
        html = INDEX.read_text(encoding="utf-8")
        assert html.count("this._maybeBoardInvite(msgIdx,") == 1  # after either chat path
        assert "if (!cfg || this.boardInviteShown || this.boardInviteDismissed) return;" in html
        assert "localStorage.setItem('openosint-board-invite-dismissed', '1')" in html
        assert "(cfg.local_providers || []).includes(backend)" in html
        assert "if (backend === 'openai' && !this._hostedEndpoint(cfg, baseUrl)) return;" in html
        assert "if (parts.some(p => p.failed) || !answered || !found) return;" in html
