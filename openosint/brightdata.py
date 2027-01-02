"""
Bright Data referral links for every OpenOSINT placement, in one place.

Scheme: ``?sid1=<surface>&sid2=<moment>[&sid3=<tool>]`` plus the same values as
``utm_source=openosint&utm_medium&utm_campaign[&utm_content]``. PartnerStack reports the SubIDs
(``sid1..3``); the UTMs are kept for Bright Data's side.

Destination: :data:`PLACEMENTS` below, one base URL per placement. It is the only place to edit when a
link changes; then run ``python scripts/build_site.py``, which rebuilds the site and rewrites the links in
``README.md``, ``llms.txt`` and ``.env.example``.

* surface (``utm_medium``): where the link is shown. In-product surfaces are set once at
  startup by the entry point: ``cli`` (default), ``mcp``, ``webui`` (loopback web UI),
  and ``webui-remote`` (a network-exposed web UI).
* moment (``utm_campaign``): setup, quota, blocked or docs.
* ``OPENOSINT_NO_REFERRAL_LINKS=1`` swaps every in-product link for a plain
  ``https://brightdata.com`` and drops the commission wording; instructions stay.

Any text that shows a referral link must also show :func:`disclosure` (or the page-level
equivalent). ``tests/test_brightdata_links.py`` enforces that for the shipped files.
"""

from __future__ import annotations

import datetime
import os
import re
import shlex
from urllib.parse import urlencode

from openosint import investigation_only

_SIGNUP = "https://get.brightdata.com/openosint-signup"

# One base URL per placement: (surface, tool). (surface, None) is that surface's link for any tool
# without an entry of its own. The SubIDs and UTMs are added to whatever URL is set here.
PLACEMENTS: dict[tuple[str, str | None], str] = {
    # README.md: the Quickstart's optional live-search step. The tool table links to the docs page.
    ("readme", None): _SIGNUP,
    # llms.txt: its own sid1, so crawler and agent fetches are not counted as docs clicks.
    ("llms", None): _SIGNUP,
    # openosint.tech docs pages: Bright Data, CLI, Configuration, Troubleshooting. /tools/ links to
    # the Bright Data docs page instead.
    ("docs", None): _SIGNUP,
    # .env.example.
    ("env-example", None): _SIGNUP,
    # Tool output: missing-key messages, the `dorks` hint, the setup command, web UI Settings.
    ("cli", None): _SIGNUP,
    ("mcp", None): _SIGNUP,
    ("webui", None): _SIGNUP,
    ("webui-remote", None): _SIGNUP,
}
_PLAIN = "https://brightdata.com"

# Dashboard pages for people who already have an account (no referral link on these).
TOKEN_URL = "https://brightdata.com/cp/setting/users"
# The billing page Bright Data's own client_10020 message links: adding funds and checking credits.
BILLING_URL = "https://brightdata.com/cp/setting/billing"
# Control panel: "Create an API" adds a zone; the zones page lists and manages existing ones.
ZONE_CREATE_URL = "https://brightdata.com/cp/web_access/new"
ZONES_URL = "https://brightdata.com/cp/zones"
# Verification (KYC): without it an account can only create ISP and Datacenter zones (confirmed).
KYC_URL = "https://brightdata.com/cp/kyc"

# The guided setup as most people can run it: the README installs with uv, so `openosint` alone
# is often not on PATH.
SETUP_COMMAND = "uvx openosint setup brightdata"

OPT_OUT_ENV = "OPENOSINT_NO_REFERRAL_LINKS"
_TRUTHY = frozenset({"1", "true", "yes", "on"})

SURFACES = ("readme", "docs", "llms", "cli", "mcp", "webui", "webui-remote", "env-example")
CAMPAIGNS = ("setup", "quota", "blocked", "docs")

REFERRAL_DISCLOSURE = "OpenOSINT earns a referral commission if you sign up through this link."

