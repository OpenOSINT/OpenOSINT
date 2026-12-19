"""A user name or password inside a URL setting never reaches a log, a screen or a reply."""

from __future__ import annotations

import io
import logging
import os
import socket
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from tests.test_outcome_matrix import _shell, setup, stand_in  # noqa: F401

from openosint import cli, mcp_server, model_errors, multi_target, proxy, repl, url_credentials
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


# -- special characters, not encoded ------------------------------------------------------

REFUSED = {"/": "MARKERa/MARKERb", "#": "MARKERa#MARKERb", "?": "MARKERa?MARKERb", "digits": "12/MARKERb", "all": "MARKERa/#?@: %MARKERb"}
USED = {"@": "MARKERa@MARKERb", ":": "MARKERa:MARKERb", "%": "MARKERa%MARKERb", "space": "MARKERa MARKERb"}
PASSWORDS = {**REFUSED, **USED}
ENV = {"openai": "OPENAI_BASE_URL", "ollama": "OLLAMA_HOST"}


def _address(password, rest="127.0.0.1:9"):  # nothing listens there
    return f"http://{USER}:{password}@{rest}"


def _assert_clean(text, setting=""):
    """*setting*: the refusal must be there, and it names the setting and the fix only."""
    assert "MARKER" not in text, text[-600:]
    if setting:
        assert setting in text and "%2F" in text and "%23" in text and "%3F" in text and "127.0.0.1:9" not in text, text[-600:]


@pytest.fixture
def local_only(monkeypatch):
    real = socket.getaddrinfo

    def lookup(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost"):
            raise socket.gaierror("no outside lookups in this test")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)


@pytest.mark.parametrize("password", PASSWORDS.values(), ids=PASSWORDS)
def test_masking_works_on_the_raw_text(monkeypatch, password):
    url = _address(password)
    assert model_errors.safe_url(url) == "http://127.0.0.1:9"
    assert proxy.redact_proxy_url(url) == "http://***:***@127.0.0.1:9"
    for name in url_credentials.SETTINGS:
        with monkeypatch.context() as m:
            m.setenv(name, url)
            assert url_credentials.hide(f"to {url}/v1 and http://h/a?mail=x@y.z") == "to http://***@127.0.0.1:9/v1 and http://h/a?mail=x@y.z"
    monkeypatch.setattr(url_credentials, "_from_flags", (url,))
    assert "MARKER" not in url_credentials.hide(f"to {url}/v1")


@pytest.mark.parametrize("name", url_credentials.SETTINGS if hasattr(url_credentials, "SETTINGS") else ["OLLAMA_HOST"])
def test_the_refusal_names_the_setting_and_the_fix_only(name):
    texts = {url_credentials.refusal(name, _address(p)) for p in REFUSED.values()}
    texts.add(url_credentials.refusal(name, "https://host/v1/a@b"))
    assert len(texts) == 1  # the same text for every address, so it repeats none of it
    _assert_clean(texts.pop(), name)
    for url in (*map(_address, USED.values()), "https://host/v1/a%40b", _address("a%2Fb"), "http://localhost:11434", "", None):
        assert url_credentials.refusal(name, url) == ""


