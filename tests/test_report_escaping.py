"""Text from outside (a target, a page title, a WHOIS value) stays text in every report file."""

import http.server
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from markdown_it import MarkdownIt

from openosint import multi_target
from openosint.markdown_text import code, inline
from openosint.pdf_report import generate_pdf_report
from openosint.playbooks import runner
from openosint.playbooks.loader import load_recipe
from openosint.playbooks.runner import StepState

IMAGE_MARK = b"/Subtype /Image"
HOSTILE = 'x`|<img src="http://h.example/a.png">![a](http://h.example/b.png)[c](http://h.example/c)'


@pytest.fixture
def picture(tmp_path):
    from PIL import Image

    path = tmp_path / "private.png"
    Image.new("RGB", (8, 8), "red").save(path)
    return path


@pytest.fixture
def web_hits():
    """A server on this computer that records every request it gets. reportlab 4 fetches an <img> URL; 5 refuses it."""
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_error(404)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}/a.png", paths=hits)
    server.shutdown()
    server.server_close()


async def _pdf(tmp_path, text):
    md_path = tmp_path / "r.md"
    md_path.write_text(text, encoding="utf-8")
    return await generate_pdf_report(md_path)


@pytest.mark.parametrize("prefix", ["# ", "## ", "### ", "", "[+] ", "```\n"])
class TestPdfLines:
    async def test_local_image_is_not_embedded(self, tmp_path, picture, prefix):
        pdf = await _pdf(tmp_path, f'{prefix}a<img src="{picture}" width="8" height="8"/>')
        assert pdf is not None
        assert IMAGE_MARK not in pdf.read_bytes()

    async def test_url_is_not_requested(self, tmp_path, web_hits, prefix):
        pdf = await _pdf(tmp_path, f'{prefix}a<img src="{web_hits.url}" width="8" height="8"/>')
        assert web_hits.paths == []
        assert pdf is not None

    @pytest.mark.parametrize("text", ["a</b><font", "<para><para>", "a & b < c", '<img src="/no/such/file.png"/>'])
    async def test_markup_does_not_stop_the_pdf(self, tmp_path, prefix, text):
        assert await _pdf(tmp_path, prefix + text) is not None


async def test_playbook_target_cannot_put_an_image_in_the_pdf(tmp_path, picture):
    tools = {name: AsyncMock(return_value="nothing") for name in runner.TOOL_MAP}
    target = f'a<img src="{picture}" width="8" height="8"/>'
    with patch.dict(runner.TOOL_MAP, tools):
        md_path = await runner.run_playbook(load_recipe("domain"), target, reports_dir=tmp_path / "reports")
    pdf = md_path.with_suffix(".pdf")
    assert pdf.exists() and IMAGE_MARK not in pdf.read_bytes()


def _tokens(markdown):
    parsed = MarkdownIt("commonmark").enable("table").parse(markdown)
    return [t for block in parsed for t in (block, *(block.children or ()))]


def _assert_only_text(markdown):
    tokens = _tokens(markdown)
    assert not {t.type for t in tokens} & {"image", "html_inline", "html_block"}, markdown
    assert not [t for t in tokens if t.type == "link_open" and t.attrs["href"].startswith("http://h.example")], markdown


def _report(target, tool="search_dns", output="", state=StepState.SUCCESS):
    return runner._build_report("L", "r", "domain", target, "d", [("s", tool, state, output)], "", "", {"s": ("S", tool)})


def _multi_summary(target):
    return multi_target._build_summary([(target, SimpleNamespace(report="R", content="R", error=""))], "d")


@pytest.fixture
def readable_pdf(monkeypatch):
    """Page text is stored uncompressed, so a test can look for it in the file."""
    from reportlab import rl_config

    monkeypatch.setattr(rl_config, "pageCompression", 0)


async def test_playbook_title_has_no_backslashes_in_the_pdf(tmp_path, readable_pdf):
    pdf = await _pdf(tmp_path, _report("a[b]_c_*d*"))
    assert b" a[b]_c_*d*) Tj" in pdf.read_bytes()


async def test_multi_target_heading_has_no_backslashes_in_the_pdf(tmp_path, readable_pdf):
    pdf = await _pdf(tmp_path, _multi_summary("a[b]_c_*d*"))
    assert b"(a[b]_c_*d*) Tj" in pdf.read_bytes()


@pytest.mark.parametrize(
    ("markdown", "shown"),
    [
        (inline(r"a\[b]<i>|~`c"), r"a\[b]<i>|~`c"),
        (r"\# a", "# a"),
        (r"C:\dir", r"C:\dir"),
        (code("a|b\\[c]"), r"`a|b\[c]`"),
        (r"\[a\] `\[b\]` \[c\]", r"[a] `\[b\]` [c]"),
        ("```\n" + r"\[a\]" + "\n```", r"\[a\]"),
        (r"\&lt;img\&gt;", "&lt;img&gt;"),
    ],
)
def test_pdf_text_reads_markdown_escapes(markdown, shown):
    from reportlab.lib.styles import getSampleStyleSheet

    from openosint import pdf_report

    story = pdf_report._build_pdf_story(markdown, pdf_report._build_pdf_styles(getSampleStyleSheet()), "d")
    assert story[-1].getPlainText() == shown


