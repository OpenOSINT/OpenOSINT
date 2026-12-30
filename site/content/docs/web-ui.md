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
| `--allow-remote` | Required for any non-loopback host. It exposes the server to your network, and turns on [the login](#on-a-public-address). |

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

Bound to `127.0.0.1` or `localhost` (the default), keys in your `.env` work as before. Bound to any other interface (`--host 0.0.0.0`, which already requires `--allow-remote`), the web UI asks for a password (see [On a public address](#on-a-public-address)), and after signing in your keys work. If you turn the login off with `OPENOSINT_REQUIRE_LOGIN=0`, it never uses a key from your environment to serve a request: every caller must supply their own, and breach lookups (`search_breach`, `search_leakcheck`) are disabled outright. No other setting lifts this, and `OPENOSINT_DEMO_MODE` can only add restriction. If you were exposing the web UI on a LAN with your own keys and no per-caller authentication in front of it, that pattern no longer works.

### Behind a reverse proxy

A loopback bind only means the OS accepted the connection from this machine; it says nothing about who can reach it if nginx, Caddy, a Docker or Kubernetes sidecar, or a tunnel forwards requests from elsewhere. By default, a request carrying proxy-forwarding headers (`X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`, `Forwarded`, `CF-Connecting-IP`, `X-Real-IP`) is treated like a non-loopback bind: your local keys are never used, breach lookups and the stored entity graph are blocked, and the caller is told why. Make sure your proxy sends `X-Forwarded-For`; nginx adds none of these headers unless you configure it.

To make requests relayed by your own proxy behave like a normal local instance, set `OPENOSINT_TRUSTED_PROXY=true`. This is separate from the older `TRUSTED_PROXY`, which only affects which IP a rate-limit bucket is attributed to; reusing it would have silently upgraded a rate-limit-only setting into one that also permits credentialed access. Setting `OPENOSINT_TRUSTED_PROXY` does not blindly trust the forwarded headers' content: internally inconsistent values (for example two disagreeing `X-Forwarded-Proto` values on one request) are still treated as public.

Setting it means you choose to serve credentialed lookups to whoever your reverse proxy relays to this instance, and you are the controller for their queries, as any operator of a hosted service is for its users. Put real authentication in front of it if "whoever the proxy relays" is broader than you intend.

Saving keys, enabling active tools and accepting or rejecting pairs on the `/graph` page work without a token only if `OPENOSINT_SETUP_TOKEN` is not set, in a browser on the same computer, with no proxy in between and on an instance that is not restricted. Once `OPENOSINT_SETUP_TOKEN` is set, every browser must send it, also one on the same computer: enter it when the page asks, or send it as `X-Setup-Token`. Set it whenever a proxy is in front of OpenOSINT: a proxy that sends none of the headers above cannot be told apart from a local browser, and the token still protects your settings.

In releases after 2.43.1, reading the stored graph (the `/graph` page and the `GET /api/graph/*` routes) also needs the token once it is set, under the same rule. Without a token, everyone your trusted proxy relays can read the graph.

**LeakCheck is the exception.** [Its terms](https://leakcheck.io/tos) say: "Accounts and Plans are provided for your own use and may not be leased, sublicensed, sold, assigned, shared or otherwise transferred to third parties" (5.1), and they forbid to "resell or redistribute access to the Service or its data" (5.3). So with `OPENOSINT_TRUSTED_PROXY=true` and no login, the server's `LEAKCHECK_API_KEY` is never used for a web request, even one you make yourself on the same computer, and Settings says so. In the web UI `search_leakcheck` then runs without a key: email and username searches work, phone and domain searches are refused with a message that says why. To run those, do one of the following:

- Turn on [the login](#on-a-public-address). After signing in, the saved key is used.
- Send your own key with the request. A LeakCheck key saved in the page's Settings is stored on the server, so it is not used either. Call the API: `POST /api/run/search_leakcheck` with `{"input": "example.com", "api_keys": {"LEAKCHECK_API_KEY": "your-key"}}`.
- Use the command line, which reads the key as usual: `openosint leakcheck example.com`.

LeakCheck does permit an organisation to use its own key behind its own reverse proxy if only its own staff can reach the instance, never clients, contractors or the public. Without the login the web UI does not support this yet. Until it does, staff can use the CLI or the [MCP server](/docs/mcp/).

## On a public address

An instance that is not bound to loopback asks for a password: every page, file, API route and stream needs it. On a loopback bind the login is off; set `OPENOSINT_REQUIRE_LOGIN=1` if a proxy or tunnel makes that instance reachable for others. Only the address the server itself is bound to counts, so a container always asks.

Type anything as the user name. The recommended password is the generated one: leave `OPENOSINT_SETUP_TOKEN` unset, and OpenOSINT generates a password at the first start, prints it once in the server log and saves it in `config.env` in the data directory. To choose the password yourself, set `OPENOSINT_SETUP_TOKEN` to the output of `openssl rand -hex 32`. It needs at least 32 characters, only letters, digits, `-` and `_`, with both letters and digits. Anything weaker stops the start, and the message says where it is set and how to fix it. Without the login this rule does not apply.

- **Use https.** The browser sends the password with every request, so over plain `http://` others on the network path can read it.
- **After signing in you are the owner:** the chat, your saved keys, the stored graph and the switch for active tools work, whatever the bind address, and the page does not ask for the token again. Everyone with the password has the same access, and you are the controller for their queries.
- **LeakCheck:** your saved `LEAKCHECK_API_KEY` is used after signing in. LeakCheck accounts are for your own use ([terms](https://leakcheck.io/tos), 5.1 and 5.3, quoted above). OpenOSINT cannot tell who types the password, so do not share it with other people while a LeakCheck key is saved.
- **Health probes:** `GET /api/health` without a password answers `{"status": "ok"}` and nothing else.
- **Scripts:** requests to `/api/*` also need the header `X-OpenOSINT-Request: 1`, so that another website cannot use your signed-in browser: `curl -u me:PASSWORD -H "X-OpenOSINT-Request: 1" https://HOST/api/tools`.
- **Wrong passwords:** the replies to all failed attempts leave through one queue, ten per second. The right password never waits, so failed attempts by others do not lock you out. This slows simple guessing but does not cap it (with more than 500 attempts waiting, the others are answered at once): the strength of the password is what protects you. The server log gets the number of failed attempts, at most once a minute, never what was typed.
- **To change the password,** set `OPENOSINT_SETUP_TOKEN` in the environment and restart. It wins over the saved one.

With `OPENOSINT_REQUIRE_LOGIN=0`, a public bind is restricted as described in [Keys follow the bind address](#keys-follow-the-bind-address-v228-and-later).

## Docker

```bash
docker compose up --build
```

The container publishes `127.0.0.1:8080` only and asks for a password; type anything as the user name. Read the generated password, which is printed once:

```bash
docker compose logs openosint
```

After signing in you can save keys, use the chat and open the graph. To choose the password yourself, see [On a public address](#on-a-public-address). If the page does not open, run the same command: `docker compose up -d` also ends without an error when the server refuses to start, and the reason is only in the log.

Full access always needs the password. `OPENOSINT_REQUIRE_LOGIN=0` turns the login off and keeps the restrictions of a public address.

To use [Ollama](https://ollama.com) on the same computer, put this line in `.env` next to `docker-compose.yml`. Inside the container `localhost` is the container itself.

```bash
OLLAMA_HOST=http://host.docker.internal:11434
```

On Linux, Ollama must also listen on the Docker bridge address, not only on `127.0.0.1` (its own `OLLAMA_HOST` setting).

The image on its own has the login on too, listens on `$PORT` (8080 if unset) and keeps its data in `/data`. Mount a volume there, or the data is lost with the container:

```bash
docker build -t openosint .
docker run -p 127.0.0.1:8080:8080 -v openosint-data:/data openosint
```

The image serves these documentation pages at `http://localhost:8080/docs/`, without the videos. A `pip` install does not include them.

## One-click deploy

[Deploy on Railway](https://go.openosint.tech/deploy-railway/docs){: target="_blank" rel="sponsored noopener" }

Runs the web UI on your own Railway account, behind a password: read it in the service's Variables, under `OPENOSINT_SETUP_TOKEN`. Any user name works. Railway bills you for what you use. If you add your own domain, add it to `OPENOSINT_ALLOWED_HOSTS` too, separated by a comma.

*Deploying through this link supports OpenOSINT: Railway pays the project a share of what you spend there, at no extra cost to you.*

## AI provider

The chat follows the rule of the command line: `OPENOSINT_PROVIDER` first, also over a key typed in the browser; otherwise the only provider that is configured. With several (`ANTHROPIC_API_KEY`, `OPENAI_BASE_URL`, `OLLAMA_HOST`) and no choice, it stops, says so and sends nothing. With none, it looks for Ollama on `localhost:11434`.

## Reading an answer

The box at the top lists the checks that found something, found nothing, failed or did not run. Code writes it and updates it as tools finish; until then it says "Checks in progress". A message that runs no tool says so and points to the earlier lists. If the model fails or returns no text, the list stays and a line says why. The text below is written by an AI model and can be wrong; see [Safety](/docs/safety/).

## Files it writes

The graph database and session history live in the data directory. The web UI writes no reports; CLI and REPL reports go to `./reports/`.
