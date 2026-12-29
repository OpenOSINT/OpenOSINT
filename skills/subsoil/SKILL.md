---
name: subsoil
description: "Evidence-grade domain reconnaissance with Subsoil: certificate-transparency and passive-DNS subdomain discovery, DNS baseline, wildcard-aware brute force, SRV/PTR/AXFR checks, HTTP/TLS probing, SPF/DKIM/DMARC scoring, an entity graph and a hash-chained evidence log. Use for deep, verifiable DNS recon, subdomain discovery or a domain graph. Supports passive (default) and active modes and requires the Subsoil CLI (v1.5.2+) on PATH."
license: MIT
compatibility: "Needs uv for the OpenOSINT CLI preflight, network access, and Subsoil v1.5.2+ on PATH (Go 1.25+ or a prebuilt Linux binary). Neither mode requires an API key; optional keys only enable additional providers. No OpenOSINT or Subsoil AI provider is used."
argument-hint: "<domain> [--passive|--active]"
---

# Subsoil: evidence-grade domain reconnaissance

Invoked as `/subsoil <domain> [--passive|--active]`. Target and mode come from `$ARGUMENTS`:

```text
/subsoil example.com --passive
/subsoil example.com --active
```

- Use the first non-flag token as the domain. If it is missing, ask for one. This skill is for domains; use `/osint` for IPs or organizations.
- No mode means passive. If both mode tokens are present, or an unexpected flag appears, ask which mode was intended.
- Passive mode runs OpenOSINT's preflight plus Subsoil's strict passive pass. Active mode is the user's explicit consent for the target-facing active preset below. Neither is a substitute for authorization.
- Neither mode needs an API key. API keys do not unlock active mode; optional keys only enable extra keyed providers.

Subsoil is a separate Go CLI. OpenOSINT supplies keyless passive context (DNS, RDAP, WHOIS, email/registration); Subsoil adds certificate-transparency and passive-DNS names, a DNS baseline, wildcard-aware brute force, optional service/HTTP/AXFR checks, SPF/DKIM/DMARC scoring, an entity graph and a hash-chained evidence log. Run the commands and report their real output; never invent findings.

## Rules

1. **Authorized use only.** Only investigate domains the user owns or is authorized to assess. If the target looks like a private individual, stop and ask what the legitimate purpose is.
2. **Honor the mode.** Passive mode must not run Subsoil DNS baseline, email scoring, brute force, SRV/PTR, HTTP, capture, AXFR, recursion or fast mode. Active mode is explicit consent for the active preset only; never silently escalate from passive to active.
3. **Extra consent stays specific.** Even in active mode, AXFR, response-body capture, recursion, extended wordlists and fast mode need a separate explicit yes. If the user asks for a specific target-facing check instead of the preset, confirm that check and run only it.
4. **Every finding cites its command or artifact.** Write claims as `claim [command]` or `claim [artifact: field]`. No citation, no finding. Label each finding passive, DNS-level or active.
5. **Evidence is not truth.** A record or graph edge means the source returned it. Unresolved CT names are stale leads. The evidence chain proves the log is unaltered, not that DNS or CT data is correct.
6. **Do not hide failures.** A missing binary, source, key or check is "not checked" with its error; never "nothing found".
7. **Handle findings safely.** Do not automatically open captured response bodies or follow arbitrary links. Ask before installing software. If Subsoil is absent, report it and show the install command.
8. **No key leakage.** Never echo API keys. Optional keys stay in the user's environment.

## OpenOSINT preflight

Run these keyless checks first in either mode and keep their JSON for the report:

```bash
uvx --from openosint==2.43.3 openosint --json exposure DOMAIN --checks email,registration
uvx --from openosint==2.43.3 openosint --json dns DOMAIN
uvx --from openosint==2.43.3 openosint --json rdap DOMAIN
uvx --from openosint==2.43.3 openosint --json whois DOMAIN
```

The exposure result is not graded when `--checks` is used; say "not graded". Registry data and email checks are context, not Subsoil findings. Cite them with the OpenOSINT command.

## Subsoil setup

Check for the binary:

```bash
command -v subsoil && subsoil version
```

If it is missing, tell the user and ask before installing. With Go 1.25+:

```bash
go install github.com/subsll/subsoil/cmd/subsoil@v1.5.2
```

## Passive mode (default)

This queries third-party CT and passive-DNS sources and skips DNS enumeration, brute force and service/web probes:

```bash
subsoil scan DOMAIN --passive --out subsoil-DOMAIN-passive
```

Verify the evidence chain before citing it:

```bash
subsoil verify subsoil-DOMAIN-passive/evidence.jsonl
```

Default CT sources are crt.sh and certspotter. On crt.sh failure, Subsoil v1.5.2 falls back to crt.name; report the source attribution and the fallback evidence record rather than calling every source crt.sh. See [references/workflows.md](references/workflows.md) for queries, provenance and output fields.

## Active mode

Only run this when the invocation used active mode (or the user explicitly approved the same scope). The active preset collects CT/passive-DNS names, resolves the DNS baseline, scores email authentication, brute-forces, checks SRV/PTR and makes one-shot HTTP/TLS probes:

```bash
subsoil scan DOMAIN --brute --email-analysis --srv --ptr --http --out subsoil-DOMAIN-active
```

Verify it as well:

```bash
subsoil verify subsoil-DOMAIN-active/evidence.jsonl
```

Active mode sends DNS and HTTP traffic to or about the target and can take longer than passive mode. It does not require an API key. It intentionally excludes AXFR, body capture, recursion, extended wordlists and fast mode. If the user asks for a specific check instead, confirm the check and run only that one after consent.

After a separate explicit yes, run only the additionally approved extra(s):

```bash
subsoil scan DOMAIN --no-brute --axfr --out subsoil-DOMAIN-axfr
subsoil scan DOMAIN --no-brute --http --capture --out subsoil-DOMAIN-capture
subsoil scan DOMAIN -e --brute --recursive --fast --out subsoil-DOMAIN-deep
```

Follow the limits and source options in [references/workflows.md](references/workflows.md).

## Read, verify and report

- Prefer `report.json` for facts, `report.md` or `report.txt` for the human report, `hosts.csv` for host names and sources, and `graph.html` for the graph. `subdomains.txt` is a plain list.
- Check `errors` and evidence `source_error` entries. A failed source is "not checked", not "no subdomains".
- Verify each run with `subsoil verify <dir>/evidence.jsonl`; include the chain verdict and the SHA-256 manifest in the report.
- Do not treat a CT name as live proof; unresolved names are reported with their status.
- To check a captured file against a case, use `subsoil compare FILE --case DIR` and report whether the digest is new or already recorded.

Use the standard four-part Markdown report: **Target and scope** (authorization, mode, commands, artifacts, verify result), **Findings** (each with its citation and passive/DNS/active label; include email score, records, host sources, services, web/TLS and graph relationships), **Not checked / needs consent or prerequisites**, and **Leads to verify**. If the user selected passive mode, say which deeper checks remain and wait.
