"""A user name or password inside a URL setting never reaches a log, a screen or a reply."""

from __future__ import annotations

import io
import logging
import sys

import pytest
from fastapi.testclient import TestClient
from tests.test_outcome_matrix import setup, stand_in  # noqa: F401

from openosint import cli, mcp_server, repl, url_credentials
from openosint import web_server as ws

SECRET, USER = "MARKERpw", "MARKERuser"


def _with_login(url):
    return url.replace("://", f"://{USER}:{SECRET}@")


@pytest.fixture
def root_log(monkeypatch):
    """Call it with a program's log setup: the root logger has no handlers then, as at a real start."""
    root, written = logging.getLogger(), io.StringIO()
    level = root.level

    def start(configure):
        monkeypatch.setattr(root, "handlers", [])
        monkeypatch.setattr(sys, "stderr", written)
        configure()
        return written

    yield start
    root.setLevel(level)


@pytest.mark.parametrize("text, expected", [
    ("POST http://u:p@h:1/v1 ok", "POST http://***@h:1/v1 ok"),
    ("https://u:p@ss@h/a", "https://***@h/a"),
    ("socks5://token@h", "socks5://***@h"),
    ("http://h/a?mail=x@y.z", "http://h/a?mail=x@y.z"),
    ("http://h?mail=x@y.z and a@b.c", "http://h?mail=x@y.z and a@b.c"),
])
def test_only_the_login_is_hidden(text, expected):
    assert url_credentials.hide(text) == expected


@pytest.mark.parametrize("provider", ["openai", "ollama"])
@pytest.mark.parametrize("start", ["mcp", "cli"])
async def test_no_log_line_has_the_login(monkeypatch, setup, stand_in, root_log, provider, start):  # noqa: F811
    setup(provider, "model answers")
    name = {"openai": "OPENAI_BASE_URL", "ollama": "OLLAMA_HOST"}[provider]
    monkeypatch.setenv(name, _with_login(stand_in.url + ("/v1" if provider == "openai" else "")))
    written = root_log(mcp_server._configure_logging if start == "mcp" else lambda: cli._configure_logging(True))
    monkeypatch.setattr(logging.getLogger("httpx"), "disabled", False)
    result = await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
    assert "It resolves." in result.content[0].text
    assert "HTTP Request" in written.getvalue()  # the line that had it
    assert SECRET not in written.getvalue() + str(result) and USER not in written.getvalue()


def test_a_traceback_in_the_log_has_no_login(root_log):
    written = root_log(mcp_server._configure_logging)
    try:
        raise ValueError(_with_login("http://proxy:8080"))
    except ValueError:
        logging.getLogger("openosint.x").exception("It failed for %s", _with_login("http://proxy:8080"))
    assert "Traceback" in written.getvalue() and SECRET not in written.getvalue()


def test_the_web_replies_and_the_shell_do_not_show_it(monkeypatch, capsys):
    url = _with_login("http://127.0.0.1:9") + "/v1"
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    monkeypatch.setenv("OLLAMA_HOST", _with_login("http://127.0.0.1:9"))
    monkeypatch.setenv("OPENOSINT_PROVIDER", "openai")
    client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")
    for reply in (client.get("/api/chat/test"), client.post("/api/openai/test", json={}), client.get("/api/health")):
        assert reply.status_code == 200 and SECRET not in reply.text
    assert client.get("/api/chat/test").json()["openai_base_url"] == "http://127.0.0.1:9/v1"
    for provider in ("openai", "ollama"):
        repl._print_config("", provider, "m", url, True, url)
    out = "".join(capsys.readouterr())
    assert "127.0.0.1:9" in out and SECRET not in out


def test_an_ollama_host_with_a_login_still_works_from_the_page(setup, monkeypatch, stand_in):  # noqa: F811
    """The page gets the address without the login and sends it back with each message."""
    setup("ollama", "no tool")
    monkeypatch.setenv("OLLAMA_HOST", _with_login(stand_in.url))
    client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")
    host = client.get("/api/health").json()["ollama_host"]
    assert host == stand_in.url
    used = []
    real = ws._stream_ollama
    monkeypatch.setattr(ws, "_stream_ollama", lambda sent, address, model: used.append(address) or real(sent, address, model))
    assert "It resolves." in client.post("/api/chat", json={"message": "x", "ollama_host": host}).text
    assert used == [_with_login(stand_in.url)]
