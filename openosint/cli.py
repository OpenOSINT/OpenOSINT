# openosint/cli.py
"""
OpenOSINT command-line interface.

Default behaviour  : launches the interactive REPL (Claude Code style).
Subcommands        : direct tool execution without AI (email, username,
                     shodan, multi).

Usage:
    openosint                                   # interactive REPL
    openosint email target@example.com          # direct, no AI
    openosint username johndoe99                # direct, no AI
    openosint shodan 8.8.8.8                    # Shodan lookup, no AI
    openosint multi targets.txt                 # multi-target (file)
    openosint multi email1,email2,email3        # multi-target (inline)
    openosint --parallel email target@example.com
    openosint --json email target@example.com
    openosint --provider ollama                 # use local Ollama
"""

from __future__ import annotations

from openosint.env import load_env_or_exit

load_env_or_exit()

import argparse  # noqa: E402
import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402

from openosint import board_invite  # noqa: E402
from openosint.board_invite import is_finding  # noqa: E402
from openosint.model_errors import safe_url  # noqa: E402
from openosint.outcome import Outcome, classify  # noqa: E402
from openosint.json_output import format_tool_result  # noqa: E402
from openosint.proxy import (  # noqa: E402
    ProxyConfigError,
    get_proxy_url,
    redact_proxy_url,
    set_cli_proxy_url,
)
from openosint.tool_policy import (  # noqa: E402
    env_allows_active,
    ENV_ALLOW_ACTIVE,
    disabled_result,
    humanize,
    is_tool_enabled,
)
from openosint.tools.scrape_url import also_needed as scrape_also_needed  # noqa: E402
from openosint.tools.scrape_url import run_scrape_url_osint  # noqa: E402
from openosint.tools.search_abuseipdb import run_abuseipdb_osint  # noqa: E402
from openosint.tools.search_breach import run_breach_osint  # noqa: E402
from openosint.tools.search_censys import run_censys_osint  # noqa: E402
from openosint.tools.generate_dorks import run_dork_osint  # noqa: E402
from openosint.tools.search_dns import run_dns_osint  # noqa: E402
from openosint.tools.search_gdelt_geo import run_gdelt_geo_osint, split_geojson_fence  # noqa: E402
from openosint.tools.search_ip import run_ip_osint  # noqa: E402
from openosint.tools.search_rdap import run_rdap_osint  # noqa: E402
from openosint.tools.search_whois import run_whois_osint  # noqa: E402
from openosint.tools.search_dorks_live import run_dorks_live_osint  # noqa: E402
from openosint.tools.search_email import run_email_osint  # noqa: E402
from openosint.tools.search_footprint import run_footprint_osint  # noqa: E402
from openosint.tools.search_github import run_github_osint  # noqa: E402
from openosint.tools.search_ip2location import run_ip2location_osint  # noqa: E402
from openosint.tools.search_leakcheck import DEFAULT_LIMIT, MAX_LIMIT, SEARCH_TYPES, run_leakcheck_osint, with_key_offer  # noqa: E402
from openosint.tools.search_paste import run_paste_osint  # noqa: E402
from openosint.tools.search_shodan import run_shodan_osint  # noqa: E402
from openosint.tools.search_username import run_username_osint  # noqa: E402
from openosint.tools.search_virustotal import run_virustotal_osint  # noqa: E402
from openosint.url_credentials import hide, hide_in_logs, refusal, remember  # noqa: E402

logger = logging.getLogger(__name__)

_DIVIDER = "=" * 60


# ---------------------------------------------------------------------------
# Ollama pre-flight check
# ---------------------------------------------------------------------------