@pytest.mark.parametrize("kind", PASSWORDS)
@pytest.mark.parametrize("provider", ENV)
class TestEveryOutput:
    async def test_mcp_multi_and_shell(self, monkeypatch, setup, stand_in, root_log, local_only, capsys, provider, kind):  # noqa: F811
        setup(provider, "no tool")
        monkeypatch.setenv(ENV[provider], _address(PASSWORDS[kind]))
        written = root_log(lambda: cli._configure_logging(True))
        expected = ENV[provider] if kind in REFUSED else ""
        _assert_clean((await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})).content[0].text, expected)
        with pytest.raises((ValueError, multi_target.AllTargetsFailed)) as failed:
            await multi_target.run_multi_target(["example.com"], is_pdf_disabled=True)
        _assert_clean(str(failed.value), expected)
        repl._print_config("", provider, "m", _address(PASSWORDS[kind]), True, _address(PASSWORDS[kind]))
        _assert_clean("".join(capsys.readouterr()))
        # The shell builds its agent itself.
        kinds = {"openai": repl.OpenAICompatibleAgent, "ollama": repl.OllamaAgent}
        address = {"openai": "base_url", "ollama": "host"}[provider]
        monkeypatch.setattr("openosint.providers.make_agent", lambda p: kinds[p](**{address: _address(PASSWORDS[kind])}))
        shown, _ = await _shell(monkeypatch, provider, stand_in, "no tool")
        _assert_clean(shown, expected)
        _assert_clean(written.getvalue())

    def test_web(self, monkeypatch, root_log, local_only, provider, kind):
        for name in ("ANTHROPIC_API_KEY", *ENV.values()):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv(ENV[provider], _address(PASSWORDS[kind]))
        monkeypatch.setenv("OPENOSINT_PROVIDER", provider)
        written = root_log(lambda: cli._configure_logging(True))
        client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")
        expected = ENV[provider] if kind in REFUSED else ""
        _assert_clean(client.get("/api/health").text)
        _assert_clean(client.get("/api/chat/test").text, expected)
        _assert_clean(client.post("/api/openai/test", json={}).text, expected if provider == "openai" else "")
        _assert_clean(client.post("/api/chat", json={"message": "x"}).text, expected)
        _assert_clean(written.getvalue())


@pytest.mark.parametrize("kind", ["/", "#", "?", "space"])
@pytest.mark.parametrize("flag, setting, command", [
    ("--ollama-host", "OLLAMA_HOST", ["--provider", "ollama", "multi", "example.com"]),
    ("--ollama-host", "OLLAMA_HOST", ["--provider", "ollama"]),
    ("--openai-base-url", "OPENAI_BASE_URL", ["--provider", "openai", "multi", "example.com"]),
    ("--proxy", "OPENOSINT_PROXY_URL", ["proxy-test"]),
])
def test_the_command_line(tmp_path, kind, flag, setting, command):
    """As a program, with --verbose; the address once as a flag and once in the environment."""
    clean = {k: v for k, v in os.environ.items() if k not in url_credentials.SETTINGS and not k.endswith("_API_KEY")}
    clean |= {"PYTHONPATH": os.getcwd(), "OPENOSINT_HOME": str(tmp_path)}
    url = _address(PASSWORDS[kind])
    for options, env in (([flag, url], clean), ([], {**clean, setting: url})):
        done = subprocess.run([sys.executable, "-m", "openosint.cli", "--verbose", *options, *command],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        assert done.returncode != 0
        _assert_clean(done.stdout + done.stderr, setting if kind in REFUSED else "")


@pytest.mark.parametrize("kind", PASSWORDS)
async def test_the_proxy_line_and_a_tool_behind_it(monkeypatch, root_log, local_only, kind):
    monkeypatch.setenv("OPENOSINT_PROXY_URL", _address(PASSWORDS[kind]))
    monkeypatch.setenv("VIRUSTOTAL_API_KEY", "dummy")
    written = root_log(mcp_server._configure_logging)
    result = await mcp_server.call_tool("search_virustotal", {"target": "openosint.tech"})
    assert result.isError
    _assert_clean(result.content[0].text + written.getvalue(), "OPENOSINT_PROXY_URL" if kind in REFUSED else "")
    if kind in USED:
        proxy.log_proxy_status(logging.getLogger("openosint.x"))
        assert "Upstream proxy active: http://***@127.0.0.1:9" in written.getvalue()
        _assert_clean(written.getvalue())


@pytest.mark.parametrize("url", [f"{USER}:{SECRET}@host:8080", f"{USER}@host", "host:8080", "host"])
def test_a_proxy_address_without_a_scheme_does_not_show_the_user_name(monkeypatch, url):
    monkeypatch.setenv("OPENOSINT_PROXY_URL", url)
    with pytest.raises(proxy.ProxyConfigError) as failed:
        proxy.get_proxy_url()
    assert "has no scheme" in str(failed.value) and "host" not in str(failed.value)
    assert USER.lower() not in str(failed.value).lower()