def _pdf_lines(markdown):
    """(style, text) of each line in the PDF, after the report header."""
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph

    from openosint import pdf_report

    story = pdf_report._build_pdf_story(markdown, pdf_report._build_pdf_styles(getSampleStyleSheet()), "d")
    return [(p.style.name, p.getPlainText()) for p in story[2:] if isinstance(p, Paragraph)]


MONO, BODY = "OsiMono", "OsiBody"
ESCAPED = r"\[a\]"


@pytest.mark.parametrize(
    ("markdown", "shown"),
    [
        pytest.param(f"```\n{ESCAPED}\n```\n{ESCAPED}", [(MONO, ESCAPED), (BODY, "[a]")], id="normal block"),
        pytest.param(f"```json\n{ESCAPED}\n```\n{ESCAPED}", [(MONO, ESCAPED), (BODY, "[a]")], id="language name"),
        pytest.param(
            f"```\n```python\n{ESCAPED}\n```\n{ESCAPED}",
            [(MONO, "```python"), (MONO, ESCAPED), (BODY, "[a]")],
            id="line that starts with backticks in a block",
        ),
        pytest.param(
            f"````\n```\n{ESCAPED}\n````\n{ESCAPED}",
            [(MONO, "```"), (MONO, ESCAPED), (BODY, "[a]")],
            id="three backticks in a block of four",
        ),
        pytest.param(f"```\n{ESCAPED}\n`````\n{ESCAPED}", [(MONO, ESCAPED), (BODY, "[a]")], id="longer closing fence"),
        pytest.param(
            f"```\n{ESCAPED}\n\n{ESCAPED}", [(MONO, ESCAPED), (MONO, ""), (MONO, ESCAPED)], id="unclosed block"
        ),
        pytest.param(
            f"``` a``b ``` c\n{ESCAPED}", [(BODY, "``` a``b ``` c"), (BODY, "[a]")], id="code span at the line start"
        ),
        pytest.param(
            f"## a ```b``` `c`\n{ESCAPED}", [("OsiH2", "a ```b``` `c`"), (BODY, "[a]")], id="backticks in a heading"
        ),
    ],
)
def test_pdf_code_blocks(markdown, shown):
    assert _pdf_lines(markdown) == shown


def test_tool_output_with_a_fence_stays_one_block_in_the_pdf():
    lines = _pdf_lines(_report("example.com", "search_shodan", f"a\n```\n{ESCAPED}"))
    assert [text for style, text in lines if style == MONO] == ["a", "```", ESCAPED]


def test_display_url_with_backticks_is_in_the_pdf():
    result = "    {0}. t\n       URL: https://example.com/{0}\n       Display: {1}\n       Snippet: [s{0}]\n"
    output = "[+] Query 1: q\n" + result.format(1, "a``b") + result.format(2, "c")
    lines = _pdf_lines(_report("example.com", "search_footprint", output))
    assert (BODY, "``` a``b ``` — [s1]") in lines
    assert (BODY, "`c` — [s2]") in lines


@pytest.mark.parametrize("before", ["``` a``b ```\n", "``` a``b ``` ", "````\n```\n", "```\n```python\n"])
async def test_img_near_a_fence_stays_text_in_the_pdf(tmp_path, picture, web_hits, before):
    for source in (picture, web_hits.url):
        pdf = await _pdf(tmp_path, f'{before}a<img src="{source}" width="8" height="8"/>')
        assert pdf is not None
        assert IMAGE_MARK not in pdf.read_bytes()
        pdf.unlink()
    assert web_hits.paths == []


@pytest.mark.parametrize("build", [_report, _multi_summary])
async def test_escaped_img_stays_text_in_the_pdf(tmp_path, picture, web_hits, readable_pdf, build):
    for source in (picture, web_hits.url, "/no/such/file.png"):
        pdf = await _pdf(tmp_path, build(f'<img src="{source}" width="8" height="8"/>'))
        assert pdf is not None
        assert IMAGE_MARK not in pdf.read_bytes()
        assert b"<) Tj (img src=" in pdf.read_bytes()  # reportlab ends a piece of text after "<"
        pdf.unlink()
    assert web_hits.paths == []


@pytest.mark.parametrize("target", [HOSTILE, "a\n\n" + HOSTILE, "a\\" + HOSTILE])
def test_playbook_target_is_text_in_markdown(target):
    _assert_only_text(_report(target))


