# Changelog

All notable changes to OpenOSINT are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
OpenOSINT adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

## [2.45.0] — 2027-01-02

### Changed

- Bright Data: the account-suspended message (HTTP 407) and the rate-limit message (HTTP 429, first time per process) now mention Bright Data's first-deposit match and, until 2027-03-13, the promo code, where to enter it and the referral disclosure. `OPENOSINT_NO_REFERRAL_LINKS=1` keeps only the deposit match; `OPENOSINT_INVESTIGATION_ONLY=1` removes the whole hint.

### Docs

- Bright Data page: the same offers under "Usage and limits", with links to Bright Data's terms.

## [2.44.1] — 2026-12-31

One site could use up the memory during a username search. Update if you use `search_username`.

### Security

- `search_username`: a site can no longer use up the memory. sherlock reads each response whole, and dmoj.ca answers it with a 1 MB gzip file that unpacks to 1 GB, so a scan needed about 4 GB; with less, the system killed it and every result was lost. Now each response is limited to 5 MB after decompression and sites are checked 40 at a time. DMOJ is never queried: with enough memory it was reported as an account for any name.
  - The limit needs the Python that sherlock is installed in. Where it cannot be found (usual for `uv tool` on Windows), the search runs without the limit, on a site list without DMOJ, and the result says so. To turn it on: `pip install sherlock-project` in OpenOSINT's environment, or `uv tool install openosint --with sherlock-project`.

### Changed

- `search_username` names the sites that gave no answer, by reason, on `[not checked]` lines.
- `search_username`: a site that answers 403, 429 or a server error now counts as blocked, not as "no account" and, for sites recognised by an error text, not as an account. Expect fewer sites under "not found". This does not apply where the limit is off.
- `search_username`: when the time runs out, the accounts found so far are returned and the other sites are listed as not attempted. Before, the whole scan failed.
- `search_username` no longer contacts the sites it drops as false positives, makes no sherlock update check, and leaves no `<username>.txt` file (sherlock 0.16.0 wrote one). This does not apply where the limit is off.
- `run_username_osint_structured()`: each row also has `status` and `reason`. `include_skipped=True` adds a row for each site that gave no answer. The site list passed in is not modified any more.

### Docs

- Docs: one-click deploy on Railway (README, web UI page), with the values of the template in `docs/deploy/railway.md`.

## [2.44.0] — 2026-12-30

The web UI now asks for a password unless it is bound to loopback. This includes Docker and Docker Compose. Read the upgrade notes before you update.

### Upgrade notes

**You run the Docker image without `docker-compose.yml` (`docker run`, your own Compose file, Kubernetes):**

- **Mount a volume on `/data`.** The image no longer declares `VOLUME /data`, because Railway refuses to build an image that does. Docker used to create an unnamed volume by itself; without a mount, keys, `graph.db` and history are now deleted with the container. If you never named a volume, copy your data out before you remove the old container: `docker cp <container>:/data ./openosint-data`.
- **The web UI asks for a password.** Recommended: leave `OPENOSINT_SETUP_TOKEN` unset and read the generated password in the log of the first start. `OPENOSINT_REQUIRE_LOGIN=0` gives the old, restricted behavior.
- **`$PORT` is honored.** If your environment sets it, the container listens there instead of on 8080.

**You use the project's `docker-compose.yml`:**

- **The web UI now asks for a password here too.** Update your copy of the file as well. Recommended: remove `OPENOSINT_SETUP_TOKEN` from `.env` and read the generated password with `docker compose logs openosint`.
- **Full access needs the password.** `OPENOSINT_REQUIRE_LOGIN=0` turns the login off and restricts the instance: no chat, saved keys or graph.
- **`OPENOSINT_PUBLISHED_BIND` is gone.** It has no effect any more.

**You run `openosint web --allow-remote`:**

- **The web UI asks for a password,** because the server is not bound to loopback. `OPENOSINT_REQUIRE_LOGIN=0` gives the old, restricted behavior.

**You already set `OPENOSINT_SETUP_TOKEN`, and the web UI now asks for a password:**

- **An older, shorter token stops the start.** As the password it needs at least 32 characters, only letters, digits, `-` and `_`, with both letters and digits. Remove it to have one generated, or use `openssl rand -hex 32`. The message says whether it is set in the environment or in `config.env`. A run on loopback without the login still accepts the old token.
- **`docker compose up -d` still exits with 0 when the server refuses to start.** The reason is in the log: `docker compose logs openosint`.

### Security
- Fixed: in Docker Compose installs of 2.30.0 to 2.43.3 whose port line in `docker-compose.yml` was edited to publish beyond this computer (for example `"8080:8080"`), anyone who could reach the port could use the chat with the operator's AI key, run lookups with API keys saved on the server and read the stored graph (on 2.43.3 only if no `OPENOSINT_SETUP_TOKEN` was set), without a password (advisory: [GHSA-gv6h-9364-2h55](https://github.com/OpenOSINT/OpenOSINT/security/advisories/GHSA-gv6h-9364-2h55)). If you edited that line, update now, including `docker-compose.yml`. The unmodified file, and `pip`, `pipx` and `uvx` installs on their own, are not affected.

