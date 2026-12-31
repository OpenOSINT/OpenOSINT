"""Local stand-in for the sites sherlock queries, including hostile ones.

Runs as its own process (`python fake_sites.py`), so its memory is not counted
against the Actor. Prints the port it listens on.
"""

from __future__ import annotations

import gzip
import os
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MB = 1 << 20
NOT_FOUND_TEXT = b"No such user"


def _gzip_bomb(size_mb: int) -> bytes:
    """About 1 KB on the wire per decompressed MB, like the one dmoj.ca serves."""
    packer = zlib.compressobj(9, zlib.DEFLATED, 31)
    block = bytes(MB)
    return b"".join(packer.compress(block) for _ in range(size_mb)) + packer.flush()


PAGE = b"<html>" + os.urandom(75_000).hex().encode() + b"</html>"
ROUTES = {
    "found": (PAGE, None),
    "missing": (NOT_FOUND_TEXT, None),
    "bomb": (_gzip_bomb(1024), "gzip"),
    "zipped": (gzip.compress(PAGE), "gzip"),
    "4mb": (b"x" * (4 * MB), None),
    "big": (b"x" * (6 * MB), None),
}


class Handler(BaseHTTPRequestHandler):
    def _start(self, status: int, length: int | None, encoding: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if encoding:
            self.send_header("Content-Encoding", encoding)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_GET(self) -> None:
        route = self.path.split("/")[1]
        if route == "drop":
            self.connection.close()
        elif route == "drip":  # never idle long enough to trip a per-read timeout
            self._start(200, None)
            for _ in range(200):
                self.wfile.write(b"x")
                time.sleep(0.1)
        elif route == "drip-headers":  # the body never starts, so no body limit applies
            self.wfile.write(b"HTTP/1.1 200 OK\r\n")
            for i in range(200):
                self.wfile.write(f"X-{i}: x\r\n".encode())
                time.sleep(0.1)
        elif route == "redirect-bomb":
            self.send_response(302)
            self.send_header("Location", "/bomb/x")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif route.isdigit():
            self._start(int(route), 0)
        else:
            body, encoding = ROUTES[route]
            self._start(200, len(body), encoding)
            self.wfile.write(body)

    def do_HEAD(self) -> None:
        self._start(int(self.path.split("/")[1]), 0)

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ValueError):
            self.close_connection = True  # the client hung up, as it should

    def log_message(self, *_args) -> None:
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


if __name__ == "__main__":
    server = Server(("127.0.0.1", 0), Handler)
    print(server.server_port, flush=True)
    server.serve_forever()
