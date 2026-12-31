"""search_username against hostile sites: a local gzip bomb under a 1 GB cap, drips, refusals. No outbound network."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

import psutil
import pytest
import urllib3

from openosint import investigation_only
from openosint.outcome import NOT_CHECKED_LINE, Outcome, classify, not_checked_parts
from openosint.tools import search_username
from openosint.tools.sherlock_exclusions import FALSE_POSITIVE_SITES, NEVER_QUERIED
from openosint.utils import SubprocessResult

sherlock_project = pytest.importorskip("sherlock_project", reason="needs sherlock-project (in the dev extra)")

ROOT = Path(__file__).resolve().parent.parent
FAKE_SITES = ROOT / "actors" / "username-recon" / "tests" / "fake_sites.py"
CAP_MB = 1024

TEXT_SCAN = """
import asyncio
from openosint.tools.search_username import run_username_osint
print(asyncio.run(run_username_osint("someone")))
"""
STRUCTURED_SCAN = """
import asyncio
from openosint.tools.search_username import build_sherlock_site_data, run_username_osint_structured
print(asyncio.run(run_username_osint_structured("someone", build_sherlock_site_data())))
"""


@pytest.fixture(scope="module")
def base_url():
    with subprocess.Popen([sys.executable, str(FAKE_SITES)], stdout=subprocess.PIPE, text=True) as server:
        yield f"http://127.0.0.1:{server.stdout.readline().strip()}"
        server.terminate()


@pytest.fixture
def site(base_url):
    def _site(route: str, error_type: str = "message") -> dict:
        return {
            "url": f"{base_url}/{route}/{{}}",
            "urlMain": base_url,
            "username_claimed": "x",
            "errorType": error_type,
            "errorMsg": "No such user",
        }

    return _site


@pytest.fixture
def install_sites(tmp_path, monkeypatch):
    """Make sherlock, in child processes, see this site list as the one installed with it."""

    def _install(sites: dict) -> None:
        copy = tmp_path / "sherlock_project"
        shutil.copytree(Path(sherlock_project.__file__).parent, copy)
        (copy / "resources" / "data.json").write_text(json.dumps(sites))
        monkeypatch.setenv("PYTHONPATH", str(tmp_path))
        monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "1")

    return _install


def _tree(root: int) -> list[psutil.Process]:
    """A process and everything it started."""
    try:
        process = psutil.Process(root)
        return [process, *process.children(recursive=True)]
    except psutil.Error:
        return []


def _memory_mb(process: psutil.Process) -> int:
    try:
        info = process.memory_info()
    except psutil.Error:  # it has just ended
        return 0
    return getattr(info, "peak_wset", info.rss) // (1 << 20)  # Windows keeps the peak itself


def _kill(process: psutil.Process) -> None:
    try:
        process.kill()
    except psutil.Error:
        pass


def _run_capped(code: str) -> tuple[str, int, int]:
    """Run code; kill it and all it started at CAP_MB. Returns (stdout, exit code, peak MB)."""
    peak = 0
    with subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, text=True) as scan:
        while scan.poll() is None:
            tree = _tree(scan.pid)
            peak = max(peak, sum(map(_memory_mb, tree)))
            if peak > CAP_MB:
                for process in tree:
                    _kill(process)
            time.sleep(0.03)
        return scan.stdout.read(), scan.returncode, peak


@pytest.mark.parametrize("code", [TEXT_SCAN, STRUCTURED_SCAN], ids=["text", "structured"])
def test_a_gzip_bomb_stays_under_the_memory_cap_and_keeps_the_other_results(code, site, install_sites):
    install_sites({"Good": site("found"), "Gone": site("missing"), "Bomb": site("redirect-bomb")})

    out, exit_code, peak = _run_capped(code)

    print(f"peak: {peak} MB")
    assert peak <= CAP_MB
    assert exit_code == 0
    assert "Good" in out
    if code is TEXT_SCAN:
        assert f"{NOT_CHECKED_LINE} response too large (1): Bomb" in out


def _scan(sites: dict, **kwargs) -> dict[str, str]:
    from openosint.tools import sherlock_guard

    return {r.site: r.outcome for r in sherlock_guard.scan("someone", sites, **{"timeout": 1, **kwargs})}


def test_every_site_gets_its_own_outcome(site):
    outcomes = _scan({
        "Found": site("found"),
        "Zipped": site("zipped"),
        "FourMB": site("4mb"),
        "Missing": site("missing"),
        "Big": site("big"),
        "Bomb": site("bomb"),
        "Dropped": site("drop"),
        "NotFound": site("404", "status_code"),
        "Forbidden": site("403", "status_code"),
        "Limited": site("429", "status_code"),
        "Broken": site("503", "status_code"),
        "Format": {**site("found"), "regexCheck": "^[0-9]+$"},
    })
    assert outcomes == {
        "Found": "found",
        "Zipped": "found",
        "FourMB": "found",
        "Missing": "not_found",
        "Big": "too_large",
        "Bomb": "too_large",
        "Dropped": "error",
        "NotFound": "not_found",
        "Forbidden": "blocked",
        "Limited": "blocked",
        "Broken": "blocked",
        "Format": "not_applicable",
    }


def test_a_message_site_that_refuses_is_not_an_account(site):
    """Its error page lacks the "no such user" text, which sherlock takes for an account."""
    assert _scan({code: site(code) for code in ("403", "429", "503")}) == {
        "403": "blocked", "429": "blocked", "503": "blocked",
    }


def test_dripping_sites_time_out_alone(site, monkeypatch):
    from openosint.tools import sherlock_guard

    monkeypatch.setattr(sherlock_guard, "MIN_BATCH_SECONDS", 3)
    started = time.monotonic()
    outcomes = _scan({"Drip": site("drip"), "Headers": site("drip-headers"), "Found": site("found")})
    assert outcomes == {"Drip": "timeout", "Headers": "timeout", "Found": "found"}
    assert time.monotonic() - started < 10


def test_out_of_time_keeps_what_was_found(site, monkeypatch):
    from openosint.tools import sherlock_guard

    monkeypatch.setattr(sherlock_guard, "BATCH_SIZE", 1)
    scan = sherlock_guard.scan("someone", {"A": site("found"), "B": site("found")}, timeout=1, deadline=time.time() + 5)
    first = next(scan)
    monkeypatch.setattr(sherlock_guard.time, "time", lambda: float("inf"))
    assert [first.outcome, *(r.outcome for r in scan)] == ["found", "not_attempted"]


def test_dmoj_is_never_queried_and_nothing_is_kept_between_scans(site):
    sites = {"Found": site("found"), "DMOJ": site("bomb")}
    before = json.dumps(sites)
    assert _scan(sites) == _scan(sites) == {"Found": "found"}
    assert json.dumps(sites) == before  # sherlock stores each response in the entry it is given


def _pack(data: bytes, wbits: int) -> bytes:
    import zlib

    packer = zlib.compressobj(wbits=wbits)
    return packer.compress(data) + packer.flush()


@pytest.mark.parametrize("encoding,body", [
    ("", b"hello"),
    ("identity", b"hello"),
    ("gzip", _pack(b"hello", 31)),
    ("gzip", _pack(b"hel", 31) + _pack(b"lo", 31)),
    ("gzip", _pack(b"hello", 31) + b"trailing"),
    ("deflate", _pack(b"hello", 15)),
    ("deflate", _pack(b"hello", -15)),
])
def test_unpack_reads_what_sites_send(encoding, body):
    from openosint.tools.sherlock_guard import _unpack

    assert _unpack([body], encoding) == b"hello"
    assert _unpack([body[i : i + 1] for i in range(len(body))], encoding) == b"hello"


async def test_structured_rows_keep_their_fields_and_skipped_sites_are_opt_in(site, monkeypatch):
    sites = {"Good": site("found"), "Gone": site("missing"), "Bomb": site("bomb")}
    hits = await search_username.run_username_osint_structured("someone", sites)
    assert [(h["username"], h["platform"], h["category"], h["status"], h["reason"]) for h in hits] == [
        ("someone", "Good", None, "found", None)
    ]
    assert hits[0]["url"] == sites["Good"]["url"].format("someone")
    rows = await search_username.run_username_osint_structured("someone", sites, include_skipped=True)
    assert [(r["platform"], r["status"], r["reason"]) for r in rows] == [
        ("Good", "found", None),
        ("Bomb", "not_checked", "too_large"),
    ]


# --- sherlock's own Python cannot be found ----------------------------------


@pytest.fixture
def no_python(monkeypatch, tmp_path):
    launcher = tmp_path / "sherlock.exe"
    launcher.write_bytes(b"MZ\x00")
    monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "1")
    monkeypatch.setattr(investigation_only, "find_binary", lambda name: str(launcher))
    monkeypatch.setattr(investigation_only, "find_spec", lambda name: None)


@pytest.mark.parametrize("answer,outcome", [
    ("[+] GitHub: https://github.com/someone", Outcome.FOUND),
    ("[-] GitHub: Not Found!", Outcome.NOT_FOUND),
])
async def test_fallback_excludes_dmoj_and_warns(no_python, monkeypatch, answer, outcome):
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return SubprocessResult(stdout=answer, stderr="", return_code=0)

    monkeypatch.setattr(search_username, "run_subprocess", fake)
    out = await search_username.run_username_osint("someone")

    args = calls[0]["args"]
    assert calls[0]["binary"] == "sherlock"
    assert "--ignore-exclusions" in args and "--local" not in args
    sites = json.loads(Path(args[args.index("--json") + 1]).read_text(encoding="utf-8"))
    assert len(sites) > 300
    assert not set(sites) & (FALSE_POSITIVE_SITES | NEVER_QUERIED)
    assert classify(out) is outcome
    (warning,) = not_checked_parts(out)  # on such a line, so reports and playbooks show it too
    assert "size limit is not active" in warning and "pip install sherlock-project" in warning


async def test_the_fallback_runs_sherlocks_own_command(site, tmp_path, monkeypatch):
    """The real command, launched the way a machine without sherlock's Python does it, against local sites."""
    sites = tmp_path / "sites.json"
    sites.write_text(json.dumps({"Good": site("found"), "Gone": site("missing"), "Dropped": site("drop")}))
    monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "1")
    monkeypatch.setenv("PATH", sysconfig.get_path("scripts"), prepend=os.pathsep)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # sherlock's update check stays on this machine
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(investigation_only, "tool_python", lambda *_: None)
    monkeypatch.setattr(search_username, "_FALLBACK_SITES", sites)

    out = await search_username.run_username_osint("someone")

    assert f"[+] Good: {site('found')['url'].format('someone')}\n" in out
    assert f"{NOT_CHECKED_LINE} 1 of 3 sites" in out and "Dropped" in out
    assert "size limit is not active" in out
    assert "\r" not in out


