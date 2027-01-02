"""Bright Data referral links: one UTM scheme, an opt-out, and a disclosure wherever a link appears."""

from __future__ import annotations

import datetime
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from openosint import brightdata
from openosint.settings_catalog import missing_keys_message, public_catalog

ROOT = Path(__file__).resolve().parent.parent
REFERRAL_IDS = {"signup": "openosint-signup"}
PRODUCT_PAGE_IDS = ("jx2wfi", "openosint-unlocker")  # retired: tool rows link to /docs/bright-data/
RETIRED_IDS = (*PRODUCT_PAGE_IDS, "984ni58s2oad")  # the last one: the old default program link
REFERRAL_ID = REFERRAL_IDS["signup"]
REFERRAL_URL_RE = re.compile(r"https://get\.brightdata\.com/[A-Za-z0-9_-]+[^\s)\"'<>`]*")


@pytest.fixture(autouse=True)
def _default_surface(monkeypatch):
    monkeypatch.delenv(brightdata.OPT_OUT_ENV, raising=False)
    monkeypatch.setattr(brightdata, "_surface", "cli")


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


class TestReferralLink:
    def test_default_link_follows_the_scheme(self):
        url = brightdata.referral_link()

        assert url.startswith(f"https://get.brightdata.com/{REFERRAL_ID}?")
        assert _query(url) == {
            "sid1": "cli",
            "sid2": "setup",
            "utm_source": "openosint",
            "utm_medium": "cli",
            "utm_campaign": "setup",
        }

    def test_content_is_added_as_utm_and_sid3(self):
        query = _query(brightdata.referral_link("setup", content="scrape_url"))

        assert query["utm_content"] == query["sid3"] == "scrape_url"

    @pytest.mark.parametrize(
        ("medium", "content", "dest"),
        [
            ("readme", None, "signup"),
            ("llms", "search_dorks_live", "signup"),
            ("docs", "search_dorks_live", "signup"),
            ("docs", None, "signup"),
            ("env-example", None, "signup"),
            ("cli", None, "signup"),
            ("cli", "scrape_url", "signup"),  # no entry of its own: the surface's default
        ],
    )
    def test_each_placement_routes_to_todays_link(self, medium, content, dest):
        url = brightdata.static_link(medium, "setup", content)

        assert url.startswith(f"https://get.brightdata.com/{REFERRAL_IDS[dest]}?")

    @pytest.mark.parametrize("surface", ["cli", "mcp", "webui", "webui-remote"])
    def test_every_in_product_surface_has_a_link(self, surface):
        brightdata.set_surface(surface)

        assert brightdata.referral_link().startswith("https://get.brightdata.com/")

    def test_a_placement_missing_from_the_table_is_rejected(self, monkeypatch):
        monkeypatch.delitem(brightdata.PLACEMENTS, ("env-example", None))
        with pytest.raises(ValueError, match="PLACEMENTS"):
            brightdata.static_link("env-example", "setup")

    def test_changing_one_placement_changes_only_that_link(self, monkeypatch):
        monkeypatch.setitem(brightdata.PLACEMENTS, ("mcp", None), "https://get.brightdata.com/mcp-page")

        assert brightdata.static_link("mcp", "setup").startswith("https://get.brightdata.com/mcp-page?")
        assert REFERRAL_IDS["signup"] in brightdata.static_link("cli", "setup")

    @pytest.mark.parametrize("surface", brightdata.SURFACES)
    def test_medium_follows_the_surface_set_at_startup(self, surface):
        brightdata.set_surface(surface)

        url = brightdata.referral_link(content="scrape_url")  # every surface has a link for it

        assert _query(url)["utm_medium"] == surface
        assert brightdata.current_surface() == surface

    def test_unknown_surface_or_campaign_is_rejected(self):
        with pytest.raises(ValueError, match="surface"):
            brightdata.set_surface("twitter")
        with pytest.raises(ValueError, match="campaign"):
            brightdata.referral_link("sale")

    @pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
    def test_opt_out_returns_a_plain_link_without_tracking(self, monkeypatch, value):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, value)

        assert brightdata.referral_link("setup", content="scrape_url") == "https://brightdata.com"
        assert brightdata.disclosure() == ""
        assert brightdata.disclosure_suffix() == ""

    @pytest.mark.parametrize("value", ["", "0", "false", "no"])
    def test_other_values_leave_links_on(self, monkeypatch, value):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, value)

        assert REFERRAL_ID in brightdata.referral_link()
        assert "commission" in brightdata.disclosure()

    def test_static_link_ignores_surface_and_opt_out(self, monkeypatch):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")
        brightdata.set_surface("mcp")

        url = brightdata.static_link("docs", "docs", content="search_footprint")

        assert _query(url) == {
            "sid1": "docs",
            "sid2": "docs",
            "sid3": "search_footprint",
            "utm_source": "openosint",
            "utm_medium": "docs",
            "utm_campaign": "docs",
            "utm_content": "search_footprint",
        }

    def test_resolve_fills_placeholders_and_drops_the_disclosure_on_opt_out(self, monkeypatch):
        text = f"Get one: {brightdata.LINK_PLACEHOLDER} - free tier. {brightdata.DISCLOSURE_PLACEHOLDER}"

        assert REFERRAL_IDS["signup"] in brightdata.resolve(text)
        assert "commission" in brightdata.resolve(text)
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")
        assert brightdata.resolve(text).startswith("Get one: https://brightdata.com - free tier.")
        assert "commission" not in brightdata.resolve(text)


