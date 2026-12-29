"""OPENOSINT_REQUIRE_LOGIN: HTTP Basic login in front of every route of the web server."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import stat
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

import openosint.env as env_module
import openosint.web_server as ws
from openosint import web_login
from openosint.config_store import config_path, read_config, write_config
from openosint.settings_catalog import SETTINGS

ROOT = Path(__file__).parent.parent
TOKEN = "3f9a1c77e0b24d58a6c1f0e29b7d4835"
REMOTE = ("203.0.113.5", 12345)
BASE = "http://osint.example.com"
GATED = [
    ("GET", "/"),
    ("GET", "/graph"),
    ("GET", "/docs"),
    ("GET", "/docs/index.html"),
    ("GET", "/static/vendor/alpine.min.js"),
    ("GET", "/api/tools"),
    ("GET", "/api/policy"),
    ("POST", "/api/policy"),
    ("GET", "/api/sponsors"),
    ("GET", "/api/tiles/0/0/0"),
    ("POST", "/api/run/generate_dorks"),
    ("GET", "/api/stream/generate_dorks?input=example.com"),
    ("GET", "/api/chat/test"),
    ("POST", "/api/openai/test"),
    ("POST", "/api/chat"),
    ("POST", "/api/checks"),
    ("POST", "/api/setup"),
    ("GET", "/api/setup/status"),
    ("POST", "/api/demo/chat"),
    ("GET", "/api/graph/subgraph?entity_id=a"),
    ("GET", "/api/graph/entity?entity_id=a"),
    ("GET", "/api/graph/review/candidates"),
    ("POST", "/api/graph/review/decide"),
    ("OPTIONS", "/api/setup"),
    ("GET", "/api/health/"),
    ("GET", "/any/other/path"),
]


def basic(password: str, user: str = "me") -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def owner(password: str = TOKEN) -> dict[str, str]:
    """What this instance's own page sends: the password and the header that another site cannot set."""
    return {**basic(password), web_login.REQUEST_HEADER: "1"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(ws, "_SETUP_ATTEMPTS", {})
    monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", False)
    monkeypatch.setattr(ws, "TRUSTED_PROXY", False)
    monkeypatch.setattr(web_login, "FAILURE_INTERVAL_SECS", 0)
    saved = dict(os.environ)
    for name in (
        *(s.key for s in SETTINGS), "OPENOSINT_ALLOW_ACTIVE", "OPENOSINT_DEMO_MODE",
        "OPENOSINT_ALLOWED_HOSTS",
    ):
        os.environ.pop(name, None)
    os.environ["OPENOSINT_REQUIRE_LOGIN"] = "1"
    os.environ["OPENOSINT_SETUP_TOKEN"] = TOKEN
    yield
    os.environ.clear()
    os.environ.update(saved)


def client(peer=REMOTE, host="0.0.0.0", **kwargs):
    app = ws.create_app(host=host, port=8080)
    return AsyncClient(transport=ASGITransport(app=app, client=peer), base_url=BASE, **kwargs)


class TestEverythingNeedsTheLogin:
    @pytest.mark.parametrize("method,path", GATED)
    async def test_no_credentials(self, method, path):
        async with client() as c:
            r = await c.request(method, path)
        assert r.status_code == 401
        assert r.headers["www-authenticate"].startswith("Basic ")
        assert "OPENOSINT_SETUP_TOKEN" in r.text and TOKEN not in r.text

    async def test_every_registered_route_is_gated(self):
        app = ws.create_app(host="0.0.0.0", port=8080)
        paths = {re.sub(r"{[^}]*}", "0", r.path) for r in app.routes} - {"/api/health"}
        assert len(paths) > 15
        async with AsyncClient(transport=ASGITransport(app=app, client=REMOTE), base_url=BASE) as c:
            for path in paths:
                assert (await c.get(path or "/")).status_code == 401, path

    @pytest.mark.parametrize(
        "headers",
        [
            basic("wrong"),
            basic(""),
            basic(TOKEN + "x"),
            {"Authorization": f"Bearer {TOKEN}"},
            {"Authorization": "Basic"},
            {"Authorization": "Basic !!!"},
            {"Authorization": "Basic " + base64.b64encode(TOKEN.encode()).decode()},  # no colon
            {"Authorization": "Basic " + base64.b64encode(b"\xff\xfe:\xff").decode()},
            {"X-Setup-Token": TOKEN},
        ],
    )
    async def test_bad_credentials(self, headers):
        async with client() as c:
            assert (await c.get("/api/tools", headers=headers)).status_code == 401

    async def test_two_authorization_headers_are_refused(self):
        good, bad = basic(TOKEN)["Authorization"], basic("wrong")["Authorization"]
        async with client() as c:
            r = await c.get("/api/tools", headers=[("Authorization", good), ("Authorization", bad)])
        assert r.status_code == 401

    async def test_token_in_the_url_is_not_accepted(self):
        async with client() as c:
            for query in (f"token={TOKEN}", f"setup_token={TOKEN}", f"password={TOKEN}"):
                assert (await c.get(f"/api/tools?{query}")).status_code == 401

    @pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
    async def test_loopback_peer_and_bind_need_it_too(self, host):
        async with client(peer=("127.0.0.1", 1), host=host) as c:
            assert (await c.get("/", headers={"Host": "127.0.0.1:8080"})).status_code == 401

    async def test_websocket_is_refused(self):
        app = ws.create_app(host="0.0.0.0", port=8080)
        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "websocket.connect"}

        headers = [(b"authorization", basic(TOKEN)["Authorization"].encode())]
        await app({"type": "websocket", "path": "/x", "headers": headers, "client": REMOTE}, receive, send)
        assert [m["type"] for m in sent] == ["websocket.close"]


