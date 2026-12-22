"""Which requests may change settings or read local data, per deployment shape."""

from __future__ import annotations

import os

import pytest
from httpx import ASGITransport, AsyncClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

import openosint.web_server as ws
from openosint.settings_catalog import SETTINGS

TOKEN = "correct-horse-battery"
WITH_TOKEN = {"X-Setup-Token": TOKEN}
REMOTE = ("203.0.113.5", 12345)
BRIDGE = ("172.17.0.1", 12345)  # a browser on the host, seen from inside a container
JSON = {"Content-Type": "application/json"}

FORWARDED = [
    {"X-Forwarded-For": "203.0.113.9"},
    {"X-Forwarded-Proto": "https"},
    {"X-Forwarded-Host": "osint.example.com"},
    {"Forwarded": "for=203.0.113.9;proto=https"},
    {"CF-Connecting-IP": "203.0.113.9"},
    {"X-Real-IP": "203.0.113.9"},
    {"X-Forwarded-For": ""},
]
DECISION = {"entity_id": "person-a", "canonical_id": "person-b", "decision": "accept"}
GRAPH_READS = [
    "/api/graph/subgraph?entity_id=person-a",
    "/api/graph/entity?entity_id=person-a",
    "/api/graph/review/candidates",
]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(ws, "_ROOT", tmp_path / "package-root")
    monkeypatch.setattr(ws, "_SETUP_ATTEMPTS", {})
    monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", False)
    monkeypatch.setenv("OPENOSINT_GRAPH_DB", str(tmp_path / "graph.db"))
    for name in ("OPENOSINT_SETUP_TOKEN", "OPENOSINT_DEMO_MODE", "OPENOSINT_PUBLISHED_BIND", "OPENOSINT_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    saved = dict(os.environ)  # the routes write os.environ directly
    for name in (*(s.key for s in SETTINGS), "OPENOSINT_ALLOW_ACTIVE"):
        os.environ.pop(name, None)
    yield
    os.environ.clear()
    os.environ.update(saved)


def client(peer=("127.0.0.1", 12345), host="127.0.0.1", behind_uvicorn=False):
    app = ws.create_app(host=host, port=8080)
    if behind_uvicorn:  # uvicorn's default: a loopback peer's X-Forwarded-For replaces request.client
        app = ProxyHeadersMiddleware(app)
    return AsyncClient(transport=ASGITransport(app=app, client=peer), base_url="http://127.0.0.1:8080")


async def save_key(c, headers=None):
    return await c.post("/api/setup", json={"SHODAN_API_KEY": "k"}, headers=headers or {})


async def allow_active(c, headers=None):
    return await c.post("/api/policy", json={"allow_active": True}, headers=headers or {})


class TestRelayedRequestsNeedTheToken:
    @pytest.mark.parametrize("trusted", [False, True])
    @pytest.mark.parametrize("headers", FORWARDED)
    async def test_setup(self, headers, trusted, monkeypatch):
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", trusted)
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        async with client() as c:
            assert (await save_key(c, headers)).status_code == 403
            assert "SHODAN_API_KEY" not in os.environ
            assert (await save_key(c, {**headers, **WITH_TOKEN})).status_code == 200

    @pytest.mark.parametrize("headers", FORWARDED)
    async def test_policy_behind_a_trusted_proxy(self, headers, monkeypatch):
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", True)
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        async with client() as c:
            assert (await allow_active(c, headers)).status_code == 403
            assert "OPENOSINT_ALLOW_ACTIVE" not in os.environ
            assert (await allow_active(c, {**headers, **WITH_TOKEN})).status_code == 200

    async def test_policy_behind_an_undeclared_proxy_is_refused_even_with_the_token(self, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        async with client() as c:
            r = await allow_active(c, {"X-Forwarded-Proto": "https", **WITH_TOKEN})
        assert r.status_code == 403

    @pytest.mark.parametrize("trusted", [False, True])
    async def test_status_and_policy_do_not_offer_what_would_be_refused(self, trusted, monkeypatch):
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", trusted)
        headers = {"X-Forwarded-Proto": "https"}
        async with client() as c:
            status = (await c.get("/api/setup/status", headers=headers)).json()
            policy = (await c.get("/api/policy", headers=headers)).json()
        assert status["can_save"] is False
        assert status["config_path"] is None
        assert "OPENOSINT_SETUP_TOKEN" in status["forbidden_message"]
        assert policy["can_change"] is False


class TestDemoModeNeedsTheToken:
    @pytest.mark.parametrize("host", ["0.0.0.0", None])
    async def test_setup_on_an_exposed_bind(self, host, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        async with client(host=host) as c:
            assert (await save_key(c)).status_code == 403
            assert (await c.get("/api/setup/status")).json()["can_save"] is False
            assert (await save_key(c, WITH_TOKEN)).status_code == 200

    async def test_setup_in_forced_demo_mode(self, monkeypatch):
        monkeypatch.setenv("OPENOSINT_DEMO_MODE", "1")
        async with client() as c:
            assert (await save_key(c)).status_code == 403


class TestTokenGuessingIsThrottled:
    async def test_relayed_setup_attempts(self, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        headers = {"X-Forwarded-Proto": "https", "X-Setup-Token": "wrong"}
        async with client() as c:
            codes = [(await save_key(c, headers)).status_code for _ in range(ws._SETUP_RL_MAX + 1)]
        assert codes == [403] * ws._SETUP_RL_MAX + [429]

    async def test_policy_attempts_share_the_limit(self, monkeypatch):
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", True)
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        async with client(REMOTE) as c:
            codes = [(await allow_active(c, {"X-Setup-Token": "wrong"})).status_code for _ in range(ws._SETUP_RL_MAX + 1)]
            assert codes == [403] * ws._SETUP_RL_MAX + [429]
            assert (await save_key(c, WITH_TOKEN)).status_code == 429


class TestAConfiguredTokenIsNeverWaived:
    """Also not for a browser on this computer: a proxy that sends no forwarding headers looks the same."""

    @pytest.fixture(autouse=True)
    def _token(self, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)

    @pytest.mark.parametrize("send", [save_key, allow_active])
    async def test_settings(self, send):
        async with client() as c:
            assert (await send(c)).status_code == 403
            assert (await send(c, {"X-Setup-Token": "wrong"})).status_code == 403
            assert not {"SHODAN_API_KEY", "OPENOSINT_ALLOW_ACTIVE"} & set(os.environ)
            assert (await send(c, WITH_TOKEN)).status_code == 200

    async def test_graph_decisions(self):
        async with client() as c:
            assert (await c.post("/api/graph/review/decide", json=DECISION)).status_code == 403
            assert (await c.post("/api/graph/review/decide", json=DECISION, headers=WITH_TOKEN)).status_code == 200

    async def test_guesses_are_throttled(self):
        async with client() as c:
            codes = [(await save_key(c, {"X-Setup-Token": "wrong"})).status_code for _ in range(ws._SETUP_RL_MAX + 1)]
        assert codes == [403] * ws._SETUP_RL_MAX + [429]

    async def test_the_page_is_told_to_ask_for_it(self):
        async with client() as c:
            status = (await c.get("/api/setup/status")).json()
            policy = (await c.get("/api/policy")).json()
        assert status["can_save"] is False
        assert "OPENOSINT_SETUP_TOKEN" in status["forbidden_message"]
        assert policy["can_change"] is False and policy["restricted"] is False

    async def test_a_blank_token_counts_as_unset(self, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", "  ")
        async with client() as c:
            assert (await save_key(c)).status_code == 200


class TestGraphRoutes:
    @pytest.mark.parametrize("path", GRAPH_READS)
    async def test_restricted_requests_cannot_read(self, path):
        async with client() as c:
            assert (await c.get(path, headers={"X-Forwarded-For": "203.0.113.9"})).status_code == 403
        async with client(REMOTE, host="0.0.0.0") as c:
            assert (await c.get(path)).status_code == 403

    async def test_restricted_requests_cannot_write(self, monkeypatch, tmp_path):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        for headers in ({}, WITH_TOKEN):
            async with client(REMOTE, host="0.0.0.0") as c:
                assert (await c.post("/api/graph/review/decide", json=DECISION, headers=headers)).status_code == 403
        async with client() as c:
            r = await c.post("/api/graph/review/decide", json=DECISION, headers={"X-Forwarded-Proto": "https"})
        assert r.status_code == 403
        assert not (tmp_path / "graph.db").exists()

    @pytest.mark.parametrize("path", GRAPH_READS)
    async def test_a_direct_local_browser_can_read(self, path):
        async with client() as c:
            assert (await c.get(path)).status_code in (200, 404)  # 404: the store is empty

    async def test_a_direct_local_browser_can_write(self):
        async with client() as c:
            assert (await c.post("/api/graph/review/decide", json=DECISION)).status_code == 200


    @pytest.mark.parametrize("shape", ["compose", "trusted proxy"])
    async def test_other_unrestricted_requests_write_with_the_token_only(self, shape, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        if shape == "compose":
            monkeypatch.setenv("OPENOSINT_PUBLISHED_BIND", "127.0.0.1")
            c, headers = client(BRIDGE, host="0.0.0.0"), {}
        else:
            monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", True)
            c, headers = client(), {"X-Forwarded-Proto": "https"}
        async with c:
            url = "/api/graph/review/decide"
            assert (await c.post(url, json=DECISION, headers=headers)).status_code == 403
            # A long review is not throttled: only wrong tokens count.
            codes = {
                (await c.post(url, json=DECISION, headers={**headers, **WITH_TOKEN})).status_code
                for _ in range(ws._SETUP_RL_MAX + 5)
            }
        assert codes == {200}


# shape -> (peer, bind host, environment, OPENOSINT_TRUSTED_PROXY, request headers)
READ_SHAPES = {
    "direct local": (("127.0.0.1", 1), "127.0.0.1", {}, False, {}),
    "direct local, proxy trusted": (("127.0.0.1", 1), "127.0.0.1", {}, True, {}),
    "trusted proxy": (("127.0.0.1", 1), "127.0.0.1", {}, True, {"X-Forwarded-For": "203.0.113.9"}),
    "compose": (BRIDGE, "0.0.0.0", {"OPENOSINT_PUBLISHED_BIND": "127.0.0.1"}, False, {}),
    "undeclared proxy": (("127.0.0.1", 1), "127.0.0.1", {}, False, {"X-Forwarded-For": "203.0.113.9"}),
    "contradicting headers": (("127.0.0.1", 1), "127.0.0.1", {}, True, {"X-Forwarded-Proto": "https, http"}),
    "allow-remote": (REMOTE, "0.0.0.0", {}, False, {}),
    "allow-remote, trusted proxy": (REMOTE, "0.0.0.0", {}, True, {"X-Forwarded-For": "203.0.113.9"}),
    "demo mode": (("127.0.0.1", 1), "127.0.0.1", {"OPENOSINT_DEMO_MODE": "1"}, False, {}),
    "demo mode, trusted proxy": (
        ("127.0.0.1", 1), "127.0.0.1", {"OPENOSINT_DEMO_MODE": "1"}, True, {"X-Forwarded-For": "203.0.113.9"},
    ),
}
UNRESTRICTED = {"direct local", "direct local, proxy trusted", "trusted proxy", "compose"}


class TestGraphReads:
    """Restricted: never. Otherwise: with the token if one is configured, freely if not."""

    @pytest.fixture
    def shaped(self, monkeypatch):
        def make(shape):
            peer, host, env, trusted, headers = READ_SHAPES[shape]
            for name, value in env.items():
                monkeypatch.setenv(name, value)
            monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", trusted)
            return client(peer, host=host), headers

        return make

    @pytest.mark.parametrize("sent", [None, "wrong", TOKEN])
    @pytest.mark.parametrize("configured", [False, True])
    @pytest.mark.parametrize("shape", READ_SHAPES)
    @pytest.mark.parametrize("path", GRAPH_READS)
    async def test_every_combination(self, path, shape, configured, sent, shaped, monkeypatch):
        if configured:
            monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        c, headers = shaped(shape)
        if sent:
            headers = {**headers, "X-Setup-Token": sent}
        async with c:
            code = (await c.get(path, headers=headers)).status_code
        readable = shape in UNRESTRICTED and (not configured or sent == TOKEN)
        assert (code in (200, 404)) if readable else (code == 403)  # 404: the store is empty

    async def test_wrong_tokens_are_throttled_and_share_the_limit_with_decisions(self, shaped, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        c, headers = shaped("trusted proxy")
        async with c:
            wrong = {**headers, "X-Setup-Token": "wrong"}
            codes = [(await c.get(GRAPH_READS[i % 3], headers=wrong)).status_code for i in range(ws._SETUP_RL_MAX + 1)]
            assert codes == [403] * ws._SETUP_RL_MAX + [429]
            r = await c.post("/api/graph/review/decide", json=DECISION, headers={**headers, **WITH_TOKEN})
            assert r.status_code == 429

    @pytest.mark.parametrize("sent", [{}, WITH_TOKEN])
    async def test_opening_the_page_and_reading_with_the_token_do_not_count_as_guesses(self, sent, shaped, monkeypatch):
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        c, headers = shaped("trusted proxy")
        async with c:
            for _ in range(ws._SETUP_RL_MAX + 5):
                await c.get(GRAPH_READS[2], headers={**headers, **sent})
            assert (await c.get(GRAPH_READS[2], headers={**headers, **WITH_TOKEN})).status_code == 200


class TestServerSideAiSettings:
    """A restricted request never uses, or learns, the operator's own AI endpoint."""

    @pytest.fixture
    def probes(self, monkeypatch):
        monkeypatch.setenv("OPENAI_BASE_URL", "http://llm.internal:4000/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "operator-key")
        seen = []

        async def probe(base_url, api_key):
            seen.append((base_url, api_key))
            return {"reachable": True, "auth_ok": True, "status_code": 200}

        monkeypatch.setattr(ws, "_probe_openai_endpoint", probe)
        return seen

    async def test_restricted(self, probes):
        async with client(REMOTE, host="0.0.0.0") as c:
            replies = [await c.get("/api/chat/test"), await c.post("/api/openai/test", json={})]
        assert probes == []
        assert all("llm.internal" not in r.text for r in replies)

    @pytest.mark.parametrize("host,probed", [("0.0.0.0", False), ("127.0.0.1", True)])
    async def test_health_contacts_and_names_ollama_only_when_unrestricted(self, host, probed, monkeypatch):
        calls = []
        monkeypatch.setattr(
            ws, "_get_ai_backend", lambda: calls.append(1) or ("ollama", "http://ollama.internal:11434", True)
        )
        async with client(host=host) as c:
            body = (await c.get("/api/health")).json()
        assert bool(calls) is probed
        expected = ("ollama", "http://ollama.internal:11434", True) if probed else ("none", None, None)
        assert (body["ai_backend"], body["ollama_host"], body["ollama_reachable"]) == expected

    async def test_direct_local(self, probes):
        async with client() as c:
            assert (await c.get("/api/chat/test")).json()["backend"] == "openai"
            assert (await c.post("/api/openai/test", json={})).json()["reachable"] is True
        assert len(probes) == 2


class TestLegitimateFlowsStillWork:
    @pytest.mark.parametrize("peer", ["127.0.0.1", "::1"])
    async def test_first_run_from_a_local_browser_without_a_token(self, peer):
        headers = {"Origin": "http://127.0.0.1:8080", "Sec-Fetch-Site": "same-origin"}
        async with client((peer, 12345), behind_uvicorn=True) as c:
            assert (await c.get("/api/setup/status")).json()["can_save"] is True
            assert (await c.get("/api/policy")).json()["can_change"] is True
            assert (await save_key(c, headers)).json()["applied"] == ["SHODAN_API_KEY"]
            assert (await allow_active(c, headers)).json()["allow_active"] is True

    async def test_a_trusted_proxy_with_the_token(self, monkeypatch):
        monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", True)
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        headers = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https", **WITH_TOKEN}
        async with client(behind_uvicorn=True) as c:
            assert (await save_key(c, headers)).status_code == 200
            assert (await allow_active(c, headers)).status_code == 200
            assert (await c.get(GRAPH_READS[2], headers=headers)).status_code == 200

    async def test_docker_compose_published_on_loopback_with_the_token(self, monkeypatch):
        monkeypatch.setenv("OPENOSINT_PUBLISHED_BIND", "127.0.0.1")
        monkeypatch.setenv("OPENOSINT_SETUP_TOKEN", TOKEN)
        async with client(BRIDGE, host="0.0.0.0") as c:
            assert (await save_key(c)).status_code == 403
            assert (await save_key(c, WITH_TOKEN)).status_code == 200
            assert (await c.get(GRAPH_READS[2])).status_code == 403
            assert (await c.get(GRAPH_READS[2], headers=WITH_TOKEN)).status_code == 200