class TestInProductMessages:
    def test_missing_key_message_uses_the_current_surface_and_discloses(self):
        brightdata.set_surface("mcp")

        message = missing_keys_message(
            "scrape_url", ["BRIGHTDATA_API_KEY", "BRIGHTDATA_UNLOCKER_ZONE"]
        )

        assert "utm_medium=mcp" in message and "sid1=mcp" in message
        assert "utm_source=openosint" in message
        assert REFERRAL_IDS["signup"] in message
        assert "commission" in message

    def test_opt_out_removes_tracking_and_the_commission_claim_but_keeps_the_instructions(
        self, monkeypatch
    ):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")

        message = missing_keys_message(
            "scrape_url", ["BRIGHTDATA_API_KEY", "BRIGHTDATA_UNLOCKER_ZONE"]
        )

        assert "get.brightdata.com" not in message and "utm_" not in message
        assert "sid1" not in message and "commission" not in message
        assert "BRIGHTDATA_API_KEY" in message and "Get one: https://brightdata.com" in message

    def test_web_catalog_resolves_links_and_notes(self, monkeypatch):
        brightdata.set_surface("webui")
        entry = next(e for e in public_catalog() if e["key"] == "BRIGHTDATA_SERP_ZONE")
        assert "sid1=webui" in entry["url"] and "commission" in entry["note"]

        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")
        entry = next(e for e in public_catalog() if e["key"] == "BRIGHTDATA_API_KEY")
        assert entry["url"] == "https://brightdata.com" and "commission" not in entry["note"]

    def test_invalid_key_errors_point_at_the_token_page_not_the_referral_link(self, monkeypatch):
        """The user already has an account: a signup link there would only be a sales push."""
        from openosint.brightdata_response import TOKEN_URL
        from openosint.tools import scrape_url, search_footprint

        class Resp:
            status_code = 401
            text = "Invalid token"
            headers: dict = {}

        monkeypatch.setattr(scrape_url.requests, "post", lambda *a, **k: Resp())
        monkeypatch.setattr(search_footprint.requests, "post", lambda *a, **k: Resp())

        for call in (
            lambda: scrape_url._fetch_unlocker("https://e.com", "k", "z", 5),
            lambda: search_footprint._fetch_serp("https://e.com", "k", "z", 5),
        ):
            with pytest.raises(Exception) as err:
                call()
            message = str(err.value)
            assert TOKEN_URL in message
            assert "get.brightdata.com" not in message and "commission" not in message