### Added
- Web UI: a login in front of every page, file, API route and stream, on by default unless the server is bound to loopback (`OPENOSINT_REQUIRE_LOGIN`). A password is generated, saved in the data directory and printed once, unless you set your own as `OPENOSINT_SETUP_TOKEN`. The owner can then use the chat, saved keys (LeakCheck's too) and the graph on a public address. With the login off, a public bind stays as restricted as before. [Docs](https://openosint.tech/docs/web-ui/#on-a-public-address)
- A workflow that publishes the Docker image to `ghcr.io/openosint/openosint` on release tags.

### Changed
- Docker: the image and `docker-compose.yml` have the login on; the image listens on `$PORT` and has no `VOLUME` line. See the upgrade notes.
- IP2Location.io is now credited as an integration partner that provides API access in kind. It is not a paid sponsor, so its sponsor placements are gone: the README badge and card, the CLI banner, `openosint sponsors`, `/api/sponsors`, the web UI's "Featured integrations" list, the website footer and cards, and the "sponsored" labels. `search_ip2location`, its settings and its integration guide work as before.
- The sponsor category "IP Geolocation & Threat Intelligence" is open.
- `SPONSORSHIP.md` and the sponsors page show GitHub traffic as of 2026-12-23. The sponsors page shows the current star and fork counts, and `SPONSORSHIP.md` names TestMu AI as a current sponsor.
- The privacy policy and the subprocessors page call IP2Location an integration partner instead of a sponsored lookup. What is sent, to whom and why is unchanged.

## [2.43.3] — 2026-12-22

Update if other people reach your web UI through a proxy with `OPENOSINT_TRUSTED_PROXY=true`, and set `OPENOSINT_SETUP_TOKEN`.

### Security
- Web UI: once `OPENOSINT_SETUP_TOKEN` is set, reading the stored graph needs it too: `GET /api/graph/subgraph`, `/api/graph/entity` and `/api/graph/review/candidates`, under the same rules as accepting or rejecting pairs. Before, everyone who reached the instance through a trusted proxy could read the graph without it. This closes the limitation named in [GHSA-vm37-9j7f-qhg3](https://github.com/OpenOSINT/OpenOSINT/security/advisories/GHSA-vm37-9j7f-qhg3). Suggested by Qedix by Qohere ([@qedix](https://github.com/qedix)).
  - This includes a browser on the same computer and Docker Compose. The `/graph` page shows a token field in its top bar when the server asks for the token. Scripts send `X-Setup-Token`.
  - Without a setup token nothing changes. If you use `OPENOSINT_TRUSTED_PROXY=true` without one, everyone your proxy relays can still read the graph: set the token.

### Changed
- Web UI: a request without a setup token no longer counts towards the limit on wrong tokens. Only wrong tokens do.

## [2.43.2] — 2026-12-22

Update if you create reports with `openosint playbook`, `openosint multi` or the interactive REPL, above all for targets that you did not write yourself. The details are in the project's [security advisories](https://github.com/OpenOSINT/OpenOSINT/security/advisories).

### Fixed
- PDF reports: headings are escaped like the rest of the text. A heading with markup in it no longer changes the PDF or stops it from being created.
- Markdown reports: targets, and text that comes from a source (page titles, WHOIS and DNS values, error messages), are written as text. They can no longer add HTML, images or links of their own, or end a code block early.
- A line break in a search result's title or description can no longer add a line to the output, and the "Checks" list shows failure reasons as plain text.
- Markdown reports: only `http` and `https` addresses become links.

### Changed
- In report files, `<`, `>`, `[`, `]`, `|`, `~`, `` ` `` and `\` in such text now have a backslash before them. Markdown viewers and the PDF do not show it.
- `SECURITY.md`, the privacy policy, the subprocessors page and the demo pages say when the public demo was switched off: `demo.openosint.tech` has redirected since 2026-11-14, and the demo itself ran until 2026-12-22.

## [2.43.1] — 2026-12-21

Security release. Update if you run the web UI behind a proxy, with `--allow-remote` or in demo mode, or if you use the lookup tools with input that you did not write yourself (an AI agent, the MCP server, an API). The details are in the project's [security advisories](https://github.com/OpenOSINT/OpenOSINT/security/advisories).

### Upgrade notes

**You use `openosint web` only on your own computer, without a proxy and without `OPENOSINT_SETUP_TOKEN`:** update; there is nothing to change.

**You host the web UI for others, or reach it through a proxy** (nginx, Caddy, a tunnel, a container sidecar), with `--allow-remote`, or in demo mode:

- **Set `OPENOSINT_SETUP_TOKEN`** to a long random string if you want to change settings from the browser. Once it is set, every browser must send it to save keys or AI settings, to switch active tools on or off (they stay off on a restricted instance), and to accept or reject pairs on the `/graph` page. This now includes a browser on the same computer. If it is not set, only a browser on the same computer, with no proxy in between and on an instance that is not restricted, can do these things.
- **Where to enter it:** in Settings, under "API keys". The `/graph` page has its own token field, which appears when the token is needed. Scripts send it as the `X-Setup-Token` header.
- **Your proxy must send `X-Forwarded-For`.** OpenOSINT uses the forwarding headers to see that a request came through a proxy. nginx sends none unless you configure it: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`. Requests from a proxy that sends none of these headers still look like a browser on the same computer. Set `OPENOSINT_SETUP_TOKEN` in any case: it protects your settings even then. It does not protect the stored graph from being read.
- **`X-Real-IP` now counts as a forwarding header.** If your proxy sends only that one, its requests are now restricted until you set `OPENOSINT_TRUSTED_PROXY=true`. See "Behind a reverse proxy" in the Web UI docs.
- **The stored entity graph is not available on a restricted instance**: demo mode, `--allow-remote`, or a proxy without `OPENOSINT_TRUSTED_PROXY=true`.
- **Check your settings after the update** if other people could reach the instance: the saved keys, `OPENAI_BASE_URL`, `OLLAMA_HOST` and the active-tools switch.

**Docker Compose:** the review buttons on the `/graph` page now ask for the setup token, as saving keys already did.

### Changed
- Web UI: request authorization is stricter, as described above. A restricted instance also no longer tests or names the server's own AI endpoint.
- `search_breach` accepts only an email address and `search_virustotal` only an IP address, domain, URL or file hash. `search_github` looks up a profile only for a valid GitHub login; anything else is a search.

### Fixed
- Lookup inputs are validated and encoded before they become part of a request address.
- API keys that a source takes in the request address (IP2Location, ipinfo.io, Shodan) no longer appear in `--verbose` logs. Since 2.42.0 they no longer appear in results. If you shared results from an older version, or logs from any version, change those keys.
- Errors from VirusTotal and from the Bright Data setup no longer repeat the request address or header.
- Web UI: "Save" in the OpenAI settings and the active-tools switch send the setup token. When the server refuses, the page shows its reason, and the switch goes back to its real state.
- Website: on the sponsors page, the LeakCheck and TestMu AI logos could not be read by visitors whose system is in dark mode.

### Tests
- The test suite no longer reads the user's own settings, and it blocks outbound network calls.

## [2.43.0] — 2026-12-21

### Added
- `search_leakcheck` (`openosint leakcheck`): breach lookups with LeakCheck, a sponsored integration. In the CLI, REPL, AI agent, MCP server and web UI. Two modes:
  - Without a key: email addresses and usernames. Returns the number of matches, the types of field exposed, and the names and dates of the breaches.
  - With your own key: also phone numbers and domains (domains need LeakCheck's Enterprise plan). Returns records. Passwords, password hashes, government IDs, payment cards and bank details are never shown; the result says `[hidden]`.
- `LEAKCHECK_API_KEY`, optional, in the environment, `.env`, `config.env` or the web UI's Settings. Use your own key and do not share it: its results may not be served to other people.
- Where `search_leakcheck` is limited for that reason: a web instance in restricted mode refuses it, with or without a key; with `OPENOSINT_TRUSTED_PROXY=true` the server's key is never used for web requests, and phone and domain searches say so; OpenOSINT Cloud does not offer it. `investigate_graph` runs it without the key.
- After keyless matches, the CLI and the MCP server add one line with a link to get a LeakCheck key. It is not part of JSON results, the entity graph, the list of checks or the web UI.
- `docs/integrations/leakcheck.md`.
- LeakCheck is the Featured Integration sponsor for Breach / Compromised-Credential Data: named in the README, on the website, in the CLI banner, in `openosint sponsors` and in the web UI, which shows "Powered by LeakCheck" under its results.

### Changed
- `/api/sponsors` no longer returns the `contact` of a sponsor.
- `OPENOSINT_INVESTIGATION_ONLY=1` also removes LeakCheck's referral parameter (`from`) from its links.

## [2.42.0] — 2026-12-19

Everything below applies with `OPENOSINT_INVESTIGATION_ONLY` off, unless it says otherwise.

### Changed: behaviour you may need to act on
- **`openosint exposure` no longer contacts the domain by default.** The TLS and HTTP-header checks, the DKIM selector probes and queries to the domain's own name servers run only with `--allow-active` (accepted before or after the command, or `OPENOSINT_ALLOW_ACTIVE=1`). In an interactive terminal the command asks first, "This will contact <domain> directly. Continue? [y/N]", and the default is no. In a script, a pipe or without a terminal it does not ask: it runs the passive parts and says how to enable the rest. The grade appears only when the active checks ran; otherwise `grade` is `null`. **Scripts that read the grade must add `--allow-active`.** With only contacting checks selected and no permission, it exits with 2.
- **Exit codes.** A direct lookup that did not complete (network failure, timeout, missing key, refused input) now exits with 1 instead of 0. "Nothing found" is a completed lookup and still exits with 0. `multi` exits with 2 without a usable provider or for a missing target file, and with 1 when no target was investigated. `exposure` and `playbook` still exit with 0 when every check failed.
- **The AI provider of `multi` and of the MCP tool `investigate_multi`.** They always used Anthropic, also with `--provider ollama` or `openai`, and sent the target there; without an Anthropic key, only with recent versions of Anthropic's library (seen with 2.23.0, not with 1.17.0 or earlier). They now use `--provider`, then the new `OPENOSINT_PROVIDER`, then the only provider that is configured. With none, or with several and no choice, they stop and send nothing. **MCP setups with more than one provider must set `OPENOSINT_PROVIDER`.**
- **The AI provider of the web chat.** It follows the same rule. `OPENOSINT_PROVIDER` decides, also over the page's selection and over a key typed in the browser. With several providers configured (`ANTHROPIC_API_KEY`, `OPENAI_BASE_URL`, `OLLAMA_HOST`) and no choice, it stops and sends nothing; before, it used Anthropic. **Web setups with more than one provider must set `OPENOSINT_PROVIDER`.** With none, it still looks for a local Ollama.
- **An address setting with an unencoded `/`, `#` or `?` before an `@` is refused.** This applies to `OPENAI_BASE_URL`, `OLLAMA_HOST`, `OPENOSINT_PROXY_URL` and their flags, in every interface. In a user name or password, write `/` as `%2F`, `#` as `%23` and `?` as `%3F`. The rule also stops an address that works today and has an `@` in its path: **`https://host/v1/a@b` must become `https://host/v1/a%40b`.** It applies also to an address typed in the web page's Settings: the page shows the message, and `/api/setup` does not save the address. The message names the setting and the fix, and repeats no part of the address. Nothing is sent. The command line exits with 2, or with 1 for the proxy.
- **Every answer written by an AI model starts with a list of checks, written by code**: what was found, not found, failed or not run. The list comes from the recorded tool runs only, so it is there also when the model fails, returns no text or is cut short; a line then says why there is no text. "No checks were run" means that no tool ran. The model's text follows, labelled as written by an AI model. In a conversation (REPL and web chat) each message lists its own checks: one that runs no tool says "No new checks were run for this message" and points to the earlier lists. A saved report lists the checks of the whole conversation once. This applies to the REPL, `multi` (each target and the combined result), the MCP tool `investigate_multi`, saved reports and the web chat, also with a key typed in the browser. **Programs that parse an answer will see the list before the text.**

### Fixed
- **`search_ip2location` said "Proxy: No, VPN: No, TOR: No, Datacenter: No, Threat: clean" when the source had not said so. This is in 2.41.0 and earlier.** It ignored the top-level `is_proxy`, also when it was true, and read a data-center field that does not exist. It now prints `is_proxy`, `fraud_score` and every `proxy` field with the source's own names and values, and names each of `is_proxy`, `is_vpn`, `is_tor`, `is_data_center` and `threat` that the source did not send as `[not checked]`. **Check again any address you cleared with this tool.** The old lines (`Proxy: No`, …) are gone.
- A check that failed or did not run is no longer reported as "nothing found" in the cases we know of. Corrected: DNS (a failed lookup was reported as "No SPF record… anyone can spoof"), sherlock and holehe (sites that failed or blocked the request, and runs that failed), sublist3r (empty output), psbdmp, WHOIS, GitHub commit e-mails, Censys (any error text with "not found"), phoneinfoga (a failed run with some output), failed search queries and empty steps in playbook reports, lookalike counts in the exposure report, and empty answers in `multi`. The self-hosting document lists the known cases that remain.
- When part of a lookup fails (SPF or DMARC in a DNS check, some sites of sherlock or holehe), the list of checks shows that part as failed, in AI answers and in playbook reports. A playbook report no longer says "no SPF record" or "no DMARC record" when that lookup failed.
- `search_domain` no longer reports sublist3r's error text as a subdomain. Only valid host names under the domain count; without any, the lookup failed.
- An empty or unexpected reply with status 200 is a failed check. In 2.41.0 and earlier it read as an answer: "No breaches found" in the breach search, "Malicious: 0" in VirusTotal, "Abuse Confidence Score: 0%" in AbuseIPDB, "No users found" in GitHub and "No Shodan results found" in Shodan.
- **A failed AI request could show the provider's raw reply to the user. This is in 2.41.0 and earlier.** The reply can repeat parts of the request. It could appear in the REPL, in `multi` and its saved reports, in MCP results and in the web chat. Fixed: the message gives a short reason in our own words, without the provider's text.
- A tool that crashes is listed as a failed check. Before, it ended the answer and was not listed.
- Web chat with a key typed in the browser: a crashed tool, or a lookup refused by the local limit of 30 per minute, is a failed check. It was listed as "Found", or as "Nothing found" when the error began with "No". The server now decides the status and sends it with the result; the page no longer works it out from the text. The card of a failed check says "error", also with a key set on the server.
- GitHub: a search that GitHub did not finish (`incomplete_results`), or that counts matches without sending them, is no longer "No users found". Without matches the check failed; with some, they are shown with a `[not checked]` line. Shodan results that are counted but not sent are a failed check, and so is an empty list without a total. Results without a total say "total not sent", not "0 total".
- VirusTotal: a scan count that was not sent is named as not checked, never shown as 0; the counts that were sent are shown. Counts that are all zero, or belong to a URL scan that has not finished, are reported as not checked. An empty reply from IP2Location, or an error sent with status 200, is a failed check; the message gives the error's number only.
- **A user name or password inside a URL setting (`OPENAI_BASE_URL`, `OLLAMA_HOST`, `OPENOSINT_PROXY_URL`) could be written to the log. This is in 2.41.0 and earlier.** The command line logged it with `--verbose`; the MCP server, which now uses these settings, would have logged it by default. It is replaced by `***`. The shell's `config` command, the message that Ollama is not running, `/api/health`, `/api/chat/test` and `/api/openai/test` no longer show it either, also when the password contains `/`, `#`, `?`, `@`, `:`, `%` or a space. An error of the Ollama library could show part of such a password, also in an MCP answer. A proxy address without `://` after the scheme, such as `http:user:password@host`, is refused with "has no scheme"; no part of it is shown, the host included. If you used such a URL, check old logs and change the password.
- **Part of a password typed in the web page's Settings could be written to the server's log. This is in 2.41.0 and earlier.** It needed `OPENOSINT_ALLOW_CLIENT_BACKEND` and `OPENOSINT_ALLOWED_BASE_URLS`, both off by default, and an AI server address with an unencoded `/`, `#` or `?` in its password. Such an address is now refused before anything reads it. For this one, and for any other address that cannot be read, the log gets a short line of our own, without the address and without a traceback. If you used such an address there, check old logs and change the password.
- Web page, Settings: Save says when the Base URL was not accepted. It said "Saved", also when the server had not saved it. `/api/setup` gives the reason in `message`, and no longer saves an address whose port is not a number.
- An answer that the AI provider cut off says so in its last line: "This answer was cut off by the AI provider." That line, and the one about the tool call limit, stay when the filter removes the text above them and when `multi` or MCP shortens the answer.
- Web chat: when the connection to the server breaks while a tool runs, the list of checks has that tool on a line of its own, "Not completed", and its card says so. With a key typed in the browser, when the server answers again at once, the tool is listed under "Failed" instead. Before, it was listed under "Not run", and the next message could say "No checks were run". Without any news of what ran, the answer says that the connection broke, and the next message says "No new checks were run for this message".
- Web chat: the list stays when the connection or the stream breaks, and a later message still knows the checks of an answer that had no text. A tool without its API key no longer stays marked "running".
- Web chat: with several AI providers configured and none chosen, the header says so. It said "Not configured", and the first-run card appeared.
- "Not registered" (RDAP, WHOIS) and "no record" (VirusTotal) are answers, no longer errors. WHOIS recognises it for some endings only, such as .com; for others it reports an error.
- The AI model's text passes a filter that drops some sentences claiming an absence no check supports. It is not reliable: 10 of 25 false sentences got through in English, 14 in Italian, 20 in Spanish. When an SPF or DMARC lookup failed, sentences that contain `SPF`, `DMARC`, `_dmarc`, `v=spf1` or `v=DMARC1` are dropped in any language; other names, such as "SPF1" or the long form of DMARC, are not recognised. Most sentences that only hint at a missing record get through: of 20, 16 when the SPF lookup failed, 17 when DMARC failed, 15 when both did. Claims about proxy, VPN, Tor or threats need `search_ip2location` to have received that field. The list of checks is the authoritative part.
- Usernames, e-mail addresses, domains, IP addresses and phone numbers are checked before any program or request starts; a malformed one, such as a username with spaces, is refused. `multi` no longer treats the path of a missing file as a target.
- sherlock uses the site list installed with it, and leaves out the results of the sites its maintainers list as false positives. No list is downloaded at run time (2.41.0 downloaded it from `data.sherlockproject.xyz`).
- The Enter key sends the message in the web chat.
- A model that is not installed in Ollama gives a clear message instead of a traceback. Most network errors are described in plain words.
- `/docs/` of the local server: pages are styled and their links work; the Docker image includes them, without the videos; a `pip` install says that they are not included.
- Install guide: the `docker compose run` command works. CI runs the commands of the guide.

### Added
- `OPENOSINT_INVESTIGATION_ONLY=1`, in the environment or in `config.env`: no update checks by holehe and sherlock, no satellite background in the Globe view, no Investigator Board note and no "Star on GitHub" prompt; sponsor names stay, with links that carry no campaign or referral parameters. Where an update check cannot be skipped, the search refuses to run. Off by default.
- `OPENOSINT_PROVIDER` and `OLLAMA_MODEL`. The command line now also reads `OLLAMA_HOST` as the default of `--ollama-host`: if you had set it for something else, it takes effect.
- `outcome` in JSON results: `found`, `not_found` or `not_checked`. `error` is now filled when the check did not complete; before, it stayed `null` for failures a tool reported as text.
- MCP results of a check that failed, is turned off or lacks a key have `isError: true`.
- `docs/self-hosting-for-public-bodies.md`: the hosts we know of, what was verified and what was not, where data is stored, and the known limits.
- `publiccode.yml` (standard 0.7.0), in English and Italian.

### Changed
- Results of sherlock and holehe have a new layout: they say how many sites gave no answer, and holehe's list shows only the sites where the address is registered.
- Playbook reports end with a list of checks, and say "Not checked" where they said "Step error" or "No results found". The exposure report says "none in the checks that completed" when some checks did not.
- The report layout asked of the AI model has no fixed "Online Presence" and "Data Breaches" sections any more: it writes sections only for tools that returned something.
- With a key typed in the browser, the answer is not shown when the local server cannot make the list of checks, and nothing is sent when the server's settings cannot be read.
- `exposure` describes the full e-mail check as "asks the domain's name servers"; before, as "passive".
- The REPL's `save` command also saves the list of checks of an answer that failed.
- Documents: claims that were too strong are corrected, among them "every finding cites the call that produced it". It was also in the home page's search description, its link-preview text and the preview image, and in other words in the visible text of the home page. Five dated blog posts carry a correction.
- The Docker image includes the Ollama and OpenAI clients and the documentation pages, so it is larger. `docker-compose.yml` adds `host.docker.internal`, so that the container can reach a model server on the same computer.
- The Investigator Board note no longer appears after a result that is a failure or a refused input.
- Failed lookups are logged at level info in most tools, no longer as warnings; the library's own error text is at level debug.
- The website's analytics script loads on openosint.tech only. Pages served locally at `/docs/` do not load it.
- The law-enforcement and defence pages, and their PDF briefs, say what was verified, on which version and date, and what was not, phoneinfoga included.

### For programs that import the package
- `multi_target.run_multi_target()`: `api_key` is **deprecated** but still works, in the same position; it gives a `DeprecationWarning`. Use the new `make_agent` (see `openosint.providers`). Without either, the configured provider is used. `OPENOSINT_PROVIDER` wins over `api_key`.
- `run_multi_target()` raises `AllTargetsFailed` when no target was investigated; its text is the summary that was returned before. It raises `ProviderError` (a `ValueError`) without a usable provider.
- `multi_target.parse_targets()` raises `ValueError` for the path of a file that does not exist.
- `agent.run()` returns the list of checks **of this message**, a label, and the model's filtered text in `content`. `content` stays empty when the model failed or returned no text. New in `AgentResponse`: `checks`, the list of this message alone, also when `content` is empty; and `report`, never empty, with every check of the conversation once, then the text or the reason why there is none. `tool_calls` is now filled also after an error. `error` no longer contains the provider's own text. `checks_report.narrative_of()` returns the model's text.
- `run_domain_osint()`: "Scan error: sublist3r returned no subdomain…" instead of "No subdomains found". Results contain a `[not checked]` line.
- `run_email_osint()`, `run_username_osint()`: new layout; an error when no site answered.
- `run_rdap_osint()`, `run_whois_osint()`: "No … record exists" for an unregistered name instead of "Scan error"; WHOIS without usable data is an error.
- `run_virustotal_osint()`: "No VirusTotal record exists for this target." instead of "Scan error"; "Scan error" for an empty reply, and a `[not checked]` line when scan counts are missing, which names them when others were sent.
- `run_breach_osint()`, `run_abuseipdb_osint()`, `run_github_osint()`, `run_shodan_osint()`: "Scan error" for an empty or unexpected reply.
- `run_censys_osint()`: rate limit, authentication and other failures start with "Scan error:".
- `run_dns_osint()`: "Scan error" when no lookup was answered, `[not checked]` lines when some were not.
- `run_paste_osint()`, `run_github_osint()`: an answer in an unknown format is an error.
- `providers.make_agent()` raises `ProviderError`, and `proxy.get_proxy_url()` `ProxyConfigError`, for an address that is refused (see "behaviour you may need to act on"). The agents return it in `error`.
- `run_ip2location_osint()`: new lines for the proxy and threat fields, see "Fixed".
- Network errors have shorter texts, and malformed input returns "Scan error: Invalid …" before any request. **Code that matches the old wording will stop matching.**
- `run_username_osint_structured()` raises `InvalidInput` (an `OSINTError`) for a malformed name and `ToolExecutionError` when no site answered. `build_sherlock_site_data()` reads the installed list and downloads nothing.
- `format_tool_result()` and `to_json()` add `outcome` and fill `error`. `RecordSet` has a new last field, `failed`. `compute_email_security_grade()` can return `"unknown"`.
- `POST /api/run/{tool}` adds `outcome` to every reply, and a crash reads "Internal error: ...". `POST /api/checks` expects that `outcome` with each call; a call without it counts as failed. `tool_result` events of `/api/chat` have it too.
- `checks` events of `/api/chat` have `if_lost` before a tool runs: the list to show when nothing more arrives. `POST /api/checks` gives it when the request names the tool in `started`.
- The tests of the web page's code need Node 20.11 or later; with an older one they are skipped, with a message.
- `run_exposure()`: `passive=False` is new and the default behaviour is unchanged. The reason code `dkim_skipped` is new.
- `/api/chat`: a new event `checks` carries the list. It comes before the first text, says "Checks in progress" while a tool runs, and follows each tool result; each one replaces the one before. "No checks were run" is only sent when the turn has ended. An answer without text ends with a `text` event that says so; a failed model gives an `error` event that starts with "The AI model failed:". Text arrives sentence by sentence. `model` is now empty by default and means the configured provider; `ollama_host` and `ollama_model` default to the server's settings. `POST /api/checks` is new. `/api/health` returns `ai_backend: "none"` when several providers are configured and none is chosen (before: the first one), and adds `investigation_only`, `provider` and `configured_providers`, `/api/policy` adds `provider`, and `/api/chat/test` and `/api/openai/test` can add `message`.
- Private functions with a new return type: `search_dns._query` (can be `None`), `search_github._discover_emails` (a pair), `_format_email_results`, `_format_username_results` and `_format_domain_results` (can raise).

### Known limits
More are in `docs/self-hosting-for-public-bodies.md`.
- Web chat: if the server stops just before its message that a tool started arrives, a later tool can still appear under "Not run", although it had started.
- An Ollama address with a user name and password works in the web page only. In the shell, `multi` and MCP the login is not sent, so a server that asks for it refuses the request (HTTP 401).
- Notices in an RDAP reply that data was left out are not read.
- Censys, Shodan, GitHub and `search_paste` show the first results only.
- The "FLAGGED" line of `search_ip2location` ignores `is_spammer` and `is_botnet`; their values are shown.
- With Anthropic, the shell, `multi` and MCP do not show the text of an answer that reached the length limit; they say why.
- The `DeprecationWarning` of `run_multi_target(api_key=...)` is not shown by default.

## [2.41.0] — 2026-12-14

### Added
- Bright Data promo code `openosintbd` (30% off the first SERP API / Web Unlocker payment) next to every referral link: CLI and MCP missing-key messages, the `dorks` hint, `setup brightdata`, web UI Settings, README, llms.txt, .env.example and the docs pages. Defined once in `openosint/brightdata.py` (`PROMO_CODE`, `PROMO_TEXT`, `PROMO_LAST_DAY`); the CLI stops showing it after 2027-03-13 (the code expires 2027-03-14), and `OPENOSINT_NO_REFERRAL_LINKS=1` removes it with the referral link. The Bright Data docs page and `setup brightdata` also say where to enter it (Billing → Apply a promo code). Web UI Settings shows it on the API key field only; the zone fields keep the disclosure.

### Changed
- Bright Data errors follow what Bright Data's product team confirmed. HTTP 407 with `x-brd-err-code: client_10020` now says the account is suspended because the free credits ran out and there is no balance, and links https://brightdata.com/cp/setting/billing; the batch stops there. In `setup brightdata`, a 403 when adding a zone says the API key must belong to a user with Admin or Ops permission (Account settings) and falls back to the dashboard steps. `client_10100` now says the zone reached its usage limit and links https://brightdata.com/cp/zones (it is a limit set on the zone, per Bright Data's error catalog), no longer that free credits may be used up. Other zone refusals say that without verification (https://brightdata.com/cp/kyc) an account can only create ISP and Datacenter zones; a 403 when listing zones says the key's permission level does not allow it and offers an Admin or Ops key or the dashboard steps. Messages show `x-brd-status-code` when present instead of the Direct API's outer 200. Every billing link is https://brightdata.com/cp/setting/billing. HTTP 5xx from Bright Data and timeouts link the status page, https://brightdata.com/network-status. The token check stays `GET /zone/get_active_zones`, which uses no credits.

## [2.40.0] — 2026-12-13

### Added
- A one-time note about the hosted Investigator Board, from the maker of OpenOSINT, after an investigation that succeeded and found something. Web UI: a dismissible card under the answer, once per page session, gone for good once dismissed (stored in localStorage). REPL: one panel after the answer, once per session. CLI subcommands: one line after the output, only when stdout is a terminal; never with `--json`, when piped, or for `exposure --report`. MCP: one `[show_user]` line, once per server process, sent as its own content block after the tool result (never inside it, never with `json_output`). Never shown after an error, a missing key or an empty result.
- Each interface links with its own `ref` (`oss-webui`, `oss-repl`, `oss-cli`, `oss-mcp`), all in one table, `PLACEMENTS` in `openosint/board_invite.py`. No telemetry and no network call: the link is the only thing that leaves, and only when clicked.
- `OPENOSINT_NO_BOARD_INVITE=1`, in the environment or in `config.env`, turns the note off everywhere. It is off by default with Ollama. For the OpenAI-compatible provider the endpoint address decides, not the provider type: on only for api.openai.com and a short list of well-known hosted APIs (`HOSTED_MODEL_HOSTS`), off for localhost, loopback and private addresses, `.local` and `.internal` names, and any host not on that list. The same rule applies in the CLI, the REPL and the web UI.

## [2.39.0] — 2026-12-13

### Changed

- A tool that lacks a key now shows where to get one to the person, not only to the model. Web UI: a card with a clickable link and its note, once per tool per session, and https links in tool output are clickable. REPL: the missing-key result is printed once per tool per session. MCP: the result asks the model to show the "Get one" line as written, once per tool per session. The Agent Skill does the same. The referral disclosure always stays with the link; `OPENOSINT_NO_REFERRAL_LINKS=1` still gives a plain link with no commission wording. The message also says "This tool is enabled; it only needs …", so an agent no longer reports a tool as disabled when only its key is missing.
- `openosint dorks` ends with one line on stderr saying how to get these results live: with Bright Data set up, `uvx openosint search-dorks-live <target>`; otherwise the guided setup command and the signup link with its disclosure. `--json` output is unchanged.
- Hints and docs name `uvx openosint setup brightdata`; a uvx install has no `openosint` on PATH.
- README and tools-page Bright Data rows link to the setup page (/docs/bright-data/) instead of Bright Data product pages; llms.txt links carry their own `sid1=llms`. The README Quickstart has an optional live-search step. The first link on the Bright Data docs page is the tracked signup link.
- Every Bright Data referral link takes its base URL from one table, `PLACEMENTS` in `openosint/brightdata.py`, one entry per placement; `scripts/build_site.py` rewrites the links in `README.md`, `llms.txt` and `.env.example` from it, and `--check` fails if they drift.
- `openosint setup brightdata`: when Bright Data refuses to add a zone, it no longer says the token was rejected (it was accepted moments before). It says the account may need verification or the token's role may not allow it, links "Create an API" (https://brightdata.com/cp/web_access/new), and prints the manual steps. Zone steps and the zone-not-found error link the same page, and https://brightdata.com/cp/zones for existing zones.

## [2.38.2] — 2026-11-15

### Changed

- The Bright Data link surface `demo` is removed (the public demo at demo.openosint.tech is being retired). A network-exposed web UI is `webui-remote`, a loopback one `webui`; `PUBLIC_DEMO_HOST` and the `OPENOSINT_ALLOWED_HOSTS` check that selected `demo` are gone. The local `openosint web` UI is unchanged.
- The public demo at demo.openosint.tech is retired (it now redirects to the OpenOSINT Cloud app). The README "Live demo" link and the demo deploy and setup steps in RELEASING.md are gone; SECURITY.md, the privacy policy and the sub-processors page no longer describe it as live; the demo terms and privacy notice stay as a past-tense record. The local `openosint web` UI is unchanged.

## [2.38.1] — 2026-11-14

### Fixed

- GDELT news lookups no longer fail when `lastupdate.txt` names a file GDELT has not published yet. GDELT was seen listing a slot whose file, and the three before it, answered 404; because only the newest file was tried on a cold start, every lookup reported the source as unavailable. On a 404 for the newest file the tool now walks back up to `OPENOSINT_GDELT_FALLBACK_SLOTS` earlier 15-minute slots (default 8, 0 to 32; 0 turns it off). Only a 404 walks back: any other failure is still reported as an outage.

## [2.38.0] — 2026-11-05

### Added

- `openosint setup brightdata`: a guided, opt-in setup for the Bright Data tools. It explains what Bright Data is used for, asks before opening the signup page (a plain `brightdata.com` link with `OPENOSINT_NO_REFERRAL_LINKS=1`), reads the token hidden, validates it by listing your zones (`GET /zone/get_active_zones`, never the billable request endpoint), then uses an existing zone or, only after an explicit yes, creates a SERP API or Web Unlocker zone (`POST /zone`, documented as "Add a Zone"; Admin or Ops role). Values are saved to `config.env` at 0600, a saved value is replaced only after asking, and a user who is already set up is told so with no signup link. It refuses to run without a terminal (exit 2). The missing-key message now mentions it. The signup step also tells you that signing up with a work email is the safer choice if you use Bright Data at work.
- New docs page "Using OpenOSINT with Bright Data" (`/docs/bright-data/`) with the setup steps and the exact messages you can see. A test fails if the quoted output drifts from the code.

### Changed

- Bright Data referral links are built in one place (`openosint/brightdata.py`) and routed per placement: signup steps use the Signup link, `search_dorks_live` and `search_footprint` the SERP API link, `scrape_url` the Web Unlocker link, anything else the base link. Each link carries `sid1` (surface), `sid2` (moment) and `sid3` (tool) next to the UTMs, and every place a link appears states that OpenOSINT earns a commission. `OPENOSINT_NO_REFERRAL_LINKS=1` still replaces all of them with plain `https://brightdata.com` and drops the commission wording.
- The missing-key message is worded for where it is shown. The last line names the right place per interface (CLI: environment or `config.env`; MCP: the client's `env` block, then restart; web UI and demo: Settings). For the Bright Data tools it lists the dashboard steps for exactly the settings still missing (sign up, copy the token from account settings, create a SERP API or Web Unlocker zone) and no longer drops the zone guidance. A user who already has a token and only lacks a zone is not shown the signup link. `scrape_url` no longer makes a new user hit the passive-mode refusal and then the missing-key error in sequence: the refusal now carries an `also_needed` field and both are shown together.
- Bright Data errors are now classified in one place (`openosint/brightdata_response.py`) for `search_dorks_live`, `search_footprint` and `scrape_url`. `search_dorks_live` and `search_footprint` stop at the first account-level failure instead of sending every query, and the result names the cause: token rejected (with the account settings page), zone not found (with the variable to set), a possible usage limit (`x-brd-err-code: client_10100`, worded "may mean your free credits are used up" because Bright Data does not document it), or a Bright Data-side 500/502/503/504 (never blamed on your key; retry, then contact Bright Data support). Results gathered before the stop are kept.
- `scrape_url` and `search_footprint` now read Bright Data's `x-brd-*` outcome headers, as `search_dorks_live` already did. `scrape_url` now tells a block from the target's own answer: a CAPTCHA or protection page is an error, while the target's own HTTP status (404, 410, 401, 5xx) is returned as a `[Target returned HTTP N]` line followed by the page body, because a removed page or profile is itself a finding. For the SERP tools a non-200 from the search engine is still a failure.
- Invalid-key and wrong-zone messages no longer include the Bright Data signup link: you already have an account, so they point at your token page or billing page instead.

## [2.37.1] — 2026-11-05

### Security hardening

- A legacy package-root `.env` is no longer copied into `~/.openosint/config.env` automatically. Before this change, the first start of the CLI, web server or MCP server from a source or editable checkout (and only when `config.env` did not exist yet) copied every known setting from that `.env` (up to 16 names, 11 of them secrets: Anthropic, OpenAI, Shodan, VirusTotal, Bright Data and others) into the data directory without asking. The copy was announced on stderr only, which MCP hosts and the web UI usually hide. The file was created user-only (0600), but the directory kept its existing mode if it already existed. The copy also made the stale-key problem below possible.
- Stale-key shadowing: `config.env` takes priority over a legacy `.env`, so after you rotated a key in the `.env`, the older copied value kept winning silently. When both files define the same setting with different values, startup now prints a warning that names the winning file, the overridden file and the setting names (never values).
- New explicit command: `openosint config import [--from PATH] [--only KEY,...] [--yes]` copies settings from a `.env` after listing the names and asking for confirmation (non-interactive use needs `--yes`). It never overwrites a value already in `config.env`, leaves the `.env` in place, and offers to set the data directory to 0700 when it is readable by other users. A startup hint tells you when a package-root `.env` has settings that are not saved.
- Migrating: nothing breaks. Your `.env` is still read as before at lower priority than `config.env`. If an earlier version already copied it, `config.env` already holds those values; compare the two files and delete whichever you no longer want.

## [2.37.0] — 2026-11-02

### Added

- Keyless CLI subcommands `openosint whois DOMAIN`, `rdap DOMAIN`, `ip ADDRESS`, `gdelt QUERY` and `dorks TARGET`, each with `--json` (same envelope as `dns`: `tool`, `target`, `timestamp`, `results`, `error`). They call the existing tool functions unchanged and go through `TOOL_POLICY` like the MCP tools (all five are passive). `gdelt` leaves out the raw GeoJSON block that only the web globe uses.
- Test that fails when `.claude-plugin/plugin.json` `version` differs from `pyproject.toml`.
- Agent Skill and Claude Code plugin. `skills/osint` (passive recon of a domain, IP or organization) and `skills/exposure` (wraps `openosint exposure`) follow the Agent Skills format and install with `npx skills add OpenOSINT/OpenOSINT`. `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` and `.mcp.json` make `/plugin marketplace add OpenOSINT/OpenOSINT` then `/plugin install openosint@openosint` work, and register the MCP server in passive mode (`uvx --from openosint==2.37.0 openosint-mcp`, no `--allow-active`; the skills and `.mcp.json` pin the release they were written for). The skill calls the CLI first, so it works on any agent without the MCP server, and uses MCP tools only when the server is connected. The default flow needs no API keys; the skill names the variable to set when a keyed tool would help, and requires every finding to cite the tool call that produced it. No tool behaviour changed.

## [2.36.1] — 2026-10-19

### Changed

- The Bright Data referral link now appears where Bright Data is named without a link: the README tool and CLI tables, the site tools table, the configuration page (with a one-line referral disclosure) and `llms.txt`. The "invalid API key" errors of `scrape_url`, `search_footprint` and `search_dorks_live` end with `Get a key: <link>`. Links carry UTM parameters; tool behaviour, arguments and return values are unchanged.

## [2.36.0] — 2026-10-15

### Added

- `run_exposure(..., checks=...)` and `openosint exposure --checks email,registration`: run only some of the four checks. `PASSIVE_CHECKS` (`email`, `registration`) never connect to the target, so a hosted service can stay strictly passive; `CHECK_NAMES` lists all four. Both are part of `openosint.exposure.api`. An unknown name, an empty selection or a bare string raises `ValueError` before any network call. The default (`checks=None`) is unchanged.
- `ExposureReport.not_run` (and `"not_run"` in `to_dict()`): the checks left out by a selection. It is empty for a normal run.

### Changed

- A report from a selection is **not graded**: `grade` and `score` are `None` and the terminal and HTML reports say "Not graded" (EN and IT). A letter computed from some checks would read like a full result. A run that selects all four checks is graded exactly as before.

## [2.35.0] — 2026-10-13

### Added

- `openosint.exposure.api`: the supported library API of the exposure engine (`run_exposure`, `ExposureReport`, `render_html`, `normalize_domain`, `registrable_domain`, `DomainNotRegistered`).
- `openosint exposure --public-only` (and `run_exposure(..., public_only=True)`), for hosted use. The TLS and header checks resolve the host once, refuse it when any answer is non-public (loopback, private, link-local, CGNAT, multicast, reserved, IPv6 ULA, and IPv4-mapped forms), and connect to the vetted IP with SNI and certificate verification against the hostname. Redirects are followed by hand (at most 3, https on port 443 only) and every hop is vetted and pinned the same way. A refused target is reported as a skipped check. Environment proxy settings are ignored in this mode. Off by default; behaviour without the flag is unchanged.

## [2.34.0] — 2026-10-11

### Added

- `openosint exposure DOMAIN`: a passive, point-in-time external exposure report graded A-F (beta, no AI provider needed). Checks email authentication (SPF, DMARC, DKIM, MX), TLS, domain registration (age, expiry, DNSSEC via RDAP) and security headers. Email and RDAP checks use DNS or the registry only; the TLS and header checks contact the target on port 443. It does not scan ports, log in or collect personal data, and the grade is not a compliance certification.
- `--json` for structured output, `--report FILE.html --lang it|en` for a self-contained, printable HTML report with top priorities, passed checks and a glossary, and `--resolver IP` to choose the recursive DNS resolver.
- `--lookalikes`: DNS-only search for registered typo, homoglyph and TLD-swap domains. Never part of the score or grade.
- DNS lookups for the domain's own email records (MX, SPF, DMARC, DKIM) go to its authoritative nameservers, with retries and a recursive fallback, so the grade does not depend on stale resolver caches. Lookalikes and third-party SPF includes use the recursive resolver. Common provider DKIM selectors are probed concurrently.

### Changed

- The report format is beta and may change; the HTML report footer shows its `report_version`.

### Fixed

- DNSSEC evidence reads "DNSSEC: not signed" instead of a Python dict repr; a test now scans all evidence for dict and list reprs.

## [2.33.1] — 2026-10-10

### Fixed

- Web UI: the "Tools & noise level" section, including the "Enable active tools" toggle, is now in the main Settings panel in both local and demo mode. In local mode it was hidden inside the collapsed "Use only for this browser session" section. In demo mode the toggle stays locked with its existing message.
- The `search_virustotal` noise note is now self-contained: "URL submission is a separate active mode, off by default: it makes VirusTotal fetch the URL and makes it visible to the VirusTotal community." It no longer says "see the next row", which made no sense in the web UI, tool descriptions and MCP clients. The README table and a new drift test keep it in sync.

## [2.33.0] — 2026-10-10

OpenOSINT is now passive by default. Agents and MCP clients are only offered tools that query third-party data sources or compute locally; noisy and target-touching tools are an explicit opt-in. Every agent loop has a per-request tool-call cap, every tool carries a noise label (web UI, tool descriptions, README table), and the docs no longer claim that hallucination is impossible.

> ### ⚠ Behavior changes
>
> **OpenOSINT is now passive by default, everywhere** (CLI, REPL, web UI, MCP server, Cloud gateway, playbooks, `investigate_graph`).
> Agents and MCP clients are only offered tools that query third-party data sources or compute locally. These tools are **off until you opt in**:
> `search_username`, `search_email`, `search_domain` (noisy), `scrape_url` (touches the target), `search_phone` (unverified), VirusTotal **URL submission** (VirusTotal fetches the URL and the community can see it), and the 9 DKIM selector probes inside `search_dns`.
>
> **To restore the old behavior:** pass `--allow-active` (CLI/REPL/web/MCP server), set `OPENOSINT_ALLOW_ACTIVE=1`, or use Settings → "Enable active tools" in the web UI. A public or demo instance can never enable them.
>
> Direct CLI subcommands (`openosint username …`, `email`, `scrape`) now exit with code 2 and a message unless `--allow-active` is given.
>
> **Every agent loop is now capped at 15 tool calls per user request** (`OPENOSINT_MAX_TOOL_CALLS`; each new message resets it), and `investigate_multi` shares one cap of 30 across all targets (`OPENOSINT_MAX_TOOL_CALLS_MULTI`). When the cap is reached the investigation stops with an explicit message. Before this, the Anthropic, Ollama and OpenAI-compatible agent loops had no limit.

### Added

- `openosint/tool_policy.py`: one classification per tool (`passive` / `touches target` / `noisy` / `unverified` / `inherits`) with an honest one-line note, used by every surface. A test fails if a registered tool has no label.
- Noise labels in the web UI Settings tool list, in tool descriptions sent to agents and MCP clients, and in a generated README table.
- `--allow-active` (CLI, `openosint-mcp`), `OPENOSINT_ALLOW_ACTIVE`, `POST /api/policy` and a Settings toggle.
- Disabled tools return a structured `disabled_in_passive_mode` result explaining how to enable them.
- `GET /api/policy` (mode, cap, list of active tools).

### Changed

- `search_dns` no longer runs DKIM selector probes in passive mode and says so in its output.
- `investigate_graph` routes only to passive tools in passive mode and spends the same per-request cap.
- README, docs and the hallucination article no longer claim that hallucination is "structurally impossible". The accurate claim: tool results come from real executions and every finding is shown with the tool call that produced it; the model can still misread or misattribute them, and AI output is a lead, not proof.
- `search_domain` is no longer described as "passive": it scrapes search engines and aggregators from your IP.

### Removed

- RapidProxy is no longer listed as a sponsor (README, SPONSORSHIP.md, docs pages, `sponsors.json`); its integration page and logo assets are deleted.

### Fixed

- The Ollama and OpenAI-compatible agent loops (CLI/REPL and web chat) could loop on tool calls with no bound.
- Upstream banners, social and donation lines (sherlock's OSINTSearch promotion, holehe's Twitter/GitHub/donation lines, sublist3r's banner) no longer appear in `search_username`, `search_email` and `search_domain` results. The credit is OpenOSINT's own line: results now end with "Results via sherlock / holehe / sublist3r (project URL)".
- In demo mode on a loopback bind (`OPENOSINT_DEMO_MODE`), `restriction_reason` no longer says "this instance is not bound to loopback"; it reports the real reason, in `/api/health`, `/api/policy` and the Settings UI.

## [2.32.0] — 2026-10-09

Live geolocated news is back on the globe, via GDELT's 15-minute GKG feed (the GDELT GEO API was retired). Headlines now show on globe points, results accumulate across searches, the globe flies to new results, and the Globe nav shows an "N places" badge. Also fixes the news-before-globe race, the blank coverage pill, the dropped bounding box, and the Alpine warning on user messages.

> **New environment variables** (all optional): `OPENOSINT_GDELT_WINDOW_HOURS` (default `6`, max `24`), `OPENOSINT_GDELT_MAX_ARTICLES` (default `30000`), `OPENOSINT_GDELT_USE_PROXY` (default off).

### Changed
- `search_gdelt_geo` works again: the GDELT GEO 2.0 API it called was retired (HTTP 404), so it now reads GDELT's 15-minute GKG article feed (`data.gdeltproject.org`, keyless) and keeps a rolling window in memory (default 6 hours; `OPENOSINT_GDELT_WINDOW_HOURS`, hard cap `OPENOSINT_GDELT_MAX_ARTICLES`, oldest dropped first). Same tool name, same GeoJSON point shape and `[service_unavailable]` result. Query matching is against headlines and URLs (`"phrases"`, `OR`, `*`), country-level mentions are dropped, and points now carry `title`, `url`, `domain` and `tone`.
- Lazy and polite: nothing is downloaded until the tool is first used. The first search loads only the newest file; older files load on one background thread, one download at a time. Upstream load is one file per 15 minutes regardless of how many searches run. The result and the globe say how far back they cover ("News: last 15 min — older articles still loading").
- Downloads are fail-closed: https `data.gdeltproject.org` only, no redirects, compressed and decompressed size caps, per-field length caps, URL validation; any violation returns the structured service-unavailable result.
- The globe shows the headline and domain of a news point as plain text; box-select now asks for query `"*"` in the selected area, and a search with no matches clears the previous search's dots.

- Globe: news accumulates per conversation across searches, the camera flies to new results, and the Globe nav shows an "N places" badge (cleared with the trash icon).

### Fixed
- News that arrived before the globe was first opened was lost; the coverage pill could render blank; the Alpine warning on every user message (`msg.parts` on messages without parts) is gone.
- `POST /api/run/search_gdelt_geo` dropped the selected bounding box; `RunRequest` now accepts an optional 4-number `bbox` (HTTP 422 if malformed) and passes it to the tool.

### Added
- Opt-in live check: `OPENOSINT_LIVE=1 pytest tests/test_gdelt_geo_live.py`.

## [2.31.0] — 2026-10-06

Keys saved on this computer from the web UI, a first-run panel, clear messages for tools that need a key, the graph store and MCP graph tools without native builds, a new `search_rdap` tool, and a graceful fallback when the GDELT GEO service is down.

> **Behavior changes**
> - Keys saved from the web UI now go to `$OPENOSINT_HOME/config.env` (default `~/.openosint/config.env`, user-only permissions) instead of `<package root>/.env`. Precedence is real environment > `config.env` > legacy `.env`. A legacy package-root `.env` that would have been loaded is copied once, with a stderr notice (keys named, never values); the old file stays and keeps working.
> - A key saved in the UI while a real environment variable of the same name is set is stored but reported as not active (the environment wins on every start).
> - `/api/setup` now throttles repeated non-loopback attempts (HTTP 429) and its 403 explains the Docker case. The loopback / `OPENOSINT_SETUP_TOKEN` rules are unchanged.
> - Tool count is 21 (`search_rdap`).

### Added
- Graph store without native builds: `openosint.graph.ftm_compat` re-exports followthemoney when it imports and otherwise uses vendored `make_entity_id` / `Statement` / property types that produce byte-identical ids (enforced by a CI parity job against the real library). The `/graph` page, `/api/graph/*`, `graph_neighbors` and `graph_review_candidates` now work on a plain `uvx openosint web`; `graph_export` and dedup still need the `graph` / `graph-dedup` extras and say so.
- `search_rdap`: keyless RDAP domain registration lookup (registrar, dates, name servers, status) in the agent, MCP server and web UI.
- `GET /api/setup/status`, a settings catalog, a first-run panel (dismissible; what works with no keys, one-step AI provider, Ollama as the free local option) and a key form that lists every supported key, grouped, with where to get each.
- `OPENOSINT_SETUP_TOKEN` is passed through `docker-compose.yml`; the UI has a token field.
- CI: vendored-id parity job (`REQUIRE_FTM=1`, fails instead of skipping), key-survives-restart check on the `uvx` path, and Docker checks for the blocked-setup message and the token path.

### Changed
- Web UI Settings on a local install now leads with "Save on this computer" (all keys, grouped, including the OpenAI-compatible endpoint), which writes through `/api/setup` to `config.env`; the browser-only provider and tool-key fields moved behind "Use only for this browser session (not saved)". Each key shows whether it is configured (never its value) and whether an environment variable overrides a saved value. The public demo keeps browser-only keys and its copy unchanged.

### Fixed
- "Save to server" in the web UI did nothing: it iterated `this.apiKeys`, which was never defined. A 403 now shows the server's explanation instead of "Save failed".
- Every credentialed tool now returns one structured message when its key is missing (`Scan error` line, `[key_required] VAR, VAR`, a link per key, where to put it) and names all missing variables at once (Censys ID+secret, Bright Data key+zone). Sponsor and referral links carry UTM parameters.
- The keyless rate limiter now covers `search_github`, `search_email`, `search_username` and `search_domain`, and also guards `/api/stream/{tool}`, which bypassed it.
- The web UI reported holehe/sherlock/sublist3r as unavailable when installed next to OpenOSINT (the `uvx` case) because it searched only `PATH`; it now uses the same lookup as the tools. Missing-binary messages give the exact `uv tool install` command.
- Tests no longer read or write the developer's real `~/.openosint`.
- `search_gdelt_geo` now returns a clear "service unavailable" result when the GDELT GEO API fails (404, 429, 5xx, timeouts, malformed responses), and the globe shows a notice instead of failing silently.

## [2.30.0] — 2026-10-01

One-command install (`uvx openosint web`), Docker fixes, and CI that now runs on Ubuntu, macOS and Windows.

> **Behavior changes**
> - Docker now publishes the web UI on `127.0.0.1:8080` by default instead of all host interfaces. To expose it deliberately, run `OPENOSINT_BIND=0.0.0.0 docker compose up` (see the README Docker section for the security note).
> - `openosint web` exits with a clear message when the port is busy instead of printing a URL and then a raw uvicorn error.

### Added
- One-command web UI install: `uvx openosint web` (after installing [uv](https://docs.astral.sh/uv/)). The README Installation section now leads with it; `pip install openosint && openosint web` remains the documented fallback.
- `OPENOSINT_HOME` environment variable to relocate the data directory (`graph.db`, session history). Defaults to `~/.openosint`, so existing installs are unchanged; `OPENOSINT_GRAPH_DB` still takes precedence for `graph.db`.
- `openosint web` banner now prints the data directory and, when no AI provider is configured, a one-line notice. No network probe is made to print it.
- CI workflow `install-check`: tests and lint on Python 3.10 and 3.12, a clean `uvx` install (no keys, isolated HOME) with web and MCP health checks on Ubuntu, macOS and Windows, the graph extra on Ubuntu, and `docker compose up` on a fresh checkout with no `.env`.

### Changed
- `openosint web` binds its port before printing the URL or opening the browser. If the port is busy it exits with `Port N is already in use. Pick another one with: openosint web --port N+1` instead of printing a URL and then a raw uvicorn error.
- Docker: `.env` is now optional in `docker-compose.yml` (a fresh clone previously failed or created a directory named `.env`). The image installs the `graph` extra instead of `web` (which only added `playwright`), stores `graph.db` and history in an `openosint-data` volume via `OPENOSINT_HOME=/data`, and keeps UI-saved keys in that volume. A new `.dockerignore` keeps a local `.env` and `.venv` out of the image.
- **Behavior change:** `docker-compose.yml` now publishes the web UI on `127.0.0.1:8080` instead of all host interfaces. The setup endpoint accepts API keys, so LAN exposure should be deliberate: run `OPENOSINT_BIND=0.0.0.0 docker compose up` (see the README Docker section for the security note). Anyone reaching the container from another machine must set `OPENOSINT_BIND`.
- The MCP server's `serverInfo.version` now reports the OpenOSINT version (it reported the `mcp` library's version).
- 7 graph tests that exercise unimplemented `NotImplementedError` stubs are marked `xfail` (non-strict) so the suite is green.
- Package description says 20 tools, matching the tool catalog.
- Docker: `docker-compose.yml` sets `OPENOSINT_PUBLISHED_BIND` (derived from `OPENOSINT_BIND`) so a port published on loopback only is no longer treated as network-exposed, and defaults `OPENOSINT_ALLOWED_HOSTS=localhost,127.0.0.1` so the `Host` check is active. Only an exact `127.0.0.1`, `localhost` or `::1` lifts the restriction; unset, empty or anything else keeps it. The banner says when it is lifted. Never set it by hand when the port is reachable from other interfaces.
- Docker: `/app/.env` is a symlink to `/data/.env` that is no longer pre-created empty, so a fresh container logs no `Loaded .env` line until a key is saved.

### Fixed
- `/api/sponsors` returned 500 on pip/wheel installs because `sponsors.json` was not packaged. The file now lives at `openosint/sponsors.json` (still the single source of truth, also read by `scripts/render_sponsors.py`) and ships in the wheel; a missing file falls back to an empty list.
- `.mcp/server.json` described 16 tools; it now says 20, and the docs-consistency test checks it.

### Removed
- `.do/app.yaml` (DigitalOcean App Platform spec, unused).

## [2.29.1] — 2026-10-01

### Security
- Fixed: the local web server could be driven by any website open in the same browser while `openosint web` was running (advisory: [GHSA-2wrv-jxxj-r2xc](https://github.com/OpenOSINT/OpenOSINT/security/advisories/GHSA-2wrv-jxxj-r2xc)). The server now validates the `Host` header and refuses cross-site browser requests to every `/api/*` endpoint except `/api/health`, and `/api/setup` requires `Content-Type: application/json`. All users of the web UI should upgrade. The MCP server, CLI and REPL are not affected.
- New settings: `OPENOSINT_ALLOWED_HOSTS` (extra hostnames the server answers to; also the way to turn on `Host` checking on `--allow-remote` and Docker binds) and `OPENOSINT_ALLOWED_ORIGINS` (extra browser origins allowed to call the API). See the README Web UI section.
- Behavior change: reaching the UI through a name other than `localhost` or `127.0.0.1` on a loopback bind now needs `OPENOSINT_ALLOWED_HOSTS`. A browser-based front end on another origin needs `OPENOSINT_ALLOWED_ORIGINS`.

## [2.29.0] — 2026-09-17

### Added
- `openosint/tools/search_rdap.py`: RDAP (RFC 7482/9083) domain lookup tool — the structured-JSON replacement for WHOIS used by the `openosint-domain-recon` Apify Actor. Unlike legacy WHOIS, gTLD RDAP is required by ICANN policy to redact registrant PII by default, and nothing prints a terms-of-service banner to stdout.
- `openosint/tools/search_dns.py`: `mailProfile` classification (`"no-mail"` / `"sending"` / `"unknown"`) for `analyze_email_security()`, plus the `GRADING_RUBRIC` constant documenting the full A-F rubric. A confirmed non-mail domain (RFC 7505 null MX, or no MX at all, with a strict `-all` SPF authorizing no sender — `example.com` is the canonical case) is no longer capped for "missing DKIM"; DKIM isn't required for a domain that can't send mail in the first place.
- Structured (non-text) helper functions across the OSINT tools — `run_username_osint_structured()`, `build_sherlock_site_data()`, `collect_dns_records()`, `parse_rdap_domain()` — returning machine-readable dicts/dataclasses instead of formatted strings, for Apify Actors and other callers that need structured output rather than CLI display text.

### Changed
- `openosint-username-recon` Actor: monetization switched from per-(username, platform)-hit charging (`username-found`) to per-username charging (`username-scanned`, once per username that produces at least a partial result set). Fixes unpredictable run cost — a popular username matching 100+ sites previously cost over $1 at $0.01/hit; the new model is a flat $0.04/username. The Actor now checks the remaining charge budget before starting each username and stops cleanly if the next username wouldn't fit, and reports the number of sites skipped due to timeouts per username in both the run status message and a new `SUMMARY` key-value-store record.

### Fixed
- `openosint-domain-recon` Actor: a domain with a correctly locked-down non-mail posture (null MX, `SPF -all`, `DMARC p=reject`) was previously capped at grade C for "missing DKIM," even though a domain that can't send mail has no use for DKIM.

## [2.28.2] — 2026-09-14

### Fixed
- **With `--provider openai`, gpt-4o refused to run tools that use API keys**, reporting the credentials as missing even when correctly configured. Tool descriptions said "Requires <VAR>", which the model treated as a precondition it had to verify and could not. Tools are now always called, and whatever error they return is reported.
- README: optional features install via extras, e.g. `pip install "openosint[openai]"`.

## [2.28.0] — 2026-09-13

### Changed — BREAKING
- **Web UI: locally-held provider keys are now gated by bind address, not an
  env var.** Previously, whether a request could use a key from your `.env`
  depended on `OPENOSINT_DEMO_MODE`, which defaulted to off — meaning a
  server bound to a non-loopback interface used your keys for any caller
  unless you remembered to set that variable. It's now a network-exposure
  invariant: bound to `127.0.0.1`/`localhost`, keys work as before, no
  change needed. Bound to anything else (`--host 0.0.0.0` with
  `--allow-remote`, or an undeterminable bind address) — your keys are
  never used to serve a request; callers must supply their own, and
  `search_breach` is disabled outright regardless of key source.
  `OPENOSINT_DEMO_MODE` still exists but can now only add restriction, never
  remove it. **If you were exposing the web UI on your LAN and relying on
  your own `.env` keys with no other authentication in front of it, that no
  longer works** — see the README's Web UI section.
- **Cloud API: request logs no longer contain the target you queried.**
  `cloud/main.py`'s INFO-level root logger was letting every tool module's
  free-text log line (built for CLI/MCP debugging, and including the raw
  target) through. Cloud logging is now limited to a redacted customer
  identifier, tool name, elapsed time, and outcome status.
- **Web UI: a loopback bind behind a reverse proxy is no longer silently
  trusted.** A request carrying proxy-forwarding headers
  (`X-Forwarded-For`/`-Proto`/`-Host`, `Forwarded`, `CF-Connecting-IP`) is
  now treated the same as a non-loopback bind — local keys withheld, breach
  blocked — unless the new `OPENOSINT_TRUSTED_PROXY=true` is set. This is a
  separate variable from `TRUSTED_PROXY` (rate-limit IP attribution only,
  a lower-stakes setting some self-hosters already have on) — see the
  README before setting it, including the note that doing so makes you the
  controller for anyone the proxy relays to this instance.

### Deprecated
- `OPENOSINT_MODEL` is deprecated in favor of `ANTHROPIC_MODEL`, consistent with `OPENAI_MODEL`. The old name still works and logs a one-time warning.

### Fixed
- **`.env` was ignored with a regular `pip install openosint`.** The CLI and web server looked for `.env` inside site-packages instead of the directory the command runs from. All entry points now share one loader:
  - CLI and web UI: `$OPENOSINT_ENV_FILE`, then `.env` searching upward from the current directory, then the repo root (source checkouts).
  - MCP server: `$OPENOSINT_ENV_FILE`, then the repo root, then the current directory, because MCP clients start it from an arbitrary directory.

  Real environment variables always win. `[*] Loaded .env: <path>` is printed to stderr. If `OPENOSINT_ENV_FILE` points to a missing file, OpenOSINT prints one error line and exits with code 2. Missing-key errors now say when no `.env` was found.
- **`search_dorks_live`: Bright Data failures showed a `JSONDecodeError`
  traceback instead of the actual error.** Bright Data returns HTTP 200 at
  the API level even when the fetch failed, reporting the real outcome in
  `x-brd-*` response headers. These are now read and turned into a clear
  message, e.g. `Bright Data 502 captcha: redirect location was rejected`.
  Rate-limit and CAPTCHA failures add a hint about the 15-second block.
  There is no automatic retry: Bright Data blocks a repeated identical
  query for at least 15 seconds, and cataloged errors are not billed.
- A failed dork no longer stops the scan or prints a traceback: it logs a
  warning, the remaining dorks run, and if all fail the summary lists the
  distinct error codes.
- 401/403 responses now include Bright Data's own redacted body, with a
  specific hint when the API key has expired.
- Result URLs are normalized: opaque Google `/goto?url=...` redirect
  tokens and snippet text leaking into the URL field are no longer shown
  as links. Unresolvable links render as `(unresolved)`.
- The Twitter dork is now grouped as `("{target}") (site:x.com OR
  site:twitter.com)`; the previous form let Google match either the
  quoted term or a site independently, returning unrelated results.

## [2.27.0] — 2026-08-26

### Added
- **Local graph visualization in the web UI** — a new `/graph` explorer renders
  the FollowTheMoney entity graph store (Cytoscape.js, vendored offline) with
  node color/shape by schema, solid confirmed edges, dashed `same_as` candidate
  edges labeled with their score, canonical-cluster grouping, and a node side
  panel showing every statement with full provenance. Includes a **human review
  queue** for `same_as` candidates: two entities aligned property-by-property
  with provenance, the rule-based match score (labeled as such, not a
  probability), and Accept / Reject / Skip / Undo — one pair at a time, no bulk
  actions. New read-only, localhost-only endpoints (`/api/graph/subgraph`,
  `/api/graph/entity`, `/api/graph/review/candidates`, `/api/graph/review/decide`)
  read the local SQLite store only and make no outbound network calls.

### Fixed
- **A fresh install got a broken MCP server — the `mcp` dependency is now
  pinned to `>=1.0.0,<2`.** The previous requirement (`mcp>=1.0.0`) let a
  clean install resolve mcp 2.x, whose breaking API changes (`Server.list_tools`
  and `mcp.server.fastmcp` were removed) make `openosint.mcp_server` crash on
  import. **This affects 2.26.0: a fresh `pip install openosint==2.26.0` today
  installs a non-functional MCP server.** Existing environments that already
  had mcp 1.x are unaffected. Upgrade to 2.27.0, or in an affected 2.26.0
  environment run `pip install "mcp<2"`.
- **The web UI loaded Cytoscape from a CDN, and one of those tags was already
  broken in production.** `index.html` pulled `cytoscape` and `cytoscape-fcose`
  from third-party CDNs; the `cytoscape-fcose` tag never actually worked (its
  `cose-base`/`layout-base` dependencies were never loaded, so it silently fell
  back to the built-in layout), and any CDN request leaks that the tool is
  running to a third party. Cytoscape.js is now vendored into the repo and
  served locally; the dead `cytoscape-fcose` CDN tag was removed.
- **The web UI no longer contacts any third-party CDN.** The remaining
  runtime CDN dependencies — Alpine.js (jsdelivr), Tailwind
  (`cdn.tailwindcss.com`, the browser JIT build Tailwind itself says is not
  for production), and the Inter / JetBrains Mono fonts (Google Fonts, which
  transmits the visitor's IP to Google on every page load) — are now served
  locally: Alpine.js 3.14.1 is vendored, Tailwind 3.4.17 is a prebuilt CSS
  file committed to the repo (regenerated with the standalone CLI, no Node
  toolchain required), and the fonts are self-hosted woff2 files with their
  SIL OFL 1.1 licenses recorded alongside. Loading the web UI now makes zero
  external requests.

## [2.26.0] — 2026-08-25

### Added
- **Graph module (`openosint.graph`), an additive FollowTheMoney entity
  graph** — turns scan results into FollowTheMoney (FtM) entities with
  statement-level provenance, an append-only SQLite store, non-destructive
  same_as deduplication, and a human review queue. It sits alongside the
  existing Entity Correlation Graph without changing anything about it, and
  is entirely opt-in behind two new extras. See
  [docs/graph.md](docs/graph.md) for the full guide.
  - `pip install "openosint[graph]"` (Python 3.10+) enables entity mapping,
    the append-only store, and two new MCP tools: `graph_export` (streams
    the graph as newline-delimited FtM entity JSON, with support for
    excluding whole datasets — e.g. omitting all HaveIBeenPwned-derived
    breach data) and `graph_neighbors` (traverses the graph from one entity
    out to a given depth, with per-edge provenance).
  - `pip install "openosint[graph-dedup]"` **requires Python 3.11+** — this
    is nomenklatura's own requirement, not a choice made by this project;
    `openosint` itself still supports Python 3.10+. It adds non-destructive
    same_as candidate scoring and the third new MCP tool,
    `graph_review_candidates`: nothing in this module ever auto-merges
    entities — a human must explicitly accept or reject every suggested
    match, and a rejected pair is never re-suggested.

### Fixed
- **Breach findings never actually expanded an investigation.** The internal
  parser that turns `search_breach` (HaveIBeenPwned) results into pivotable
  entities had a regex bug that meant a breach name was never recognized,
  even when breaches were found and reported to the user. This silently
  disabled breach-triggered pivoting in the auto-pivot investigation engine
  (`investigate_graph`) — an investigation that found breaches never chased
  the breach name any further. No prior test exercised this path. Past
  investigations that relied on auto-pivoting from a breached email may have
  missed connections the breach data would have revealed. Fixed.

## [2.25.1] — 2026-08-24

### Breaking
- Client-supplied AI backend destinations (a request-supplied `openai_base_url`
  or a non-default `ollama_host` sent to `POST /api/chat` or
  `POST /api/openai/test`) are now **rejected by default** — see
  **GHSA-q6cw-g86h-m2cq** below. The shipped web UI does not currently send
  either field with a real value: its "OpenAI-compat" BYOK panel talks to
  providers directly from the browser and never reaches these endpoints, so
  this should not affect normal use of the bundled UI. If you have custom
  client code (browser extension, direct API integration, or a modified
  build) that relies on sending these fields to your own server, set
  `OPENOSINT_ALLOW_CLIENT_BACKEND=1` there to keep it working.

### Security
- **[GHSA-q6cw-g86h-m2cq]** `POST /api/chat` and `POST /api/openai/test`
  filled a missing `openai_api_key` from the server's `OPENAI_API_KEY`
  environment variable even when the destination `openai_base_url` came from
