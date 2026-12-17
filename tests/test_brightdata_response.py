"""Classifying api.brightdata.com/request responses. Fake responses only, no network, no real key."""

from __future__ import annotations

import pytest

import requests

from openosint.brightdata_response import (
    BILLING_URL,
    STATUS_PAGE_URL,
    TOKEN_URL,
    BrightDataError,
    Kind,
    classify,
    status_hint,
)

SECRET = "sekret-token-123"


class Resp:
    def __init__(self, status=200, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}


def _classify(resp, **kw):
    kw.setdefault("api_key", SECRET)
    kw.setdefault("zone", "serp_api1")
    kw.setdefault("zone_env", "BRIGHTDATA_SERP_ZONE")
    kw.setdefault("product", "SERP API")
    return classify(resp, **kw)


class TestOk:
    @pytest.mark.parametrize(
        "headers", [{}, {"x-brd-status-code": "200"}, {"x-brd-status-code": "204"}]
    )
    def test_a_good_response_is_not_an_error(self, headers):
        assert _classify(Resp(200, "ok", headers)) is None

    def test_an_empty_200_without_brd_headers_is_left_to_the_tool(self):
        assert _classify(Resp(200, "")) is None


class TestTokenRejected:
    def test_401_names_the_token_page_and_stops_the_batch(self):
        err = _classify(Resp(401, "Invalid token"))

        assert isinstance(err, BrightDataError)
        assert err.kind is Kind.TOKEN_REJECTED and err.stop_batch is True and err.status_code == 401
        assert TOKEN_URL in str(err) and "Invalid token" in str(err)

    def test_no_referral_link_on_an_existing_users_error(self):
        message = str(_classify(Resp(401, "Auth method is not supported")))

        assert (
            "get.brightdata.com" not in message
            and "get.brightdata.com" not in message
            and "commission" not in message
        )

    def test_the_key_is_redacted_from_the_body(self):
        message = str(_classify(Resp(401, f"bad {SECRET}")))

        assert SECRET not in message and "***REDACTED***" in message

    def test_an_expired_token_says_to_renew_it(self):
        message = str(_classify(Resp(401, '{"error": "Token expired"}')))

        assert "Token expired" in message and "renew it in the Bright Data dashboard" in message


class TestZone:
    def test_unknown_zone_names_the_zone_and_the_variable(self):
        err = _classify(Resp(400, 'zone "my_zone" not found'), zone="my_zone")

        assert err.kind is Kind.ZONE_NOT_FOUND and err.stop_batch is True
        assert "'my_zone'" in str(err) and "BRIGHTDATA_SERP_ZONE" in str(err)

    def test_other_400s_do_not_stop_the_batch(self):
        err = _classify(
            Resp(400, '{"error":"Request validation failed","error_code":"validation"}')
        )

        assert err.kind is Kind.REQUEST_REJECTED and err.stop_batch is False
        assert "validation" in str(err)


class TestZoneUsageLimit:
    """Bright Data error catalog: client_10100, HTTP 502, a usage limit set on the zone."""

    def test_client_10100_names_the_zone_and_links_the_zones_page(self):
        err = _classify(Resp(502, "", {"x-brd-err-code": "client_10100"}), zone="serp_api1")
        message = str(err)

        assert err.kind is Kind.ZONE_USAGE_LIMIT and err.stop_batch is True
        assert message == (
            "Bright Data zone 'serp_api1' reached its usage limit (HTTP 502, client_10100). "
            "Raise or remove the limit at https://brightdata.com/cp/zones."
        )

    def test_it_says_nothing_about_free_credits_or_renewal(self):
        message = str(_classify(Resp(502, "", {"x-brd-err-code": "client_10100"})))

        assert "credit" not in message and "1st" not in message and BILLING_URL not in message

    def test_on_the_direct_api_it_shows_the_brd_status(self):
        headers = {"x-brd-status-code": "502", "x-brd-err-code": "client_10100"}

        err = _classify(Resp(200, "", headers))

        assert "(HTTP 502, client_10100)" in str(err) and err.status_code == 502

    def test_it_never_blames_the_key(self):
        message = str(_classify(Resp(200, "", {"x-brd-err-code": "client_10100"})))

        assert "token" not in message.lower() and "BRIGHTDATA_API_KEY" not in message


class TestRateLimit:
    def test_429_is_retryable_and_mentions_the_documented_unfunded_limit(self):
        err = _classify(Resp(429, ""))

        assert err.kind is Kind.RATE_LIMITED and err.stop_batch is False
        assert "1,000 requests/minute" in str(err) and BILLING_URL in str(err)


class TestBrightDataSideErrors:
    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    def test_5xx_from_the_api_is_never_blamed_on_the_key(self, status):
        err = _classify(Resp(status, "<html>502 Bad Gateway</html>"))
        message = str(err)

        assert (
            err.kind is Kind.SERVICE_ERROR and err.stop_batch is True and err.status_code == status
        )
        assert f"HTTP {status}" in message
        assert "Bright Data-side" in message and "not a problem with your key" in message
        assert "retry in a few minutes" in message.lower()
        assert "contact Bright Data support" in message
        assert message.endswith(f"Status page: {STATUS_PAGE_URL}")  # the only link
        assert message.count("http") == 1
        assert TOKEN_URL not in message and "BRIGHTDATA_API_KEY" not in message


