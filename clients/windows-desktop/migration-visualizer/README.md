# OtterWorks migration map

A read-only companion app for the desktop .NET 10 migration. It does not alter the desktop client, approve PRs, merge branches, send messages, or release anything.

## Run

Requires Node 20+ and the authenticated GitHub CLI (`gh`) with read access to `COG-GTM/otterworks`. No npm dependencies or build step are needed; the browser uses native ES modules and the server serves the committed static assets.

```sh
npm start                 # production server, 0.0.0.0:4173
npm run check             # JavaScript syntax checks
npm test                  # status invariants and HTTP/refresh integration tests
```

Environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `4173` | HTTP port |
| `MIGRATION_FEED_PATH` | `status.json` | JSON status feed, or a shared Markdown file with a fenced `json` block |
| `MIGRATION_CACHE_DIR` | `$HOME/.cache/otterworks-migration-map` | Last successful GitHub snapshot, outside repository/Docker build contexts. Keep overrides outside those contexts too. New directories are private; existing directory permissions are preserved. The old default `.cache/github.json` is relocated on startup when the new snapshot is missing or unusable. |

Serve behind the authenticated Devin App proxy. The server has no standalone login and is not intended to be exposed directly to the internet. Routes are allowlisted and read-only. No token is sent to the browser. The server uses the existing `gh` credentials, never a token in a committed file.

Before a rollback, stop the current server and give the older build a private **copy** of the snapshot, never the live cache directory. Early builds can discard tracked PRs outside their discovery results. From the older checkout:

```sh
rollback_cache="$(mktemp -d "$HOME/.cache/otterworks-migration-map-rollback.XXXXXX")"
install -m 600 "$HOME/.cache/otterworks-migration-map/github.json" "$rollback_cache/github.json"
MIGRATION_CACHE_DIR="$rollback_cache" npm start
```

After re-upgrading, use the original `$HOME/.cache/otterworks-migration-map` directory again (the current default); it retains the tracked PRs the older build may have dropped from its copy. Do not copy the rollback cache over the original, or put either snapshot inside a repository/Docker build context. For a custom cache location, substitute that original snapshot path and restore that same override on upgrade.

## How automatic updates work

- One `gh api graphql` request polls PRs #1312/#1313 and the 100 most recently updated repository PRs every 3 minutes, even with no browser tab open (20 CLI calls/hour). No base-branch restriction: explicitly tagged stacked PRs are discoverable too. Tabs reread the current snapshot every 30 seconds and when brought into view. The refresh button updates the view, not the GitHub polling limit. First load serves cached/baseline data immediately while GitHub refreshes in the background. Partial GitHub responses update available PRs and retain missing records with a warning. Missing check lookups retain last-known checks plus an unknown marker, never a fresh all-passed result.
- Later PRs are included **only** when their description contains a standalone line `Migration-Step: N` (1–9). Once discovered, every tracked PR is refreshed explicitly in the same GraphQL request, even outside the recent-100 discovery window. This keeps unrelated desktop work out. Use one step per PR. For multiple tagged PRs on one step, the highest PR number is authoritative; use separate step numbers, not multiple simultaneous PRs for one step.
- Partial CI results merge by GitHub check ID, so a newer pass replaces the same check's cached failure/pending result without duplicating it. Incomplete and truncated aliases also merge within one poll; only a non-truncated successful lookup takes precedence for the same known PR head. Checks from a different known head are not carried forward. Anonymous legacy check snapshots remain only until identifiable current results arrive; an incomplete snapshot always retains an unknown marker.
- A merged PR completes its step; an approval does not. A closed, unmerged PR is not complete and keeps its review action open for follow-up. Drafts are in progress. CI results are shown in step details; these GitHub checks do not prove Windows build CI, full QA, or design approval. Missing and older-than-six-minute full syncs are visibly identified, with the last good sync date and relative age.
- Decisions, ownership and release gates are read afresh from `MIGRATION_FEED_PATH` on each API request. The managing migration agent updates the shared file after the owner answers a decision or a step/gate changes, then calls `shared_file_sync`. Shared-file subscribers receive the new revision automatically, so the running app needs no redeploy.
- The seed `status.json` is a verified baseline, **not a live Inbox connection**. Without a shared feed the UI explicitly calls it a baseline snapshot. GitHub failure retains its last successful cache and displays a stale-data warning. Shared-feed failure explicitly falls back to the baseline.
- `updatedAt` is the source verification timestamp, not the browser refresh time. Do not bump it unless the source was checked.

### Feed contract

Use `status.json` as the initial schema. Keep the `actions`, `gates`, `stepOverrides`, `updatedAt` and `source` keys. A decision action has `status: "open"` until answered, then `"resolved"`. Preserve resolved items so the app can show their outcome in `detail`. `stepOverrides` uses step numbers as keys and accepts `planned`, `working`, `review`, `complete`, or `blocked`, with an optional `note`. Live PR state takes precedence over an override for the same step.

The three gate IDs are `qa`, `design`, and `parker`; set `status: "complete"` only with explicit evidence recorded in `detail`. Approval to contact design is **not** design sign-off. Choosing a QA owner is **not** a green QA pass. Keep gate updates independent of PR status. The UI never offers a release or merge button.

Only actions with `kind: "Review"` automatically resolve when their referenced PR merges. Decisions and approvals need an explicit source answer, even when they reference a merged PR. Closed-unmerged PRs never auto-resolve a review, but an explicit source resolution is respected.

The app is ready for an explicit release decision only when steps 1–8 are complete, all three gates are complete, and exactly one `qa-owner` action is explicitly `resolved`. Step 9 records the actual cut-over separately. Keeping the Framework 4.8 build available is a standing constraint, not an optional gate.

## Provenance and scope

Baseline: migration-status, decisions, people, review and release-rule memory notes; the six open Inbox items checked December 18, 2026; and the actual PRs #1312/#1313. The DPAPI packaging and README notes distinguish the original plan from work already present in #1312. The visualizer follows the navy/steel palette, system font, restrained borders and flat controls from `frontend/client-app/tailwind.config.ts`. It is a companion web app, not a proposed change to the WPF UI.
