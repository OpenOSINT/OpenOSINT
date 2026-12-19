"""`openosint exposure` contacts the domain only after --allow-active or a yes at the prompt."""

from __future__ import annotations

import pytest

from openosint import cli
from openosint.exposure import dns_auth, email_check, headers_check, registration_check, runner, tls_check
from openosint.exposure.models import STATUS_OK, CheckResult


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    """Every check is a stub that records its name; no network."""
    seen = []

    def stub(name):
        def run(*args, **kwargs):
            seen.append(name)
            return CheckResult(name, STATUS_OK, runner.CHECKS[name][1])

        return run

    monkeypatch.delenv("OPENOSINT_ALLOW_ACTIVE", raising=False)
    monkeypatch.setattr(runner, "CHECKS", {n: (stub(n), noise) for n, (_f, noise) in runner.CHECKS.items()})
    return seen


def _run(monkeypatch, *argv, tty=False, answer=None):
    asked = []
    monkeypatch.setattr("sys.argv", ["openosint", *argv])
    monkeypatch.setattr(cli, "_is_interactive", lambda: tty)

    def reply(prompt=""):
        asked.append(prompt)
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", reply)
    cli.main()
    return asked


def test_without_a_terminal_only_passive_parts_run(monkeypatch, calls, capsys):
    assert _run(monkeypatch, "exposure", "example.com") == []
    out, err = capsys.readouterr()
    assert sorted(calls) == ["email", "registration"]
    assert "Grade:" not in out and "Not graded" in out
    assert "--allow-active" in out + err and "tls" in out


def test_prompt_wording_and_default_no(monkeypatch, calls, capsys):
    asked = _run(monkeypatch, "exposure", "Example.com", tty=True, answer="")
    assert asked == [""]
    assert "This will contact example.com directly. Continue? [y/N]" in capsys.readouterr().err
    assert sorted(calls) == ["email", "registration"]


@pytest.mark.parametrize("answer", ["n", "no", "maybe", None])
def test_anything_but_yes_is_no(monkeypatch, calls, answer):
    _run(monkeypatch, "exposure", "example.com", tty=True, answer=answer)
    assert "tls" not in calls


@pytest.mark.parametrize("answer", ["y", "YES"])
def test_yes_runs_everything_and_grades(monkeypatch, calls, capsys, answer):
    _run(monkeypatch, "exposure", "example.com", tty=True, answer=answer)
    assert sorted(calls) == ["email", "http_headers", "registration", "tls"]
    assert "Grade:" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [("--allow-active", "exposure", "example.com"), ("exposure", "example.com", "--allow-active")])
def test_allow_active_does_not_ask(monkeypatch, calls, capsys, argv):
    assert _run(monkeypatch, *argv, tty=True) == []
    assert len(calls) == 4 and "Grade:" in capsys.readouterr().out


def test_passive_selection_does_not_ask(monkeypatch, calls):
    assert _run(monkeypatch, "exposure", "example.com", "--checks", "email,registration", tty=True) == []
    assert len(calls) == 2


def test_contact_only_selection_without_permission_runs_nothing(monkeypatch, calls, capsys):
    with pytest.raises(SystemExit) as stop:
        _run(monkeypatch, "exposure", "example.com", "--checks", "tls")
    assert stop.value.code == 2 and calls == [] and "--allow-active" in capsys.readouterr().err


def test_bad_domain_is_refused_before_the_prompt(monkeypatch, calls):
    with pytest.raises(SystemExit):
        _run(monkeypatch, "exposure", "8.8.8.8", tty=True, answer="y")
    assert calls == []


async def test_library_default_is_unchanged(calls):
    report = await runner.run_exposure("example.com")
    assert len(calls) == 4 and report.grade


def test_passive_email_check_uses_only_the_resolver_and_skips_dkim(monkeypatch):
    import dns.resolver

    names = []

    def resolve(name, rtype, *a):
        names.append(name)
        raise dns.resolver.NoAnswer()

    monkeypatch.setattr(email_check, "_resolve", resolve)
    monkeypatch.setattr(dns_auth, "_ask", lambda *a: pytest.fail("asked the domain's own name server"))
    result = email_check.run("example.com", "example.com", dns_auth.DnsConfig(passive=True))
    assert not [n for n in names if "_domainkey" in n]
    assert not [f.id for f in result.findings if f.id.startswith("dkim")]
    assert any("DKIM not checked" in n for n in result.notes)


def test_modules_still_exist():
    assert headers_check and registration_check and tls_check


def test_lookalike_result_counts_only_variants_that_answered():
    from openosint.exposure.lookalikes_check import build_findings
    from openosint.exposure.models import Lookalike

    rows = tuple(Lookalike(f"a{i}.test", "typo", state, False, False, None)
                 for i, state in enumerate(["not_registered", "unknown", "unknown"]))
    (only,) = build_findings(rows)
    assert "1 of 3 variants answered" in only.evidence and "2 not checked" in only.evidence
