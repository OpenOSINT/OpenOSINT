# Integrations

Per-vendor pages for OpenOSINT's sponsored and partner tool integrations: what the
provider does, which tool(s) it plugs into, credential setup, and a
runnable example — verified against this codebase, not marketing copy.

## Disclaimer

A "Featured" entry on this list is paid sponsorship under
[SPONSORSHIP.md](../../SPONSORSHIP.md). [IP2Location.io](ip2location.md) is an
integration partner that provides API access in kind, not a paid sponsor.
**Inclusion does not imply the
provider is technically superior to alternatives** — OpenOSINT doesn't
vouch for data quality or accuracy, sponsored or not. One vendor per
category holds the "Featured" slot at a time; that's a placement
exclusivity, not a merit ranking.

## By category

| Category | Status | Page |
|---|---|---|
| Breach / Compromised-Credential Data | Featured — LeakCheck | [leakcheck.md](leakcheck.md) |
| Email / Identity Lookup | **Open** | see [SPONSORSHIP.md](../../SPONSORSHIP.md) |
| IP Geolocation & Threat Intelligence | **Open** | see [SPONSORSHIP.md](../../SPONSORSHIP.md) |

Open categories have no sponsor yet. Interested vendors should start at
[SPONSORSHIP.md](../../SPONSORSHIP.md).

## Adding a new page

Copy [`TEMPLATE.md`](TEMPLATE.md), fill in every section against the actual
tool code (not the vendor's marketing site), and add a row to the table
above. Every code example must run as-is against this repo; mark anything
unverifiable as `TODO` rather than guessing.