# Affiliate promo code, shown next to every referral link until it expires. Edit here to change it,
# or set PROMO_CODE = "" to remove it everywhere; then run `python scripts/build_site.py`.
# Terms from Bright Data: first payment (pay-as-you-go) or first subscription only.
PROMO_CODE = "openosintbd"
PROMO_LAST_DAY = datetime.date(2027, 3, 13)  # inclusive; the code itself dies 2027-03-14 16:24
PROMO_TEXT = (
    f"Promo code {PROMO_CODE}: 30% off your first SERP API / Web Unlocker payment, "
    f"until {PROMO_LAST_DAY.isoformat()}."
)
# Where to enter it (attribution needs it). Only on the Bright Data docs page, in `setup brightdata` and
# in add_funds_hint().
PROMO_HOW_TO = "Enter it in your Bright Data dashboard under Billing → Apply a promo code."
# The promo sentence as it appears in published files, so the site build can rewrite or remove it.
# PROMO_TEXT must keep this shape: "Promo code <code>: <text without a full stop>."
PROMO_RE = re.compile(r" ?Promo code \S+: [^.\n]*\.")
# The disclosure where the code appears without a referral link ("through this link" would be wrong).
# PROMO_DOCS_URL says the code and the deposit match can be used together.
PROMO_DOCS_URL = "https://docs.brightdata.com/general/account/billing-and-pricing/promo-codes"
PROMO_CODE_DISCLOSURE = (
    "It can be combined with the deposit match; OpenOSINT earns a referral commission if you use it."
)

# Bright Data's first-deposit match, with every figure. Source: DEPOSIT_MATCH_URL (read 2027-01-02).
# Edit here to change it, or set it to "" to remove add_funds_hint() everywhere; then run
# `python scripts/build_site.py`.
DEPOSIT_MATCH_URL = "https://docs.brightdata.com/general/account/billing-and-pricing"
DEPOSIT_MATCH_TEXT = (
    "Bright Data's docs say it matches your first deposit dollar-for-dollar, up to $500, in credits to "
    "use within 90 days; keeping them needs at least $5 of usage a month."
)

# Static catalogs (settings, web tool metadata) hold these; resolve() fills them at use time,
# so the link reflects the surface and opt-out of the running process, not of import time.
LINK_PLACEHOLDER = "{brightdata-referral}"
DISCLOSURE_PLACEHOLDER = "{brightdata-disclosure}"
# The disclosure without the promo: for fields shown next to the API key's, so the promo shows once.
DISCLOSURE_ONLY_PLACEHOLDER = "{brightdata-disclosure-only}"

# Set once by the entry point (see set_surface). Process-wide on purpose: one process serves one surface.
_surface = "cli"


def set_surface(surface: str) -> None:
    """Record which surface this process serves (``cli`` is the default)."""
    global _surface
    if surface not in SURFACES:
        raise ValueError(f"unknown surface {surface!r}; expected one of {SURFACES}")
    _surface = surface


def current_surface() -> str:
    return _surface


def links_enabled() -> bool:
    if investigation_only.is_on():
        return False
    return os.environ.get(OPT_OUT_ENV, "").strip().lower() not in _TRUTHY


def _base(medium: str, content: str | None) -> str:
    base = PLACEMENTS.get((medium, content)) or PLACEMENTS.get((medium, None))
    if not base:
        raise ValueError(f"no Bright Data link in PLACEMENTS for ({medium!r}, {content!r})")
    return base


def _build(medium: str, campaign: str, content: str | None) -> str:
    if medium not in SURFACES:
        raise ValueError(f"unknown surface {medium!r}; expected one of {SURFACES}")
    if campaign not in CAMPAIGNS:
        raise ValueError(f"unknown campaign {campaign!r}; expected one of {CAMPAIGNS}")
    base = _base(medium, content)
    params = {"sid1": medium, "sid2": campaign}
    if content:
        params["sid3"] = content
    params |= {"utm_source": "openosint", "utm_medium": medium, "utm_campaign": campaign}
    if content:
        params["utm_content"] = content
    return f"{base}?{urlencode(params)}"


def referral_link(campaign: str = "setup", *, content: str | None = None) -> str:
    """The link for an in-product message; plain brightdata.com when the user opted out."""
    tracked = _build(_surface, campaign, content)  # also validates the arguments
    return tracked if links_enabled() else _PLAIN


def static_link(medium: str, campaign: str, content: str | None = None) -> str:
    """A link for a published file (site, README). Ignores the runtime surface and opt-out."""
    return _build(medium, campaign, content)


def promo(today: datetime.date | None = None) -> str:
    """The promo sentence, or "" once it expired or when no code is set."""
    if not PROMO_CODE or (today or datetime.date.today()) > PROMO_LAST_DAY:
        return ""
    return PROMO_TEXT


def promo_how_to(today: datetime.date | None = None) -> str:
    """Where to enter the code, or "" whenever :func:`promo` is off."""
    return PROMO_HOW_TO if promo(today) else ""