class TestHealth:
    async def test_anonymous_health_says_nothing_but_ok(self):
        os.environ["OPENOSINT_ALLOWED_HOSTS"] = "osint.example.com"
        async with client() as c:
            r = await c.get("/api/health", headers={"Host": "healthcheck.railway.app"})
        assert (r.status_code, r.json()) == (200, {"status": "ok"})

    async def test_owner_sees_the_full_health(self):
        async with client() as c:
            body = (await c.get("/api/health", headers=owner())).json()
        assert body["restricted"] is False and body["demo_mode"] is False and body["version"]


class TestOwnerCanUseTheInstance:
    async def test_page_static_tool_and_stream(self):
        async with client(headers=owner()) as c:
            assert "OpenOSINT" in (await c.get("/")).text
            r = await c.post("/api/run/generate_dorks", json={"input": "example.com"})
            assert r.json()["status"] == "ok"
            r = await c.get("/api/stream/generate_dorks?input=example.com")
            assert "example.com" in r.text

    async def test_behind_a_proxy_without_trusted_proxy(self):
        async with client(headers={**owner(), "X-Forwarded-For": "1.2.3.4", "X-Forwarded-Proto": "https"}) as c:
            assert (await c.get("/api/policy")).json()["restricted"] is False

    async def test_saves_a_key_and_enables_active_tools_without_a_second_token(self):
        async with client(headers=owner()) as c:
            assert (await c.get("/api/setup/status")).json()["can_save"] is True
            assert (await c.post("/api/setup", json={"SHODAN_API_KEY": "k"})).json()["applied"] == ["SHODAN_API_KEY"]
            assert (await c.post("/api/policy", json={"allow_active": True})).status_code == 200
            assert (await c.get("/api/policy")).json()["allow_active"] is True

    async def test_demo_mode_still_restricts(self):
        os.environ["OPENOSINT_DEMO_MODE"] = "1"
        async with client(headers=owner()) as c:
            assert (await c.get("/api/policy")).json()["restricted"] is True


