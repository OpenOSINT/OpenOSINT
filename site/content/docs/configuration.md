---
title: "Configuration"
label: "Configuration"
seo_title: "OpenOSINT configuration: API keys and environment variables"
description: "Every OpenOSINT API key and environment variable, which tools need one, where settings live and the order they load in. Generated from the code."
group: Use
order: 7
---
OpenOSINT starts with zero configuration. A key is only needed by the tool that uses it, plus one AI provider if you use the chat or REPL.

## Where settings come from

Highest priority first. The first source to set a variable wins.

1. Real environment variables.
2. `config.env` in the data directory: `~/.openosint/config.env`, or `$OPENOSINT_HOME/config.env`. The web UI saves keys here with user-only permissions where the OS supports it.
3. A `.env` file, found by searching upward from the directory you run `openosint` from, or the file named by `OPENOSINT_ENV_FILE`.

OpenOSINT reads a `.env` in place and never copies it into `config.env` on its own. To copy settings on purpose, run `openosint config import` (optionally `--from PATH` and `--only KEY,KEY`). It lists the setting names, asks for confirmation (`--yes` when there is no terminal), never overwrites a value already in `config.env`, and leaves your `.env` untouched. It never prints values.

If `config.env` and a `.env` hold different values for the same setting, `config.env` wins. Startup prints a warning that names both files and the settings, so a stale key in `config.env` cannot silently override the one you just changed in `.env`.

For the MCP server, set the variables in the client's `env` block; see [MCP server](/docs/mcp/).

## API keys and tokens

This table is generated from the key catalog in the code, so it matches the version you install.

<!-- gen:config-keys -->

`uvx openosint setup brightdata` walks through the Bright Data settings: it asks before opening the signup page, reads the token hidden, checks it by listing your zones, and can create the SERP API and Web Unlocker zones after an explicit yes. It saves what you confirm to `config.env` (user-only), never replaces a saved value without asking, and never calls the billable request endpoint. It needs an interactive terminal.

The Bright Data key and zones are created in the [Bright Data dashboard](%%BRIGHTDATA_LINK_DOCS%%) (a free tier is available). That is a referral link: OpenOSINT earns a commission if you sign up through it, at no extra cost to you. %%BRIGHTDATA_PROMO%%

These tools need no key: <!-- gen:keyless -->. Tools that are noisy or touch the target also need `--allow-active`; see the [tools reference](/tools/).

## Behaviour settings

In a user name or password inside an address, write `/` as `%2F`, `#` as `%23` and `?` as `%3F`; in a path, write `@` as `%40`. An address with one of the first three before an `@` is refused. This applies to `OPENAI_BASE_URL`, `OLLAMA_HOST` and `OPENOSINT_PROXY_URL`, in releases after 2.41.0.

| Variable | Default | Purpose |
|---|---|---|
| `OPENOSINT_ALLOW_ACTIVE` | off | `1` enables active tools. Same as `--allow-active`. |
| `OPENOSINT_PROVIDER` | unset | `anthropic`, `ollama` or `openai`: the AI provider for the REPL, `multi`, the MCP tool `investigate_multi` and the web chat. `--provider` overrides it on the command line; in the web interface nothing overrides it, also not a key typed in the browser. In releases after 2.41.0. |
| `OLLAMA_HOST`, `OLLAMA_MODEL` | `http://localhost:11434`, `llama3.2` | The Ollama server and model. A login in the address (`http://user:password@host`) works in the web page only, not in the shell, `multi` or MCP. |
| `OPENOSINT_MAX_TOOL_CALLS` | %%MAX_CALLS%% | Maximum calls per user request. |
| `OPENOSINT_MAX_TOOL_CALLS_MULTI` | %%MAX_CALLS_MULTI%% | One shared cap for `investigate_multi` across all targets. |
| `ANTHROPIC_MODEL` | `%%DEFAULT_MODEL%%` | Model requested from Anthropic. `OPENOSINT_MODEL` still works but is deprecated. |
| `OPENOSINT_HOME` | `~/.openosint` | Data directory: `config.env`, `graph.db`, session history. |
| `OPENOSINT_GRAPH_DB` | `$OPENOSINT_HOME/graph.db` | Overrides only the graph database path. |
| `OPENOSINT_ENV_FILE` | unset | Explicit path to a `.env` file. A bad path is an error. |
| `OPENOSINT_PROXY_URL` | unset | Upstream proxy (`http://`, `https://` or `socks5://`) for web-facing tools. `--proxy` overrides it. |
| `OPENOSINT_ALLOWED_HOSTS` | loopback names | Extra `Host` values the web UI accepts, comma-separated. |
| `OPENOSINT_ALLOWED_ORIGINS` | unset | Extra browser origins allowed to call `/api/*`. |
| `OPENOSINT_ALLOW_REMOTE` | off | `1` is the same as `--allow-remote` for `openosint web`. |
| `OPENOSINT_SETUP_TOKEN` | unset | Once set, saving keys, enabling active tools and reviewing graph pairs need it, from every browser, also one on this computer. Unset, only a browser on this computer with no proxy in between can do these. In releases after 2.43.1, reading the stored graph in the web UI also needs it once set. Sent as `X-Setup-Token`. |
| `OPENOSINT_REQUIRE_LOGIN` | off on a loopback bind, otherwise on | Puts a login in front of the whole web UI. The password is `OPENOSINT_SETUP_TOKEN` (at least 32 characters: letters and digits, also `-` and `_`), or a generated one if that is unset. `0`, `false`, `no` and `off` turn it off; an instance that is not bound to loopback is then restricted. Any other value turns it on. See [Web UI](/docs/web-ui/#on-a-public-address). |
| `OPENOSINT_GDELT_WINDOW_HOURS` | 6 (max 24) | Hours of news the globe keeps in memory. |
| `OPENOSINT_GDELT_MAX_ARTICLES` | 30000 | Hard cap on stored news articles; oldest are dropped first. |
| `OPENOSINT_GDELT_USE_PROXY` | off | Route GDELT downloads through the proxy. |
| `OPENOSINT_NO_BOARD_INVITE` | off | `1` hides the one-time note about the hosted Investigator Board shown after a successful investigation, in every interface. Set it in the environment or in `config.env`. It is already off with Ollama, and with an OpenAI-compatible endpoint whose address is localhost, a loopback or private address, a `.local` or `.internal` name, or any host that is not a well-known hosted API (the list is `HOSTED_MODEL_HOSTS` in `openosint/board_invite.py`; api.openai.com is on it). The same rule applies in the web UI. |
| `OPENOSINT_INVESTIGATION_ONLY` | off | `1` switches off the Globe view's satellite background, the update checks of holehe and sherlock, the Investigator Board note and the "Star on GitHub" prompt. Sponsor names stay, and their links go straight to the site without campaign or referral parameters. If an update check cannot be skipped, that search refuses to run. It does not change which tools are on, and does not cover phoneinfoga, whose traffic has not been verified. Set it in the environment or in `config.env`. In releases after 2.41.0. Details: [Self-hosting for public bodies](https://github.com/OpenOSINT/OpenOSINT/blob/main/docs/self-hosting-for-public-bodies.md). |

A real environment variable always wins over a saved value, and the web UI says so when that happens.

## A `.env` file

Create a file named `.env` in the directory you work from:

```bash
ANTHROPIC_API_KEY=sk-ant-...
SHODAN_API_KEY=your-key
```
