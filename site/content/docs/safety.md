---
title: "Safety and responsible use"
label: "Safety"
seo_title: "OpenOSINT safety: passive mode, tool-call cap, noise labels"
description: "OpenOSINT is passive by default. How active tools are enabled, the per-request tool-call cap of %%MAX_CALLS%%, what each noise label means, and responsible use."
group: Reference
order: 9
---
OpenOSINT is built so that a default install does not touch your target and cannot run away with requests.

## Passive by default

In passive mode agents and MCP clients are only offered tools that query third-party data sources or compute locally. Tools that touch the target's infrastructure, or send many requests about it from your IP, are not just refused: they are not offered to the model at all, and an MCP client does not see them in `tools/list`. If a disabled tool is requested anyway, it returns a structured `disabled_in_passive_mode` result that says how to enable it.

Enable active tools only when you mean to:

| Where | How |
|---|---|
| CLI and REPL | `openosint --allow-active ...` |
| Any process | `OPENOSINT_ALLOW_ACTIVE=1` |
| Web UI | Settings, "Enable active tools" (local installs only) |
| MCP server | `openosint-mcp --allow-active`, or `OPENOSINT_ALLOW_ACTIVE=1` in the client's `env` |

`openosint exposure` follows the same rule: without `--allow-active` it asks in a terminal before it contacts the domain, and in a script it runs only the passive parts.

A web instance in demo mode, bound to a non-loopback address, or reached through a proxy that sends forwarding headers cannot enable active tools. Signing in lifts that limit (`OPENOSINT_REQUIRE_LOGIN`). For a proxy in front of a loopback bind, so does `OPENOSINT_TRUSTED_PROXY`, for when you know who can reach it.

## Tool-call cap

Each user request may spend at most `OPENOSINT_MAX_TOOL_CALLS` tool calls (default %%MAX_CALLS%%); every new message starts a fresh budget. `investigate_multi` shares one cap across all its targets (`OPENOSINT_MAX_TOOL_CALLS_MULTI`, default %%MAX_CALLS_MULTI%%). When the cap is reached the investigation stops with an explicit message and keeps the results so far.

## Noise labels

| Level | Meaning |
|---|---|
| passive | Queries third-party data sources or computes locally. Standard DNS lookups are the one indirect exception: they reach the target's nameservers through your resolver. |
| touches target | Makes requests the target's own infrastructure can see. |
| noisy | High request volume, or requests to many services about the target. Expect rate limits, blocks and possible alerts. |
| unverified | Network behaviour not yet confirmed with a traffic capture. Treated as non-passive. |
| inherits | A fan-out tool that only runs what the current mode allows. |

What each tool actually sends, generated from the code:

<!-- gen:noise -->

## Responsible use

- **Passive is not private.** Every service you query sees your search, and usually your API key or IP address. Treat lookups on Shodan, Have I Been Pwned, VirusTotal, Bright Data and similar services as visible to those providers.
- **Authorization.** Investigate only targets you are permitted to. Local laws on personal data differ; the legal and operational responsibility is yours. Read the [disclaimer](https://github.com/OpenOSINT/OpenOSINT/blob/main/DISCLAIMER.md).
- **Failed is not absent.** A check that failed or did not run is listed as failed or not run, not as "nothing found". That includes a tool that crashed and a lookup that a rate limit refused, also when the AI key is typed in the browser. This is tested for the cases we know of, not for every reply a source can send; the [self-hosting notes](https://github.com/OpenOSINT/OpenOSINT/blob/main/docs/self-hosting-for-public-bodies.md#known-limits) list the known limits. In the shell, `multi`, the MCP tool `investigate_multi`, saved reports and the web chat, an AI answer starts with a list of the checks, also when the model fails or returns no text. "No checks were run" means that no tool ran. A tool that was running when the connection to the local server broke is listed as "Not completed", or as "Failed" when the AI key is typed in the browser and the server answers again at once. One accepted limit: if the server stops just before its message that a tool started arrives, a later tool can still appear under "Not run", although it had started. An answer that the AI provider cut off says so; with Anthropic, the shell, `multi` and MCP give the reason instead of the text. Code writes that list from the tool calls, and it is the authoritative part.
- **The text after the list is written by an AI model and can be wrong.** It is labelled as such. A filter drops some sentences that claim an absence no check supports, but many get through: 10 of 25 in our English test, 14 of 25 in Italian, 20 of 25 in Spanish. When an SPF or DMARC lookup failed, sentences that name the record (`SPF`, `DMARC`, `_dmarc`, `v=spf1`, `v=DMARC1`) are dropped, but most of those that only hint at it get through: of 20, 16 when the SPF lookup failed, 17 when DMARC failed, 15 when both did. Do not rely on it.
- **Verify the output.** Tool results are real; the AI's reading of them is not proof. Check a finding at its source before you act on it.
- **Stored personal data.** The optional [entity graph](/docs/entity-graph/) keeps data on your disk. You are its controller.