class TestCrossSite:
    """The browser sends Basic credentials by itself, so they prove nothing about who made the request."""

    CROSS = [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
    ]
    POSTS = [p for m, p in GATED if m == "POST"]

    @pytest.mark.parametrize("headers", CROSS)
    @pytest.mark.parametrize("path", POSTS)
    async def test_posts_are_refused(self, path, headers):
        async with client(headers=owner()) as c:
            assert (await c.post(path, json={}, headers=headers)).status_code == 403

    @pytest.mark.parametrize("extra", [{}, {"Sec-Fetch-Site": "none"}, {"Referer": BASE + "/"}, {web_login.REQUEST_HEADER: ""}])
    @pytest.mark.parametrize("method,path", [(m, p) for m, p in GATED if p.startswith("/api/")])
    async def test_every_api_route_needs_the_header_of_the_page(self, method, path, extra):
        # Over plain http a browser sends neither Origin nor Sec-Fetch-Site with <img src=...>.
        async with client(headers={**basic(TOKEN), **extra}) as c:
            r = await c.request(method, path)
        assert r.status_code == 403 and web_login.REQUEST_HEADER in r.text

    async def test_every_registered_api_route_needs_it(self):
        app = ws.create_app(host="0.0.0.0", port=8080)
        paths = {re.sub(r"{[^}]*}", "0", r.path) for r in app.routes if r.path.startswith("/api/")}
        assert len(paths) > 15
        async with AsyncClient(transport=ASGITransport(app=app, client=REMOTE), base_url=BASE) as c:
            for path in paths:
                assert (await c.get(path, headers=basic(TOKEN))).status_code == 403, path

    async def test_a_preflight_for_the_header_gets_no_permission(self):
        headers = {"Origin": "https://evil.example", "Access-Control-Request-Method": "GET",
                   "Access-Control-Request-Headers": web_login.REQUEST_HEADER}
        async with client() as c:
            r = await c.options("/api/chat/test", headers=headers)
        assert r.status_code == 401 and "access-control-allow-origin" not in r.headers

    async def test_both_pages_load_the_script_that_adds_the_header_first(self):
        async with client(headers=owner()) as c:
            assert web_login.REQUEST_HEADER in (await c.get("/static/api-header.js")).text
            for page in ("/", "/graph"):
                html = (await c.get(page)).text
                assert html.index("/static/api-header.js") < html.index("<body")

    async def test_pages_cannot_be_framed(self):
        async with client() as c:
            assert (await c.get("/", headers=basic(TOKEN))).headers["x-frame-options"] == "DENY"


class TestWrongPasswords:
    async def test_strangers_cannot_lock_the_owner_out(self):
        async with client() as c:
            for _ in range(50):
                assert (await c.get("/", headers=basic("wrong"))).status_code == 401
            assert (await c.get("/", headers=basic(TOKEN))).status_code == 200

    async def test_failures_leave_one_at_a_time(self, monkeypatch):
        monkeypatch.setattr(web_login, "FAILURE_INTERVAL_SECS", 0.05)
        loop = asyncio.get_running_loop()
        async with client() as c:
            start = loop.time()
            await asyncio.gather(*(c.get("/", headers=basic(f"wrong{i}")) for i in range(10)))
        assert loop.time() - start >= 0.45

    async def test_the_owner_never_waits_even_with_a_full_queue(self, monkeypatch):
        monkeypatch.setattr(web_login, "FAILURE_INTERVAL_SECS", 30)
        monkeypatch.setattr(web_login, "MAX_WAITING_FAILURES", 20)
        async with client() as c:
            pending = [asyncio.create_task(c.get("/", headers=basic("wrong"))) for _ in range(20)]
            await asyncio.sleep(0.05)
            assert (await asyncio.wait_for(c.get("/", headers=basic(TOKEN)), timeout=5)).status_code == 200
            assert not any(t.done() for t in pending)
            # The queue is bounded: one more failure is answered at once, with the browser's prompt.
            r = await asyncio.wait_for(c.get("/", headers=basic("wrong")), timeout=5)
            assert r.status_code == 401 and "www-authenticate" in r.headers
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            monkeypatch.setattr(web_login, "FAILURE_INTERVAL_SECS", 0)  # cancelled ones left their places
            assert (await asyncio.wait_for(c.get("/", headers=basic("wrong")), timeout=5)).status_code == 401

    async def test_failures_are_logged_as_one_count_without_the_password(self, monkeypatch, caplog):
        monkeypatch.setattr(web_login, "FAILURE_LOG_SECS", 0.2)
        caplog.set_level(logging.DEBUG)
        async with client() as c:
            for _ in range(7):
                await c.get("/", headers=basic("my-other-password", user="somebody"))
            await c.get("/")  # no password: not an attempt
            await asyncio.sleep(0.4)
        records = [r.getMessage() for r in caplog.records if r.name == "openosint.web_login"]
        assert len(records) == 1 and records[0].endswith(": 7")
        assert "my-other-password" not in caplog.text and "somebody" not in caplog.text


