---
title: "Agent Skill and Claude Code plugin"
label: "Agent Skill & plugin"
seo_title: "OpenOSINT Agent Skill and Claude Code plugin: install"
description: "Install the OpenOSINT Agent Skill or Claude Code plugin for passive OSINT and exposure checks. Install steps per agent, passive rules and troubleshooting."
group: Get started
order: 2
---
OpenOSINT ships as an [Agent Skill](https://agentskills.io/) and as a Claude Code plugin. An agent that has it can investigate a domain, IP address or organization with real, passive tools, and is told to cite the tool call behind each finding. It needs [`uv`](https://docs.astral.sh/uv/getting-started/installation/) and network access. It needs no API key and no OpenOSINT AI provider: your agent is the model. The optional `subsoil` skill also needs the [Subsoil CLI](https://github.com/subsll/subsoil) v1.5.2+ on `PATH`.

## Install

### Claude Code (plugin)

The plugin bundles all three skills and a passive [MCP server](/docs/mcp/), pinned to release %%VERSION%%.

```text
/plugin marketplace add OpenOSINT/OpenOSINT
/plugin install openosint@openosint
/openosint:osint example.com
```

### Any agent that supports Agent Skills

Codex, Gemini CLI, Cursor and other Agent Skills clients can install the skills only (no MCP server):

```bash
npx skills add OpenOSINT/OpenOSINT
```

Then ask your agent in plain words, or invoke the skill by name, for example `/osint example.com` in Claude Code. See [the namespacing note](#osint-or-openosintosint-does-nothing) below.

### By hand

Copy `skills/osint/`, `skills/exposure/` and `skills/subsoil/` from the [repository](https://github.com/OpenOSINT/OpenOSINT/tree/main/skills) into the skills folder your agent reads (for Claude Code, `~/.claude/skills/` or `.claude/skills/` in a project).

## What the skills do

| Skill | Use it for | What it runs |
|---|---|---|
| `osint` | Recon on a domain, IP address or organization | `exposure`, `dns`, `rdap`, `whois`, `dorks`, `gdelt` and `ip` as the target needs, then a Markdown report |
| `exposure` | "How exposed is this domain?" | `openosint exposure DOMAIN`: email authentication and registration, then, once you allow contact with the domain, TLS, security headers and an A to F grade |
| `subsoil` | Deeper, evidence-grade domain recon: CT/passive-DNS names, DNS records, email authentication, services, graph | OpenOSINT `rdap`, `whois`, `dns` and `exposure --checks email,registration` preflight, then the separately installed [Subsoil CLI](https://github.com/subsll/subsoil) in passive or active mode (`--passive` default, `--active` explicit); graph, evidence verification and comparison |

The `osint` and `exposure` skills call the [CLI](/docs/cli/) with `--json` through `uvx --from openosint==%%VERSION%% openosint ...`, so they work on any agent without an MCP server. The `subsoil` skill uses that CLI for its passive preflight, then invokes the Subsoil CLI for scans. When the `openosint` MCP server is already connected, the `osint` skill uses its tools instead; they return the same data.

The `subsoil` skill takes `--passive` (the default) or `--active` in its invocation. Passive mode runs the OpenOSINT preflight and Subsoil's strict certificate-transparency/passive-DNS pass. Active mode is explicit user consent for Subsoil's target-facing DNS baseline, email-authentication scoring, wildcard-aware brute force, SRV/PTR and one-shot HTTP/TLS checks; AXFR, response-body capture, recursion, extended wordlists and fast mode still need a separate yes. **Neither mode needs an API key.** API keys only enable optional keyed OpenOSINT tools or Subsoil's opt-in OTX source, and they never unlock active mode. Active mode applies only to the Subsoil CLI invocation; it does not turn on OpenOSINT's own active tools.

The report has four parts: target and scope, findings (each with its citation), what was not checked or needs a key, and leads to verify. The `subsoil` skill adds artifact paths and the evidence-chain verdict to the target-and-scope section.

## The passive rules

The skills give the agent these rules. They are instructions to an AI model, so check that the answer follows them. The `subsoil` skill takes its mode explicitly: passive is the default, and active is the user's consent for the target-facing Subsoil preset. Its additional invasive options still need a separate yes; neither mode needs an API key.

1. **Passive by default.** No `--allow-active`, no `OPENOSINT_ALLOW_ACTIVE`, and no `scrape`, `username`, `email` or subdomain brute-force unless you ask for that tool by name. If an active tool would help, the agent says so and asks.
2. **Authorization.** Only targets you own or are authorized to assess. If the target looks like a private individual, the agent stops and asks what the legitimate purpose is. OpenOSINT is not designed for people search.
3. **Every finding cites its tool call**, written as `claim [tool: args]`. No citation, no finding.
4. **Summaries are leads, not proof.** The agent reports what a tool returned, and shows errors and empty results as such.
5. **A missing key is named, not skipped.** The agent tells you which variable to set. See [Configuration](/docs/configuration/).

The `exposure` TLS and header checks connect to the domain on port 443. The skill runs the email and registration checks first, and the others after you say yes; the grade needs both. The email check contacts the domain's own name servers, and probes DKIM, only with `--allow-active`.

## Troubleshooting

### `uvx` is not found

Install uv (`curl -LsSf https://astral.sh/uv/install.sh | sh` on macOS and Linux), then open a new terminal so it is on your `PATH`. Desktop apps often start with a minimal `PATH`: for the plugin's MCP server, or any MCP client, use the absolute path from `which uvx` (macOS, Linux) or `where uvx` (Windows) as the command.

### `/osint` or `/openosint:osint` does nothing

Skills installed by the Claude Code plugin are namespaced by the plugin name, so they are `/openosint:osint`, `/openosint:exposure` and `/openosint:subsoil`. Skills installed on their own (`npx skills add`, or copied by hand) are not namespaced, so the same skill is `/osint`, `/exposure` or `/subsoil`. If a command is not found, type `/` and look at the list to see which form you have.

### The first run is slow, or fails offline

`uvx` downloads the pinned OpenOSINT release the first time and caches it. That needs network access; later runs start from the cache.

### The subsoil skill asks for Subsoil

The plugin does not install Subsoil. With Go 1.25+, run `go install github.com/subsll/subsoil/cmd/subsoil@v1.5.2`, or download a Linux binary from the [Subsoil releases](https://github.com/subsll/subsoil/releases). Then check `subsoil version`. The other two skills do not need Subsoil.

### A tool says a key is missing

That is expected for the keyed tools (Shodan, Censys, VirusTotal, AbuseIPDB, HaveIBeenPwned). The default flow does not use them. See [Configuration](/docs/configuration/) for the variable names, or [Troubleshooting](/docs/troubleshooting/).

### I want the noisy tools

Ask for the tool by name and set `OPENOSINT_ALLOW_ACTIVE=1` yourself. Read the [noise table](/docs/safety/) first: those tools send traffic from your IP or to the target.
