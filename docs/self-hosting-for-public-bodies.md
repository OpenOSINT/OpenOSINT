# Self-hosting OpenOSINT: notes for public bodies

For IT and security staff who need to know what OpenOSINT does on a network before they allow it.
This is the same MIT-licensed software everyone can download. It is a general-purpose research tool
for public sources, and the project is maintained by one person.

## What was checked, and what was not

| | |
|---|---|
| Version | 2.42.0; the traffic was recorded on its code shortly before the release |
| Date | 17 December 2026 |
| How | reading OpenOSINT's own code, and recording the traffic of single commands on Linux (Docker) |
| Traffic recorded | the tools that need no API key, `exposure`, sherlock 0.16.2, holehe 1.61, sublist3r 1.0, the web interface |
| **Not verified** | **phoneinfoga** (`search_phone`): its traffic was never recorded |
| **Not verified** | `search_leakcheck`, added after this check, and calls that need an API key: `search_breach`, `search_shodan`, `search_censys`, `search_virustotal`, `search_abuseipdb`, `search_ip2location`, `search_footprint`, `scrape_url`. Their hosts below come from the code or from the source's own library |
| **Not verified** | traffic on macOS and Windows; nothing was tested on Windows |

This is the project's own check, not an independent audit. The lists name the hosts we know of. Other versions
of the wrapped programs can contact other hosts. Check the version you deploy.

## What runs on your machine

- The command line, the interactive shell, the web interface (bound to `127.0.0.1` by default) and the
  MCP server are Python programs that run locally. No account or licence key is needed.
- Lookups go from your machine straight to each source. Nothing passes through a server of the project.
- The AI model is your choice: Anthropic's API, any OpenAI-compatible endpoint, or a local model through
  Ollama. With a remote model, your prompts and the lookup results are sent to that provider. `multi`, the
  MCP tool `investigate_multi` and the web chat use the same choice (`OPENOSINT_PROVIDER`, or `--provider` on the
  command line). With several providers and no choice they stop and send nothing. With `OPENOSINT_PROVIDER=ollama`
  nothing goes to Anthropic, even if a key is set or typed in the browser. In 2.41.0 and earlier, `multi` and
  `investigate_multi` always used Anthropic.
  Direct commands such as `openosint dns example.com` use no AI model.
- We found no telemetry, analytics, error reporting or update check in OpenOSINT's own code or traffic.