def test_windows_line_ends_do_not_reach_the_result():
    out = search_username._format_username_results("[+] A: http://a/x\r\n[-] B: Not Found!\r\n", "x")
    assert "[+] A: http://a/x\n" in out


async def test_no_warning_when_the_guard_runs(monkeypatch):
    async def fake(**kwargs):
        return SubprocessResult(stdout="[-] GitHub: Not Found!", stderr="", return_code=0)

    monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "1")
    monkeypatch.setattr(investigation_only, "tool_python", lambda *_: sys.executable)
    monkeypatch.setattr(search_username, "run_subprocess", fake)
    assert "size limit" not in await search_username.run_username_osint("someone")


# --- answers built to stall or break the scan --------------------------------


# Each makes requests or urllib3 raise something that sherlock does not catch, in at least one supported version.
BAD_URLS = ("http://[::1", "http://a..b/", "http://" + "a" * 70 + ".com/")


@pytest.fixture
def hostile_url():
    """/charset/<name>/ declares that charset; /slow/ sends a byte now and then for 30 s; /redirect/<n>/ to BAD_URLS."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            _, kind, charset, *_ = self.path.split("/")
            if kind == "redirect":
                self.send_response(302)
                self.send_header("Location", BAD_URLS[int(charset)])
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", f"text/html; charset={charset}")
            self.end_headers()
            try:
                if kind == "slow":
                    for _ in range(60):
                        self.wfile.write(b"x")
                        time.sleep(0.5)
                elif charset == "windows-1253":
                    self.wfile.write(b"\xd2" * 1000)  # not a character in that charset
                elif charset == "us-ascii":
                    self.wfile.write(b"\xff" * (2 << 20))  # 2 MB that become 6 MB of replacement characters
                else:
                    self.wfile.write("нет такого".encode("cp1251") if charset == "windows-1251" else b"-" + b"b" * 400_000)
            except OSError:
                pass  # the client hung up, as it should

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_a_declared_charset_cannot_stall_or_break_the_batch(site, hostile_url):
    def entry(charset: str, message: str = "No such user") -> dict:
        return {**site("found"), "url": f"{hostile_url}/charset/{charset}/{{}}", "errorMsg": message}

    started = time.monotonic()
    outcomes = _scan({
        "Punycode": entry("punycode"),
        "Idna": entry("idna"),
        "Unknown": entry("no-such-charset"),
        "Cyrillic": entry("windows-1251", "нет такого"),
        "Good": site("found"),
    })
    assert outcomes == {
        "Punycode": "found", "Idna": "found", "Unknown": "found", "Cyrillic": "not_found", "Good": "found",
    }
    assert time.monotonic() - started < 5


def test_a_redirect_to_a_malformed_url_fails_alone(site, hostile_url):
    bad = {url: {**site("found"), "url": f"{hostile_url}/redirect/{i}/{{}}"} for i, url in enumerate(BAD_URLS)}
    assert _scan({"Good": site("found"), **bad}) == {"Good": "found", **dict.fromkeys(BAD_URLS, "error")}


def test_undecodable_text_is_decoded_once(site, hostile_url, monkeypatch):
    """sherlock reads .text about seven times, after every time limit; 5 MB of this took half a second each."""
    from openosint.tools import sherlock_guard

    seen = []
    outcome = sherlock_guard._outcome
    monkeypatch.setattr(
        sherlock_guard, "_outcome", lambda info, result: seen.append(info["request_future"].result()) or outcome(info, result)
    )
    _scan({"Greek": {**site("found"), "url": f"{hostile_url}/charset/windows-1253/{{}}"}})
    assert (seen[0].encoding, seen[0].content.decode("utf-8")) == ("utf-8", "\ufffd" * 1000)


def test_the_size_limit_also_holds_after_decoding(site, hostile_url):
    grows = {**site("found"), "url": f"{hostile_url}/charset/us-ascii/{{}}"}
    assert _scan({"Good": site("found"), "Grows": grows}) == {"Good": "found", "Grows": "too_large"}


@pytest.mark.skipif(not hasattr(urllib3.HTTPResponse, "read1"), reason="known limit with older urllib3")
def test_a_dripping_body_does_not_leave_its_thread_running(site, hostile_url, monkeypatch):
    import threading

    from openosint.tools import sherlock_guard

    monkeypatch.setattr(sherlock_guard, "MIN_BATCH_SECONDS", 2)
    before = set(threading.enumerate())
    assert _scan({"Slow": {**site("found"), "url": f"{hostile_url}/slow/utf-8/{{}}"}}) == {"Slow": "timeout"}
    time.sleep(2)
    left = [t for t in set(threading.enumerate()) - before if t.name.startswith("ThreadPoolExecutor")]
    assert not left
