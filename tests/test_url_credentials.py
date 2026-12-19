"""A user name or password inside a URL setting never reaches a log, a screen or a reply."""

from __future__ import annotations

import io
import json
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

import pytest
from fastapi.testclient import TestClient
from tests.node_version import needs_node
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


SCHEMELESS = [f"{start}{USER}:{{}}@host:8080" for start in ("", "http:", "https:", "HTTP:", "socks5:", "http:/")]


@pytest.mark.parametrize("url", [
    f"{USER}@host", "host:8080", "host", "https:host:1", "http:/host:1", f"socks5:{USER}@host",
    *(address.format(password) for address in SCHEMELESS for password in (SECRET, "MARKERa://MARKERb", *PASSWORDS.values())),
])
def test_a_proxy_address_without_a_scheme_does_not_show_the_user_name(monkeypatch, url):
    monkeypatch.setenv("OPENOSINT_PROXY_URL", url)
    with pytest.raises(proxy.ProxyConfigError) as failed:
        proxy.get_proxy_url()
    assert "has no scheme" in str(failed.value) and "host" not in str(failed.value)
    assert USER.lower() not in str(failed.value).lower()


@pytest.mark.parametrize("password", PASSWORDS.values(), ids=PASSWORDS)
def test_the_command_line_prints_nothing_of_a_proxy_address_without_a_scheme(tmp_path, password):
    env = {k: v for k, v in os.environ.items() if k not in url_credentials.SETTINGS}
    env |= {"PYTHONPATH": os.getcwd(), "OPENOSINT_HOME": str(tmp_path), "OPENOSINT_PROXY_URL": f"http:{USER}:{password}@secrethost"}
    done = subprocess.run([sys.executable, "-m", "openosint.cli", "--verbose", "proxy-test"],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    out = done.stdout + done.stderr
    assert done.returncode != 0 and "has no scheme" in out and "secrethost" not in out
    _assert_clean(out)


@pytest.mark.parametrize("url", ["http://host:1", "HTTPS://host:1", " http://host:1", f"http://{USER}:{SECRET}@host:1"])
def test_a_proxy_address_with_a_scheme_is_still_used(monkeypatch, url):
    monkeypatch.setenv("OPENOSINT_PROXY_URL", url)
    assert proxy.get_proxy_url() == url


# -- typed in the page's Settings ---------------------------------------------------------

# The library's own error quotes the address, or a piece of it, for each of these.
UNREADABLE = {"port": "http://127.0.0.1:MARKER/v1", "nfkc": f"http://{USER}:MARKER\u2100@127.0.0.1:9/v1",
              "bracket": f"http://{USER}:[MARKERa]@127.0.0.1:9/v1", "label": f"http://{'MARKER' * 20}.example/v1"}
TYPED = {**{kind: _address(p) + "/v1" for kind, p in PASSWORDS.items()}, **UNREADABLE}


@pytest.fixture
def page_client(monkeypatch, root_log, local_only):
    """The server with the settings under which a typed address is read. Errors become replies, as in a real server."""
    for name in ("ANTHROPIC_API_KEY", "OPENOSINT_PROVIDER", "OPENAI_MODEL", *ENV.values()):
        monkeypatch.setenv(name, "")  # so that what /api/setup sets is undone too
        monkeypatch.delenv(name)
    monkeypatch.setenv("OPENOSINT_ALLOW_CLIENT_BACKEND", "1")
    client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost", raise_server_exceptions=False, client=("127.0.0.1", 1))
    return client, root_log(lambda: cli._configure_logging(True))


@pytest.mark.parametrize("allowed", ["", "127.0.0.1:9"])
@pytest.mark.parametrize("kind", TYPED)
def test_a_typed_address_is_refused_before_a_library_sees_it(monkeypatch, page_client, kind, allowed):
    client, written = page_client
    monkeypatch.setenv("OPENOSINT_ALLOWED_BASE_URLS", allowed)
    looked_up, lookup = [], socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: looked_up.append(host) or lookup(host, *a, **k))
    for path, body, name in (
        ("/api/openai/test", {"openai_base_url": TYPED[kind]}, "OPENAI_BASE_URL"),
        ("/api/chat", {"message": "x", "model": "openai", "openai_base_url": TYPED[kind]}, "OPENAI_BASE_URL"),
        ("/api/chat", {"message": "x", "model": "ollama", "ollama_host": TYPED[kind]}, "OLLAMA_HOST"),
    ):
        reply = client.post(path, json=body)
        assert reply.status_code == (200 if kind in REFUSED else 403), reply.text
        _assert_clean(reply.text, name if kind in REFUSED else "")
    _assert_clean(written.getvalue())
    assert "Traceback" not in written.getvalue()
    if kind in REFUSED:
        assert looked_up == []
        assert "An address sent by the page was refused" in written.getvalue()