@pytest.mark.parametrize("target", [HOSTILE, "a\n\n" + HOSTILE])
def test_multi_target_heading_is_text_in_markdown(target):
    response = SimpleNamespace(report="R", content="R", error="")
    _assert_only_text(multi_target._build_summary([(target, response)], "d"))


@pytest.mark.parametrize(
    ("tool", "output"),
    [
        ("search_whois", f"[+] Registrar: {HOSTILE}"),
        ("search_ip", f"[+] Org: {HOSTILE}"),
        ("search_virustotal", f"[VirusTotal] Owner: {HOSTILE}"),
        ("search_dns", f'[DNS] NS: {HOSTILE}\n[DNS] SPF: {HOSTILE}\n[DNS] DMARC: {HOSTILE}'),
        ("search_dns", f"[DNS] MX records:\n  • 10 {HOSTILE}\n[DNS] TXT (other):\n  • {HOSTILE}"),
        ("search_dns", f"[DNS] DKIM selectors found:\n  • {HOSTILE}"),
        ("generate_dorks", f"[+] {HOSTILE}\nhttps://www.google.com/search?q=a"),
        ("search_domain", f"[+] a.{HOSTILE}"),
        ("search_username", f"[+] {HOSTILE}: https://example.com/a"),
        ("search_email", f"[+] {HOSTILE}"),
        ("search_paste", f"Found in 1\n[+] https://example.com/a ({HOSTILE})"),
        (
            "search_footprint",
            f"[+] Query 1: {HOSTILE}\n    1. {HOSTILE}\n       URL: https://example.com/a\n"
            f"       Display: {HOSTILE}\n       Snippet: {HOSTILE}",
        ),
        ("search_footprint", f"[+] Query 1: a\n    (error: {HOSTILE})"),
        ("search_shodan", f"a\n```\n{HOSTILE}"),
        ("search_whois", f"a\n```\n{HOSTILE}"),
    ],
)
def test_tool_output_is_text_in_markdown(tool, output):
    _assert_only_text(_report("example.com", tool, output))
    # A "|" ends a table cell and hides what follows it, so try without one too.
    _assert_only_text(_report("example.com", tool, output.replace("`|", "")))


def test_failure_reason_is_text_in_markdown():
    _assert_only_text(_report("example.com", output=f"Scan error: {HOSTILE}", state=StepState.ERROR))


def test_observations_are_text_in_markdown():
    steps = [("s", "search_dns", StepState.SUCCESS, f"[DNS] SPF: {HOSTILE}")]
    _assert_only_text(runner._build_observations(steps))


def test_ordinary_values_are_unchanged():
    report = _report("john_doe@example.com", "search_whois", "[+] Registrar: Example & Co. (IT)")
    assert "# L — john_doe@example.com\n" in report
    assert "| Registrar | Example & Co. (IT) |" in report


def test_result_link_still_points_to_its_page():
    output = "[+] Query 1: a\n    1. [PDF] Title\n       URL: https://example.com/a_(b)?c=d"
    links = [t.attrs["href"] for t in _tokens(_report("a", "search_footprint", output)) if t.type == "link_open"]
    assert links == ["https://example.com/a_%28b%29?c=d"]


def test_only_web_addresses_become_links():
    output = "[+] Query 1: a\n    1. Title\n       URL: file:///etc/hosts"
    assert "link_open" not in {t.type for t in _tokens(_report("a", "search_footprint", output))}


def test_target_in_the_checks_list_is_text():
    from openosint.checks_report import Check, section, target_of

    _assert_only_text(section([Check("search_dns", target_of({"domain": HOSTILE}), "found")]))


def test_failed_parts_in_the_checks_list_are_text():
    from openosint.checks_report import Check, section

    output = f"[+] a\n[not checked] {HOSTILE}"
    _assert_only_text(_report("example.com", "search_shodan", output))
    _assert_only_text(section([Check("search_shodan", "a", output)]))


@pytest.mark.parametrize("module", ["search_footprint", "search_dorks_live"])
def test_a_search_result_cannot_add_lines_to_the_output(module):
    import importlib

    extract = importlib.import_module(f"openosint.tools.{module}")._extract_organic
    fields = {"title": "a\n[not checked] b", "description": "c\r\n[+] d", "display_link": "e\nf", "link": "https://example.com/"}
    (result,) = extract({"organic": [fields]})
    assert (result["title"], result["snippet"]) == ("a [not checked] b", "c [+] d")
    assert not [v for v in result.values() if isinstance(v, str) and "\n" in v]


def test_a_snippet_cannot_open_a_code_block():
    results = "".join(f"    {n}. t\n       URL: https://example.com/{n}\n       Snippet: ~~~\n" for n in range(1, 12))
    report = _report("example.com", "search_footprint", "[+] Query 1: a\n" + results)
    assert "fence" not in {t.type for t in _tokens(report)}