class TestLeakCheckKey:
    """LeakCheck's terms allow an account "for your own use": a signed-in owner's request may use the key."""

    @pytest.fixture
    def seen(self, monkeypatch):
        os.environ["LEAKCHECK_API_KEY"] = "server-key"
        keys = []

        async def fake(value, search_type, timeout_seconds, api_key):
            keys.append(api_key)
            return "ok"

        monkeypatch.setattr(ws, "run_leakcheck_osint", fake)
        return keys

    @pytest.mark.parametrize("trusted", [False, True])
    async def test_the_signed_in_owner_uses_the_saved_key(self, seen, trusted, monkeypatch):
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", trusted)
        async with client(headers=owner()) as c:
            for value in ("a@example.com", "example.com", "+39040123456"):
                assert (await c.post("/api/run/search_leakcheck", json={"input": value})).json()["output"] == "ok"
            await c.get("/api/stream/search_leakcheck?input=example.com")
            await ws._RUNNERS["search_leakcheck"]("example.com", 5)  # how the chat calls it
            field = next(k for k in (await c.get("/api/setup/status")).json()["keys"] if k["key"] == "LEAKCHECK_API_KEY")
        assert seen == [None] * 5  # None: the tool reads the server's key
        assert field["configured"] is True and field["unused"] is False

    async def test_nobody_else_reaches_it(self, seen):
        async with client() as c:
            for headers in ({}, basic("wrong"), basic(TOKEN)):
                r = await c.post("/api/run/search_leakcheck", json={"input": "a@example.com"}, headers=headers)
                assert r.status_code in (401, 403)
            os.environ["OPENOSINT_DEMO_MODE"] = "1"
            r = await c.post("/api/run/search_leakcheck", json={"input": "a@example.com"}, headers=owner())
        assert r.status_code == 403 and seen == []

    async def test_settings_says_when_a_trusted_proxy_keeps_the_key_unused(self, seen, monkeypatch):
        os.environ["OPENOSINT_REQUIRE_LOGIN"] = "0"
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", True)
        app = ws.create_app(host="127.0.0.1", port=8080)
        transport = ASGITransport(app=app, client=("127.0.0.1", 1))
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as c:
            keys = {k["key"]: k for k in (await c.get("/api/setup/status")).json()["keys"]}
            await c.post("/api/run/search_leakcheck", json={"input": "a@example.com"})
        assert keys["LEAKCHECK_API_KEY"]["unused"] is True and seen == [""]
        assert not any(k["unused"] for name, k in keys.items() if name != "LEAKCHECK_API_KEY")
        assert "k.unused" in (ROOT / "openosint/web/index.html").read_text(encoding="utf-8")