class TestEntryPointsSetTheSurface:
    def test_mcp_main_sets_mcp(self, monkeypatch):
        from openosint import mcp_server

        async def _noop():
            return None

        monkeypatch.setattr(mcp_server, "_serve", _noop)
        mcp_server.main([])

        assert brightdata.current_surface() == "mcp"

    @pytest.mark.parametrize(
        ("host", "allowed_hosts", "force_demo", "surface"),
        [
            ("127.0.0.1", "", False, "webui"),
            ("127.0.0.1", "", True, "webui"),  # rehearsing demo restrictions locally is still local
            ("0.0.0.0", "", False, "webui-remote"),  # any other network-exposed server
            ("0.0.0.0", "intranet.example.com", False, "webui-remote"),
            ("127.0.0.1", "intranet.example.com", False, "webui"),
        ],
    )
    def test_web_app_sets_webui_or_webui_remote(
        self, monkeypatch, host, allowed_hosts, force_demo, surface
    ):
        from openosint import web_server

        monkeypatch.setenv("OPENOSINT_ALLOWED_HOSTS", allowed_hosts)
        monkeypatch.setenv("OPENOSINT_DEMO_MODE", "1" if force_demo else "")
        web_server.create_app(host=host)

        assert brightdata.current_surface() == surface

    def test_an_undetermined_bind_address_is_remote_not_local(self, monkeypatch):
        from openosint import web_server

        monkeypatch.setenv("OPENOSINT_ALLOWED_HOSTS", "")
        web_server.create_app(host=None)

        assert brightdata.current_surface() == "webui-remote"