class TestStatusPage:
    def test_it_is_bright_datas_official_page(self):
        assert STATUS_PAGE_URL == "https://brightdata.com/network-status"

    @pytest.mark.parametrize(
        "exc", [requests.Timeout("t"), requests.ConnectTimeout("t"), requests.ReadTimeout("t")]
    )
    def test_a_timeout_gets_the_status_page(self, exc):
        assert status_hint(exc) == f" Bright Data status: {STATUS_PAGE_URL}"

    def test_other_network_errors_do_not(self):
        assert status_hint(requests.ConnectionError("dns")) == ""


class TestAccountSuspended:
    """Confirmed by Bright Data: no free credits and no balance -> 407 + x-brd-err-code client_10020."""

    def test_407_client_10020_says_suspended_and_links_billing(self):
        err = _classify(Resp(407, "", {"x-brd-err-code": "client_10020"}))
        message = str(err)

        assert err.kind is Kind.ACCOUNT_SUSPENDED and err.stop_batch is True
        assert err.status_code == 407 and err.error_code == "client_10020"
        assert "suspended" in message and "free credits ran out" in message
        assert "no balance" in message
        assert BILLING_URL == "https://brightdata.com/cp/setting/billing"
        assert BILLING_URL in message

    def test_on_the_direct_api_it_shows_the_brd_status_not_the_outer_200(self):
        headers = {"x-brd-status-code": "407", "x-brd-err-code": "client_10020"}

        err = _classify(Resp(200, "", headers))

        assert "HTTP 407" in str(err) and "HTTP 200" not in str(err)
        assert err.status_code == 407 and err.kind is Kind.ACCOUNT_SUSPENDED

    def test_it_never_blames_the_token(self):
        message = str(_classify(Resp(407, "", {"x-brd-err-code": "client_10020"})))

        assert "token" not in message.lower() and TOKEN_URL not in message

    def test_a_tool_stops_with_it(self, monkeypatch):
        from openosint.tools import search_footprint

        resp = Resp(407, "", {"x-brd-err-code": "client_10020"})
        monkeypatch.setattr(search_footprint.requests, "post", lambda *a, **k: resp)

        with pytest.raises(BrightDataError, match="suspended") as err:
            search_footprint._fetch_serp("https://e.com", SECRET, "z", 5)
        assert err.value.stop_batch is True


class TestToolTimeouts:
    @pytest.mark.parametrize("module", ["search_footprint", "search_dorks_live", "scrape_url"])
    def test_a_timeout_points_at_the_status_page(self, monkeypatch, module):
        import importlib

        tool = importlib.import_module(f"openosint.tools.{module}")
        fetch = tool._fetch_unlocker if module == "scrape_url" else tool._fetch_serp

        def boom(*a, **k):
            raise requests.ReadTimeout("read timed out")

        monkeypatch.setattr(tool.requests, "post", boom)
        with pytest.raises(Exception, match="no answer in time") as err:
            fetch("https://e.com", SECRET, "z", 5)
        assert STATUS_PAGE_URL in str(err.value)


class TestTargetOutcomes:
    def test_captcha_or_protection_page_is_a_target_block(self):
        err = _classify(
            Resp(
                200,
                "",
                {
                    "x-brd-status-code": "502",
                    "x-brd-error-code": "reject_block",
                    "x-brd-error": "captcha or protection page found",
                },
            ),
            product="Web Unlocker",
        )

        assert (
            err.kind is Kind.TARGET_BLOCKED
            and err.stop_batch is False
            and err.error_code == "reject_block"
        )
        assert "blocked" in str(err).lower() and "retry" in str(err).lower()

    def test_the_targets_own_403_is_reported_as_the_targets(self):
        err = _classify(Resp(200, "<html>denied</html>", {"x-brd-status-code": "403"}))

        assert err.kind is Kind.TARGET_STATUS and err.status_code == 403
        assert "target" in str(err).lower()

    def test_existing_x_brd_message_formats_are_unchanged(self):
        err = _classify(
            Resp(
                200,
                "",
                {
                    "x-brd-status-code": "502",
                    "x-brd-error-code": "expect_body",
                    "x-brd-error": "response body was rejected",
                },
            )
        )

        assert str(err) == "Bright Data 502 expect_body: response body was rejected"

    def test_unexpected_status_keeps_a_body_preview(self):
        err = _classify(Resp(418, f"teapot {SECRET}"))

        assert (
            err.kind is Kind.UNEXPECTED
            and "418" in str(err)
            and "teapot" in str(err)
            and SECRET not in str(err)
        )


class TestForbidden:
    def test_403_is_a_policy_or_permission_refusal_not_a_bad_key(self):
        err = _classify(Resp(403, "Forbidden: You tried to target x but got blocked"))

        assert err.kind is Kind.FORBIDDEN and err.stop_batch is False
        assert "403" in str(err) and "permission" in str(err).lower()
        assert "token" not in str(err).lower()
