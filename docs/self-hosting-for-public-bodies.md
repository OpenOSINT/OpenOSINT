# Self-hosting OpenOSINT: notes for public bodies

For IT and security staff who need to know what OpenOSINT does on a network before they allow it.
This is the same MIT-licensed software everyone can download. It is a general-purpose research tool
for public sources, and the project is maintained by one person.

The lists below come from a reading of the source code on 17 December 2026 (version 2.41.0 plus the
changes described here), and from traces of a few commands. They are not an independent audit. Check them
against the version you deploy.

## What runs on your machine

- The command line, the interactive shell, the web interface (bound to `127.0.0.1` by default) and the
  MCP server are Python programs that run locally. No account or licence key is needed.
- Lookups go from your machine straight to each source. Nothing passes through a server of the project.
- The AI model is your choice: Anthropic's API (the default), any OpenAI-compatible endpoint, or a local
  model through Ollama. With a remote model, your prompts and the lookup results are sent to that provider.
  Direct commands such as `openosint dns example.com` use no AI model.
- OpenOSINT's own code has no telemetry, analytics, error reporting or update check.

Install and first run: [openosint.tech/docs/install](https://openosint.tech/docs/install/).

## Passive mode

Passive mode is the default. Tools that contact the target, or many sites at once, stay off until someone
sets `--allow-active`, `OPENOSINT_ALLOW_ACTIVE=1`, or the switch in the web settings.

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
| `search_breach` | `haveibeenpwned.com` | passive |
| `search_github` | `api.github.com` | passive |
| `search_paste` | `psbdmp.ws` | passive |
| `search_shodan` | `api.shodan.io` | passive |
| `search_censys` | `search.censys.io` | passive |
| `search_virustotal` | `www.virustotal.com` | passive; submitting a URL needs active mode |
| `search_gdelt_geo` | `data.gdeltproject.org` | passive |
| `search_dorks_live`, `search_footprint` | `api.brightdata.com`, which queries Google | passive |
| `scrape_url` | `api.brightdata.com`, which fetches the target page | active |
| `search_username` | hundreds of sites, through sherlock | active |
| `search_email` | many sites, through holehe | active |
| `search_domain` | search engines, `crt.sh`, Netcraft, DNSDumpster, VirusTotal, ThreatCrowd and `api.sublist3r.com`, through sublist3r | active |
| `search_phone` | not verified: phoneinfoga's traffic has not been captured | active |

These commands contact a host because you run them, whatever the mode:

| Command | Contacts |
|---|---|
| `openosint exposure DOMAIN` | your DNS resolver, the domain's own name servers, RDAP, and the domain's web server on port 443 (TLS certificate and HTTP headers); `--lookalikes` adds DNS lookups of similar names |
| `openosint proxy-test` | `api.ipify.org` |
| `openosint setup brightdata` | `api.brightdata.com`, after asking |

The AI provider you configure is contacted for each request to the assistant: `api.anthropic.com`, your
OpenAI-compatible endpoint, or your Ollama host. With none configured, the program looks for Ollama on
`localhost:11434`.

## Contacts that are not part of a search

| What | Host | When |
|---|---|---|
| holehe's own update check | `pypi.org`; if a newer version exists it upgrades itself with `pip3 install --upgrade holehe` | each email search (active mode only) |
| sherlock's own update check and site list | `api.github.com`, `raw.githubusercontent.com` | each username search (active mode only) |
| Satellite background of the Globe view | `tiles.maps.eox.at`, requested by the local server, not through a configured proxy | when someone opens the Globe view |
| Links to sponsors, to Bright Data, to API key pages, to GitHub and to the hosted Investigator Board | the linked site | only if someone clicks |
| Installation | PyPI, and for Docker also Docker Hub and the Debian mirrors | when you install or build; `uvx` can check again on later runs |

The public website, openosint.tech, uses Cloudflare Web Analytics. The copy of its pages in the repository,
which a clone or a Docker install serves at `/docs/`, does not load it (releases after 2.41.0).

### Switch them off

Set `OPENOSINT_INVESTIGATION_ONLY=1` in the environment, or as a line in `~/.openosint/config.env`.
It is off by default and is available in releases after 2.41.0. When on:

- holehe and sherlock run without their update checks, and sherlock uses the site list it was installed
  with. Where that is not possible, for example with the Windows launchers, the search refuses to run;
- the Globe view draws without its satellite background;
- the note about the hosted Investigator Board, the sponsor lines and the GitHub line are not shown, and
  links to key pages carry no referral or campaign parameters.

It does not change passive mode, and it does not cover:

- phoneinfoga, whose traffic has not been verified. Leave it uninstalled, or capture its traffic first;
- installation. Install a pinned version from your own package mirror (`pip install openosint==X.Y.Z`)
  instead of using `uvx`.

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

## Security reports and contact

Report a vulnerability privately as described in [SECURITY.md](../SECURITY.md). Other questions:
commercial@openosint.tech.
