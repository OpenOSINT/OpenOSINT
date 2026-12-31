# Pricing — OpenOSINT Username Recon

Configure these events and prices in the Apify Console under **Publication > Monetization**. The values below are suggestions, not fixed.

| Event name | When it fires | Suggested price |
|---|---|---|
| `username-scanned` | Once per username that at least one site gave an answer for, after its accounts and its `SUMMARY` entry are saved. | $0.04 |

## Design notes

- **Why per-username, not per-hit.** The Apify Store already has several sherlock-based username-recon Actors. Charging per (username, platform) hit — the original design — made cost unpredictable for buyers: a popular username like `octocat` matches ~112 sites, so at $0.01/hit that's $1.12 for one username, while comparable Store listings charge roughly $0.04 per username scanned regardless of hit count. Per-username pricing at $0.04 is competitive and predictable: the buyer knows the exact cost before running the Actor (`usernames.length * $0.04`, capped below by run limits).
- A username is charged once **at least one site gave an answer** for it, even if zero accounts were found (a clean "not registered anywhere" result is still a real finding worth paying for). A username no site answered for is never charged, and neither is one whose scan the 40-minute run budget cut short (its partial results are still delivered, marked `partial` in `SUMMARY`).
- The charge comes last: accounts are pushed after each chunk, then the `SUMMARY` record is saved, then the event is charged. If the run dies in between, the user keeps the rows and is not charged for that username.
- Discovered accounts are still pushed to the dataset — one item per (username, platform) hit — but that push is **not** a separate billable event. Only the per-username `username-scanned` event is charged.
- Before scanning each username, the Actor checks whether one more `username-scanned` event still fits within the run's configured charge limit and stops cleanly if it doesn't — so a capped budget never gets exceeded mid-scan.
- There is no flat per-run "start" fee (unlike some other OpenOSINT Actors) — that's a deliberate simplification for this Actor. Add one later (e.g. a `run-started` event) if that turns out to be a meaningful cost sink.
