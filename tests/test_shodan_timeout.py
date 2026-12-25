"""Regression tests for Shodan HTTP request timeout (#113)."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import shodan

from openosint.tools.search_shodan import run_shodan_osint


@pytest.mark.asyncio
async def test_shodan_lookup_times_out_when_server_never_answers(monkeypatch):
    """Against a TCP server that accepts and never responds, the HTTP request itself
    must time out so the worker thread terminates promptly instead of hanging."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    accepted: list[socket.socket] = []

    def _accept_and_stall():
        try:
            conn, _ = server.accept()
            accepted.append(conn)
            time.sleep(5)
        except OSError:
            pass

    thread = threading.Thread(target=_accept_and_stall, daemon=True)
    thread.start()

    orig_init = shodan.Shodan.__init__

    def _local_init(self, key, proxies=None):
        orig_init(self, key, proxies=proxies)
        self.base_url = f"http://127.0.0.1:{port}"

    monkeypatch.setattr(shodan.Shodan, "__init__", _local_init)
    monkeypatch.setattr("openosint.tools.search_shodan.get_requests_proxies", lambda: None)

    try:
        start = time.monotonic()
        result = await run_shodan_osint("8.8.8.8", timeout_seconds=1, api_key="test-key")
        elapsed = time.monotonic() - start
    finally:
        for conn in accepted:
            conn.close()
        server.close()

    assert "timed out" in result.lower()
    assert elapsed < 3.0
