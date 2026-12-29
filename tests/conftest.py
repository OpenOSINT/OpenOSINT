"""Shared pytest configuration."""

import os
import runpy
import subprocess
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_GUARD = ROOT / "tests" / "netguard"
_REAL_HOME = Path.home()

# Everything here runs BEFORE any openosint module is imported: openosint.env reads the
# data directory's config.env and a .env at import time, and session_history resolves its
# directory at import time. Without this, a test run would use the developer's real keys.
# HOME moves too: a child given only HOME would otherwise find the real ~/.openosint.
_TEST_HOME = tempfile.mkdtemp(prefix="openosint-test-home-")
os.environ["HOME"] = os.environ["USERPROFILE"] = _TEST_HOME
os.environ["OPENOSINT_HOME"] = str(Path(_TEST_HOME) / ".openosint")

# The guard (tests/netguard): any outbound call or read of a real key file fails the test.
_GUARD_LOG = Path(_TEST_HOME) / "guard.log"
_GUARD_ENV = {
    "OPENOSINT_TEST_GUARD_LOG": str(_GUARD_LOG),
    "OPENOSINT_TEST_GUARD_FILES": os.pathsep.join(
        [
            str(_REAL_HOME / ".openosint"),
            str(_REAL_HOME / ".config" / "openosint"),
            *(str(folder / ".env") for folder in (ROOT, *ROOT.parents)),  # a .env is searched for upward
        ]
    ),
}
os.environ.update(_GUARD_ENV)
runpy.run_path(str(_GUARD / "sitecustomize.py"))

_popen_init = subprocess.Popen.__init__


def _guarded_popen_init(self, *args, env=None, **kwargs):
    """Every child gets the guard, and imports this checkout: the interpreter's own install may be another one."""
    child = dict(os.environ if env is None else env)
    paths = [str(_GUARD), child.get("PYTHONPATH", ""), str(ROOT)]  # a test's own path beats this checkout
    node = f'{child.get("NODE_OPTIONS", "")} --require "{(_GUARD / "guard.cjs").as_posix()}"'.strip()
    child |= {**_GUARD_ENV, "PYTHONPATH": os.pathsep.join(p for p in paths if p), "NODE_OPTIONS": node}
    _popen_init(self, *args, env=child, **kwargs)


subprocess.Popen.__init__ = _guarded_popen_init


def _drop_real_settings():
    """Forget keys exported in the developer's shell, and never look for a .env in this process."""
    import openosint.env as env_module
    from openosint.settings_catalog import SETTING_NAMES

    env_module._load_attempted = True
    for name in SETTING_NAMES:
        os.environ.pop(name, None)


_drop_real_settings()


def _guard_reports():
    if not _GUARD_LOG.exists():
        return ""
    text = _GUARD_LOG.read_text(encoding="utf-8")
    _GUARD_LOG.unlink()
    return text


@pytest.fixture(autouse=True)
def _nothing_leaves_this_machine():
    yield
    reports = _guard_reports()
    if reports:
        pytest.fail(f"the test guard refused:\n{reports}", pytrace=False)


@pytest.fixture
def leftover_threads_end_first(monkeypatch):
    """Wait for a test's own threads BEFORE monkeypatch is undone: a leftover one would then call the real source."""
    before = set(threading.enumerate())
    yield
    for thread in set(threading.enumerate()) - before:
        thread.join(5)


def pytest_sessionfinish(session):
    """A call made outside a test (at import, or by a child that outlived its test) fails the run too."""
    reports = _guard_reports()
    if reports:
        print(f"\nthe test guard refused, outside a test:\n{reports}")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def _isolated_openosint_home(tmp_path, monkeypatch):
    """Each test gets its own empty data directory."""
    monkeypatch.setenv("OPENOSINT_HOME", str(tmp_path / "openosint-home"))


@pytest.fixture(autouse=True)
def _login_off_unless_the_test_is_about_it(monkeypatch):
    """A server that is not bound to loopback asks for a password unless it is told not to."""
    monkeypatch.setenv("OPENOSINT_REQUIRE_LOGIN", "0")


@pytest.fixture(autouse=True)
def _fresh_key_prompt_session(monkeypatch):
    """The MCP "show the user the link" line is sent once per tool per process; each test is a new session."""
    from openosint import settings_catalog

    monkeypatch.setattr(settings_catalog, "_shown_to_user", set())


