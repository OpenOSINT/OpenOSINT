"""Two sources take the key in the request address. It must not reach a result or a log line, --verbose included."""

import asyncio
import http.server
import io
import logging
import threading

import pytest
import requests

from openosint import setup_brightdata, url_credentials
from openosint.tools import search_ip, search_ip2location, search_virustotal
from openosint.utils import network_reason

KEY = "FAKE-key-0123456789"


class _Reply(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"ip": "8.8.8.8"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_source():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Reply)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


@pytest.fixture
def verbose_log(monkeypatch):
    """The root logger as --verbose sets it up."""
    written = io.StringIO()
    handler = logging.StreamHandler(written)
    monkeypatch.setattr(logging.getLogger(), "handlers", [handler])
    monkeypatch.setattr(logging.getLogger(), "level", logging.DEBUG)
    before = logging.getLogger("urllib3").level
    url_credentials.hide_in_logs()
    yield written
    logging.getLogger("urllib3").setLevel(before)


def _ip2location(monkeypatch, url):
    monkeypatch.setattr(search_ip2location, "_API_URL", url)
    return asyncio.run(search_ip2location.run_ip2location_osint("8.8.8.8", api_key=KEY))


def _ipinfo(monkeypatch, url):
    monkeypatch.setattr(search_ip, "_IPINFO_URL", url + "{ip}/json")
    return asyncio.run(search_ip.run_ip_osint("8.8.8.8", api_key=KEY))


@pytest.mark.parametrize("lookup", [_ip2location, _ipinfo])
@pytest.mark.parametrize("answers", [True, False], ids=["reply", "transport error"])
def test_a_lookup_never_shows_the_key_or_the_address(monkeypatch, verbose_log, local_source, lookup, answers):
    result = lookup(monkeypatch, local_source if answers else "http://127.0.0.1:9/")
    text = result + verbose_log.getvalue()
    assert ("Scan error" in result) is not answers
    assert KEY not in text and "key=" not in text and "token=" not in text


def test_a_traceback_or_another_library_cannot_log_the_key(verbose_log):
    log = logging.getLogger("some.library")
    log.warning("GET /?ip=8.8.8.8&key=%s&format=json", KEY)
    try:
        raise requests.ConnectionError(f"Max retries exceeded with url: /json?token={KEY}")
    except requests.ConnectionError:
        log.exception("failed")
    out = verbose_log.getvalue()
    assert KEY not in out and "key=***&format=json" in out and "token=***" in out


def test_the_reason_for_a_failure_logs_only_the_kind_of_error(verbose_log):
    # requests repeats the whole header value when it holds a line break
    network_reason(requests.exceptions.InvalidHeader(f"Invalid header value: 'Bearer {KEY}'"))
    assert KEY not in verbose_log.getvalue() and "InvalidHeader" in verbose_log.getvalue()


def test_errors_that_repeat_a_header_or_address_are_not_shown(monkeypatch):
    def refuse(*args, **kwargs):
        raise requests.exceptions.InvalidHeader(f"Invalid header value: '{KEY}' for url: https://source.example/x")

    monkeypatch.setattr(requests, "post", refuse)
    monkeypatch.setattr(requests, "get", refuse)
    shown = [
        asyncio.run(search_virustotal.run_virustotal_osint("https://example.com/a", api_key=KEY)),
        setup_brightdata.list_zones(KEY).message,
        setup_brightdata.create_zone(KEY, setup_brightdata.ZONES[0], "z")[1],
    ]
    for text in shown:
        assert text and KEY not in text and "source.example" not in text


def test_a_failed_poll_does_not_show_the_address(monkeypatch):
    class Submitted:
        status_code = 200

        def json(self):
            return {"data": {"id": "analysis-1"}}

    def refuse(*args, **kwargs):
        raise requests.ConnectionError("Max retries exceeded with url: /api/v3/analyses/analysis-1")

    monkeypatch.setattr(search_virustotal, "_POLL_DELAY", 0)
    monkeypatch.setattr(requests, "post", lambda *a, **k: Submitted())
    monkeypatch.setattr(requests, "get", refuse)
    out = asyncio.run(search_virustotal.run_virustotal_osint("https://example.com/a", api_key=KEY))
    assert "Scan error" in out and "/api/v3" not in out