class TestHandWrittenFilesFollowTheTable:
    """README.md, llms.txt and .env.example are rewritten from PLACEMENTS by scripts/build_site.py."""

    def _build_site(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("build_site", ROOT / "scripts" / "build_site.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_the_committed_files_match_the_table(self):
        build_site = self._build_site()

        for name, text in build_site.root_files().items():
            assert (ROOT / name).read_text(encoding="utf-8") == text, (
                f"{name} is out of date: run python scripts/build_site.py"
            )

    def test_a_new_placement_url_is_written_into_the_readme(self, monkeypatch):
        build_site = self._build_site()
        monkeypatch.setitem(brightdata.PLACEMENTS, ("readme", None), "https://get.brightdata.com/new-signup")

        files = build_site.root_files()

        assert "https://get.brightdata.com/new-signup?sid1=readme&sid2=setup" in files["README.md"]
        assert "openosint-signup?sid1=readme" not in files["README.md"]
        assert "openosint-signup?sid1=llms" in files["llms.txt"]  # other placements unchanged


class TestRepositoryFiles:
    """Every shipped file that carries the referral link follows the scheme and discloses it."""

    def _files(self):
        paths = [ROOT / "README.md", ROOT / ".env.example", ROOT / "llms.txt"]
        paths += sorted((ROOT / "site" / "content").rglob("*.*"))
        paths += sorted((ROOT / "docs").rglob("*.html")) + [ROOT / "docs" / "llms.txt"]
        return [p for p in paths if p.is_file() and "get.brightdata.com" in p.read_text(encoding="utf-8")]

    def test_the_known_placements_are_found(self):
        names = {p.relative_to(ROOT).as_posix() for p in self._files()}

        assert {"README.md", ".env.example", "llms.txt", "docs/docs/bright-data/index.html"} <= names

    def test_every_link_uses_the_scheme(self):
        for path in self._files():
            for raw in REFERRAL_URL_RE.findall(path.read_text(encoding="utf-8")):
                query = _query(raw.replace("&amp;", "&"))
                where = f"{path.relative_to(ROOT)}: {raw}"
                assert urlsplit(raw).path.lstrip("/") in REFERRAL_IDS.values(), where
                assert query.get("sid1") == query.get("utm_medium"), where
                assert query.get("sid2") == query.get("utm_campaign"), where
                assert query.get("utm_source") == "openosint", where
                assert query.get("utm_medium") in brightdata.SURFACES, where
                assert query.get("utm_campaign") in brightdata.CAMPAIGNS, where

    def test_every_file_with_a_link_discloses_it(self):
        for path in self._files():
            text = path.read_text(encoding="utf-8").lower()
            assert "commission" in text or "affiliate" in text, (
                f"{path.relative_to(ROOT)} has no disclosure"
            )

    def test_llms_txt_discloses_next_to_its_link(self):
        line = next(
            line for line in (ROOT / "llms.txt").read_text(encoding="utf-8").splitlines()
            if "get.brightdata.com" in line
        )
        assert "sid1=llms" in line and "commission" in line

    def test_no_shipped_file_links_to_a_product_page(self):
        for path in self._files():
            text = path.read_text(encoding="utf-8")
            for retired in PRODUCT_PAGE_IDS:
                assert f"get.brightdata.com/{retired}" not in text, path.relative_to(ROOT)

    def test_no_tracked_file_contains_a_retired_id(self):
        """Covers what the site check and the tests above do not: docs/*.md, actors/, skills/, CHANGELOG.md."""
        if not (ROOT / ".git").exists() or not shutil.which("git"):
            pytest.skip("needs a git checkout to list the tracked files")
        this_file = Path(__file__).resolve().relative_to(ROOT).as_posix()
        patterns = [arg for retired in RETIRED_IDS for arg in ("-e", retired)]

        found = subprocess.run(
            ["git", "grep", "-l", "-F", *patterns, "--", ".", f":(exclude){this_file}"],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )

        assert found.returncode in (0, 1), found.stderr  # 1 = no match; anything else is a git error
        assert found.stdout.splitlines() == [], "retired Bright Data link: use openosint-signup"

    def test_tool_rows_link_to_the_setup_page(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        tools_page = (ROOT / "docs" / "tools" / "index.html").read_text(encoding="utf-8")
        for tool in ("search_dorks_live", "search_footprint", "scrape_url"):
            row = next(line for line in readme.splitlines() if line.startswith(f"| [`{tool}`]"))
            assert "(https://openosint.tech/docs/bright-data/)" in row and "¹" not in row
        assert "get.brightdata.com" not in tools_page
        assert tools_page.count('href="/docs/bright-data/"') >= 6  # three rows, three detail sections

    def test_the_bright_data_page_opens_with_the_tracked_signup_link(self):
        page = (ROOT / "site" / "content" / "docs" / "bright-data.md").read_text(encoding="utf-8")
        intro = next(line for line in page.splitlines() if line.startswith("Three OpenOSINT tools"))
        assert "%%BRIGHTDATA_LINK_DOCS%%" in intro and "https://brightdata.com)" not in intro
        assert "The Bright Data links on this page are referral links" in page

    def test_the_stale_web_unlocker_sample_is_gone(self):
        page = (ROOT / "site" / "content" / "partials" / "tools-detail.html").read_text(
            encoding="utf-8"
        )

        assert "Remote status" not in page
        assert "[Web Unlocker] URL: https://example.com" in page


class TestPromoCode:
    """One promo, defined in brightdata.py, next to every referral link until its last day."""

    def test_promo_runs_through_its_last_day_then_stops(self):
        last = brightdata.PROMO_LAST_DAY

        assert last == datetime.date(2027, 3, 13)  # the code itself dies 2027-03-14 at 16:24

        assert brightdata.promo(last) == brightdata.PROMO_TEXT
        assert brightdata.promo(last + datetime.timedelta(days=1)) == ""

    def test_promo_text_states_only_the_agreed_terms(self):
        assert brightdata.PROMO_TEXT == (
            "Promo code openosintbd: 30% off your first SERP API / Web Unlocker payment, until 2027-03-13."
        )
        assert brightdata.PROMO_RE.fullmatch(brightdata.PROMO_TEXT)  # the build can find and rewrite it

    def test_an_empty_code_removes_it(self, monkeypatch):
        monkeypatch.setattr(brightdata, "PROMO_CODE", "")

        assert brightdata.promo() == ""
        assert brightdata.disclosure() == brightdata.REFERRAL_DISCLOSURE

    def test_in_product_messages_carry_it_next_to_the_link(self, monkeypatch):
        monkeypatch.setattr(brightdata, "promo", lambda today=None: brightdata.PROMO_TEXT)

        message = missing_keys_message("scrape_url", ["BRIGHTDATA_API_KEY", "BRIGHTDATA_UNLOCKER_ZONE"])
        hint = brightdata.dorks_hint("example.com", configured=False)

        for text in (message, hint, brightdata.disclosure()):
            assert "openosintbd" in text

    def test_expired_promo_leaves_the_disclosure_alone(self, monkeypatch):
        monkeypatch.setattr(brightdata, "promo", lambda today=None: "")

        assert brightdata.disclosure() == brightdata.REFERRAL_DISCLOSURE
        assert "openosintbd" not in brightdata.dorks_hint("example.com", configured=False)

    def test_opt_out_drops_it(self, monkeypatch):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")

        assert brightdata.disclosure() == ""
        assert "openosintbd" not in missing_keys_message("scrape_url", ["BRIGHTDATA_API_KEY"])

    def test_the_build_rewrites_or_drops_the_sentence(self, monkeypatch):
        build_site = TestHandWrittenFilesFollowTheTable()._build_site()
        text = "Sign up. Promo code oldcode: 10% off something, until 2020-01-01. Next."

        monkeypatch.setattr(brightdata, "promo", lambda today=None: brightdata.PROMO_TEXT)
        assert build_site.with_current_promo(text) == f"Sign up. {brightdata.PROMO_TEXT} Next."
        monkeypatch.setattr(brightdata, "promo", lambda today=None: "")
        assert build_site.with_current_promo(text) == "Sign up. Next."

    def test_shipped_files_show_it_only_while_it_runs(self):
        files = TestRepositoryFiles()._files()
        running = bool(brightdata.promo())

        for path in files:
            assert ("openosintbd" in path.read_text(encoding="utf-8")) == running, path.relative_to(ROOT)

    def test_how_to_goes_with_the_promo(self, monkeypatch):
        last = brightdata.PROMO_LAST_DAY

        assert brightdata.promo_how_to(last) == (
            "Enter it in your Bright Data dashboard under Billing → Apply a promo code."
        )
        assert brightdata.promo_how_to(last + datetime.timedelta(days=1)) == ""
        monkeypatch.setattr(brightdata, "PROMO_CODE", "")
        assert brightdata.promo_how_to(last) == ""

    def test_how_to_is_only_on_the_bright_data_page(self):
        how_to = "Apply a promo code"
        running = bool(brightdata.promo())
        page = (ROOT / "docs" / "docs" / "bright-data" / "index.html").read_text(encoding="utf-8")

        assert page.count(how_to) == (3 if running else 0)  # Referral links, step 1, limits
        for path in TestRepositoryFiles()._files():
            if path.parent.name != "bright-data":
                assert how_to not in path.read_text(encoding="utf-8"), path.relative_to(ROOT)
        message = missing_keys_message("scrape_url", ["BRIGHTDATA_API_KEY", "BRIGHTDATA_UNLOCKER_ZONE"])
        assert how_to not in message and how_to not in brightdata.dorks_hint("x.com", configured=False)

    def test_add_funds_hint_expires_with_the_promo_and_keeps_the_deposit_match(self):
        last = brightdata.PROMO_LAST_DAY

        hint = brightdata.add_funds_hint(last)
        assert brightdata.PROMO_TEXT in hint and "commission" in hint
        assert brightdata.add_funds_hint(last + datetime.timedelta(days=1)) == brightdata.DEPOSIT_MATCH_TEXT

    def test_an_empty_deposit_match_removes_the_whole_hint(self, monkeypatch):
        monkeypatch.setattr(brightdata, "DEPOSIT_MATCH_TEXT", "")

        assert brightdata.add_funds_hint(brightdata.PROMO_LAST_DAY) == ""

    @pytest.mark.parametrize("env", [brightdata.OPT_OUT_ENV, "OPENOSINT_INVESTIGATION_ONLY"])
    def test_the_published_hint_ignores_the_builders_environment(self, monkeypatch, env):
        last = brightdata.PROMO_LAST_DAY
        expected = brightdata.add_funds_hint(last)
        monkeypatch.setenv(env, "1")

        assert brightdata.add_funds_hint(last, published=True) == expected
        assert brightdata.add_funds_hint(last) != expected

    def test_web_settings_show_the_promo_once_and_the_disclosure_on_every_field(self, monkeypatch):
        monkeypatch.setattr(brightdata, "promo", lambda today=None: brightdata.PROMO_TEXT)
        brightdata.set_surface("webui")

        notes = {e["key"]: e["note"] for e in public_catalog() if e["key"].startswith("BRIGHTDATA")}

        assert set(notes) == {"BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE", "BRIGHTDATA_UNLOCKER_ZONE"}
        assert all("commission" in note for note in notes.values())
        assert [k for k, note in notes.items() if "openosintbd" in note] == ["BRIGHTDATA_API_KEY"]

    def test_the_missing_key_line_keeps_the_promo_whatever_the_key_order(self, monkeypatch):
        monkeypatch.setattr(brightdata, "promo", lambda today=None: brightdata.PROMO_TEXT)

        message = missing_keys_message("search_dorks_live", ["BRIGHTDATA_SERP_ZONE", "BRIGHTDATA_API_KEY"])

        get_one = next(line for line in message.splitlines() if line.startswith("Get one:"))
        assert "openosintbd" in get_one and "commission" in get_one
