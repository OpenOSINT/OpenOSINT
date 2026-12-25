# Subsoil workflows and reading results

Reference for the `subsoil` skill. Commands below assume an authorized target; replace `DOMAIN` and use a fresh output directory for each pass. Tested with Subsoil v1.5.2.

## Install and check

`subsoil` must be on `PATH`. With Go 1.25+:

```bash
go install github.com/subsll/subsoil/cmd/subsoil@v1.5.2
subsoil version
```

Linux binaries and `SHA256SUMS` are published on the [Subsoil releases page](https://github.com/subsll/subsoil/releases). Ask before installing software.

## Modes and API keys

- **Passive mode** (default): `/subsoil DOMAIN` or `/subsoil DOMAIN --passive` runs the OpenOSINT preflight and the strict passive Subsoil pass. It never runs target-facing checks.
- **Active mode**: `/subsoil DOMAIN --active` explicitly authorizes the target-facing preset in the command map. It is a user authorization choice, not an API-key feature.

Neither mode needs an API key. Optional keys only add providers:

- Subsoil OTX is opt-in: set `SUBSOIL_OTX_KEY`; `--sources otx` or `--sources all` needs it. The built-in CT and active checks need no key.
- OpenOSINT's keyed tools (Shodan, Censys, VirusTotal, AbuseIPDB, HaveIBeenPwned, Bright Data, IPinfo, GitHub and the other keyed rows in the OpenOSINT README) are not used by this skill's preflight. They need their own keys only if you choose them separately.

Setting a key never enables active mode; only the user's explicit mode choice does.

## Command map

| Capability | Command | Needs |
|---|---|---|
| Passive CT / passive-DNS names | `subsoil scan DOMAIN --passive --out DIR` | Passive mode (default) |
| Active preset: DNS baseline, email score, brute force, SRV/PTR, HTTP/TLS | `subsoil scan DOMAIN --brute --email-analysis --srv --ptr --http --out DIR` | Active mode |
| DNS baseline + email score only | `subsoil scan DOMAIN --no-brute --email-analysis --out DIR` | Active mode, or explicit consent to this check |
| SRV and PTR only | `subsoil scan DOMAIN --no-brute --srv --ptr --out DIR` | Active mode, or explicit consent to this check |
| HTTP(S) / TLS only | `subsoil scan DOMAIN --no-brute --http --out DIR` | Active mode, or explicit consent to this check |
| Save response bodies | add `--capture` to an HTTP scan | Extra explicit consent, even in active mode |
| Zone transfer | `subsoil scan DOMAIN --no-brute --axfr --out DIR` | Extra explicit consent, even in active mode |
| Brute force only | `subsoil scan DOMAIN --brute --out DIR` | Active mode |
| Extended / deep brute force | add `-e`, `--recursive`, `--fast` | Extra explicit consent, even in active mode |
| Verify evidence | `subsoil verify DIR/evidence.jsonl` | Always run it |
| Case comparison | `subsoil compare FILE --case DIR` | User asks for the comparison |

Respect the mode the user chose; do not silently upgrade passive to active. The active preset already includes passive collection, so do not run a separate passive pass for the same target. The email pass cannot be combined with the passive pass. A scan with no mode flag includes both DNS baseline and brute force, so the skill passes the mode-specific flags shown above. If the user asks for one specific target-facing check without active mode, obtain explicit consent for that check and run only that row. Email scoring uses the default DKIM selectors; `--dkim-selectors` overrides them.

## Reading an output directory

Every run writes the selected formats. The defaults include:

- `subdomains.txt` — plain name list (always written).
- `hosts.csv` — host names, addresses, source labels, status and SHA-256 (always written).
- `email-analysis.csv` — SPF/DKIM/DMARC components and issues when email analysis ran.
- `evidence.jsonl` and `evidence.jsonl.sha256` — hash-chained log and detached file hash (always written).
- `SHA256SUMS` — manifest of outputs.
- `report.json` — complete machine-readable result when JSON is selected: `records`, `hosts`, `srv`, `ptr`, `axfr`, `http`, `email_analysis`, `wildcard`, `stats`, `errors` and `evidence`.
- `report.md` / `report.txt` / `report.html` — human-readable reports when selected.
- `graph.html` — interactive entity graph when selected (opens locally; the ECharts runtime needs network access).

`--format text,json,md,html,graph` selects the report files; `hosts.csv`, `subdomains.txt`, `evidence.jsonl`, `evidence.jsonl.sha256` and `SHA256SUMS` are still written with any selection. `hosts.csv` lists `sources` values such as `crt.sh`, `certspotter`, `crt.name` (the crt.sh fallback) and `hackertarget`. `report.json` hosts carry `sources` and a per-finding SHA-256. A host marked unresolved is a CT name with no A/AAAA response, not proof that the name never existed.

## Source behaviour and limits

- Default CT sources are `crt.sh` and `certspotter`. With v1.5.2 the crt.sh source falls back to the independent `crt.name` CT index if crt.sh returns an error or times out. Fallback names are labelled `crt.name`; the evidence log adds a `source_fallback` record with the primary error. Disable this with `--no-crt-fallback`; use `--sources` to choose sources.
- `otx` is optional and needs `SUBSOIL_OTX_KEY`; `hackertarget` is available but noisy. `--sources all` includes them. These providers are independent of the active/passive mode. Never ask the user to paste a key into chat.
- A failed source is recorded in `errors` and evidence as a source error. An empty result from a healthy source is not the same thing.
- The tool caps names and HTTP probes (`--max-hosts`, default 5000; `--max-http`, default 200). Graph rendering caps at 2,500 entities and 5,000 relationships; the JSON, HTML and Markdown reports keep the full findings.
- `--qps`, `--workers`, `--timeout` and `--source-timeout` tune load. Use `--exclude` to drop a matching name regex; use `--ipv6` for AAAA; use `--no-resolve-ips` to skip IP resolution and hide brute-force addresses.
- Brute force uses the embedded list; `-e` switches to the 20k list. `-w FILE` / `--wordlist` accepts list files, directories of lists, gzip files and `-` for stdin. Wordlists are local input, not findings.
- `graph.html` loads ECharts from an external asset host and may not render offline; `report.html` is self-contained. A graph edge is a relationship reported by a source, not proof of ownership or control.

## Evidence, verification and comparison

Run `subsoil verify DIR/evidence.jsonl` after each pass. Report the verdict, root SHA-256 and whether the sidecar matches. A valid chain proves the records have not changed since they were written; it does not make the source data true. The report states the limitations of unresolved CT names and wildcard filtering.

`subsoil compare FILE --case DIR` checks whether a captured file's SHA-256 already appears in a case. Exit code `0` means already recorded, `1` means new evidence, and `2` is a usage or comparison error. Report the digest and verdict; do not call an unknown hash malicious.

## Reporting checklist

- [ ] Authorization, target scope and selected mode stated.
- [ ] API-key use noted, if any; neither mode requires one.
- [ ] Every check labelled passive, DNS-level or active; unrun checks listed as not checked.
- [ ] OpenOSINT preflight results cited by command.
- [ ] Subsoil findings cite `report.json` fields or the command that produced them.
- [ ] Email score includes its components and grade only when present.
- [ ] Evidence verification verdict included; artifacts linked.
- [ ] Deeper checks not yet approved are offered, not run.