def _check_ollama_server(host: str) -> bool:
    """Return True if the Ollama HTTP server is accepting connections."""
    import socket
    import urllib.parse

    parsed = urllib.parse.urlparse(host)
    hostname = parsed.hostname or "localhost"
    port = parsed.port or 11434
    try:
        with socket.create_connection((hostname, port), timeout=3):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(level=level, format="[%(levelname)s] %(name)s: %(message)s")
    hide_in_logs()


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openosint",
        description=(
            "OpenOSINT — AI-powered OSINT framework.\n"
            "Run without arguments to start the interactive REPL."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  openosint                                   # interactive AI session\n"
            "  openosint email target@example.com          # direct email scan\n"
            "  openosint username johndoe99                # direct username scan\n"
            "  openosint shodan 8.8.8.8                    # Shodan host lookup\n"
            "  openosint censys 8.8.8.8                   # Censys host lookup\n"
            "  openosint censys example.com               # Censys certificate search\n"
            "  openosint ip2location 8.8.8.8              # IP2Location lookup\n"
            "  openosint leakcheck target@example.com     # LeakCheck breach lookup\n"
            "  openosint multi targets.txt                 # multi-target from file\n"
            "  openosint multi a@x.com,b@y.com             # multi-target inline\n"
            "  openosint --parallel email target@example.com\n"
            "  openosint --json email target@example.com\n"
            "  openosint --provider ollama                 # use local Ollama\n"
            "  openosint --provider ollama --ollama-model mistral\n"
            "  openosint --proxy socks5://user:pass@host:1080 email target@example.com\n"
            "  openosint proxy-test                        # verify the configured proxy\n"
        ),
    )
    parser.add_argument(
        "--allow-active",
        action="store_true",
        dest="allow_active",
        help=(
            "Enable active tools. Off by default: OpenOSINT runs passive tools only. Active tools "
            "either touch the target (scrape_url, VirusTotal URL submission, DNS DKIM probes) or are "
            "noisy (search_username, search_email, search_domain: hundreds of requests from your IP, "
            "rate limits, WAF blocks, possible alerts to the account owner) or unverified (search_phone). "
            "Same as OPENOSINT_ALLOW_ACTIVE=1."
        ),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug-level logging.",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        metavar="KEY",
        help="Anthropic API key (overrides ANTHROPIC_API_KEY env var).",
    )
    parser.add_argument(
        "--parallel",
        action="store_true",
        dest="is_parallel",
        help=(
            "Run independent complementary tools concurrently using asyncio.gather(). "
            "For 'email': runs search_email + search_breach in parallel. "
            "For 'username': runs search_username + search_paste in parallel."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Output results as structured JSON instead of formatted text.",
    )
    parser.add_argument(
        "--provider",
        type=str,
        default=None,
        choices=["anthropic", "ollama", "openai"],
        help="AI provider for the interactive REPL and for multi. Default: $OPENOSINT_PROVIDER; without it, the REPL "
        "uses anthropic and multi uses the only provider that is configured.",
    )
    parser.add_argument(
        "--ollama-model",
        type=str,
        default=os.environ.get("OLLAMA_MODEL", "llama3.2"),
        metavar="MODEL",
        help="Ollama model name (default: llama3.2).  Used when --provider ollama.",
    )
    parser.add_argument(
        "--ollama-host",
        type=str,
        default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        metavar="URL",
        help="Ollama server URL (default: $OLLAMA_HOST or http://localhost:11434).",
    )
    parser.add_argument(
        "--openai-base-url",
        type=str,
        default=os.environ.get("OPENAI_BASE_URL", "http://localhost:4000/v1"),
        metavar="URL",
        help=(
            "Base URL of a self-hosted OpenAI-compatible endpoint (LiteLLM, "
            "llama-swap, vLLM, LM Studio, …).  Used when --provider openai.  "
            "Default: $OPENAI_BASE_URL or http://localhost:4000/v1.  To reach "
            "hosted OpenAI instead, pass https://api.openai.com/v1."
        ),
    )
    parser.add_argument(
        "--openai-model",
        type=str,
        default=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        metavar="MODEL",
        help=(
            "Model name to request from the OpenAI-compatible endpoint.  "
            "Used when --provider openai.  Default: $OPENAI_MODEL or gpt-4o-mini."
        ),
    )
    parser.add_argument(
        "--openai-api-key",
        type=str,
        default=None,
        metavar="KEY",
        help=(
            "API key for the OpenAI-compatible endpoint.  "
            "Falls back to $OPENAI_API_KEY (local servers may ignore it)."
        ),
    )
    parser.add_argument(
        "--no-pdf",
        action="store_true",
        dest="is_pdf_disabled",
        help="Disable automatic PDF generation alongside Markdown reports.",
    )
    parser.add_argument(
        "--proxy",
        type=str,
        default=None,
        metavar="URL",
        help=(
            "Upstream proxy for web-facing tools (http://, https://, or socks5://). "
            "Overrides OPENOSINT_PROXY_URL. Excludes DNS lookups, generate_dorks, "
            "the Anthropic client, and the Bright Data tools (scrape/footprint/search-dorks-live)."
        ),
    )

    subparsers = parser.add_subparsers(dest="command", metavar="command")

    # shell — explicit alias for REPL
    subparsers.add_parser(
        "shell",
        help="Start the interactive REPL (default when no command given).",
    )

    # email
    email_cmd = subparsers.add_parser(
        "email",
        help="Check an email on the tested services via holehe (no AI).",
    )
    email_cmd.add_argument("target", type=str, metavar="ADDRESS")
    email_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=120,
        metavar="SECONDS",
        help="Maximum execution time (default: 120).",
    )
    email_cmd.add_argument(
        "--all-services",
        action="store_true",
        help="Also run every holehe module that failed our tests. UNVERIFIED: hits are listed apart, as leads "
        "to check by hand, and a \"no\" from these modules is not counted.",
    )

    # username
    username_cmd = subparsers.add_parser(
        "username",
        help="Direct username scan via sherlock (no AI).",
    )
    username_cmd.add_argument("target", type=str, metavar="USERNAME")
    username_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=180,
        metavar="SECONDS",
        help="Maximum execution time (default: 180).",
    )

    # shodan
    shodan_cmd = subparsers.add_parser(
        "shodan",
        help="Shodan host lookup or keyword search (no AI). Requires SHODAN_API_KEY.",
    )
    shodan_cmd.add_argument(
        "query",
        type=str,
        metavar="QUERY",
        help="IP address for host lookup, or any Shodan search query.",
    )
    shodan_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # virustotal
    virustotal_cmd = subparsers.add_parser(
        "virustotal",
        help="VirusTotal lookup for IP, domain, URL, or file hash (no AI). Requires VIRUSTOTAL_API_KEY.",
    )
    virustotal_cmd.add_argument(
        "target",
        type=str,
        metavar="TARGET",
        help="IPv4 address, domain, full URL, or file hash (MD5/SHA-1/SHA-256).",
    )
    virustotal_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # censys
    censys_cmd = subparsers.add_parser(
        "censys",
        help="Censys lookup for IP or domain (no AI). Requires CENSYS_API_ID and CENSYS_SECRET.",
    )
    censys_cmd.add_argument(
        "target",
        type=str,
        metavar="TARGET",
        help="IPv4 address for host lookup, or domain for certificate search.",
    )
    censys_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # github
    github_cmd = subparsers.add_parser(
        "github",
        help="GitHub OSINT: profile, repos, and commit-email discovery (no AI).",
    )
    github_cmd.add_argument(
        "query",
        type=str,
        metavar="QUERY",
        help="GitHub username, email address, or keyword.",
    )
    github_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # dns
    dns_cmd = subparsers.add_parser(
        "dns",
        help="DNS record enumeration with email security analysis (no AI).",
    )
    dns_cmd.add_argument(
        "domain",
        type=str,
        metavar="DOMAIN",
        help="Target domain (e.g. example.com).",
    )
    dns_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=10,
        metavar="SECONDS",
        help="DNS query timeout (default: 10).",
    )

    # whois / rdap / gdelt / dorks: keyless, passive wrappers (no AI)
    for name, arg, metavar, help_text in _KEYLESS_COMMANDS:
        keyless_cmd = subparsers.add_parser(name, help=help_text)
        keyless_cmd.add_argument(arg, type=str, metavar=metavar)
        if name != "dorks":
            keyless_cmd.add_argument(
                "-t",
                "--timeout",
                type=int,
                default=30,
                metavar="SECONDS",
                help="Request timeout (default: 30).",
            )

    # exposure
    exposure_cmd = subparsers.add_parser(
        "exposure",
        help="External exposure report (no AI). Runs the email and registration checks; the TLS, HTTP-header and DKIM "
        "checks contact the domain, so they and the A-F grade need --allow-active or a yes at the prompt.",
    )
    exposure_cmd.add_argument("domain", type=str, metavar="DOMAIN", help="Target domain (e.g. example.com).")
    exposure_cmd.add_argument(
        "--allow-active",
        action="store_true",
        dest="allow_active",
        default=argparse.SUPPRESS,  # keeps the global --allow-active given before the command
        help="Contact the domain without asking: TLS, HTTP headers, DKIM selectors and its own name servers.",
    )
    # default=SUPPRESS: a subparser default would overwrite the global --json given before the command
    exposure_cmd.add_argument(
        "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS, help="Output structured JSON."
    )
    exposure_cmd.add_argument(
        "--report",
        type=str,
        metavar="PATH.html",
        default=None,
        help="Also write a self-contained HTML report (prints cleanly to PDF from a browser).",
    )
    exposure_cmd.add_argument(
        "--lookalikes",
        action="store_true",
        help="Also look for registered lookalike domains (typos, homoglyphs, TLD swaps). DNS only; "
        "not part of the score or grade.",
    )
    exposure_cmd.add_argument(
        "--resolver",
        type=_ip_literal,
        metavar="IP",
        default=None,
        help="Recursive DNS resolver for lookups outside the domain's own nameservers (default: system resolver).",
    )
    exposure_cmd.add_argument(
        "--public-only",
        action="store_true",
        help="Refuse to connect to targets that resolve to non-public addresses (loopback, private, link-local, "
        "CGNAT, ...) and vet every redirect hop. For hosted use; ignores proxy settings.",
    )
    exposure_cmd.add_argument(
        "--checks",
        type=_check_names,
        metavar="NAMES",
        default=None,
        help="Comma-separated checks to run: email, registration, tls, http_headers (default: all). "
        "email,registration do not contact the domain. A selection is not graded.",
    )
    exposure_cmd.add_argument(
        "--lang", choices=("en", "it"), default="en", help="Report language (default: en). Used with --report."
    )

    # abuseipdb
    abuseipdb_cmd = subparsers.add_parser(
        "abuseipdb",
        help="AbuseIPDB reputation check for an IP address (no AI). Requires ABUSEIPDB_API_KEY.",
    )
    abuseipdb_cmd.add_argument(
        "ip",
        type=str,
        metavar="IP_ADDRESS",
        help="IPv4 or IPv6 address to check.",
    )
    abuseipdb_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # leakcheck
    leakcheck_cmd = subparsers.add_parser(
        "leakcheck",
        help=(
            "LeakCheck breach lookup for an email or username (no AI, no key needed). "
            "With your own LEAKCHECK_API_KEY: also records, phone numbers and domains."
        ),
    )
    leakcheck_cmd.add_argument(
        "query",
        type=str,
        metavar="QUERY",
        help="Email address or username; with a key, also a phone number or domain.",
    )
    leakcheck_cmd.add_argument(
        "--type",
        dest="search_type",
        choices=SEARCH_TYPES,
        default="auto",
        help="What QUERY is (default: auto, detected from QUERY).",
    )
    leakcheck_cmd.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        metavar="N",
        help=f"Most records or sources to show, 1 to {MAX_LIMIT} (default: {DEFAULT_LIMIT}).",
    )
    leakcheck_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # ip2location
    ip2location_cmd = subparsers.add_parser(
        "ip2location",
        help="IP2Location lookup for geolocation, ISP, VPN/Proxy/Tor/Datacenter detection (no AI). Requires IP2LOCATION_API_KEY.",
    )
    ip2location_cmd.add_argument(
        "ip",
        type=str,
        metavar="IP_ADDRESS",
        help="IPv4 or IPv6 address to look up.",
    )
    ip2location_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Request timeout (default: 30).",
    )

    # search-dorks-live
    dorks_live_cmd = subparsers.add_parser(
        "search-dorks-live",
        help=(
            "Execute live Google dork searches via Bright Data SERP API (no AI). "
            "Requires BRIGHTDATA_API_KEY and BRIGHTDATA_SERP_ZONE."
        ),
    )
    dorks_live_cmd.add_argument(
        "target",
        type=str,
        metavar="TARGET",
        help="Any target: name, email, username, or domain.",
    )
    dorks_live_cmd.add_argument(
        "--max-dorks",
        type=int,
        default=5,
        metavar="N",
        dest="max_dorks",
        help="Number of dork queries to run (default: 5, max: 12).",
    )
    dorks_live_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Per-request timeout (default: 30).",
    )

    # scrape
    scrape_cmd = subparsers.add_parser(
        "scrape",
        help=(
            "Fetch a URL via Bright Data Web Unlocker and return clean Markdown (no AI). "
            "Bypasses Cloudflare/CAPTCHA. Requires BRIGHTDATA_API_KEY and BRIGHTDATA_UNLOCKER_ZONE."
        ),
    )
    scrape_cmd.add_argument(
        "url",
        type=str,
        metavar="URL",
        help="Full URL to fetch (must start with http:// or https://).",
    )
    scrape_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=60,
        metavar="SECONDS",
        help="Request timeout (default: 60).",
    )

    # footprint
    footprint_cmd = subparsers.add_parser(
        "footprint",
        help=(
            "Entity-type-aware SERP footprint via Bright Data (no AI). "
            "Requires BRIGHTDATA_API_KEY and BRIGHTDATA_SERP_ZONE."
        ),
    )
    footprint_cmd.add_argument(
        "target",
        type=str,
        metavar="TARGET",
        help="Any OSINT target: email, username, domain, phone, or full name.",
    )
    footprint_cmd.add_argument(
        "--max-queries",
        type=int,
        default=3,
        metavar="N",
        dest="max_queries",
        help="Number of SERP queries to run (default: 3, each is billable).",
    )
    footprint_cmd.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Per-request timeout (default: 30).",
    )

    # multi
    multi_cmd = subparsers.add_parser(
        "multi",
        help="Investigate multiple targets in parallel (AI-powered).",
    )
    multi_cmd.add_argument(
        "targets",
        type=str,
        metavar="TARGETS",
        help=("Comma-separated list of targets, or path to a file with one target per line."),
    )

    # web
    web_cmd = subparsers.add_parser(
        "web",
        help="Start the web server (opens browser automatically).",
    )
    web_cmd.add_argument(
        "--port",
        type=int,
        default=8080,
        metavar="PORT",
        help="Port to listen on (default: 8080).",
    )
    web_cmd.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        metavar="HOST",
        help="Host/IP to bind to (default: 127.0.0.1, localhost-only).",
    )
    web_cmd.add_argument(
        "--no-browser",
        action="store_true",
        dest="no_browser",
        help="Do not open a browser tab automatically.",
    )
    web_cmd.add_argument(
        "--allow-remote",
        action="store_true",
        dest="allow_remote",
        help=(
            "Required to bind to a non-loopback host (e.g. 0.0.0.0). "
            "Exposes /api/setup and every other route to the network."
        ),
    )

    # proxy-test
    subparsers.add_parser(
        "proxy-test",
        help="Verify the configured upstream proxy by fetching your exit IP.",
    )

    # history
    history_parser = subparsers.add_parser(
        "history",
        help="Browse saved REPL session history.",
    )
    history_parser.add_argument(
        "--all",
        action="store_true",
        dest="history_all",
        help="List all saved sessions (up to 50).",
    )
    history_parser.add_argument(
        "--last",
        type=int,
        metavar="N",
        dest="history_last",
        default=None,
        help="List last N sessions.",
    )
    history_sub = history_parser.add_subparsers(dest="history_action", metavar="action")

    history_open = history_sub.add_parser("open", help="Open session by number from the list.")
    history_open.add_argument("n", type=int, metavar="N", help="Session number (1-based).")

    history_sub.add_parser("clear", help="Delete all session history files.")

    # config
    config_parser = subparsers.add_parser(
        "config",
        help="Manage saved settings in ~/.openosint/config.env.",
    )
    config_sub = config_parser.add_subparsers(dest="config_action", metavar="action", required=True)
    config_import = config_sub.add_parser(
        "import",
        help="Copy settings from a legacy .env into config.env (never done automatically).",
    )
    config_import.add_argument(
        "--from",
        dest="config_source",
        metavar="PATH",
        default=None,
        help="The .env to read (default: the .env this run loaded).",
    )
    config_import.add_argument(
        "--only",
        metavar="KEY[,KEY...]",
        default=None,
        help="Copy only these setting names.",
    )
    config_import.add_argument(
        "--yes",
        action="store_true",
        help="Do not ask for confirmation (required when stdin is not a terminal).",
    )

    # setup
    setup_parser = subparsers.add_parser(
        "setup",
        help="Guided, opt-in setup for an integration.",
    )
    setup_sub = setup_parser.add_subparsers(dest="setup_target", metavar="integration", required=True)
    setup_sub.add_parser(
        "brightdata",
        help="Check or create your Bright Data token and zones (asks before every change).",
    )

    # sponsors
    subparsers.add_parser(
        "sponsors",
        help="List current sponsors and featured integrations.",
    )

    # playbook
    playbook_cmd = subparsers.add_parser(
        "playbook",
        help="Run a deterministic investigation playbook (no AI required).",
    )
    playbook_cmd.add_argument(
        "recipe",
        type=str,
        metavar="RECIPE",
        help="Recipe name (e.g. 'domain') or path to a YAML file.",
    )
    playbook_cmd.add_argument(
        "target",
        type=str,
        metavar="TARGET",
        help="Investigation target (e.g. example.com).",
    )

    return parser


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


