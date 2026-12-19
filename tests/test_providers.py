"""multi and investigate_multi use the configured provider, and nothing else."""

from __future__ import annotations

import pytest

from openosint import cli, mcp_server, multi_target, providers
from openosint.agent import AgentResponse, OllamaAgent, OpenAICompatibleAgent, OpenOSINTAgent

VARS = ("ANTHROPIC_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "OLLAMA_HOST", "OPENOSINT_PROVIDER")


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for name in VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def used(monkeypatch):
    """Which agents ran; none of them touches the network."""
    seen = []

    def patch(cls):
        async def _run(self, prompt, on_tool_call, tool_calls):
            seen.append((cls.__name__, getattr(self, "host", None) or getattr(self, "base_url", None)))
            return AgentResponse(content="ok")

        monkeypatch.setattr(cls, "_run", _run)

    for cls in (OpenOSINTAgent, OllamaAgent, OpenAICompatibleAgent):
        patch(cls)
    return seen


def _cli(monkeypatch, *argv):
    monkeypatch.setattr("sys.argv", ["openosint", *argv])
    cli.main()


def test_cli_multi_with_ollama_never_builds_an_anthropic_client(monkeypatch, used):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda **k: pytest.fail("Anthropic client built"))
    _cli(monkeypatch, "--provider", "ollama", "--ollama-host", "http://h:1", "multi", "example.com")
    assert used == [("OllamaAgent", "http://h:1")]


def test_cli_multi_with_openai_uses_its_endpoint(monkeypatch, used):
    _cli(monkeypatch, "--provider", "openai", "--openai-base-url", "http://h:2/v1", "multi", "example.com")
    assert used == [("OpenAICompatibleAgent", "http://h:2/v1")]


def test_cli_multi_without_a_provider_stops(monkeypatch, used, capsys):
    with pytest.raises(SystemExit) as stop:
        _cli(monkeypatch, "multi", "example.com")
    assert stop.value.code != 0 and used == []
    assert "No AI provider is configured" in capsys.readouterr().err


def test_cli_multi_anthropic_without_a_key_stops(monkeypatch, used, capsys):
    with pytest.raises(SystemExit):
        _cli(monkeypatch, "--provider", "anthropic", "multi", "example.com")
    assert used == [] and "ANTHROPIC_API_KEY" in capsys.readouterr().err


async def test_mcp_uses_the_only_configured_provider(monkeypatch, used):
    monkeypatch.setenv("OLLAMA_HOST", "http://h:3")
    result = await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
    assert not result.isError and used == [("OllamaAgent", "http://h:3")]


async def test_mcp_with_several_providers_asks_instead_of_guessing(monkeypatch, used):
    monkeypatch.setenv("OLLAMA_HOST", "http://h:3")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    result = await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
    assert result.isError and used == []
    assert "OPENOSINT_PROVIDER" in result.content[0].text


async def test_mcp_setting_decides(monkeypatch, used):
    monkeypatch.setenv("OLLAMA_HOST", "http://h:3")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
    assert [name for name, _ in used] == ["OllamaAgent"]


async def test_mcp_with_no_provider_stops(used):
    result = await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
    assert result.isError and used == [] and "No AI provider is configured" in result.content[0].text


def test_unknown_setting_is_refused(monkeypatch):
    monkeypatch.setenv("OPENOSINT_PROVIDER", "claud")
    with pytest.raises(providers.ProviderError, match="claud"):
        providers.resolve(None)


async def test_a_run_where_every_target_failed_is_an_error(monkeypatch):
    async def _run(self, prompt, on_tool_call, tool_calls):
        return AgentResponse(content="", error="server down")

    monkeypatch.setattr(OllamaAgent, "_run", _run)
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    result = await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
    assert result.isError and len(result.content) == 1


async def test_an_empty_answer_is_not_no_findings(monkeypatch):
    async def _run(self, prompt, on_tool_call, tool_calls):
        return AgentResponse(content="")

    monkeypatch.setattr(OllamaAgent, "_run", _run)
    with pytest.raises(multi_target.AllTargetsFailed) as failed:
        await multi_target.run_multi_target(["example.com"], make_agent=OllamaAgent)
    assert "No findings" not in str(failed.value) and "no text" in str(failed.value)


async def test_old_calls_with_api_key_still_work(monkeypatch, used):
    with pytest.warns(DeprecationWarning, match="api_key"):
        out = await multi_target.run_multi_target(["example.com"], "sk-ant-test", True)
    assert [name for name, _ in used] == ["OpenOSINTAgent"] and "example.com" in out
    with pytest.warns(DeprecationWarning):
        await multi_target.run_multi_target(["example.com"], api_key="sk-ant-test", is_pdf_disabled=True)


async def test_old_call_without_arguments_uses_the_provider_rule(monkeypatch, used):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    await multi_target.run_multi_target(["example.com"])
    assert [name for name, _ in used] == ["OpenOSINTAgent"]


async def test_the_setting_wins_over_an_old_api_key(monkeypatch, used):
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    with pytest.warns(DeprecationWarning):
        await multi_target.run_multi_target(["example.com"], api_key="sk-ant-test")
    assert [name for name, _ in used] == ["OllamaAgent"]