class TestWithoutLogin:
    @pytest.mark.parametrize("value", ["0", "false", "No", " off "])
    async def test_public_bind_stays_as_restricted_as_before(self, value):
        os.environ["OPENOSINT_REQUIRE_LOGIN"] = value
        async with client(headers=owner()) as c:
            health = (await c.get("/api/health")).json()
            assert health["restricted"] is True and health["demo_mode"] is True
            assert (await c.post("/api/policy", json={"allow_active": True})).status_code == 403
            assert "Server-side LLM is disabled" in (await c.post("/api/chat", json={"message": "x"})).text
            assert (await c.post("/api/setup", json={"SHODAN_API_KEY": "k"})).status_code == 403

    @pytest.mark.parametrize("value", ["1", "true", "yes", "ture", "2", " On ", "none"])
    @pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
    async def test_anything_else_turns_it_on(self, host, value):
        os.environ["OPENOSINT_REQUIRE_LOGIN"] = value
        async with client(peer=("127.0.0.1", 1), host=host) as c:
            assert (await c.get("/", headers={"Host": "127.0.0.1:8080"})).status_code == 401

    @pytest.mark.parametrize("value", [None, ""])
    @pytest.mark.parametrize(
        "host,code", [("127.0.0.1", 200), ("localhost", 200), ("::1", 200), ("0.0.0.0", 401), ("192.168.1.5", 401), (None, 401)]
    )
    async def test_unset_only_a_loopback_bind_goes_without(self, host, code, value):
        os.environ.pop("OPENOSINT_REQUIRE_LOGIN")
        if value is not None:
            os.environ["OPENOSINT_REQUIRE_LOGIN"] = value
        async with client(peer=("127.0.0.1", 1), host=host) as c:
            assert (await c.get("/", headers={"Host": "127.0.0.1:8080"})).status_code == code

    async def test_a_loopback_run_starts_with_an_older_short_token(self):
        os.environ.pop("OPENOSINT_REQUIRE_LOGIN")
        os.environ["OPENOSINT_SETUP_TOKEN"] = "hunter2"
        async with client(peer=("127.0.0.1", 1), host="127.0.0.1") as c:
            headers = {"Host": "127.0.0.1:8080", "X-Setup-Token": "hunter2"}
            assert (await c.post("/api/setup", json={"SHODAN_API_KEY": "k"}, headers=headers)).status_code == 200

    @pytest.mark.parametrize("name", ["Procfile", "Procfile.demo"])
    def test_the_hosted_demo_turns_it_off_by_itself(self, name):
        assert "OPENOSINT_REQUIRE_LOGIN=${OPENOSINT_REQUIRE_LOGIN:-0} openosint web" in (ROOT / name).read_text()


