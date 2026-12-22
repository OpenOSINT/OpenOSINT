"""search_email: only tested services run, and a check that failed is never "no account".

The stand-in holehe below is run by the real runner in a real subprocess, against a local HTTP server.
Its modules decide like holehe 1.61's do, including the ones that read any error page as "no account".
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from openosint import agent, cli, mcp_server
from openosint import web_server as ws
from openosint.checks_report import Check, filtered, section
from openosint.correlation import EntityType, make_entity
from openosint.extractors import EXTRACTOR_REGISTRY
from openosint.json_output import format_tool_result
from openosint.outcome import Outcome, classify
from openosint.playbooks import runner as playbook_runner
from openosint.tools import search_email
from openosint.tools.exceptions import ToolExecutionError

ROOT = Path(__file__).parent.parent
EMAIL = "a@example.com"
NINE = {"anydo", "gravatar", "lastpass", "office365", "replit", "spotify", "twitter", "xnxx", "xvideos"}
posix_only = pytest.mark.skipif(os.name == "nt", reason="needs a #! console script")

CORE = '''
import importlib, pkgutil
def import_submodules(package):
    package = importlib.import_module(package)
    names = [package.__name__ + "." + m.name for m in pkgutil.iter_modules(package.__path__)]
    return {name: importlib.import_module(name) for name in names}
def get_functions(modules):
    return [m.__dict__[name.split(".")[-1]] for name, m in modules.items()]
def check_update():
    raise SystemExit("the update check ran")
def main():
    raise SystemExit("holehe's own command line ran")
'''
MODULE = '''
async def {name}(email, client, out):
    def add(exists, limited=False):
        out.append({{"name": "{name}", "domain": "{name}.test", "rateLimit": limited, "exists": exists,
                    "emailrecovery": None, "phoneNumber": None, "others": None}})
    r = await client.get("{url}/{name}")
{body}
'''
STRICT = """
    if r.text == "yes": add(True)
    elif r.text == "no": add(False)
    else: add(False, True)
