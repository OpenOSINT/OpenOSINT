"""search_leakcheck: both modes, every way a reply can go wrong, and what must never be shown."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
import requests

from openosint import __version__
from openosint.json_output import format_tool_result
from openosint.outcome import Outcome, classify
from openosint.tools import search_leakcheck as lc

KEY = "k" * 20 + "-Test_Key.1"
SECRET = "Tr0ub4dor-FAKE-pass"
PUBLIC = {
    "success": True, "found": 2, "fields": ["username", "password"],
    "sources": [{"name": "Invented Shop", "date": "2019-07"}, {"name": "Madeup.example", "date": ""}],
}
ROW = {
    "email": "example@example.com", "username": "example", "password": SECRET, "ssn": "000-FAKE", "city": "Nowhere",
    "source": {"name": "Invented Shop", "breach_date": "2019-07", "unverified": 0, "passwordless": 1, "compilation": 0},
    "fields": ["email", "username", "password"],
}
EMPTY = {"success": True, "found": 0, "quota": 9, "result": []}


def pro(*rows):
    return {"success": True, "found": len(rows), "quota": 9, "result": list(rows)}


class Reply:
    """The parts of a streamed requests.Response that the tool uses."""

    def __init__(self, body, status=200):
        self.status_code, self.sent, self.closed = status, 0, False
        self._raw = body if isinstance(body, bytes) else json.dumps(body).encode()

    def iter_content(self, chunk_size):
        for start in range(0, len(self._raw), chunk_size):
            self.sent += chunk_size
            yield self._raw[start:start + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True


@pytest.fixture(autouse=True)
def _no_key_and_no_waiting(monkeypatch):
    monkeypatch.delenv("LEAKCHECK_API_KEY", raising=False)
    for throttle in (lc._PUBLIC_THROTTLE, lc._PRO_THROTTLE):
        monkeypatch.setattr(throttle, "wait", lambda: None)


@pytest.fixture
def api(monkeypatch):
    """Answer every request with ``api.reply``; the requests made are in ``api.calls``."""

    class Api:
        reply = Reply(PUBLIC)
        calls: list[tuple[str, dict]] = []

    Api.calls = []

    def get(url, **kwargs):
        Api.calls.append((url, kwargs))
        if isinstance(Api.reply, Exception):
            raise Api.reply
        return Api.reply

    # Only this tool's view of requests: a background thread of another tool must not end up in api.calls.
    monkeypatch.setattr(lc, "requests", SimpleNamespace(get=get, RequestException=requests.RequestException))
    return Api


# --- the two modes ---------------------------------------------------------


@pytest.mark.parametrize("value,kind", [("example@example.com", "email"), ("example", "username")])
async def test_keyless_lookup(api, value, kind):
    out = await lc.run_leakcheck_osint(value)

    (url, sent), = api.calls
    assert (url, sent["params"]) == ("https://leakcheck.io/api/public", {"check": value})
    assert "X-API-Key" not in sent["headers"]
    assert classify(out) is Outcome.FOUND
    for text in ("public API", "Matches: 2", "username, password", "Source: Invented Shop (2019-07)", "Source: Madeup.example (no date given)"):
        assert text in out
    assert f"Searched as: {kind}" in out and "--type" in out and "search_type" in out
    assert all(line.startswith("[LeakCheck]") for line in out.splitlines())


@pytest.mark.parametrize("value,search_type,sent_value,kind", [
    ("example@example.com", "auto", "example%40example.com", "email"),
    ("a@mail.example.co.uk", "auto", "a%40mail.example.co.uk", "email"),
    ("example", "auto", "example", "username"),
    ("+1 206 555 0100", "auto", "12065550100", "phone"),
    ("example.com", "auto", "example.com", "domain"),
    ("john.doe", "auto", "john.doe", "domain"),
    ("john.doe", "username", "john.doe", "username"),
    ("12065550100", "username", "12065550100", "username"),
])
async def test_keyed_lookup_always_names_the_type(api, value, search_type, sent_value, kind):
    api.reply = Reply(pro(ROW))
    out = await lc.run_leakcheck_osint(value, search_type, api_key=KEY)

    (url, sent), = api.calls
    assert url == f"https://leakcheck.io/api/v2/query/{sent_value}"
    assert sent["params"] == {"type": kind, "limit": lc.DEFAULT_LIMIT}
    assert f"Searched as: {kind}" in out and "--type" in out
    for text in ("Pro API v2", "Source: Invented Shop (2019-07)", "unverified: 0, passwordless: 1, compilation: 0",
                 "fields: email, username, password", "username: example", "Quota left: 9"):
        assert text in out


async def test_the_key_can_come_from_the_environment_and_an_empty_one_switches_it_off(api, monkeypatch):
    monkeypatch.setenv("LEAKCHECK_API_KEY", KEY)
    api.reply = Reply(EMPTY)
    await lc.run_leakcheck_osint("example")
    api.reply = Reply(PUBLIC)
    await lc.run_leakcheck_osint("example", api_key="")
    assert ["v2" in url for url, _ in api.calls] == [True, False]


@pytest.mark.parametrize("key", [None, KEY])
async def test_user_agent_and_redirects(api, key):
    api.reply = Reply(EMPTY if key else PUBLIC)
    await lc.run_leakcheck_osint("example", api_key=key)
    sent = api.calls[0][1]
    assert sent["headers"]["User-Agent"] == f"OpenOSINT/{__version__}"
    assert sent["allow_redirects"] is False and "proxies" in sent


# --- outcomes --------------------------------------------------------------


@pytest.mark.parametrize("key,body", [(None, {"success": True, "found": 0, "fields": [], "sources": []}), (None, {"success": True, "found": 0}), (KEY, EMPTY)])
async def test_nothing_found_is_a_completed_check(api, key, body):
    api.reply = Reply(body)
    out = await lc.run_leakcheck_osint("example", api_key=key)
    assert classify(out) is Outcome.NOT_FOUND and "Searched as: username" in out


@pytest.mark.parametrize("key", [None, KEY])
@pytest.mark.parametrize("body", [
    None, {}, [], "ok", b"not json", {"success": False, "error": f"raw {KEY}"}, {"found": 0}, {"success": True},
    {"success": "true", "found": 0, "result": []}, {"success": True, "found": 1, "result": [], "sources": []},
    {"success": True, "found": True, "result": [], "sources": []}, {"success": True, "found": 1, "result": ["x"], "sources": ["x"], "fields": []},
    {"success": True, "found": -1, "result": [], "sources": []},
])
async def test_an_unusable_reply_is_a_failed_check(api, key, body):
    api.reply = Reply(body)
    out = await lc.run_leakcheck_osint("example", api_key=key)
    assert out.startswith("Scan error: ") and classify(out) is Outcome.NOT_CHECKED
    assert KEY not in out and "raw" not in out


async def test_keyed_zero_with_rows_or_without_a_list_is_a_failed_check(api):
    for body in ({"success": True, "found": 0, "result": [ROW]}, {"success": True, "found": 0}):
        api.reply = Reply(body)
        assert classify(await lc.run_leakcheck_osint("example", api_key=KEY)) is Outcome.NOT_CHECKED


@pytest.mark.parametrize("status,error,expected", [
    (401, "Invalid X-API-Key", "did not accept the API key"), (400, "Invalid X-API-Key", "did not accept the API key"),
    (400, "Invalid query", "HTTP 400"), (403, "Active plan required", "paid plan"), (403, "Limit reached", "quota"),
    (403, "", "HTTP 403"), (400, "Invalid API key format", "HTTP 400"), (422, "", "HTTP 422"), (429, "Too many requests", "rate limit"),
    (500, "", "HTTP 500"), (503, None, "HTTP 503"), (301, None, "HTTP 301"), (302, None, "HTTP 302"),
])
async def test_error_statuses_are_failed_checks_and_are_not_retried(api, status, error, expected):
    api.reply = Reply({"success": False, "error": f"{error} secret-detail"} if error is not None else b"<html>", status)
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    assert out.startswith("Scan error: ") and expected in out and classify(out) is Outcome.NOT_CHECKED
    assert "secret-detail" not in out and len(api.calls) == 1


@pytest.mark.parametrize("exc,expected", [(requests.ConnectionError("boom"), "the connection failed"), (requests.Timeout("timed out"), "timeout")])
async def test_network_failures(api, exc, expected):
    api.reply = exc
    out = await lc.run_leakcheck_osint("example")
    assert out.startswith("Scan error: Network error") and expected in out


# --- input -----------------------------------------------------------------


@pytest.mark.parametrize("value,search_type", [("+390401234567", "auto"), ("example.com", "auto"), ("390401234567", "phone"), ("example.com", "domain")])
async def test_phone_and_domain_without_a_key(api, value, search_type):
    out = await lc.run_leakcheck_osint(value, search_type)
    assert out.splitlines()[1] == "[key_required] LEAKCHECK_API_KEY"
    assert "https://leakcheck.io/?from=gh_openosint" in out
    assert "Email and username lookups work without a key" in out and "Searched as:" in out and "--type" in out
    assert classify(out) is Outcome.NOT_CHECKED and not api.calls


@pytest.mark.parametrize("key", [None, KEY])
@pytest.mark.parametrize("value,search_type", [
    ("Mario Rossi", "auto"), ("Mario Rossi", "username"), ("ab", "auto"), ("", "auto"), ("  ", "auto"), ("a@", "auto"),
    ("https://example.com/x", "auto"), ("192.0.2.1", "auto"), ("a" * 64, "auto"), ("-x", "username"), ("a/b", "username"),
    ("example", "email"), ("example", "phone"), ("example", "password"), ("example", "hash"), ("example", "origin"), ("a\nb", "auto"),
])
async def test_refused_before_any_request(api, key, value, search_type):
    out = await lc.run_leakcheck_osint(value, search_type, api_key=key)
    assert out.startswith("Scan error: Invalid") and classify(out) is Outcome.NOT_CHECKED and not api.calls


@pytest.mark.parametrize("length", [24, 64])
async def test_the_public_api_would_read_these_as_an_email_hash(api, length):
    out = await lc.run_leakcheck_osint("a1" * (length // 2), "username")
    assert out.startswith("Scan error: Invalid") and "hash" in out and not api.calls


@pytest.mark.parametrize("value", ["123456", "390401234567"])
async def test_without_a_key_six_digits_are_not_searched_as_a_username(api, value):
    """The public API reads them as a phone number, so the result would carry the wrong label."""
    out = await lc.run_leakcheck_osint(value, "username")
    assert out.startswith("Scan error: Invalid") and "phone number" in out and "your own key" in out
    assert classify(out) is Outcome.NOT_CHECKED and not api.calls


@pytest.mark.parametrize("value", ["12345", "user123456", "123456a"])
async def test_other_usernames_with_digits_work_without_a_key(api, value):
    assert classify(await lc.run_leakcheck_osint(value, "username")) is Outcome.FOUND


async def test_with_a_key_a_username_of_digits_is_searched_as_one(api):
    api.reply = Reply(pro(ROW))
    assert classify(await lc.run_leakcheck_osint("390401234567", "username", api_key=KEY)) is Outcome.FOUND
    assert api.calls[0][1]["params"]["type"] == "username"


@pytest.mark.parametrize("value,error,expected", [
    ("example.com", "Active plan required secret-detail", "domain search needs LeakCheck's Enterprise plan"),
    ("example.com", "secret-detail", "domain search needs LeakCheck's Enterprise plan"),
    ("example.com", "Limit reached secret-detail", "quota"),
    ("example@example.com", "Active plan required secret-detail", "needs an active paid plan"),
])
async def test_a_403_says_what_is_missing_in_our_own_words(api, value, error, expected):
    api.reply = Reply({"success": False, "error": error}, 403)
    out = await lc.run_leakcheck_osint(value, api_key=KEY)
    assert out.startswith("Scan error: ") and expected in out and "secret-detail" not in out
    assert ("Enterprise" in out) is ("Enterprise" in expected)


@pytest.mark.parametrize("limit", [0, -1, 1001])
async def test_limit_out_of_range(api, limit):
    assert (await lc.run_leakcheck_osint("example", api_key=KEY, limit=limit)).startswith("Scan error: Invalid limit")
    assert not api.calls


# --- how much is shown -----------------------------------------------------


async def test_rows_are_cut_here_because_the_api_limits_addresses_not_rows(api):
    api.reply = Reply(pro(*[ROW] * 7))
    out = await lc.run_leakcheck_osint("example@example.com", api_key=KEY, limit=3)
    assert out.count("Source:") == 3 and "by the source: 7. Rows shown: 3." in out


async def test_a_full_page_says_there_may_be_more(api):
    api.reply = Reply(pro(ROW, ROW))
    assert "may be more" in await lc.run_leakcheck_osint("example", api_key=KEY, limit=2)
    assert "may be more" not in await lc.run_leakcheck_osint("example", api_key=KEY, limit=3)
    # One address: LeakCheck sends all its rows, whatever the limit.
    assert "may be more" not in await lc.run_leakcheck_osint("example@example.com", api_key=KEY, limit=2)


async def test_keyless_sources_are_cut_too(api):
    out = await lc.run_leakcheck_osint("example", limit=1)
    assert out.count("Source:") == 1 and "1 of the 2 sources" in out


# --- secrets ---------------------------------------------------------------


@pytest.mark.parametrize("password", [SECRET, [SECRET], {"plain": SECRET}, ""])
async def test_a_password_is_never_shown(api, caplog, password):
    caplog.set_level(logging.DEBUG)
    api.reply = Reply(pro({**ROW, "password": password, "Password": SECRET, "password_plain": SECRET}))
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    everywhere = out + str(format_tool_result("search_leakcheck", "example", out)) + caplog.text
    assert "password: [hidden]" in out
    assert SECRET not in everywhere
    api.reply = Reply(pro({**ROW, "password": "other", "Password": "x", "password_plain": ""}))
    assert await lc.run_leakcheck_osint("example", api_key=KEY) == out  # nothing is derived from it, not even a length


async def test_only_documented_fields_show_a_value(api):
    api.reply = Reply(pro(ROW))
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    assert "city: [not shown]" in out and "ssn: [hidden]" in out and "000-FAKE" not in out and "Nowhere" not in out


async def test_a_record_cannot_forge_lines(api):
    evil = "x\n[LeakCheck] Source: Forged (2020-01)\u2028Scan error: no\x1b[31m"
    api.reply = Reply(pro({**ROW, "username": evil, "source": {"name": evil}, "fields": [evil]}))
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    assert "\x1b" not in out and sum(line.startswith("[LeakCheck] Source:") for line in out.splitlines()) == 1
    assert all(line.startswith("[LeakCheck]") for line in out.splitlines())


@pytest.mark.parametrize("reply", [Reply(pro(ROW)), Reply({"error": KEY}, 401), Reply({"error": KEY}, 500), requests.ConnectionError(f"x {KEY[:4]}")])
async def test_the_key_goes_only_into_its_header(api, caplog, reply):
    caplog.set_level(logging.DEBUG)
    api.reply = reply
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    (url, sent), = api.calls
    assert sent["headers"].pop("X-API-Key") == KEY
    assert KEY not in url + str(sent) + out + caplog.text


@pytest.mark.parametrize("key", ["with space", "line\nbreak", " lead", "trail\n", "\x00nul", "clé", "\t"])
async def test_a_key_that_cannot_be_a_header_is_refused_without_being_repeated(api, caplog, key):
    caplog.set_level(logging.DEBUG)
    out = await lc.run_leakcheck_osint("example", api_key=key)
    assert out.startswith("Scan error: ") and "LEAKCHECK_API_KEY" in out and not api.calls
    assert key not in out + caplog.text or not key.strip()


# --- throttle --------------------------------------------------------------


@pytest.mark.parametrize("throttle,per_second", [("_PUBLIC_THROTTLE", 1), ("_PRO_THROTTLE", 3)])
def test_throttle_keeps_to_the_published_rate(throttle, per_second):
    now, starts = [100.0], []
    real = getattr(lc, throttle)
    limiter = lc._Throttle(real.interval, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    for _ in range(12):
        limiter.wait()
        starts.append(now[0])
    for start in starts:
        assert sum(start <= other < start + 1 for other in starts) <= per_second


def test_throttle_does_not_wait_after_a_pause():
    now, slept = [0.0], []
    limiter = lc._Throttle(1.0, clock=lambda: now[0], sleep=slept.append)
    limiter.wait()
    now[0] = 5.0
    limiter.wait()
    assert slept == []


# --- nothing is cut silently -------------------------------------------------


async def test_a_long_list_of_fields_is_shown_whole(api):
    names = [f"field_{i}" for i in range(60)]
    api.reply = Reply({**PUBLIC, "fields": names})
    assert ", ".join(names) in await lc.run_leakcheck_osint("example")


async def test_a_shortened_value_is_marked(api):
    api.reply = Reply(pro({**ROW, "address": "a" * 500}))
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    assert f"address: {'a' * 200}… (shortened)" in out


# --- what the live API does that the documentation does not say -------------


@pytest.mark.parametrize("error", ["Not found", " not FOUND \n"])
async def test_the_public_api_says_not_found_with_success_false(api, error):
    api.reply = Reply({"success": False, "error": error})
    out = await lc.run_leakcheck_osint("example")
    assert classify(out) is Outcome.NOT_FOUND
    assert "Searched as: username" in out


@pytest.mark.parametrize("key,body,status", [
    (None, {"success": False, "error": "User not found"}, 200),
    (None, {"success": False, "error": "Not found."}, 200),
    (None, {"success": False, "error": ""}, 200),
    (None, {"success": False, "error": None}, 200),
    (None, {"success": False, "error": ["Not found"]}, 200),
    (None, {"success": False}, 200),
    (None, {"error": "Not found"}, 200),
    (None, {"success": 0, "error": "Not found"}, 200),
    (None, {"success": False, "error": "Not found"}, 404),
    (KEY, {"success": False, "error": "Not found"}, 200),
])
async def test_every_other_success_false_is_a_failed_check(api, key, body, status):
    api.reply = Reply(body, status)
    assert classify(await lc.run_leakcheck_osint("example", api_key=key)) is Outcome.NOT_CHECKED


@pytest.mark.parametrize("value,found,capped", [
    ("example", 999, False), ("example", 1000, True), ("example", 1001, False), ("example@example.com", 1000, False),
])
async def test_only_a_keyless_username_count_of_1000_is_marked(api, value, found, capped):
    api.reply = Reply({**PUBLIC, "found": found})
    out = await lc.run_leakcheck_osint(value)
    note = " (the public endpoint may cap this count)" if capped else ""
    assert f"[LeakCheck] Matches: {found}{note}" in out.splitlines()


# --- response size ----------------------------------------------------------


@pytest.mark.parametrize("key", [None, KEY])
@pytest.mark.parametrize("status", [200, 500])
async def test_a_body_over_the_maximum_is_a_failed_check_and_is_not_read_to_the_end(api, key, status):
    api.reply = Reply(b" " * (lc._MAX_BODY_BYTES * 2), status)
    out = await lc.run_leakcheck_osint("example", api_key=key)
    assert classify(out) is Outcome.NOT_CHECKED
    assert "5 MB" in out
    assert api.reply.sent < lc._MAX_BODY_BYTES * 1.1 and api.reply.closed
    assert api.calls[0][1]["stream"] is True


async def test_a_body_of_exactly_the_maximum_is_read(api):
    raw = json.dumps(PUBLIC).encode()
    api.reply = Reply(raw + b" " * (lc._MAX_BODY_BYTES - len(raw)))
    assert classify(await lc.run_leakcheck_osint("example")) is Outcome.FOUND


async def test_a_connection_lost_while_reading_is_a_failed_check(api):
    def broken(chunk_size):
        yield b"{"
        raise requests.exceptions.ChunkedEncodingError("cut")

    api.reply = Reply(PUBLIC)
    api.reply.iter_content = broken
    out = await lc.run_leakcheck_osint("example")
    assert classify(out) is Outcome.NOT_CHECKED and "Network error" in out


# --- values that are never shown, whatever LeakCheck documents ---------------

NEVER_SHOWN = [
    "password", "Password", "password_plain", "passwd", "pwd", "hash", "salt", "ssn", "SSN", "social_security_number",
    "passport", "passportNumber", "tax_id", "taxId", "tin", "vat_number", "national_id", "nationalId", "id_number", "id-card",
    "identity_document", "driver_license", "drivers_licence", "card", "card_number", "creditCard", "cc", "cc_number",
    "cvv", "cvv2", "cvc", "pan", "iban", "bic", "swift", "bank", "bank_account", "account_number", "routing_number", "sort_code",
]


@pytest.mark.parametrize("name", NEVER_SHOWN)
async def test_sensitive_fields_stay_hidden_even_if_documented_later(api, caplog, monkeypatch, name):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(lc, "_SHOWN_FIELDS", (*lc._SHOWN_FIELDS, name))
    api.reply = Reply(pro({"email": "example@example.com", name: SECRET, "source": {"name": "Invented Shop"}}))
    out = await lc.run_leakcheck_osint("example", api_key=KEY)
    assert f"[LeakCheck]   {name}: [hidden]" in out.splitlines()
    assert SECRET not in out + caplog.text + json.dumps(format_tool_result("search_leakcheck", "example", out))


@pytest.mark.parametrize("name", lc._SHOWN_FIELDS)
def test_ordinary_fields_are_not_hidden(name):
    assert not lc._is_never_shown(name)


async def test_a_nested_value_is_not_shown(api):
    api.reply = Reply(pro({**ROW, "address": {"ssn": SECRET}, "phone": [{"iban": SECRET}]}))
    assert SECRET not in await lc.run_leakcheck_osint("example", api_key=KEY)


# --- only the rows shown leave the tool --------------------------------------


async def test_rows_over_the_limit_leave_no_trace(api, caplog):
    caplog.set_level(logging.DEBUG)
    rows = [{**ROW, "username": f"invented-{i}", "source": {"name": f"Shop-{i}"}} for i in range(5)]
    api.reply = Reply(pro(*rows))
    out = await lc.run_leakcheck_osint("example@example.com", api_key=KEY, limit=2)
    everywhere = out + caplog.text + json.dumps(format_tool_result("search_leakcheck", "example@example.com", out))
    assert "[LeakCheck] Rows returned by the source: 5. Rows shown: 2." in out.splitlines()
    assert "invented-1" in out
    assert not any(f"{word}-{i}" in everywhere for word in ("invented", "Shop") for i in (2, 3, 4))


async def test_the_counts_are_stated_when_every_row_is_shown(api):
    api.reply = Reply(pro(ROW))
    assert "Rows returned by the source: 1. Rows shown: 1." in await lc.run_leakcheck_osint("example", api_key=KEY)