class TestToken:
    def test_generated_once_saved_user_only_and_printed_once(self, capsys):
        os.environ["OPENOSINT_SETUP_TOKEN"] = ""  # what docker compose passes when it is unset
        token = web_login.resolve_token()
        assert len(token) >= 32
        assert capsys.readouterr().out.count(token) == 1
        assert read_config()["OPENOSINT_SETUP_TOKEN"] == token
        if os.name == "posix":
            assert stat.S_IMODE(config_path().stat().st_mode) == 0o600
        assert web_login.resolve_token() == token
        captured = capsys.readouterr()
        assert token not in captured.out + captured.err

    def test_generation_keeps_saved_keys(self):
        os.environ.pop("OPENOSINT_SETUP_TOKEN")
        write_config({"SHODAN_API_KEY": "k"})
        web_login.resolve_token()
        assert read_config()["SHODAN_API_KEY"] == "k"

    def test_environment_wins_over_the_saved_one_and_is_not_printed(self, capsys):
        write_config({"OPENOSINT_SETUP_TOKEN": "0123456789abcdef" * 2})
        assert web_login.resolve_token() == TOKEN
        assert TOKEN not in capsys.readouterr().out

    WEAK = [
        "hunter2", "liverpoolfc-2026!", "companyname2026!", "Summer2026Summer2026", "iloveyou-iloveyou",
        "3f9a1c77e0b24d58",  # random, but half as long as it must be
        "liverpoolfc-2026!liverpoolfc-2026!", "3f9a1c77e0b24d58 a6c1f0e29b7d4835", "pässwörd-långt-nog-här-1234567890ab",
        "correct-horse-battery-staple-again", "73916482055183749264018375620194",  # only letters, only digits
        "passwordpasswordpassword12345678", "a" * 31 + "1", "Summer2026Summer2026Summer2026Summer2026",
    ]

    @pytest.mark.parametrize("token", WEAK)
    def test_a_weak_one_in_the_environment_stops_the_start(self, token):
        os.environ["OPENOSINT_SETUP_TOKEN"] = token
        with pytest.raises(SystemExit) as exc:
            ws.create_app(host="0.0.0.0", port=8080)
        message = str(exc.value)
        assert "It is set in the environment" in message and "openssl rand -hex 32" in message
        assert token not in message and str(config_path()) not in message

    @pytest.mark.parametrize("is_loaded", [False, True])  # True: as in a real start, which loads config.env
    def test_a_weak_saved_one_stops_the_start_and_names_the_file(self, is_loaded, monkeypatch):
        os.environ["OPENOSINT_SETUP_TOKEN"] = "hunter2" if is_loaded else ""
        write_config({"OPENOSINT_SETUP_TOKEN": "hunter2"})
        monkeypatch.setitem(env_module._origins, "OPENOSINT_SETUP_TOKEN", "config")
        with pytest.raises(SystemExit) as exc:
            web_login.resolve_token()
        assert f"It is set in {config_path()}" in str(exc.value) and "delete its line" in str(exc.value)
        assert "hunter2" not in str(exc.value)

    @pytest.mark.parametrize("token", [TOKEN, TOKEN.upper(), "Zk3-pQ9_vT7xLm2WZr8cY1bN5hJ4dF6g", "0" + "3f9a1c77e0b24d58" + "b7d4835a6c1f0e29"])
    def test_a_random_one_is_accepted(self, token):
        os.environ["OPENOSINT_SETUP_TOKEN"] = token
        assert web_login.resolve_token() == token

    def test_generated_ones_pass_the_same_check(self):
        assert not any(web_login._weakness(web_login.secrets.token_hex(32)) for _ in range(2000))
        assert not any(web_login._weakness(web_login.secrets.token_hex(16)) for _ in range(2000))

    def test_unwritable_data_directory_stops_the_start(self, monkeypatch, capsys):
        os.environ.pop("OPENOSINT_SETUP_TOKEN")

        def fail(_updates):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(web_login, "write_config", fail)
        with pytest.raises(SystemExit) as exc:
            ws.create_app(host="0.0.0.0", port=8080)
        assert "Permission denied" in str(exc.value) and "OPENOSINT_SETUP_TOKEN" in str(exc.value)
        assert capsys.readouterr().out == ""

    async def test_the_page_cannot_replace_it(self):
        async with client(headers=owner()) as c:
            r = await c.post("/api/setup", json={"OPENOSINT_SETUP_TOKEN": "attacker-chosen-token"})
        assert r.json()["rejected"] == ["OPENOSINT_SETUP_TOKEN"]