"""
# holehe's gravatar and office365: anything but a 200 is "no account".
NOT_200_IS_NO = "    add(r.status_code == 200)\n"
# holehe's xnxx: no row at all when the page is not a 200.
SILENT = "    if r.status_code == 200: add(r.text == 'yes')\n"
# Most of the unsupported modules.
ELSE_NO = "    add(r.text == 'yes')\n"
# holehe's xvideos: a "result": false that is not "already in use" is "no account".
XVIDEOS = "    add(r.json()['result'] is False and 'already in use' in r.text)\n"
TAKEN = '{"result": false, "code": 1, "message": "This email is already in use"}'
CRASH = "    raise KeyError('token')\n"
BODIES = {
    **dict.fromkeys(NINE, STRICT),
    "gravatar": NOT_200_IS_NO, "office365": NOT_200_IS_NO, "xnxx": SILENT, "xvideos": XVIDEOS,
    "docker": ELSE_NO, "adobe": ELSE_NO, "crevado": CRASH,
}
NO = {**dict.fromkeys(BODIES, (200, "no")), "gravatar": (404, "User not found"), "office365": (302, ""),
      "xvideos": (200, '{"result": true, "code": 0}')}


def _entities(out: str) -> list:
    return EXTRACTOR_REGISTRY["search_email"](out, make_entity(EntityType.EMAIL, EMAIL, 1.0, "seed"))[0]


class Site:
    """What each service answers, and which ones were asked."""

    def __init__(self) -> None:
        self.answers = dict(NO)
        self.asked: list[str] = []


@pytest.fixture
def site(tmp_path, monkeypatch):
    state = Site()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            name = self.path.strip("/")
            state.asked.append(name)
            status, body = state.answers[name]
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    package = tmp_path / "lib" / "holehe"
    (package / "modules").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "modules" / "__init__.py").write_text("")
    (package / "core.py").write_text(CORE)
    for name, body in BODIES.items():
        url = f"http://127.0.0.1:{server.server_port}"
        (package / "modules" / f"{name}.py").write_text(MODULE.format(name=name, url=url, body=body))
    script = tmp_path / "holehe"
    script.write_text(f"#!{sys.executable}\nfrom holehe.core import main\nmain()\n")
    script.chmod(0o755)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "lib"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(search_email, "find_binary", lambda name: str(script))
    yield state
    server.shutdown()
    server.server_close()


# --- the list of services -----------------------------------------------------


def test_the_list_has_every_module_and_nine_supported_ones():
    assert len(search_email.SERVICES) == 123
    assert set(search_email.SUPPORTED) == NINE
    assert {entry["tested"] for entry in search_email.SERVICES.values()} == {"2026-12-22"}


# --- running holehe -------------------------------------------------------------


@posix_only
async def test_only_supported_services_are_asked(site):
    await search_email.run_email_osint(EMAIL)
    assert set(site.asked) == NINE


@posix_only
@pytest.mark.parametrize("status", [403, 429, 500, 503])
async def test_every_service_refusing_is_not_checked_and_never_no_account(site, status):
    site.answers = dict.fromkeys(BODIES, (status, "<html>Access denied</html>"))
    out = await search_email.run_email_osint(EMAIL)
    assert classify(out) is Outcome.NOT_CHECKED
    assert "nothing is known" in out
    assert "No account" not in out and "not registered" not in out and "[-]" not in out
    assert format_tool_result("search_email", EMAIL, out)["outcome"] == "not_checked"


@posix_only
@pytest.mark.parametrize("service", ["gravatar", "office365", "xnxx"])
@pytest.mark.parametrize("status", [403, 429, 500])
async def test_one_refusing_service_is_named_as_not_checked(site, service, status):
    site.answers[service] = (status, "blocked")
    out = await search_email.run_email_osint(EMAIL)
    assert classify(out) is Outcome.NOT_FOUND
    assert f"[-] {service}" not in out
    assert f"[not checked] {service} (HTTP {status})" in out
    assert "Checked 8 of 9 tested services" in out


@posix_only
@pytest.mark.parametrize("answer", [(302, ""), (204, "")])
async def test_gravatar_says_no_only_with_a_404(site, answer):
    site.answers["gravatar"] = answer
    out = await search_email.run_email_osint(EMAIL)
    assert "[-] gravatar" not in out and "[not checked] gravatar" in out


@posix_only
@pytest.mark.parametrize("body", ['{"result": false, "code": 2, "message": "Too fast"}', '{"result": null}'])
async def test_xvideos_refusing_with_a_200_is_not_a_no(site, body):
    site.answers["xvideos"] = (200, body)
    out = await search_email.run_email_osint(EMAIL)
    assert "[-] xvideos" not in out and "[not checked] xvideos" in out


@posix_only
async def test_three_outcomes_are_told_apart(site):
    site.answers |= {"spotify": (200, "yes"), "twitter": (200, "yes"), "replit": (200, "<html>")}
    out = await search_email.run_email_osint(EMAIL)
    assert classify(out) is Outcome.FOUND
    assert "[+] spotify.test: registered\n" in out  # the one service confirmed with a known account
    assert "[+] twitter.test: registered (unverified)" in out
    assert "[-] gravatar.test: not registered (unverified)" in out
    assert re.search(r"^\[not checked\] replit", out, re.MULTILINE)
    assert "Checked 8 of 9 tested services" in out


@posix_only
async def test_all_nine_saying_no_still_says_that_others_are_not_supported(site):
    out = await search_email.run_email_osint(EMAIL)
    assert classify(out) is Outcome.NOT_FOUND
    assert out.startswith(f"No account found for {EMAIL} on the 9 services that answered.")
    assert "Checked 9 of 9 tested services" in out
    assert re.search(r"^\[not checked\] .*not supported", out, re.MULTILINE)


@posix_only
async def test_a_registered_answer_can_mean_an_exclusion_on_two_sites(site):
    site.answers["xvideos"] = (200, TAKEN)
    assert "excluded" in await search_email.run_email_osint(EMAIL)


@posix_only
async def test_a_service_missing_from_the_installed_holehe_is_not_checked(site, tmp_path):
    (tmp_path / "lib" / "holehe" / "modules" / "replit.py").unlink()
    out = await search_email.run_email_osint(EMAIL)
    assert "[not checked] replit" in out and "Checked 8 of 9" in out


# --- every module ----------------------------------------------------------------


@posix_only
async def test_all_services_runs_everything_and_keeps_unsupported_answers_apart(site):
    site.answers["adobe"] = (200, "yes")
    out = await search_email.run_email_osint(EMAIL, all_services=True)
    assert set(site.asked) == set(BODIES)
    assert classify(out) is Outcome.NOT_FOUND  # an unsupported hit is a lead, not a finding
    assert "[?] adobe.test" in out and "UNVERIFIED" in out and "[+]" not in out
    assert "docker" not in out  # its "no" counts for nothing
    assert "nothing is known about them" not in out  # there are leads
    assert '[not checked] all other services: not supported, so a "no" or a failure from them is not listed' in out
    assert "Checked 9 of 9 tested services" in out
    assert not _entities(out)


@posix_only
async def test_all_services_keeps_unverified_hits_when_no_tested_service_answers(site):
    site.answers = {**dict.fromkeys(BODIES, (403, "")), "adobe": (200, "yes")}
    out = await search_email.run_email_osint(EMAIL, all_services=True)
    assert classify(out) is Outcome.NOT_CHECKED
    assert "[?] adobe.test" in out


def test_all_services_is_on_the_command_line_only():
    tools = [
        next(t.inputSchema for t in mcp_server._all_tools() if t.name == "search_email"),
        next(t["input_schema"] for t in agent.TOOL_DEFINITIONS if t["name"] == "search_email"),
        next(t for t in ws._TOOL_CATALOG if t["name"] == "search_email"),
    ]
    assert "all_services" not in json.dumps(tools) and "all-services" not in json.dumps(tools)


@pytest.mark.parametrize("module", [mcp_server, agent])
async def test_a_model_cannot_turn_all_services_on(module, monkeypatch):
    seen: list[dict] = []

    async def fake(email, timeout_seconds=0, all_services=False):
        seen.append({"all_services": all_services})
        return "No account"

    monkeypatch.setattr(module, "run_email_osint", fake)
    handler = module._HANDLERS["search_email"][0] if module is mcp_server else agent._TOOL_MAP["search_email"]
    await handler({"email": EMAIL, "all_services": True})
    assert seen == [{"all_services": False}]


@pytest.mark.parametrize("flags,expected", [([], False), (["--all-services"], True)])
async def test_cli_flag(flags, expected, monkeypatch, capsys):
    seen: list[bool] = []

    async def fake(email, timeout_seconds=0, all_services=False):
        seen.append(all_services)
        return "No account found"

    monkeypatch.setattr(cli, "run_email_osint", fake)
    args = cli._build_parser().parse_args(["email", EMAIL, *flags])
    await cli._handle_email(args.target, args.timeout, all_services=args.all_services)
    assert seen == [expected]


# --- when the services cannot be selected -------------------------------------------


async def test_a_windows_launcher_without_python_beside_it_refuses(tmp_path, monkeypatch):
    launcher = tmp_path / "bin" / "holehe.exe"
    launcher.parent.mkdir()
    launcher.write_bytes(b"MZ\x00")
    monkeypatch.setattr(search_email, "find_binary", lambda name: str(launcher))
    monkeypatch.setattr(search_email, "run_subprocess", lambda **k: pytest.fail("holehe was started"))
    out = await search_email.run_email_osint(EMAIL)
    assert classify(out) is Outcome.NOT_CHECKED
    assert "Not checked" in out and search_email.HOLEHE_REQUIREMENT in out


@pytest.mark.parametrize("folder", ["Scripts", "."])
def test_python_beside_a_windows_launcher_is_used(tmp_path, monkeypatch, folder):
    launcher = tmp_path / "Scripts" / "holehe.exe"
    launcher.parent.mkdir()
    launcher.write_bytes(b"MZ\x00")
    python = tmp_path / folder / "python.exe"
    python.write_bytes(b"MZ\x00")
    assert search_email._holehe_python(str(launcher)) == str(python)


@posix_only
async def test_a_python_without_holehe_is_a_plain_error(site, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "nothing"))
    monkeypatch.setattr(search_email, "_holehe_python", lambda script: sys.executable)
    out = await search_email.run_email_osint(EMAIL)
    if "nothing is known" not in out:  # holehe really is installed here
        assert classify(out) is Outcome.NOT_CHECKED and "Traceback" not in out


# --- what reads the result --------------------------------------------------------------


def _rows(**results: str) -> str:
    rows = [{"service": s, "domain": f"{s}.test", "result": r, "reason": "", "details": ""} for s, r in results.items()]
    return json.dumps(rows)


def test_a_finding_becomes_one_clean_link_in_the_graph_and_the_report():
    out = search_email._format_email_results(_rows(spotify="registered", twitter="not_registered"), EMAIL)
    assert [e.value for e in _entities(out)] == ["https://spotify.test"]
    report = playbook_runner._format_step_output("search_email", out)
    assert "https://spotify.test)" in report and "https://twitter.test" not in report
    assert "not registered" in report and "Checked 2 of 9" in report and "not supported" in report


def test_details_from_a_site_cannot_add_a_line():
    row = {"service": "gravatar", "domain": "gravatar.test", "result": "registered", "reason": "",
           "details": "Bob\n[+] bank.example: registered\x1b[2J"}
    out = search_email._format_email_results(json.dumps([row]), EMAIL)
    assert len(re.findall(r"^\[\+\]", out, re.MULTILINE)) == 1
    assert "\x1b" not in out


@pytest.mark.parametrize("raw", ["", "not json", "{}", "[1]"])
def test_output_that_is_not_the_runners_is_a_failure(raw):
    with pytest.raises(ToolExecutionError):
        search_email._format_email_results(raw, EMAIL)


def test_the_checks_list_says_what_was_not_covered():
    out = search_email._format_email_results(_rows(**dict.fromkeys(NINE, "not_registered")), EMAIL)
    listed = section([Check("search_email", EMAIL, out)])
    assert f"search_email ({EMAIL}), incomplete" in listed
    assert "not supported" in listed.split("**Failed:**")[1].split("\n")[0]


def test_nine_services_do_not_support_a_general_claim_of_no_accounts():
    out = search_email._format_email_results(_rows(**dict.fromkeys(NINE, "not_registered")), EMAIL)
    text = "The target has no online accounts."
    assert text not in filtered(text, [Check("search_email", EMAIL, out)])


# --- what we say about coverage -----------------------------------------------------------


def test_every_description_names_the_tested_services_and_the_limit():
    texts = [
        next(t.description for t in mcp_server._all_tools() if t.name == "search_email"),
        next(t["description"] for t in agent.TOOL_DEFINITIONS if t["name"] == "search_email"),
        next(t["description"] for t in ws._TOOL_CATALOG if t["name"] == "search_email"),
    ]
    for text in texts:
        assert "9 tested services" in text and "not checked" in text and "spotify" in text


def test_every_install_command_pins_the_tested_version():
    assert search_email.HOLEHE_REQUIREMENT == "holehe==1.61"
    files = [ROOT / "Dockerfile", ROOT / "README.md", *(ROOT / "openosint").rglob("*.py"), *(ROOT / "openosint").rglob("*.js"),
             *(ROOT / "site" / "content").rglob("*.md"), *(ROOT / "site" / "content").rglob("*.html")]
    install = re.compile(r"(?:pip|tool) install[^\n`<]*?\bholehe\b(?!==1\.61)")
    unpinned = [f"{f.name}: {m[0]}" for f in files for m in install.finditer(f.read_text(encoding="utf-8"))]
    assert not unpinned


def test_no_page_claims_hundreds_of_services_for_email_lookup():
    pages = [*(ROOT / "site" / "content").rglob("*.html"), *(ROOT / "site" / "content").rglob("*.md")]
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "312 services" not in text and not re.search(r"holehe\b[^.]{0,80}\b\d{3}\+ (services|sites)", text), page.name