# Direct subcommands that run one tool; refused up front when TOOL_POLICY disables it
# (non-passive tools in passive mode).
_COMMAND_TOOLS = {
    "email": "search_email",
    "username": "search_username",
    "scrape": "scrape_url",
    "whois": "search_whois",
    "rdap": "search_rdap",
    "ip": "search_ip",
    "gdelt": "search_gdelt_geo",
    "dorks": "generate_dorks",
}


# One entry per human-readable result printed by this command (one command per process).
_result_findings: list[bool] = []
_outcomes: list[Outcome] = []  # of each lookup this process ran; decides the exit code


def _print_board_invite(provider: str | None, base_url: str | None = None) -> None:
    """One line after the output: only on a terminal, and only when every result found something."""
    if not _result_findings or not all(_result_findings) or not sys.stdout.isatty():
        return
    if board_invite.take("cli", provider, base_url):
        print(f"\n[*] {board_invite.one_line('cli')}")


def _note_result(result: str) -> None:
    _result_findings.append(is_finding(result))
    _outcomes.append(classify(result))


def _print_result(result: str) -> None:
    _note_result(result)
    result = humanize(result)
    print(_DIVIDER)
    print(" SCAN RESULTS ".center(60, "="))
    print(_DIVIDER)
    print(result)
    print(_DIVIDER)