class TestPackaging:
    def test_image_requires_login_honours_port_and_has_no_volume(self):
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "ENV OPENOSINT_REQUIRE_LOGIN=1" in text
        assert "${PORT:-8080}" in text
        assert not re.search(r"^VOLUME", text, re.MULTILINE)  # Railway refuses to build it

    def test_compose_asks_for_a_password_and_publishes_on_loopback(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        assert 'OPENOSINT_REQUIRE_LOGIN: "${OPENOSINT_REQUIRE_LOGIN:-1}"' in text
        assert "${OPENOSINT_BIND:-127.0.0.1}:8080:8080" in text

    def test_the_build_context_is_an_allowlist(self):
        lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        rules = [line for line in lines if line and not line.startswith("#")]
        assert rules[0] == "*"
        assert {r for r in rules if r.startswith("!")} == {"!pyproject.toml", "!README.md", "!LICENSE", "!openosint", "!docs"}
        last_allowed = max(i for i, r in enumerate(rules) if r.startswith("!"))  # later rules win
        assert {"**/.env*", "**/.private", "**/.claude", "**/CLAUDE.md"} <= set(rules[last_allowed:])

    def test_image_is_pushed_only_after_the_tests_and_is_the_one_that_was_checked(self):
        workflows = ROOT / ".github" / "workflows"
        text = (workflows / "docker-image.yml").read_text(encoding="utf-8")
        assert "uses: ./.github/workflows/install-check.yml" in text and "needs: tests" in text
        assert "workflow_call:" in (workflows / "install-check.yml").read_text(encoding="utf-8")
        assert text.count("docker/build-push-action@") == 1 and "push: true" not in text
        assert text.index("tomllib") < text.index("check_image.sh") < text.index("docker push")

    def test_image_workflow_runs_on_tags_and_by_hand_with_pinned_actions(self):
        text = (ROOT / ".github" / "workflows" / "docker-image.yml").read_text(encoding="utf-8")
        assert "pull_request" not in text and "branches" not in text
        uses = [u for u in re.findall(r"uses: (\S+)", text) if not u.startswith("./")]
        assert uses and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) for u in uses)
        assert "permissions: {}" in text


BRIDGE = ("172.18.0.1", 40000)  # how every client of a container looks, on this computer or not


class TestComposePublishedBeyondThisComputer:
    """A container binds 0.0.0.0, so it has the login or is restricted, whatever Host a client sends."""

    LOCALHOST = {"Host": "localhost"}

    @pytest.fixture(autouse=True)
    def _compose_defaults(self):
        os.environ["OPENOSINT_ALLOWED_HOSTS"] = "localhost,127.0.0.1"
        os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:9/v1"

    @pytest.mark.parametrize("login", ["1", "ture"])
    async def test_nothing_is_answered_without_the_password(self, login):
        os.environ["OPENOSINT_REQUIRE_LOGIN"] = login
        os.environ["OPENOSINT_PUBLISHED_BIND"] = "127.0.0.1"  # no longer read
        async with client(BRIDGE, headers=self.LOCALHOST) as c:
            assert (await c.get("/api/health")).json() == {"status": "ok"}
            assert (await c.post("/api/chat", json={"message": "hi"})).status_code == 401
            for method, path in GATED:
                assert (await c.request(method, path)).status_code == 401, path

    @pytest.mark.parametrize("value", ["0", "false", "off"])
    async def test_login_off_is_restricted(self, value):
        os.environ["OPENOSINT_REQUIRE_LOGIN"] = value
        os.environ["OPENOSINT_PUBLISHED_BIND"] = "127.0.0.1"
        os.environ.pop("OPENOSINT_SETUP_TOKEN")
        async with client(BRIDGE, headers=self.LOCALHOST) as c:
            assert (await c.get("/api/health")).json()["restricted"] is True
            assert "Server-side LLM is disabled" in (await c.post("/api/chat", json={"message": "hi"})).text
            assert (await c.get("/api/graph/review/candidates")).status_code == 403
            assert not any(k.get("configured") for k in (await c.get("/api/setup/status")).json()["keys"])

    def test_the_removed_setting_is_gone(self):
        for path in ("docker-compose.yml", "Dockerfile", ".env.example", "openosint/web_server.py"):
            text = (ROOT / path).read_text(encoding="utf-8")
            assert "PUBLISHED_BIND" not in text, path