Install and first run: [openosint.tech/docs/install](https://openosint.tech/docs/install/).

### With a local model

```bash
pip install "openosint[ollama]"
ollama pull llama3.2
OPENOSINT_PROVIDER=ollama openosint
```

With Docker, put `OLLAMA_HOST=http://host.docker.internal:11434` in `.env`: inside the container, `localhost` is the
container. On Linux, Ollama must also listen on the Docker bridge address. `pip install "openosint[openai]"` adds
the client for OpenAI-compatible servers; the Docker image has both.

In a user name or password inside an address, write `/` as `%2F`, `#` as `%23` and `?` as `%3F`; in a path, write `@` as `%40`. An address with one of the first three before an `@` is refused.

## Passive mode

Passive mode is the default. Tools that contact the target, or many sites at once, stay off until someone
sets `--allow-active`, `OPENOSINT_ALLOW_ACTIVE=1`, or the switch in the web settings.
`openosint exposure` also asks before it contacts the domain (see below).

Passive is not anonymous: the third-party sources see your IP address and what you ask them.

## Hosts contacted by a search

Only when a person, or the AI model acting on a person's request, runs the tool.

| Tool | Contacts | Mode |
|---|---|---|
| `generate_dorks`, `graph_*` | nothing | passive |
| `search_dns` | your DNS resolver | passive; DKIM probes need active mode |
| `search_whois` | WHOIS servers of registries and registrars | passive |
| `search_rdap` | `data.iana.org`, then the registry's RDAP server | passive |
| `search_ip` | `ipinfo.io` | passive |
| `search_ip2location` | `api.ip2location.io` | passive |
| `search_abuseipdb` | `api.abuseipdb.com` | passive |
| `search_leakcheck` | `leakcheck.io`; receives the email address or username in clear (with a key, also a phone number or domain). `investigate_graph` runs it too, always without the key | passive |
| `search_breach` | `haveibeenpwned.com` | passive |
| `search_github` | `api.github.com` | passive |
| `search_paste` | `psbdmp.ws` | passive |
| `search_shodan` | `api.shodan.io` | passive |
| `search_censys` | `search.censys.io` | passive |
| `search_virustotal` | `www.virustotal.com` | passive; submitting a URL needs active mode |
| `search_gdelt_geo` | `data.gdeltproject.org` | passive |
| `search_dorks_live`, `search_footprint` | `api.brightdata.com`, which queries Google | passive |
| `scrape_url` | `api.brightdata.com`, which fetches the target page | active |
| `search_username` | hundreds of sites, through sherlock, from the site list installed with it | active |
| `investigate_multi` | the AI provider you chose, and the hosts of the tools it runs | as the tools |
| `search_email` | many sites, through holehe | active |
| `search_domain` | search engines, `crt.sh`, Netcraft, DNSDumpster, VirusTotal, ThreatCrowd and `api.sublist3r.com`, through sublist3r | active |
| `search_phone` | **not verified**: phoneinfoga's traffic has never been recorded | active |

These commands contact a host because you run them:

| Command | Contacts |
|---|---|
| `openosint exposure DOMAIN` | your DNS resolver, `data.iana.org` and the registry's RDAP server; `--lookalikes` adds DNS lookups of similar names |
| the same, with `--allow-active` or a yes at the prompt | also the domain's own name servers, and its web server on port 443 (TLS certificate and HTTP headers) |
| `openosint proxy-test` | `api.ipify.org` |
| `openosint setup brightdata` | `api.brightdata.com`, after asking |

The AI provider you configure is contacted for each request to the assistant: `api.anthropic.com`, your
OpenAI-compatible endpoint, or your Ollama host. With none configured, the web interface looks for Ollama on
`localhost:11434`; `multi` and `investigate_multi` stop, and the interactive shell asks for an Anthropic key.

Without a terminal, `exposure` does not ask: it runs the passive parts only and says what it skipped. In 2.41.0 and
earlier it contacted the domain without asking.

## Contacts that are not part of a search

| What | Host | When |
|---|---|---|
| holehe's own update check | `pypi.org`; if a newer version exists it upgrades itself with `pip3 install --upgrade holehe` | each email search (active mode only) |
| sherlock's own update check | `api.github.com` | each username search (active mode only). In releases after 2.44.0, only where the Python that sherlock is installed in cannot be found |
| sherlock's online site list, **only in OpenOSINT 2.41.0 and earlier** | `data.sherlockproject.xyz`, `raw.githubusercontent.com` | each username search |
| Satellite background of the Globe view | `tiles.maps.eox.at`, requested by the local server, not through a configured proxy | when someone opens the Globe view |
| Links to sponsors, to Bright Data, to API key pages, to GitHub and to the hosted Investigator Board | the linked site | only if someone clicks |
| Installation | PyPI, and for Docker also Docker Hub and the Debian mirrors | when you install or build; `uvx` can check again on later runs |

The public website, openosint.tech, uses Cloudflare Web Analytics. A clone and the Docker image serve a copy of its
pages at `/docs/`, without the videos; that copy does not load the analytics. A `pip` install does not include the pages.

### The switch: `OPENOSINT_INVESTIGATION_ONLY=1`

Set it in the environment, or as a line in `~/.openosint/config.env`. It is off by default and is available in
releases after 2.41.0.

| When it is on | |
|---|---|
| holehe and sherlock | run without their update checks. Where that is not possible (Windows launchers, or a Python path with spaces), the search refuses to run |
| Globe view | draws without its satellite background: only the points show, on a plain background |
| "Star on GitHub" | not shown, in the web interface and in the interactive shell |
| Note about the hosted Investigator Board | not shown |
| Sponsor names | stay |
| Links to sponsors, Bright Data and key pages | go straight to the site, without campaign or referral parameters and without a click-counting redirect |

It does **not**:

- change which tools are on: active tools still need their own opt-in;
- cover phoneinfoga, whose traffic has not been verified. Leave it uninstalled, or record its traffic first;
- block anything on the network, or remove ordinary links to GitHub, to sources and to key pages;
- cover installation. Install a pinned version from your own package mirror (`pip install openosint==X.Y.Z`)
  instead of using `uvx`.

### How results are worded

Every answer and report written with an AI model has two parts:

1. **The checks list.** Code writes it from the lookups that really happened: found, nothing found, failed, not run.
   When one part of a lookup fails, such as SPF in a DNS check, that part is listed as failed. In the web chat, a tool that
   was running when the connection to the local server broke is listed as "Not completed", or as "Failed" when the AI key
   is typed in the browser and the server answers again at once. The list does not depend on the model: it is there also
   when the model fails or returns no text. "No checks were run" means that no tool ran.
   In a conversation, a later message lists only its own checks; a saved report lists those of the whole conversation
   once. **This is the authoritative part.**
2. **The text.** An AI model writes it, and it is labelled as such. It can be wrong. It can say "no breaches were found"
   when nobody looked.

A filter drops sentences that claim an absence no check supports, but it is not reliable. In our test with 25 false
sentences per language, these got through: **10 in English, 14 in Italian, 20 in Spanish**. Other languages were not
measured. When an SPF or DMARC lookup failed, sentences that contain `SPF`, `DMARC`, `_dmarc`, `v=spf1` or `v=DMARC1` are
dropped, in any language. Other ways to name the record, such as "SPF1" or "Domain-based Message Authentication, Reporting
and Conformance", are not recognised. Sentences that only hint at a missing record mostly get through. In an independent
test with 20 of them (14 English, 3 Italian, 3 Spanish): **16 of 20 when the SPF lookup failed, 17 of 20 when DMARC failed,
15 of 20 when both did**, and 20 of 20 when no DNS check ran. Do not rely on the text alone for an absence.

Reports from the self-hosted tool do not keep a source URL and a time for each fact.

A firewall rule that allows only the hosts you need is still the stronger control.

## Where data is stored

Everything is on the machine that runs the program, unencrypted. Use disk encryption and file permissions.

| Data | Place |
|---|---|
| Saved settings and API keys | `~/.openosint/config.env` (file mode 600) |
| Session history: prompts, tools used, targets; the last 50 sessions | `~/.openosint/history/` |
| Entity graph, if you use it | `~/.openosint/graph.db` |
| Commands typed in the interactive shell | `~/.openosint_history` |
| Reports | `reports/` in the folder you run it from |
| Web interface preferences and, until the tab is closed, keys typed as browser-only | the browser's storage |

`OPENOSINT_HOME` moves the `~/.openosint` folder; it does not move `~/.openosint_history`. With Docker,
the folder is the `openosint-data` volume and reports go to `./reports`.

## What it does not do

- It does not work on an air-gapped network: the searches need the internet.
- It is not accredited for classified networks. Do not put classified information into it.
- It has no security certification and no support contract.
- It has no user accounts or central audit log. Anyone who can reach the web interface can use it, so keep
  it on the loopback address or behind your own access control.
- It does not verify what a source says. It gathers and presents; a person draws the conclusions.

## Known limits

Found in our own tests of December 2026 and not yet fixed:

- The filter for the AI model's text does not recognise claims that name a source, such as "No Shodan results were
  found", when that tool had no key.
- An empty reply with status 200 is a failed check in AbuseIPDB, the breach search, GitHub, IP2Location, Shodan and VirusTotal. This was
  tested with made-up replies only, as were an IP2Location error sent with status 200 and missing counts from VirusTotal and Shodan. The other sources were not tested for it.
- Web chat: if the server stops just before its message that a tool started arrives, a later tool can still appear
  under "Not run", although it had started. We accept this limit.
- An Ollama address with a user name and password works in the web page only. In the shell, `multi` and MCP the login is not sent, so a server that asks for it refuses the request (HTTP 401).
- `openosint exposure` and `openosint playbook` exit with 0 also when every check failed, or the target is invalid.
- The Shodan lookup does not end at its own time limit if the source never answers.
- Without a network, the email search prints holehe's whole Python traceback as the reason.
- The checks list can name the wrong target for tools with several arguments, such as `search_footprint (3)`.

Minor:

- The filter also drops some true sentences, and does not notice a claim about a different target.
- The stated reason for a failed connection, or for a malformed answer, can be wrong or technical.
- WHOIS recognises "not registered" for some endings only, such as .com; for others it says it has no usable data.
- With `OPENOSINT_INVESTIGATION_ONLY=1`, the Globe view still credits the imagery it does not load.
- In 2.44.0 and earlier, sites that sherlock's maintainers list as false positives are still contacted; their results are dropped.
- The home page's sample calls the email check "passive" for a run that contacted the domain.
- The `graph-dedup` extra needs a compiler on slim Linux images.
- Local pages: `/docs` without the final slash opens the app, and this document downloads instead of opening.
- On Linux the interactive shell ends without a message when its input is redirected from a file.
- `publiccode.yml` lists Windows, where nothing was tested.
- `search_paste` depends on psbdmp.ws, which had no address record when we tested it.

## Security reports and contact

Report a vulnerability privately as described in [SECURITY.md](../SECURITY.md). Other questions:
commercial@openosint.tech.