def _print_result_labeled(label: str, result: str) -> None:
    _note_result(result)
    result = humanize(result)
    print(_DIVIDER)
    print(f" {label} ".center(60, "="))
    print(_DIVIDER)
    print(result)
    print(_DIVIDER)


def _emit_json(data: dict | list) -> None:
    for item in data if isinstance(data, list) else [data]:
        if "outcome" in item:
            _outcomes.append(Outcome(item["outcome"]))
    print(json.dumps(data, indent=2))


# ---------------------------------------------------------------------------
# Direct command handlers (no AI)
# ---------------------------------------------------------------------------


async def _handle_email(
    target: str,
    timeout: int,
    is_parallel: bool = False,
    json_output: bool = False,
    all_services: bool = False,
) -> None:
    if is_parallel:
        print(f"[*] Email scan (parallel): {target}", file=sys.stderr)
        email_result, breach_result = await asyncio.gather(
            run_email_osint(email=target, timeout_seconds=timeout, all_services=all_services),
            run_breach_osint(email=target),
        )
        if json_output:
            _emit_json(
                [
                    format_tool_result("search_email", target, email_result),
                    format_tool_result("search_breach", target, breach_result),
                ]
            )
        else:
            _print_result_labeled("search_email", email_result)
            _print_result_labeled("search_breach", breach_result)
    else:
        print(f"[*] Email scan: {target}", file=sys.stderr)
        print(f"[*] Timeout: {timeout}s\n", file=sys.stderr)
        result = await run_email_osint(email=target, timeout_seconds=timeout, all_services=all_services)
        if json_output:
            _emit_json(format_tool_result("search_email", target, result))
        else:
            _print_result(result)