@pytest.fixture(autouse=True)
def _fresh_board_invite_session(monkeypatch):
    """The Board invite is shown once per process and is on by default; each test is a new session."""
    from openosint import board_invite

    monkeypatch.setattr(board_invite, "_shown", set())
    monkeypatch.delenv(board_invite.OPT_OUT_ENV, raising=False)


@pytest.fixture(autouse=True)
def _active_tools_for_legacy_tests(request, monkeypatch):
    """Passive mode is the product default. Tests written before it exist exercise the
    tools themselves, so they run with active tools on; test_passive_*.py runs on the
    real default (env unset) and opts in explicitly where it needs to."""
    if request.path.name.startswith("test_passive"):
        monkeypatch.delenv("OPENOSINT_ALLOW_ACTIVE", raising=False)
    else:
        monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "1")


# Test modules whose subjects are still `raise NotImplementedError` stubs in
# openosint/graph (see each function's docstring). Marked xfail, not skipped,
# so they start reporting XPASS once the phase is implemented.
# Remove an entry when its phase lands.
_UNIMPLEMENTED_GRAPH_STUBS = {
    "test_graph_names.py": "Phase 1 stub: extract_whois_registrant_name not implemented",
    "test_graph_dedup_candidates.py": "Phase 3 stub: dedup block_candidates not implemented",
    "test_graph_store_neighbors.py": "Phase 2 stub: rank_neighbors_for_truncation not implemented",
}
_STUB_TEST_CLASSES = {
    "TestExtractWhoisRegistrantName",
    "TestBlockCandidates",
    "TestRankNeighborsForTruncation",
}


def pytest_collection_modifyitems(items):
    for item in items:
        reason = _UNIMPLEMENTED_GRAPH_STUBS.get(item.path.name)
        if reason and item.cls is not None and item.cls.__name__ in _STUB_TEST_CLASSES:
            item.add_marker(pytest.mark.xfail(reason=reason, strict=False))


@pytest.fixture
def world(monkeypatch):
    """A perfectly configured domain. Tests mutate `w` to break one thing at a time."""
    # Imported here: openosint modules must not load before the OPENOSINT_HOME setup above.
    import ssl

    from openosint.exposure import email_check, headers_check, registration_check, tls_check
    from tests.exposure_helpers import GOOD_DMARC, GOOD_HEADERS, GOOD_SPF, make_cert, rdap_body

    w = {
        "txt": {"example.com": [GOOD_SPF], "_dmarc.example.com": [GOOD_DMARC]},
        "mx": ["10 mail.example.com."],
        "dkim": (["google: v=DKIM1; p=abc"], False),
        "bootstrap": {"com": ["https://rdap.example/"]},
        "rdap": rdap_body(),
        "tls": {"example.com": (make_cert(), "TLSv1.3"), "www.example.com": (make_cert(), "TLSv1.3")},
        "headers": dict(GOOD_HEADERS),
    }

    monkeypatch.setattr(email_check, "_txt", lambda name, zone=None: w["txt"].get(name, []))
    monkeypatch.setattr(email_check, "_mx", lambda domain, zone=None: w["mx"])
    monkeypatch.setattr(email_check, "_probe_dkim", lambda domain, zone=None: (*w["dkim"], w.get("dkim_unknown", [])))
    monkeypatch.setattr(registration_check, "_bootstrap", lambda: w["bootstrap"])
    w["rdap_queried"] = []
    w["tls_hosts"] = []
    monkeypatch.setattr(registration_check, "_rdap", lambda domain, bootstrap: w["rdap_queried"].append(domain) or w["rdap"])

    def connect(host, verify):
        w["tls_hosts"].append(host)
        entry = w["tls"][host]
        if isinstance(entry, Exception):
            if verify or not isinstance(entry, ssl.SSLError) or host not in w["tls_unverified"]:
                raise entry
            return w["tls_unverified"][host]
        return entry

    w["tls_unverified"] = {}
    monkeypatch.setattr(tls_check, "_connect", connect)
    monkeypatch.setattr(headers_check, "_get", lambda url: w["headers"])
    return w
