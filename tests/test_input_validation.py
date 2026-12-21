"""Malformed input is refused before any program or request starts."""

from __future__ import annotations

import pytest

from openosint.tools import search_domain, search_email, search_ip, search_phone, search_username
from openosint.multi_target import parse_targets


@pytest.fixture(autouse=True)
def _nothing_starts(monkeypatch):
    async def started(**kwargs):
        pytest.fail(f"started {kwargs}")

    for module in (search_domain, search_email, search_phone, search_username):
        monkeypatch.setattr(module, "run_subprocess", started)
    monkeypatch.setattr(search_ip.requests, "get", lambda *a, **k: pytest.fail("requested"))


@pytest.mark.parametrize("name", ["a/b", "../etc", "a b", "", "  ", "--csv", "-v", "--", "--proxy=http://127.0.0.1:8080", "@someone", "a;b", "a\nb", "a?b", "x" * 65, "a{?}b"])
async def test_username(name):
    out = await search_username.run_username_osint(name)
    assert out.startswith("Scan error: Invalid username")


@pytest.mark.parametrize("name", ["a/b", "--csv", ""])
async def test_username_structured(name):
    from openosint.tools.exceptions import OSINTError

    with pytest.raises(OSINTError, match="Invalid username"):
        await search_username.run_username_osint_structured(name, {})


@pytest.mark.parametrize("email", ["notanemail", "a@", "--csv", "--timeout=1", "-x@example.com", "a b@example.com", "a/b@example.com", ""])
async def test_email(email):
    assert (await search_email.run_email_osint(email)).startswith("Scan error: Invalid email")


@pytest.mark.parametrize("domain", ["a;b", "-d", "-oout.txt", "https://", "x", "a b.com", ""])
async def test_domain(domain):
    assert (await search_domain.run_domain_osint(domain)).startswith("Scan error: Invalid domain")


@pytest.mark.parametrize("ip", ["openosint.tech", "999.1.1.1", "", "8.8.8.8/json"])
async def test_ip(ip):
    assert (await search_ip.run_ip_osint(ip)).startswith("Scan error: Invalid IP")


@pytest.mark.parametrize("phone", ["not-a-number", "-n", "", "+1"])
async def test_phone(phone):
    assert (await search_phone.run_phone_osint(phone)).startswith("Scan error: Invalid phone")


@pytest.mark.parametrize("name", ["SonoTommy", "a.b-c_d", "0x", "Žofie", "_x"])
def test_ordinary_usernames_pass(name):
    from openosint.validate import username

    assert username(f" {name} ") == name


@pytest.mark.parametrize("source", ["/no/such.txt", "targets-that-do-not-exist.txt", "./list"])
def test_a_missing_targets_file_is_an_error(source):
    with pytest.raises(ValueError, match="No such file"):
        parse_targets(source)
