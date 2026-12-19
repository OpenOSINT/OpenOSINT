---
name: exposure
description: Grade a domain's external exposure A-F with OpenOSINT (email authentication, TLS, domain registration, security headers). Use when the user asks for an exposure check, security posture, email-spoofing or DMARC/SPF check, or "how exposed is this domain". No API key needed.
license: MIT
compatibility: Needs uv (for `uvx`) and network access.
argument-hint: "<domain>"
---

# OpenOSINT: exposure report

Domain: $ARGUMENTS (ask for one if empty). Only run this on domains the user owns or is authorized to assess.

First the email and registration checks. They use DNS and the registry, do not connect to the domain's web server, and give no grade. In this pinned release (2.41.0) the email check also asks the domain's own name servers and probes DKIM selectors, so the domain's operator can see it. Tell the user before you run it:

```bash
uvx --from openosint==2.41.0 openosint --json exposure DOMAIN --checks email,registration
```

The grade also needs the TLS and header checks, which connect to the domain on port 443, and DKIM probes. Tell the user this and ask. Only after an explicit yes for this domain, run the same command without `--checks` and with `--allow-active` before `exposure`.

- Optional: `--report PATH.html` writes a printable report; `--lookalikes` adds a DNS-only search for lookalike domains (not part of the grade).
- Do not pass `--allow-active` without that yes, or with any other command.

Report the grade if there is one, then each check's findings, each cited as `claim [exposure DOMAIN, <check>]`. The grade is a point-in-time summary, not a compliance result or a vulnerability scan. Findings are leads to verify, not proof. A check that failed or was not run is "not checked", never "nothing found"; do not estimate a grade.