def add_funds_hint(today: datetime.date | None = None, *, published: bool = False) -> str:
    """What makes adding funds cheaper: the deposit match and, while it runs, the promo code.

    Referral links off: the deposit match alone. Investigation-only: "", that mode carries no offers.
    ``published`` is for the site build, which ignores both settings like :func:`static_link`.
    """
    if not DEPOSIT_MATCH_TEXT or (investigation_only.is_on() and not published):
        return ""
    if not promo(today) or not (published or links_enabled()):
        return DEPOSIT_MATCH_TEXT
    return f"{DEPOSIT_MATCH_TEXT} {promo(today)} {promo_how_to(today)} {PROMO_CODE_DISCLOSURE}"


def disclosure() -> str:
    """The disclosure (plus the promo while it runs), or "" when links are off.

    ponytail: the promo rides on the disclosure because both must sit next to every referral link.
    """
    if not links_enabled():
        return ""
    return f"{REFERRAL_DISCLOSURE} {promo()}".strip()


def disclosure_suffix() -> str:
    """`` (disclosure)`` to append after an in-line link, or "" when links are off."""
    text = disclosure()
    return f" ({text})" if text else ""


def resolve_static(text: str, medium: str = "docs", campaign: str = "setup") -> str:
    """Like :func:`resolve` for a published page: always tracked and disclosed, never opted out."""
    link = static_link(medium, campaign)
    return (
        text.replace(LINK_PLACEHOLDER, link)
        .replace(DISCLOSURE_PLACEHOLDER, REFERRAL_DISCLOSURE)
        .replace(DISCLOSURE_ONLY_PLACEHOLDER, REFERRAL_DISCLOSURE)
        .strip()
    )


def resolve(text: str) -> str:
    """Fill the link and disclosure placeholders in catalog text for the running process."""
    only = REFERRAL_DISCLOSURE if links_enabled() else ""
    filled = (
        text.replace(LINK_PLACEHOLDER, referral_link())
        .replace(DISCLOSURE_PLACEHOLDER, disclosure())
        .replace(DISCLOSURE_ONLY_PLACEHOLDER, only)
    )
    return filled.replace(" ()", "").strip()  # "(…)" around a disclosure that opt-out removed


_ZONE_STEPS = {
    "BRIGHTDATA_SERP_ZONE": (
        f"Create a SERP API zone in your dashboard ({ZONE_CREATE_URL}); its name goes in "
        "BRIGHTDATA_SERP_ZONE."
    ),
    "BRIGHTDATA_UNLOCKER_ZONE": (
        f"Create a Web Unlocker zone in your dashboard ({ZONE_CREATE_URL}); its name goes in "
        "BRIGHTDATA_UNLOCKER_ZONE."
    ),
}


def setup_steps(missing: list[str], *, guided_hint: bool = True) -> list[str]:
    """Numbered dashboard steps for exactly the Bright Data settings still missing.

    ``guided_hint`` adds a closing line pointing at :data:`SETUP_COMMAND`.
    """
    if not any(name.startswith("BRIGHTDATA") for name in missing):
        return []
    steps = []
    if "BRIGHTDATA_API_KEY" in missing:
        steps.append("Sign up or log in (link above).")
        steps.append(f"Copy your API token from {TOKEN_URL}; it goes in BRIGHTDATA_API_KEY.")
    steps.extend(text for name, text in _ZONE_STEPS.items() if name in missing)
    heading = "Set up Bright Data" + (
        " (the free tier needs no credit card):" if "BRIGHTDATA_API_KEY" in missing else ":"
    )
    lines = [heading] + [f"  {i}. {step}" for i, step in enumerate(steps, start=1)]
    if guided_hint:
        lines.append(
            f"  Or run `{SETUP_COMMAND}` for a guided setup (it asks before doing anything)."
        )
    return lines


def dorks_hint(target: str, *, configured: bool) -> str:
    """One line after the keyless ``dorks`` output: how to get these results live.

    With Bright Data already set up it only names the live command; otherwise it carries the
    signup link (``sid3=dorks``) and its disclosure, or a plain link with the opt-out.
    """
    if configured:
        return (
            f"Run these live: uvx openosint search-dorks-live {shlex.quote(target)} "
            "(sends the target to Bright Data)."
        )
    return (
        f"Live Google results for these dorks: `{SETUP_COMMAND}` (Bright Data SERP API, free tier; "
        f"sends the target to Bright Data). Sign up: {referral_link('setup', content='dorks')}"
        f"{disclosure_suffix()}"
    )
