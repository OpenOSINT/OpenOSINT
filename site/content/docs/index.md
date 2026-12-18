---
title: "OpenOSINT documentation"
label: "Overview"
seo_title: "OpenOSINT documentation | CLI, MCP server and web UI"
description: "Docs for OpenOSINT %%VERSION%%, an MIT-licensed engine with %%TOOL_COUNT%% OSINT tools, passive by default. Use it as a CLI, an MCP server or a local web UI."
group: Get started
order: 1
---
OpenOSINT is an open-source engine for passive checks of public information. It wraps %%TOOL_COUNT%% investigation tools (DNS, WHOIS and RDAP, IP intelligence, breach lookups, GitHub, news and more) behind one interface. An AI agent can pick and chain the tools for you, or you can run each one directly.

This documentation covers version **%%VERSION%%**. The code is MIT licensed and needs Python 3.10 or newer.

## Who it is for

Security researchers, analysts and developers who want repeatable lookups on domains, IP addresses, emails and usernames, with a list, written by code, of the checks that ran, failed or did not run. Use it only on targets you are allowed to investigate; see [Safety](/docs/safety/).

## Three ways to use it

- **[CLI and REPL](/docs/quickstart/)**: direct subcommands such as `openosint dns example.com`, plus an interactive session where the agent chooses the tools.
- **[MCP server](/docs/mcp/)**: the same tools inside Claude Desktop, Claude Code, Cursor or any MCP client.
- **[Web UI](/docs/web-ui/)**: a local browser app with chat, a news globe and a graph view.

## How it behaves

- **Passive by default.** Tools that touch the target or send many requests from your IP are off until you opt in. See [Safety](/docs/safety/).
- **Real results only.** Tools run as Python code; only their actual output reaches the model. AI summaries are leads to verify, not proof.
- **Most tools need no key.** Some need an API key; the [configuration](/docs/configuration/) page lists which.

## Where to go next

1. Using an AI agent? Add the [Agent Skill or Claude Code plugin](/docs/agent-skill/).
2. [Install](/docs/install/) the CLI.
3. Run your first investigation in the [quickstart](/docs/quickstart/).
4. Browse the [CLI reference](/docs/cli/) and the [tools reference](/tools/).

No setup? Two hosted products run on this engine. [Quick check](https://app.openosint.tech/check?utm_source=openosint_tech&utm_medium=referral&utm_campaign=docs) runs one-off checks on a company, website or email sender; the first check is free, no account. The [Investigator Board](https://app.openosint.tech/?utm_source=openosint_tech&utm_medium=referral&utm_campaign=docs) keeps cases with sources, connections and a signed PDF report.

## Compared with other tools

| | Prompt-only OSINT skills | SpiderFoot | OpenOSINT |
|---|---|---|---|
| What runs the lookups | Nothing: the skill is instructions, and the agent improvises | Its own 200+ modules | Python tools shipped with it |
| Breadth | Whatever the agent can reach | Much broader: 200+ modules and a correlation engine, per its README | A focused tool set |
| Built to be driven by an agent | Yes, that is the format | Web UI or CLI, per its README | Agent Skill, Claude Code plugin, MCP server, CLI and web UI |
| Passive/noisy labels, off by default | No | Not claimed here | Yes, per tool |
| License | Varies | MIT | MIT |

SpiderFoot is the better choice when you want a large standalone scanner. OpenOSINT is for agents that need a small set of real, labelled tools.