@pytest.mark.parametrize("kind", REFUSED)
def test_the_refusal_does_not_tell_whether_typed_addresses_are_allowed(monkeypatch, page_client, kind):
    client, _ = page_client
    replies = []
    for flag in ("1", ""):
        monkeypatch.setenv("OPENOSINT_ALLOW_CLIENT_BACKEND", flag)
        replies.append(client.post("/api/openai/test", json={"openai_base_url": TYPED[kind]}))
    assert replies[0].status_code == replies[1].status_code == 200 and replies[0].json() == replies[1].json()


@pytest.mark.parametrize("kind", [*REFUSED, "port", "nfkc", "bracket"])
def test_setup_does_not_save_an_address_that_is_refused_later(page_client, kind):
    client, written = page_client
    reply = client.post("/api/setup", json={"OPENAI_BASE_URL": TYPED[kind], "OPENAI_MODEL": "m"})
    assert reply.status_code == 200
    assert reply.json()["rejected"] == ["OPENAI_BASE_URL"] and reply.json()["applied"] == ["OPENAI_MODEL"]
    _assert_clean(reply.text, "OPENAI_BASE_URL" if kind in REFUSED else "")
    assert "OPENAI_BASE_URL" not in os.environ
    saved = (Path(os.environ["OPENOSINT_HOME"]) / "config.env").read_text()
    _assert_clean(saved + written.getvalue())
    assert "Traceback" not in written.getvalue()


def test_setup_still_saves_an_encoded_login(page_client):
    client, _ = page_client
    reply = client.post("/api/setup", json={"OPENAI_BASE_URL": _address("a%2Fb")})
    assert reply.json()["applied"] == ["OPENAI_BASE_URL"] and reply.json()["message"] == ""


@needs_node
def test_the_page_and_the_log_of_a_real_server(tmp_path):
    """The page's own script against the program itself: Test, Save, the key form and a message."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k not in (*url_credentials.SETTINGS, "OPENOSINT_PROVIDER") and not k.endswith("_API_KEY")}
    env |= {"PYTHONPATH": os.getcwd(), "OPENOSINT_HOME": str(tmp_path), "OPENOSINT_ALLOW_CLIENT_BACKEND": "1", "ANTHROPIC_API_KEY": "dummy", "OPENOSINT_ALLOWED_BASE_URLS": "127.0.0.1:9"}
    start = f"import uvicorn; from openosint import web_server as ws; uvicorn.run(ws.create_app(host='127.0.0.1', port={port}), host='127.0.0.1', port={port})"
    log = tmp_path / "server.log"
    with log.open("w") as out:
        server = subprocess.Popen([sys.executable, "-c", start], cwd=tmp_path, env=env, stdout=out, stderr=out)
    try:
        for _ in range(300):
            try:
                urlopen(f"http://127.0.0.1:{port}/api/policy", timeout=2).close()
                break
            except OSError:
                time.sleep(0.1)
        driver = [str(Path(__file__).parent / "page_driver.mjs"), f"http://127.0.0.1:{port}", "http://127.0.0.1:9", "settings", "openai"]
        done = subprocess.run(["node", *driver, *TYPED.values()], capture_output=True, text=True, timeout=90)
    finally:
        server.kill()
        server.wait()
    assert done.returncode == 0, done.stderr[-600:]
    _assert_clean(log.read_text())
    assert "Traceback" not in log.read_text() and "/api/openai/test" in log.read_text()
    for kind, shown in zip(TYPED, json.loads(done.stdout), strict=True):
        _assert_clean(json.dumps(shown))
        if kind in REFUSED:
            for text in (shown["test"], shown["save"], shown["form"], json.dumps(shown["chat"])):
                _assert_clean(text, "OPENAI_BASE_URL")
        if kind in ("port", "nfkc", "bracket"):
            assert shown["save"].startswith("Not saved") and "Not accepted: OPENAI_BASE_URL" in shown["form"]
