"""search_ip2location shows the proxy and threat fields as the source returns them, and never fills a gap with "No"."""

from __future__ import annotations

import pytest

from openosint.tools.search_ip2location import _format_ip2location_results as fmt

BASE = {"ip": "192.0.2.1", "country_name": "Italy", "country_code": "IT"}
PROXY = {"proxy_type": "DCH", "threat": "-", "is_vpn": False, "is_tor": False, "is_data_center": True}


@pytest.mark.parametrize("value,shown", [(True, "true"), (False, "false")])
def test_is_proxy_is_read_from_the_top_level(value, shown):
    out = fmt({**BASE, "is_proxy": value}, "192.0.2.1")
    assert f"is_proxy: {shown}" in out
    assert ("FLAGGED" in out) is value
    for invented in ("clean", "VPN: No", "TOR: No", "Proxy: No", "Datacenter: No"):
        assert invented not in out
    assert "[not checked]" in out and "threat" in out


@pytest.mark.parametrize("value,shown", [(True, "true"), (False, "false")])
def test_proxy_fields_keep_their_names_and_values(value, shown):
    out = fmt({**BASE, "is_proxy": value, "fraud_score": 7, "proxy": {**PROXY, "is_vpn": value, "threat": "SPAM"}}, "192.0.2.1")
    for line in (f"is_proxy: {shown}", "fraud_score: 7", f"proxy.is_vpn: {shown}", "proxy.is_data_center: true",
                 "proxy.threat: SPAM", "proxy.proxy_type: DCH"):
        assert line in out
    assert "[not checked]" not in out


def test_a_missing_field_is_not_a_no():
    out = fmt(BASE, "192.0.2.1")
    assert "is_proxy" in out.split("[not checked]")[1] and "FLAGGED" not in out


def test_is_proxy_inside_the_proxy_object_counts():
    out = fmt({**BASE, "proxy": {"is_proxy": True}}, "192.0.2.1")
    assert "proxy.is_proxy: true" in out and "FLAGGED" in out and "[not checked]" not in out
