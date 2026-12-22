---
title: "Web UI"
label: "Web UI"
seo_title: "OpenOSINT web UI: chat, globe and graph on your machine"
description: "Run openosint web to get a local browser app with AI chat, a worldwide news globe and a graph view. Default port 8080, loopback only, no account needed."
group: Use
order: 6
---
The web UI is a local browser app. It starts without any API key; keyless tools work at once and the chat needs a provider.

## Start it

```bash
openosint web
```

Or without installing: `uvx openosint web`. The server prints its address and opens your browser. By default it listens on `http://127.0.0.1:8080/`.

| Option | Effect |
|---|---|
| `--port N` | Use another port. If 8080 is busy, OpenOSINT exits and suggests the next one. |
| `--no-browser` | Do not open a browser tab. |
| `--host HOST` | Bind to another address (default `127.0.0.1`). |
| `--allow-remote` | Required for any non-loopback host. It exposes the server to your network. |

## The three views

- **Chat.** Ask in plain language. Tool output streams in as result cards, each tied to the tool call that produced it.
- **Globe.** Recent worldwide news, placed on a map by the `search_gdelt_geo` tool. Hold Shift and drag to search only inside an area. Nothing is downloaded until you first use it.
- **Graph.** A view of the entities found in the current chat. It is built in your browser and is separate from the stored [entity graph](/docs/entity-graph/).

## Choose an AI provider

Open Settings and pick one:

