<!-- mcp-name: io.github.OpenOSINT/openosint -->

<div align="center">
  <img src="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/docs/assets/logo.svg" alt="OpenOSINT" width="270">
  <p><strong>OpenOSINT is an open-source OSINT agent for investigators and security researchers: 22 public-source tools behind a natural-language interface, with an MCP server.</strong></p>
</div>

<div align="center">

[![Release](https://img.shields.io/github/v/release/OpenOSINT/OpenOSINT?style=flat-square)](https://github.com/OpenOSINT/OpenOSINT/releases)
[![PyPI downloads](https://img.shields.io/pypi/dm/openosint?style=flat-square&label=PyPI%20downloads)](https://pypi.org/project/openosint/)
[![License MIT](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-published-blueviolet?style=flat-square)](https://registry.modelcontextprotocol.io/servers/io.github.OpenOSINT/openosint)
[![Sponsored by TestMu AI](https://img.shields.io/badge/sponsored%20by-TestMu%20AI-000000?style=flat-square)](https://go.openosint.tech/testmu/readme-badge)
[![Sponsored by LeakCheck](https://img.shields.io/badge/sponsored%20by-LeakCheck-5446F8?style=flat-square)](https://go.openosint.tech/leakcheck/readme-badge)

<img src="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/docs/assets/demo-chat.gif" width="720" alt="The hosted Quick check answering a question about an email sender: lookups with their times, then a verdict with the source of each reason">

**Run it yourself:** `uvx openosint web` (one command, no keys)<br>
**No terminal?** [Run a quick check in the browser](https://app.openosint.tech/check?utm_source=github&utm_medium=readme_hero), first check free

[Docs](https://openosint.tech/docs/) · [Claude Code plugin](#use-it-from-claude-code-or-any-mcp-client) · [MCP server](https://openosint.tech/docs/mcp/)

</div>

## Quickstart

Needs [`uv`](https://docs.astral.sh/uv/). No API keys for these commands.

```bash
# Local web app with chat, graph and globe
uvx openosint web

# Or one direct check, no AI involved. --allow-active lets it contact the domain (TLS, headers)
uvx openosint --allow-active exposure example.com
```

```text
Grade: B  Score: 88/100
Checks: email OK, registration OK (passive)
        tls OK, http_headers OK (these touch the target)
  [LOW] DMARC has no aggregate report address (dmarc_no_rua)
  [LOW] Strict-Transport-Security header missing (hsts_missing)
```

Real output, trimmed and re-wrapped. More commands: [CLI reference](https://openosint.tech/docs/cli/) · [install guide](https://openosint.tech/docs/install/).

**Optional: live search results.** `uvx openosint setup brightdata` connects [Bright Data](https://get.brightdata.com/openosint-signup?sid1=readme&sid2=setup&utm_source=openosint&utm_medium=readme&utm_campaign=setup)¹ so `search_dorks_live` and `search_footprint` return live Google results (free tier; the target is sent to Bright Data). Promo code openosintbd: 30% off your first SERP API / Web Unlocker payment, until 2027-03-13.

### Not a developer?

The same engine powers the OpenOSINT Investigator Board, a hosted case board for investigators: company lookups with sources, confirmed connections and a signed PDF report. See a sample case rebuilt from public records: [Azerbaijani Laundromat](https://app.openosint.tech/cases/azerbaijani-laundromat?utm_source=github&utm_medium=readme). For a one-off check on a company, website or email sender, use [Quick check](https://app.openosint.tech/check?utm_source=github&utm_medium=readme) in the browser; the first check is free, no account needed.

After a successful investigation, OpenOSINT shows one short note about the Investigator Board, once per session (in the web UI until you dismiss it). Nothing is sent anywhere unless you click the link. `OPENOSINT_NO_BOARD_INVITE=1`, in the environment or in `config.env`, turns it off; it is off already with Ollama, and with an OpenAI-compatible endpoint unless that endpoint is a well-known hosted API such as api.openai.com. `OPENOSINT_INVESTIGATION_ONLY=1` switches off this note, tracking parameters in links, and the contacts we know of that are not part of an investigation: see [Self-hosting for public bodies](docs/self-hosting-for-public-bodies.md).

### Run it without installing

Three hosted Actors on Apify, pay per result:

- [Email Recon](https://apify.com/complete_analogy/openosint-email-recon?utm_source=github&utm_medium=readme): which of 9 online services an email address is registered on (holehe)
- [Username Recon](https://apify.com/complete_analogy/openosint-username-recon?utm_source=github&utm_medium=readme): sites where a username exists, with direct links (sherlock)
- [Domain Recon](https://apify.com/complete_analogy/openosint-domain-recon?utm_source=github&utm_medium=readme): an A–F email-security grade, DNS records and registration data

## Guides

By the maintainer: [AI OSINT Complete Kit (v2)](https://tommasodev.gumroad.com/l/ai-osint-complete-kit) (paid): the 42-page Operator's Playbook, a 31-prompt pack and one real case walkthrough · [Free starter prompts](https://tommasodev.gumroad.com/l/free-osint-prompts)

## What you can do

Moved to [Quickstart](#quickstart) above and the [CLI reference](https://openosint.tech/docs/cli/).

## Tools

What it can look up. Per-tool docs: [openosint.tech/tools](https://openosint.tech/tools/). Only passive tools are on by default.

| Tool | What it finds | Key needed |
|---|---|---|
| [`search_dns`](https://openosint.tech/tools/#search_dns) | DNS records, SPF, DMARC | No |
| [`search_rdap`](https://openosint.tech/tools/#search_rdap) | Registrar, dates, name servers (RDAP) | No |
| [`search_whois`](https://openosint.tech/tools/#search_whois) | WHOIS registration data | No |
| [`search_ip`](https://openosint.tech/tools/#search_ip) | Hostname, ASN, city for an IP | Optional |
| [`search_ip2location`](https://openosint.tech/tools/#search_ip2location) | Geolocation, ISP, proxy/VPN/Tor flags | Yes |
| [`search_gdelt_geo`](https://openosint.tech/tools/#search_gdelt_geo) | Geolocated news mentions (GDELT) | No |
| [`generate_dorks`](https://openosint.tech/tools/#generate_dorks) | Search-dork URLs for a target | No |
| [`search_paste`](https://openosint.tech/tools/#search_paste) | Paste-site mentions | No |
| [`search_github`](https://openosint.tech/tools/#search_github) | Repos, code and users | Optional |
| [`search_leakcheck`](https://openosint.tech/tools/#search_leakcheck) | Breaches for an email or username (LeakCheck) *(sponsored)* | Optional |
| [`search_breach`](https://openosint.tech/tools/#search_breach) | Breaches for an email (HaveIBeenPwned) | Yes |
| [`search_shodan`](https://openosint.tech/tools/#search_shodan) | Open ports and banners | Yes |
| [`search_censys`](https://openosint.tech/tools/#search_censys) | Hosts and certificates | Yes |
| [`search_virustotal`](https://openosint.tech/tools/#search_virustotal) | URL, domain and IP reputation | Yes |
| [`search_abuseipdb`](https://openosint.tech/tools/#search_abuseipdb) | IP abuse reports | Yes |
| [`search_dorks_live`](https://openosint.tech/tools/#search_dorks_live) | Live dork results via [Bright Data SERP API](https://openosint.tech/docs/bright-data/) | Yes |
| [`search_footprint`](https://openosint.tech/tools/#search_footprint) | Web footprint via [Bright Data SERP API](https://openosint.tech/docs/bright-data/) | Yes |
| [`scrape_url`](https://openosint.tech/tools/#scrape_url) | Page content via [Bright Data Web Unlocker](https://openosint.tech/docs/bright-data/) (touches target) | Yes |
| [`search_username`](https://openosint.tech/tools/#search_username) | Username across platforms (sherlock; noisy) | No |
| [`search_email`](https://openosint.tech/tools/#search_email) | Accounts tied to an email (holehe; noisy) | No |
| [`search_domain`](https://openosint.tech/tools/#search_domain) | Subdomains (sublist3r; noisy) | No |
| [`search_phone`](https://openosint.tech/tools/#search_phone) | Carrier and country (phoneinfoga; unverified) | No |

Sherlock, holehe, sublist3r and phoneinfoga run as local binaries you install yourself. Setting up the Bright Data tools: [Using OpenOSINT with Bright Data](https://openosint.tech/docs/bright-data/).

## Why OpenOSINT

Tools run as real Python code. In the shell, `multi` and the web chat, code lists which checks ran, failed or did not run before any AI text. The agent skill asks the agent to cite the tool call behind each finding; nothing enforces it. Compared with SpiderFoot, OpenOSINT has far fewer modules and is built to be driven by an agent. See the [comparison](https://openosint.tech/docs/#compared-with-other-tools).

## Passive by default

Agents and MCP clients are only offered tools that query third-party sources or compute locally. Anything that touches the target or sends many requests from your IP is off until you opt in (`--allow-active`) and is not listed in an MCP client's `tools/list`. Passive is not private: every service you query sees the query. Details: [Safety](https://openosint.tech/docs/safety/).

## Use it from Claude Code or any MCP client

```text
/plugin marketplace add OpenOSINT/OpenOSINT
/plugin install openosint@openosint
/openosint:osint example.com
```

The plugin also includes `/openosint:subsoil <domain> [--passive|--active]` for evidence-grade domain reconnaissance. It requires the [Subsoil CLI](https://github.com/subsll/subsoil) v1.5.2+ on your `PATH`.

- **Passive** (default): runs the keyless OpenOSINT preflight and Subsoil's certificate-transparency/passive-DNS pass.
- **Active**: authorizes Subsoil's target-facing DNS baseline, email-authentication scoring, wildcard-aware brute force, SRV/PTR and one-shot HTTP/TLS checks. AXFR, response-body capture, recursion, extended wordlists and fast mode still need a separate yes.

Neither mode needs an API key. API keys do not unlock active mode; optional keys only enable keyed OpenOSINT tools or Subsoil's opt-in OTX source. Active mode applies only to the Subsoil CLI invocation and does not turn on OpenOSINT's own active tools. Subsoil's OTX source uses `SUBSOIL_OTX_KEY` and is never required for either mode.

```bash
claude mcp add openosint -- uvx --from openosint openosint-mcp
# Codex, Gemini CLI, Cursor and other Agent Skills clients
npx skills add OpenOSINT/OpenOSINT
```

![OpenOSINT in Claude Code: add the marketplace, install the plugin, run /openosint:osint example.com and get a report whose findings name the tool call they come from](https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/assets/demo/skill-demo.gif)

Other clients: [MCP docs](https://openosint.tech/docs/mcp/) · [Agent Skill](https://openosint.tech/docs/agent-skill/).

## Go deeper

- **Web UI:** `openosint web`, streaming chat, a news globe and a graph view. [Docs](https://openosint.tech/docs/web-ui/)
- **REPL:** `openosint` with no arguments. [CLI reference](https://openosint.tech/docs/cli/)
- **MCP server:** `uvx --from openosint openosint-mcp`. [Client configs](https://openosint.tech/docs/mcp/)

### Web UI + globe

An agent investigation lands as a point on a 3D globe; click it to pivot. [Docs](https://openosint.tech/docs/web-ui/)

### Entity graph

A FollowTheMoney graph with statement-level provenance and a review queue for `same_as` candidates. [Docs](https://openosint.tech/docs/entity-graph/)

### External exposure report (beta)

`openosint --allow-active exposure example.com` grades email authentication, TLS, registration and security headers A to F. Without `--allow-active` it asks before it contacts the domain; in a script it runs only the passive checks, without a grade. [Docs](https://openosint.tech/docs/exposure/)

### Installation

`pip install openosint` or `uvx openosint web`. Python 3.10+. [Install guide](https://openosint.tech/docs/install/)

### MCP Server

Works in Claude Desktop, Claude Code, Cursor and any MCP client. [Client configs](https://openosint.tech/docs/mcp/)

### Configuration

Keys go in the web UI Settings, `~/.openosint/config.env` or the environment. [All variables](https://openosint.tech/docs/configuration/) · [CLI reference](https://openosint.tech/docs/cli/)

### Docker

`docker compose up --build`, then open <http://localhost:8080>. [Docker notes](https://openosint.tech/docs/web-ui/#docker)

## Sponsors

<!-- SPONSORS:START -->

### Featured Integrations

<a href="https://go.openosint.tech/testmu/readme-card" rel="noopener sponsored"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/assets/sponsors/testmu-ai-white.svg"><img src="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/assets/sponsors/testmu-ai.svg" alt="TestMu AI logo" width="353"></picture></a>

**[TestMu AI](https://go.openosint.tech/testmu/readme-card)**

> TestMu AI (formerly LambdaTest) is an AI-native testing cloud platform built for modern engineering teams. It covers everything from autonomous test creation and fast execution to testing AI agents, chatbots and voice assistants.

<a href="https://go.openosint.tech/leakcheck/readme-card" rel="noopener sponsored"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/assets/sponsors/leakcheck-logo-on-dark.svg"><img src="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/assets/sponsors/leakcheck-logo-on-light.svg" alt="LeakCheck logo" width="192"></picture></a>

**[LeakCheck](https://go.openosint.tech/leakcheck/readme-card)** — powers `search_leakcheck` · [Integration guide](docs/integrations/leakcheck.md)

> Search 10B+ leaked records by email, username, phone or domain

_Open: Email / Identity Lookup · IP Geolocation & Threat Intelligence — see [SPONSORSHIP.md](SPONSORSHIP.md)._

<!-- SPONSORS:END -->

**Integration partner (not a paid sponsor):** [IP2Location.io](https://go.openosint.tech/ip2location/readme-card) provides API access in kind for `search_ip2location` · [Integration guide](docs/integrations/ip2location.md)

Sponsor on [Open Collective](https://opencollective.com/openosint_oss) · tiers in [SPONSORSHIP.md](SPONSORSHIP.md) · commercial license and support: [COMMERCIAL.md](./COMMERCIAL.md).

## Programs

<!-- PROGRAMS:START -->

<a href="https://www.microsoft.com/startups"><img src="https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/assets/badges/microsoft-for-startups.png" alt="Microsoft for Startups badge" height="80"></a>

OpenOSINT is part of Microsoft for Startups.

<!-- PROGRAMS:END -->

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). Maintainer: [Tommaso Bertocchi](https://x.com/SonoTommy_) · [@openosint_oss](https://x.com/openosint_oss). Contributors: [@consocio](https://github.com/consocio) ([#6](https://github.com/OpenOSINT/OpenOSINT/pull/6)).

## Legal Disclaimer

For authorized security research and educational use only. Only investigate targets you own or are permitted to assess. Passive does not mean anonymous. Full text: [DISCLAIMER.md](DISCLAIMER.md).

## License

MIT. See [LICENSE](./LICENSE).

¹ Bright Data links in this README are affiliate/referral links: OpenOSINT earns a commission if you sign up through them, at no extra cost to you.

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=OpenOSINT/OpenOSINT&type=Date)](https://star-history.com/#OpenOSINT/OpenOSINT&Date)
