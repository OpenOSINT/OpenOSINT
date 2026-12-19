"""The web chat follows the provider rule of the CLI and MCP."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from openosint import web_server as ws


@pytest.fixture
def sent(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_BASE_URL", "OLLAMA_HOST", "OPENOSINT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    seen = []

    def fake(name):
        async def stream(*_args):
            seen.append(name)
            yield {"type": "done"}

        return stream

    for name in ("claude", "ollama", "openai"):
        monkeypatch.setattr(ws, f"_stream_{name}", fake(name))
    return seen


def _chat(**body):
    return TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost").post("/api/chat", json={"message": "hi", **body}).text


@pytest.mark.parametrize("model", [None, "claude", "openai"])
def test_the_setting_wins_over_a_key_and_over_the_page(monkeypatch, sent, model):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    _chat(**({"model": model} if model else {}))
    assert sent == ["ollama"]


def test_the_server_settings_fill_what_the_request_leaves_out(monkeypatch, sent):
    used = []

    async def stream(_messages, host, model):
        used.append((host, model))
        yield {"type": "done"}

    monkeypatch.setattr(ws, "_stream_ollama", stream)
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_HOST", "http://h:1")
    monkeypatch.setenv("OLLAMA_MODEL", "other")
    _chat()
    assert used == [("http://h:1", "other")]


def test_several_providers_and_no_choice_sends_nothing(monkeypatch, sent):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OLLAMA_HOST", "http://h:1")
    assert "OPENOSINT_PROVIDER" in _chat() and sent == []


def test_an_explicit_choice_is_followed(monkeypatch, sent):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://h:1/v1")
    _chat(model="claude")
    assert sent == ["claude"]


def test_a_wrong_setting_sends_nothing(monkeypatch, sent):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENOSINT_PROVIDER", "olama")
    assert "olama" in _chat() and sent == []


def test_health_test_and_policy_tell_the_page(monkeypatch, sent):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")
    assert client.get("/api/health").json()["ai_backend"] != "claude"
    assert client.get("/api/chat/test").json()["backend"] != "claude"
    assert client.get("/api/policy").json()["provider"] == "ollama"


def test_several_providers_are_explained_to_the_page(monkeypatch, sent):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    data = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost").get("/api/chat/test").json()
    assert data["backend"] == "none" and "OPENOSINT_PROVIDER" in data["message"]