| Provider | What you need |
|---|---|
| Anthropic | `ANTHROPIC_API_KEY` |
| Ollama (local) | A running [Ollama](https://ollama.com) and `pip install "openosint[ollama]"` |
| OpenAI-compatible | `OPENAI_BASE_URL`, plus `OPENAI_API_KEY` if the server wants one |

Settings can also save tool keys on this computer. They go to `config.env` in the data directory (`~/.openosint/`, or `$OPENOSINT_HOME`), never into the installed package. Values are not logged or sent back to the browser. See [Configuration](/docs/configuration/).

Active tools are off by default. On a local install, Settings has an "Enable active tools" switch; a demo instance, or one reached over the network, cannot enable them (exceptions: [Safety](/docs/safety/)).

## Reaching it by another name

On a loopback bind the server only answers requests whose `Host` is `127.0.0.1`, `localhost` or `::1`, and browser requests to `/api/*` must come from the UI's own origin. If you use another host name, such as a LAN name or reverse proxy, set `OPENOSINT_ALLOWED_HOSTS=osint.lan,localhost`. A separate front end on another origin needs `OPENOSINT_ALLOWED_ORIGINS`. On a non-loopback bind (`--allow-remote`, Docker) the `Host` check only runs when `OPENOSINT_ALLOWED_HOSTS` is set, so set it there.

### Keys follow the bind address (v2.28 and later)

Bound to `127.0.0.1` or `localhost` (the default), keys in your `.env` work as before. Bound to any other interface (`--host 0.0.0.0`, which already requires `--allow-remote`), the web UI never uses a key from your environment to serve a request: every caller must supply their own, and breach lookups (`search_breach`, `search_leakcheck`) are disabled outright. `OPENOSINT_DEMO_MODE` can only add restriction. The one exception is `OPENOSINT_PUBLISHED_BIND=127.0.0.1`, which the Docker Compose file sets because it publishes the port on this computer only. If you were exposing the web UI on a LAN with your own keys and no per-caller authentication in front of it, that pattern no longer works.

### Behind a reverse proxy

A loopback bind only means the OS accepted the connection from this machine; it says nothing about who can reach it if nginx, Caddy, a Docker or Kubernetes sidecar, or a tunnel forwards requests from elsewhere. By default, a request carrying proxy-forwarding headers (`X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`, `Forwarded`, `CF-Connecting-IP`, `X-Real-IP`) is treated like a non-loopback bind: your local keys are never used, breach lookups and the stored entity graph are blocked, and the caller is told why. Make sure your proxy sends `X-Forwarded-For`; nginx adds none of these headers unless you configure it.

To make requests relayed by your own proxy behave like a normal local instance, set `OPENOSINT_TRUSTED_PROXY=true`. This is separate from the older `TRUSTED_PROXY`, which only affects which IP a rate-limit bucket is attributed to; reusing it would have silently upgraded a rate-limit-only setting into one that also permits credentialed access. Setting `OPENOSINT_TRUSTED_PROXY` does not blindly trust the forwarded headers' content: internally inconsistent values (for example two disagreeing `X-Forwarded-Proto` values on one request) are still treated as public.

Setting it means you choose to serve credentialed lookups to whoever your reverse proxy relays to this instance, and you are the controller for their queries, as any operator of a hosted service is for its users. Put real authentication in front of it if "whoever the proxy relays" is broader than you intend.

Saving keys, enabling active tools and accepting or rejecting pairs on the `/graph` page work without a token only if `OPENOSINT_SETUP_TOKEN` is not set, in a browser on the same computer, with no proxy in between and on an instance that is not restricted. Once `OPENOSINT_SETUP_TOKEN` is set, every browser must send it, also one on the same computer: enter it when the page asks, or send it as `X-Setup-Token`. Set it whenever a proxy is in front of OpenOSINT: a proxy that sends none of the headers above cannot be told apart from a local browser, and the token still protects your settings.

In releases after 2.43.1, reading the stored graph (the `/graph` page and the `GET /api/graph/*` routes) also needs the token once it is set, under the same rule. Without a token, everyone your trusted proxy relays can read the graph.

**LeakCheck is the exception.** Its results may not be served to other people, so with `OPENOSINT_TRUSTED_PROXY=true` the server's `LEAKCHECK_API_KEY` is never used for a web request, even one you make yourself on the same computer. In the web UI `search_leakcheck` then runs without a key: email and username searches work, phone and domain searches are refused with a message that says why. To run those, do one of the following:

- Send your own key with the request. A LeakCheck key saved in the page's Settings is stored on the server, so it is not used either. Call the API: `POST /api/run/search_leakcheck` with `{"input": "example.com", "api_keys": {"LEAKCHECK_API_KEY": "your-key"}}`.
- Use the command line, which reads the key as usual: `openosint leakcheck example.com`.

LeakCheck does permit an organisation to use its own key behind its own reverse proxy if only its own staff can reach the instance, never clients, contractors or the public. The web UI does not support this yet. Until it does, staff can use the CLI or the [MCP server](/docs/mcp/).

## Docker

```bash
docker compose up --build
```

The container publishes `127.0.0.1:8080` only. A browser reaches the container over the Docker network, so it cannot save keys by default. Set the keys in your compose environment or `.env`, or set `OPENOSINT_SETUP_TOKEN` to a long random string and enter it in the UI's key panel. The `/graph` page asks for the same token: for the review buttons and, in releases after 2.43.1, to show the graph.

To use [Ollama](https://ollama.com) on the same computer, put this line in `.env` next to `docker-compose.yml`. Inside the container `localhost` is the container itself.

```bash
OLLAMA_HOST=http://host.docker.internal:11434
```

On Linux, Ollama must also listen on the Docker bridge address, not only on `127.0.0.1` (its own `OLLAMA_HOST` setting).

The image serves these documentation pages at `http://localhost:8080/docs/`, without the videos. A `pip` install does not include them.

## AI provider

The chat follows the rule of the command line: `OPENOSINT_PROVIDER` first, also over a key typed in the browser; otherwise the only provider that is configured. With several (`ANTHROPIC_API_KEY`, `OPENAI_BASE_URL`, `OLLAMA_HOST`) and no choice, it stops, says so and sends nothing. With none, it looks for Ollama on `localhost:11434`.

## Reading an answer

The box at the top lists the checks that found something, found nothing, failed or did not run. Code writes it and updates it as tools finish; until then it says "Checks in progress". A message that runs no tool says so and points to the earlier lists. If the model fails or returns no text, the list stays and a line says why. The text below is written by an AI model and can be wrong; see [Safety](/docs/safety/).

## Files it writes

The graph database and session history live in the data directory. The web UI writes no reports; CLI and REPL reports go to `./reports/`.
