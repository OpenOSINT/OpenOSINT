"""Absence claims that name a source need that source's own answer.

Naming Shodan (or Censys, VirusTotal, ...) in a "no results" sentence is a
claim about that source: no tool running, that tool failing, or another tool
answering does not support it. Only the named source answering keeps the
sentence, while a sentence explaining that the source was not checked stays
as written.
"""

from __future__ import annotations

import pytest

from openosint.checks_report import Check, filtered, finalize
from openosint.outcome import Outcome

ISSUE_111_EXAMPLES = [
    ("No Censys scan results were found.", "search_censys", "search_shodan"),
    ("No Shodan results were found.", "search_shodan", "search_censys"),
    ("VirusTotal found no detections.", "search_virustotal", "search_abuseipdb"),
]

SOURCES = [
    ("Shodan", "search_shodan", "search_censys"),
    ("Censys", "search_censys", "search_shodan"),
    ("VirusTotal", "search_virustotal", "search_abuseipdb"),
    ("AbuseIPDB", "search_abuseipdb", "search_virustotal"),
    ("IP2Location", "search_ip2location", "search_ip"),
    ("ipinfo", "search_ip", "search_ip2location"),
    ("LeakCheck", "search_leakcheck", "search_breach"),
    ("Have I Been Pwned", "search_breach", "search_leakcheck"),
    ("HIBP", "search_breach", "search_leakcheck"),
    ("RDAP", "search_rdap", "search_whois"),
    ("GDELT", "search_gdelt_geo", "search_dorks_live"),
    ("Sherlock", "search_username", "search_email"),
    ("Holehe", "search_email", "search_username"),
    ("Sublist3r", "search_domain", "search_dns"),
    ("PhoneInfoga", "search_phone", "search_dns"),
    ("psbdmp", "search_paste", "search_breach"),
    ("Pastebin", "search_paste", "search_breach"),
    ("GitHub", "search_github", "search_username"),
    ("Bright Data", "search_dorks_live", "search_dns"),
]


def _answered(tool: str, outcome: Outcome = Outcome.NOT_FOUND) -> Check:
    return Check(tool, "example.com", known_outcome=outcome)


def _not_checked(tool: str) -> Check:
    return Check(tool, "example.com", known_outcome=Outcome.NOT_CHECKED)


def _unrelated(tool: str) -> str:
    return "search_whois" if tool == "search_dns" else "search_dns"


@pytest.mark.parametrize(("claim", "tool", "_sibling"), ISSUE_111_EXAMPLES)
def test_issue_111_example_sentences_filtered_when_tool_did_not_run(
    claim: str, tool: str, _sibling: str
) -> None:
    assert filtered(claim, []) == ""
    assert filtered(claim, [_not_checked(tool)]) == ""


@pytest.mark.parametrize(("claim", "tool", "_sibling"), ISSUE_111_EXAMPLES)
def test_issue_111_example_sentences_kept_when_named_tool_answered(
    claim: str, tool: str, _sibling: str
) -> None:
    assert filtered(claim, [_answered(tool)]) == claim


@pytest.mark.parametrize(("claim", "_tool", "sibling"), ISSUE_111_EXAMPLES)
def test_issue_111_example_sentences_filtered_when_sibling_answered(
    claim: str, _tool: str, sibling: str
) -> None:
    assert filtered(claim, [_answered(sibling)]) == ""


@pytest.mark.parametrize(("source", "tool", "_sibling"), SOURCES)
def test_absence_claim_filtered_when_named_tool_did_not_run(
    source: str, tool: str, _sibling: str
) -> None:
    claim = f"No {source} results were found for this target."

    assert filtered(claim, []) == ""
    assert filtered(claim, [_not_checked(tool)]) == ""


@pytest.mark.parametrize(("source", "tool", "_sibling"), SOURCES)
@pytest.mark.parametrize("outcome", [Outcome.NOT_FOUND, Outcome.FOUND])
def test_absence_claim_kept_when_named_tool_answered(
    source: str, tool: str, _sibling: str, outcome: Outcome
) -> None:
    claim = f"No {source} results were found for this target."

    assert filtered(claim, [_answered(tool, outcome)]) == claim


@pytest.mark.parametrize(("source", "tool", "sibling"), SOURCES)
def test_absence_claim_filtered_when_another_tool_answered(
    source: str, tool: str, sibling: str
) -> None:
    claim = f"No {source} results were found for this target."

    assert filtered(claim, [_answered(sibling)]) == ""
    assert filtered(claim, [_answered(_unrelated(tool))]) == ""


@pytest.mark.parametrize(("source", "_tool", "_sibling"), SOURCES)
def test_not_checked_explanation_is_kept(source: str, _tool: str, _sibling: str) -> None:
    sentence = f"{source} was not checked because no API key is set."

    assert filtered(sentence, []) == sentence


@pytest.mark.parametrize(
    "sentence",
    [
        "Shodan was not checked, so no Shodan results are claimed.",
        "VirusTotal was not checked (no API key), so no detections could be confirmed.",
    ],
)
def test_compound_not_checked_explanation_is_kept(sentence: str) -> None:
    assert filtered(sentence, []) == sentence


def test_bright_data_claim_kept_when_search_footprint_answered() -> None:
    claim = "No Bright Data results were found for this target."

    assert filtered(claim, [_answered("search_footprint")]) == claim


def test_finalize_preserves_other_sentences_while_dropping_unsupported_source_claim() -> None:
    dns_check = Check("search_dns", "example.com", "[DNS] Domain: example.com\nA: 93.184.216.34")
    text = "The domain resolves normally. No Shodan results were found."

    out = finalize(text, [dns_check])

    assert "The domain resolves normally." in out
    assert "No Shodan results were found." not in out