async def _handle_username(
    target: str,
    timeout: int,
    is_parallel: bool = False,
    json_output: bool = False,
) -> None:
    if is_parallel:
        print(f"[*] Username scan (parallel): {target}", file=sys.stderr)
        username_result, paste_result = await asyncio.gather(
            run_username_osint(username=target, timeout_seconds=timeout),
            run_paste_osint(query=target),
        )
        if json_output:
            _emit_json(
                [
                    format_tool_result("search_username", target, username_result),
                    format_tool_result("search_paste", target, paste_result),
                ]
            )
        else:
            _print_result_labeled("search_username", username_result)
            _print_result_labeled("search_paste", paste_result)
    else:
        print(f"[*] Username scan: {target}", file=sys.stderr)
        print(f"[*] Timeout: {timeout}s\n", file=sys.stderr)
        result = await run_username_osint(username=target, timeout_seconds=timeout)
        if json_output:
            _emit_json(format_tool_result("search_username", target, result))
        else:
            _print_result(result)


async def _handle_shodan(
    query: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] Shodan lookup: {query}", file=sys.stderr)
    result = await run_shodan_osint(query=query, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_shodan", query, result))
    else:
        _print_result(result)


async def _handle_virustotal(
    target: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] VirusTotal lookup: {target}", file=sys.stderr)
    result = await run_virustotal_osint(target=target, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_virustotal", target, result))
    else:
        _print_result(result)


async def _handle_censys(
    target: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] Censys lookup: {target}", file=sys.stderr)
    result = await run_censys_osint(target=target, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_censys", target, result))
    else:
        _print_result(result)


async def _handle_abuseipdb(
    ip: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] AbuseIPDB lookup: {ip}", file=sys.stderr)
    result = await run_abuseipdb_osint(ip=ip, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_abuseipdb", ip, result))
    else:
        _print_result(result)


async def _handle_github(
    query: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] GitHub lookup: {query}", file=sys.stderr)
    result = await run_github_osint(query=query, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_github", query, result))
    else:
        _print_result(result)


async def _run_gdelt(query: str, timeout: int) -> str:
    # Raw GeoJSON is for the web globe; drop it from terminal/JSON output.
    return split_geojson_fence(await run_gdelt_geo_osint(query=query, timeout_seconds=timeout))[0]


# (command, positional dest, metavar, help) for the keyless subcommands
_KEYLESS_COMMANDS = (
    ("whois", "domain", "DOMAIN", "WHOIS registration data for a domain (no AI, no key)."),
    ("rdap", "domain", "DOMAIN", "RDAP registration data for a domain (no AI, no key)."),
    ("ip", "address", "ADDRESS", "IP geolocation and ASN via ipinfo.io (no AI; IPINFO_TOKEN optional)."),
    ("gdelt", "query", "QUERY", "News mentions via GDELT (no AI, no key)."),
    ("dorks", "target", "TARGET", "Google dork URLs for a target; sends nothing (no AI, no key)."),
)

# command -> (tool name, runner(target, timeout))
_KEYLESS_HANDLERS = {
    "whois": ("search_whois", lambda t, s: run_whois_osint(domain=t, timeout_seconds=s)),
    "rdap": ("search_rdap", lambda t, s: run_rdap_osint(domain=t, timeout_seconds=s)),
    "ip": ("search_ip", lambda t, s: run_ip_osint(ip=t, timeout_seconds=s)),
    "gdelt": ("search_gdelt_geo", _run_gdelt),
    "dorks": ("generate_dorks", lambda t, s: run_dork_osint(target=t)),
}


async def _handle_keyless(
    command: str, target: str, timeout: int, json_output: bool = False
) -> None:
    tool, runner = _KEYLESS_HANDLERS[command]
    print(f"[*] {command}: {target}", file=sys.stderr)
    result = await runner(target, timeout)
    if json_output:
        _emit_json(format_tool_result(tool, target, result))
    else:
        _print_result(result)
    if command == "dorks":
        _print_dorks_hint(target)


def _print_dorks_hint(target: str) -> None:
    """Once per `dorks` run, on stderr so --json output stays clean."""
    from openosint.brightdata import dorks_hint
    from openosint.settings_catalog import missing_from

    configured = not missing_from(["BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE"], None, os.environ)
    print(f"[*] {dorks_hint(target, configured=configured)}", file=sys.stderr)


async def _handle_dns(
    domain: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] DNS lookup: {domain}", file=sys.stderr)
    result = await run_dns_osint(domain=domain, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_dns", domain, result))
    else:
        _print_result(result)


def _check_names(value: str) -> tuple[str, ...]:
    from openosint.exposure.runner import select_checks

    try:
        return select_checks([n.strip() for n in value.split(",") if n.strip()])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _ip_literal(value: str) -> str:
    from openosint.exposure.dns_auth import parse_ip

    try:
        return parse_ip(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not an IP address (e.g. 1.1.1.1)") from None


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _may_contact(domain: str) -> bool:
    """--allow-active, or a yes at the prompt. Without a terminal nobody is asked and the answer is no."""
    if env_allows_active():
        return True
    if not _is_interactive():
        return False
    print(f"This will contact {domain} directly. Continue? [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        return input().strip().lower() in ("y", "yes")
    except EOFError:
        return False


async def _handle_exposure(
    domain: str,
    json_output: bool = False,
    report_path: str | None = None,
    lang: str = "en",
    lookalikes: bool = False,
    resolver: str | None = None,
    public_only: bool = False,
    checks: tuple[str, ...] | None = None,
) -> None:
    from openosint.exposure import run_exposure
    from openosint.exposure.api import CHECK_NAMES, PASSIVE_CHECKS, normalize_domain
    from openosint.exposure.render import render

    print(f"[*] Exposure report: {domain}", file=sys.stderr)
    try:
        domain = normalize_domain(domain)
        selected = checks or CHECK_NAMES
        contact = [name for name in selected if name not in PASSIVE_CHECKS]
        may_contact = _may_contact(domain) if contact else env_allows_active()
        if contact and not may_contact:
            print(
                f"[*] Skipped, because they contact {domain}: {', '.join(contact)}, DKIM. "
                f"To include them and get a grade: openosint exposure {domain} --allow-active",
                file=sys.stderr,
            )
            selected = tuple(name for name in selected if name in PASSIVE_CHECKS)
            if not selected:
                sys.exit(2)
        extra = {"public_only": True} if public_only else {}
        if not may_contact:
            extra |= {"checks": selected, "passive": True}
        elif checks:
            extra["checks"] = checks
        report = await run_exposure(domain, lookalikes, resolver, **extra)
    except ValueError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        sys.exit(2)
    if json_output:
        _emit_json(report.to_dict())
    else:
        print(render(report))
        _result_findings.append(not report_path)  # a report written to a file gets no invite
    if report_path:
        from openosint.exposure.report import render_html

        try:
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write(render_html(report, lang))
        except OSError as exc:
            print(f"[!] Could not write report to {report_path}: {exc.strerror or exc}", file=sys.stderr)
            sys.exit(1)
        print(f"[*] Report written: {report_path}", file=sys.stderr)


async def _handle_ip2location(
    ip: str,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] IP2Location lookup: {ip}", file=sys.stderr)
    result = await run_ip2location_osint(ip=ip, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_ip2location", ip, result))
    else:
        _print_result(result)


async def _handle_leakcheck(
    query: str,
    search_type: str,
    limit: int,
    timeout: int,
    json_output: bool = False,
) -> None:
    print(f"[*] LeakCheck lookup: {query}", file=sys.stderr)
    result = await run_leakcheck_osint(query, search_type, timeout, limit=limit)
    if json_output:
        _emit_json(format_tool_result("search_leakcheck", query, result))
    else:
        _print_result(with_key_offer(result))


async def _handle_dorks_live(
    target: str,
    max_dorks: int = 5,
    timeout: int = 30,
    json_output: bool = False,
) -> None:
    print(f"[*] Live dork search: {target}", file=sys.stderr)
    result = await run_dorks_live_osint(target=target, max_dorks=max_dorks, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("search_dorks_live", target, result))
    else:
        _print_result(result)


async def _handle_scrape(
    url: str,
    timeout: int = 60,
    json_output: bool = False,
) -> None:
    print(f"[*] Web Unlocker scrape: {url}", file=sys.stderr)
    result = await run_scrape_url_osint(url=url, timeout_seconds=timeout)
    if json_output:
        _emit_json(format_tool_result("scrape_url", url, result))
    else:
        _print_result(result)


async def _handle_footprint(
    target: str,
    max_queries: int = 3,
    timeout: int = 30,
    json_output: bool = False,
) -> None:
    print(f"[*] Footprint search: {target}", file=sys.stderr)
    result = await run_footprint_osint(
        target=target, max_queries=max_queries, timeout_seconds=timeout
    )
    if json_output:
        _emit_json(format_tool_result("search_footprint", target, result))
    else:
        _print_result(result)


async def _handle_playbook(
    recipe_name: str,
    target: str,
    is_pdf_disabled: bool,
) -> None:
    from openosint.playbooks.loader import load_recipe
    from openosint.playbooks.runner import run_playbook

    try:
        recipe = load_recipe(recipe_name)
    except (ValueError, ImportError) as exc:
        print(f"[!] {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"[*] Playbook '{recipe.label}' → {target}", file=sys.stderr)
    report_path = await run_playbook(recipe, target, is_pdf_disabled=is_pdf_disabled)
    print(f"[+] Report: {report_path}", file=sys.stderr)


async def _handle_multi(
    targets_arg: str,
    provider: str | None = None,
    agent_options: dict | None = None,
    is_pdf_disabled: bool = False,
) -> None:
    from openosint import providers
    from openosint.multi_target import MAX_TARGETS, AllTargetsFailed, parse_targets, run_multi_target

    try:
        targets = parse_targets(targets_arg)
    except ValueError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        sys.exit(2)
    if not targets:
        print("[!] No targets found.", file=sys.stderr)
        sys.exit(1)
    if len(targets) > MAX_TARGETS:
        print(
            f"[!] Too many targets ({len(targets)}). Maximum is {MAX_TARGETS}.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        name = providers.resolve(provider)
        providers.make_agent(name, **(agent_options or {}))  # a missing key stops here, before any output
        print(f"[*] Multi-target investigation: {len(targets)} target(s), AI provider: {name}", file=sys.stderr)
        summary = await run_multi_target(
            targets,
            is_pdf_disabled=is_pdf_disabled,
            make_agent=lambda: providers.make_agent(name, **(agent_options or {})),
        )
    except providers.ProviderError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        sys.exit(2)
    except AllTargetsFailed as exc:
        print(exc)
        sys.exit(1)
    _print_result(summary)


# ---------------------------------------------------------------------------
# Proxy-test command handler
# ---------------------------------------------------------------------------

_IP_ECHO_URL = "https://api.ipify.org"


def _handle_proxy_test() -> None:
    import requests

    from openosint.proxy import get_requests_proxies

    proxy_url = get_proxy_url()
    if proxy_url:
        print(f"[*] Testing proxy: {redact_proxy_url(proxy_url)}", file=sys.stderr)
    else:
        print(
            "[*] No proxy configured (--proxy / OPENOSINT_PROXY_URL unset) — "
            "testing direct connection.",
            file=sys.stderr,
        )
    try:
        response = requests.get(
            _IP_ECHO_URL,
            params={"format": "json"},
            timeout=15,
            proxies=get_requests_proxies(),
        )
        response.raise_for_status()
        exit_ip = response.json().get("ip", "unknown")
        print(f"[+] Exit IP: {exit_ip}")
    except requests.RequestException as exc:
        print(f"[!] Proxy test failed: {hide(str(exc))}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# Sponsors command handler
# ---------------------------------------------------------------------------


def _handle_sponsors() -> None:
    from openosint.sponsors import SponsorsValidationError, load_sponsors

    try:
        sponsors = load_sponsors()
    except SponsorsValidationError as exc:
        print(f"[!] sponsors.json error: {exc}", file=sys.stderr)
        sys.exit(1)

    print(_DIVIDER)
    print(" SPONSORS & FEATURED INTEGRATIONS ".center(60, "="))
    print(_DIVIDER)

    tier_order = [
        ("featured", "Featured Integrations"),
        ("integration", "Integrations"),
        ("supporter", "Supporters"),
    ]
    for tier_key, tier_label in tier_order:
        tier_sponsors = [s for s in sponsors if s["tier"] == tier_key]
        if not tier_sponsors:
            continue
        print(f"\n{tier_label}:")
        for s in tier_sponsors:
            tool_note = f"  [tool: {s['tool']}]" if s.get("tool") else ""
            print(f"  • {s['name']}{tool_note}")
            print(f"    {s['tagline']}")
            print(f"    {s['url']}")

    print("\n  Full prospectus: SPONSORSHIP.md")
    print(_DIVIDER)


# ---------------------------------------------------------------------------
# Web server handler
# ---------------------------------------------------------------------------


async def _handle_web(
    host: str = "127.0.0.1",
    port: int = 8080,
    no_browser: bool = False,
    allow_remote: bool = False,
) -> None:
    import threading
    import webbrowser

    from openosint.web_server import serve_async

    def open_browser() -> None:
        display = "localhost" if host in ("0.0.0.0", "") else host
        timer = threading.Timer(1.0, lambda: webbrowser.open(f"http://{display}:{port}"))
        timer.daemon = True
        timer.start()

    await serve_async(
        host=host,
        port=port,
        allow_remote=allow_remote,
        on_started=None if no_browser else open_browser,
    )


# ---------------------------------------------------------------------------
# Config command handler
# ---------------------------------------------------------------------------


def _handle_config(args: argparse.Namespace) -> None:
    from pathlib import Path

    from openosint.config_cli import run_config_import
    from openosint.env import loaded_env_path

    source = Path(args.config_source).expanduser() if args.config_source else loaded_env_path()
    only = [n.strip() for n in args.only.split(",") if n.strip()] if args.only else None
    sys.exit(
        run_config_import(source, only, args.yes, interactive=sys.stdin.isatty() and sys.stdout.isatty())
    )


# ---------------------------------------------------------------------------
# Setup command handler
# ---------------------------------------------------------------------------


def _handle_setup() -> None:
    from openosint.setup_brightdata import run_setup_brightdata

    sys.exit(run_setup_brightdata(interactive=sys.stdin.isatty() and sys.stdout.isatty()))


# ---------------------------------------------------------------------------
# History command handler
# ---------------------------------------------------------------------------


def _handle_history(args: argparse.Namespace) -> None:
    import sys as _sys

    from rich.console import Console as _Console

    from openosint.session_history import (
        clear_sessions,
        display_history_table,
        display_session_detail,
        load_sessions,
    )

    _console = _Console()
    action = getattr(args, "history_action", None)

    if action == "open":
        sessions = load_sessions()
        n = args.n
        if n < 1 or n > len(sessions):
            _console.print(
                f"[bold red]Error:[/] Session {n} not found (total saved: {len(sessions)})"
            )
            _sys.exit(1)
        display_session_detail(sessions[n - 1], n, _console)

    elif action == "clear":
        confirm = input("Delete all session history? [y/N] ").strip().lower()
        if confirm == "y":
            deleted = clear_sessions()
            noun = "file" if deleted == 1 else "files"
            _console.print(f"  [dim]✓ Deleted {deleted} session {noun}.[/]\n")
        else:
            _console.print("  [dim]Aborted.[/]\n")

    else:
        if getattr(args, "history_all", False):
            sessions = load_sessions()
        elif getattr(args, "history_last", None):
            sessions = load_sessions(limit=args.history_last)
        else:
            sessions = load_sessions(limit=10)
        display_history_table(sessions, _console)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


async def _async_main() -> None:
    _outcomes.clear()
    parser = _build_parser()
    args = parser.parse_args()
    _configure_logging(args.verbose)
    remember(*(getattr(args, name, None) for name in ("proxy", "ollama_host", "openai_base_url")))
    if args.allow_active:
        os.environ[ENV_ALLOW_ACTIVE] = "1"
    disabled_tool = _COMMAND_TOOLS.get(args.command or "")
    if disabled_tool and not is_tool_enabled(disabled_tool):
        extra = scrape_also_needed() if disabled_tool == "scrape_url" else ""
        print(humanize(disabled_result(disabled_tool, also_needed=extra)), file=sys.stderr)
        sys.exit(2)

    set_cli_proxy_url(getattr(args, "proxy", None))
    try:
        proxy_url = get_proxy_url()
    except ProxyConfigError as exc:
        print(f"[!] Proxy configuration error: {exc}", file=sys.stderr)
        sys.exit(1)
    if proxy_url:
        print(f"[*] Upstream proxy active: {redact_proxy_url(proxy_url)}", file=sys.stderr)

    # No subcommand or explicit 'shell' → launch REPL.
    # Await directly — run_repl() is a sync wrapper that calls asyncio.run()
    # internally, which raises RuntimeError when called from a running event loop.
    if args.command in (None, "shell"):
        from openosint import providers

        try:
            args.provider = args.provider or providers.from_env() or providers.ANTHROPIC
        except providers.ProviderError as exc:
            print(f"[!] {exc}", file=sys.stderr)
            sys.exit(2)
        address = {"ollama": ("OLLAMA_HOST", "ollama_host"), "openai": ("OPENAI_BASE_URL", "openai_base_url")}.get(args.provider)
        refused = refusal(address[0], getattr(args, address[1], None)) if address else ""
        if refused:
            print(f"[!] {refused}", file=sys.stderr)
            sys.exit(2)
        if getattr(args, "provider", "anthropic") == "ollama":
            ollama_host = getattr(args, "ollama_host", "http://localhost:11434")
            if not _check_ollama_server(ollama_host):
                print(
                    f"[ERROR] Ollama server is not running at {safe_url(ollama_host)}.",
                    file=sys.stderr,
                )
                print(
                    "Make sure Ollama is installed (https://ollama.com) and running:",
                    file=sys.stderr,
                )
                print(
                    "  macOS/Linux:  curl -fsSL https://ollama.com/install.sh | sh",
                    file=sys.stderr,
                )
                print(
                    "  Windows:      https://ollama.com/download/windows",
                    file=sys.stderr,
                )
                print("", file=sys.stderr)
                print("  ollama serve          # start in terminal", file=sys.stderr)
                print("  ollama pull llama3.2  # pull a model first", file=sys.stderr)
                print("", file=sys.stderr)
                print("Then retry:  openosint --provider ollama", file=sys.stderr)
                sys.exit(1)

        from openosint.repl import OpenOSINTRepl

        repl = OpenOSINTRepl(
            api_key=getattr(args, "api_key", None),
            provider=getattr(args, "provider", "anthropic"),
            ollama_model=getattr(args, "ollama_model", "llama3.2"),
            ollama_host=getattr(args, "ollama_host", "http://localhost:11434"),
            openai_base_url=getattr(args, "openai_base_url", "http://localhost:4000/v1"),
            openai_model=getattr(args, "openai_model", "gpt-4o-mini"),
            openai_api_key=getattr(args, "openai_api_key", None),
            is_pdf_disabled=getattr(args, "is_pdf_disabled", False),
        )
        await repl.run()
        return

    is_parallel = getattr(args, "is_parallel", False)
    json_output = getattr(args, "json_output", False)
    is_pdf_disabled = getattr(args, "is_pdf_disabled", False)

    if args.command == "email":
        await _handle_email(
            args.target,
            args.timeout,
            is_parallel=is_parallel,
            json_output=json_output,
            all_services=args.all_services,
        )
    elif args.command == "username":
        await _handle_username(
            args.target, args.timeout, is_parallel=is_parallel, json_output=json_output
        )
    elif args.command == "shodan":
        await _handle_shodan(args.query, args.timeout, json_output=json_output)
    elif args.command == "virustotal":
        await _handle_virustotal(args.target, args.timeout, json_output=json_output)
    elif args.command == "censys":
        await _handle_censys(args.target, args.timeout, json_output=json_output)
    elif args.command == "github":
        await _handle_github(args.query, args.timeout, json_output=json_output)
    elif args.command == "dns":
        await _handle_dns(args.domain, args.timeout, json_output=json_output)
    elif args.command in _KEYLESS_HANDLERS:
        await _handle_keyless(
            args.command,
            getattr(args, "domain", None)
            or getattr(args, "address", None)
            or getattr(args, "query", None)
            or args.target,
            getattr(args, "timeout", 30),
            json_output=json_output,
        )
    elif args.command == "exposure":
        await _handle_exposure(
            args.domain, json_output=json_output, report_path=args.report, lang=args.lang, lookalikes=args.lookalikes, resolver=args.resolver,
            public_only=args.public_only, checks=args.checks,
        )
    elif args.command == "abuseipdb":
        await _handle_abuseipdb(args.ip, args.timeout, json_output=json_output)
    elif args.command == "leakcheck":
        await _handle_leakcheck(args.query, args.search_type, args.limit, args.timeout, json_output=json_output)
    elif args.command == "ip2location":
        await _handle_ip2location(args.ip, args.timeout, json_output=json_output)
    elif args.command == "search-dorks-live":
        await _handle_dorks_live(
            args.target,
            max_dorks=getattr(args, "max_dorks", 5),
            timeout=args.timeout,
            json_output=json_output,
        )
    elif args.command == "scrape":
        await _handle_scrape(args.url, timeout=args.timeout, json_output=json_output)
    elif args.command == "footprint":
        await _handle_footprint(
            args.target,
            max_queries=getattr(args, "max_queries", 3),
            timeout=args.timeout,
            json_output=json_output,
        )
    elif args.command == "playbook":
        await _handle_playbook(args.recipe, args.target, is_pdf_disabled)
    elif args.command == "multi":
        await _handle_multi(
            args.targets,
            provider=args.provider,
            agent_options={
                "api_key": args.api_key,
                "ollama_model": args.ollama_model,
                "ollama_host": args.ollama_host,
                "openai_base_url": args.openai_base_url,
                "openai_model": args.openai_model,
                "openai_api_key": args.openai_api_key,
            },
            is_pdf_disabled=is_pdf_disabled,
        )
    elif args.command == "web":
        await _handle_web(
            host=getattr(args, "host", "127.0.0.1"),
            port=getattr(args, "port", 8080),
            no_browser=getattr(args, "no_browser", False),
            allow_remote=getattr(args, "allow_remote", False),
        )
    elif args.command == "history":
        _handle_history(args)
    elif args.command == "config":
        _handle_config(args)
    elif args.command == "setup":
        _handle_setup()
    elif args.command == "sponsors":
        _handle_sponsors()
    elif args.command == "proxy-test":
        _handle_proxy_test()
    else:
        parser.print_help()
        sys.exit(1)

    if not json_output:
        _print_board_invite(getattr(args, "provider", None), getattr(args, "openai_base_url", None))
    if _outcomes and all(outcome is Outcome.NOT_CHECKED for outcome in _outcomes):
        sys.exit(1)  # no check completed: a script must be able to tell this from "nothing found"


def main() -> None:
    """Synchronous entry point registered in pyproject.toml."""
    try:
        asyncio.run(_async_main())
    except KeyboardInterrupt:
        print("\n[!] Interrupted.", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"[!] Fatal: {hide(str(exc))}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
