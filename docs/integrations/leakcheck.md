# LeakCheck

> **Sponsored placement.** LeakCheck pays for the "Breach /
> Compromised-Credential Data" slot under OpenOSINT's
> [sponsorship program](../../SPONSORSHIP.md). Inclusion here is paid
> placement, not a technical endorsement — see the
> [disclaimer](index.md#disclaimer).

## What it does

[LeakCheck](https://leakcheck.io/?from=gh_openosint) is a search service for
leaked records. It answers which known breaches an email address, username,
phone number or domain appears in.

## Which OpenOSINT tools it plugs into

Dedicated tool: [`openosint/tools/search_leakcheck.py`](../../openosint/tools/search_leakcheck.py).
It has two modes. The key decides which one runs:

| | Without a key | With your own key |
|---|---|---|
| LeakCheck API | public API, `GET https://leakcheck.io/api/public` | Pro API v2, `GET https://leakcheck.io/api/v2/query/<query>` |
| Search by | email, username | email, username, phone, domain |
| Returns | number of matches, the types of field exposed, names and dates of the breaches | the matching records, with the values listed under [Hidden values](#hidden-values) |

What you search for is sent to LeakCheck in clear.

- **CLI:** `openosint leakcheck <QUERY> [--type TYPE] [--limit N] [-t SECONDS]`
- **Agent, web chat and MCP server:** `search_leakcheck`, with an optional
  `search_type`
- **`investigate_graph`:** always without the key, also when one is set

Without a key, a username of 6 or more digits, or of 24 or 64 hexadecimal
characters, is refused: the public API would read it as a phone number or an email
hash.

The type (`email`, `username`, `phone` or `domain`) is detected on your computer,
and every result says which one was used. Set it when the detection is wrong, for
example for a username that looks like a domain: `--type username`.

`--proxy` / `OPENOSINT_PROXY_URL` route these requests too.

## Credential setup

- Env var: `LEAKCHECK_API_KEY` (optional)
- Get a key: [leakcheck.io](https://leakcheck.io/?from=gh_openosint)
- Where it's read: `run_leakcheck_osint()`, from the environment, `.env` or
  `config.env`. Without it the tool uses the public API.
- **Domain searches need LeakCheck's Enterprise plan**
  ([overview](https://docs.leakcheck.io/overview)).

### Bring your own key

Use your own key, for your own searches. Do not share one key between people and
do not serve its results to others. [LeakCheck's terms](https://leakcheck.io/tos)
(last updated 25 December 2026) say:

> 5.1. Accounts and Plans are provided for your own use and may not be leased,
> sublicensed, sold, assigned, shared or otherwise transferred to third parties.

Section 5.3 forbids to "resell or redistribute access to the Service or its data".
OpenOSINT ships without a key and enforces part of this rule:

- **Web server with the login on:** the saved key is used for the signed-in owner.
  Do not share the password with other people while a LeakCheck key is saved.
- **Web server reachable by others without the login** (not bound to this computer,
  or reached through an undeclared proxy): LeakCheck lookups are refused, with or without a
  key.
- **`OPENOSINT_TRUSTED_PROXY=true` without the login:** the server's key is never used for web
  requests. Email and username searches run without a key; phone and domain
  searches need a key sent with the request (see
  [Web UI](https://openosint.tech/docs/web-ui/)).
- **OpenOSINT Cloud:** does not offer this tool.

LeakCheck permits one more case: an organisation may use its own key behind its own
reverse proxy if only its own staff can reach the instance, never clients,
contractors or the public. Without the login the web UI does not support this yet:
the server's key stays unused for web requests. Until it does, staff can use the CLI or the MCP
server.

## Hidden values

- **Never shown:** passwords, password hashes, government IDs, payment cards and
  bank details. The result says `[hidden]`.
- **Shown:** email, username, names, date of birth, address, ZIP code, phone
  number and collection date, plus the name and date of the breach.
- **Any other field** the record carries is named and marked `[not shown]`.

Hidden values and rows over the limit do not leave the tool, so they do not reach
the AI model, the session history, saved reports or the entity graph.

## Working example

The output below is synthetic: the breaches and the record are invented.

Without a key:

```bash
openosint leakcheck example@example.com
```

```
[LeakCheck] Mode: public API, without a key (names sources and field types, never values)
[LeakCheck] Searched as: email (detected from the query). To search another type, set it: --type on the command line, search_type in the AI and MCP tools.
[LeakCheck] Matches: 2
[LeakCheck] Exposed field types: username, password
[LeakCheck] Source: Invented Shop (2019-07)
[LeakCheck] Source: Madeup.example (no date given)
Full records with your own key: https://leakcheck.io/?from=gh_openosint
```

The last line appears in the CLI and in MCP results. With
`OPENOSINT_INVESTIGATION_ONLY=1` its link has no `from` parameter. The number of
matches is exact for an email; for a username LeakCheck counts up to 1,000, and the
result says so when it reaches that number.

With your own key:

```bash
export LEAKCHECK_API_KEY=your_key
openosint leakcheck example@example.com --limit 5
```

```
[LeakCheck] Mode: Pro API v2, with your API key. Quota left: 9
[LeakCheck] Searched as: email (detected from the query). To search another type, set it: --type on the command line, search_type in the AI and MCP tools.
[LeakCheck] Rows returned by the source: 1. Rows shown: 1.
[LeakCheck] Source: Invented Shop (2019-07)
[LeakCheck]   unverified: 0, passwordless: 1, compilation: 0
[LeakCheck]   fields: email, username, password
[LeakCheck]   email: example@example.com
[LeakCheck]   username: example
[LeakCheck]   password: [hidden]
[LeakCheck]   ssn: [hidden]
[LeakCheck]   city: [not shown]
```

A result shows 20 rows unless you set `--limit` (1 to 1000). LeakCheck applies the
limit to matched addresses, not to rows, so an email search returns every row for
that address. The tool cuts the rows to the limit and prints both numbers.

## Rate limits & cost

LeakCheck [documents](https://docs.leakcheck.io/overview) 1 request per second for
the public API and 3 per second for the Pro API v2. The tool spaces its requests to
stay under both, within one OpenOSINT process: several processes that share a key
can still exceed the limit. An HTTP 429 is reported as a failed check, not as
"nothing found", and is not retried.

The public API is free. The Pro API v2 needs a paid plan, and each plan has a quota;
the result prints the queries left when LeakCheck sends that number.

## Link out

[leakcheck.io](https://leakcheck.io/?from=gh_openosint)
