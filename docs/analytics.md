# analytics

`analytics.duckdb` on HeavyPad (`/home/stoat/prefect-analytics/`) is the
warehouse for personal activity data. Prefect flows write raw tables; Dagster
runs dbt over them hourly (`transform` hands off to it, see
[deploy/dagster](../deploy/dagster/README.md)). Part of the point is
dogfooding Prefect, Dagster and dbt together, so models should feed something
that is actually read.

## tables and who reads them

| table | written by | read by |
|---|---|---|
| `raw_github_issues` | `ingest` (notifications, authored, stored-open refresh) | hub, Grafana "github intelligence", `ingest`'s open-item refresh |
| `raw_tangled_items` | `ingest` | dbt `int_tangled_items_scored` |
| `raw_emails`, `raw_email_classifications` | `ingest`, `classify-emails` | `classify-emails`, `email-triage`, dbt `int_emails_scored` |
| `raw_email_triage` | `email-triage` | decision history (append per run) |
| `raw_liked_posts` | `ingest` (likes from the last 7 days, resolved once) | hub discovery pool (phi reads it) |
| `raw_phi_observations`, `raw_phi_interactions` | frozen historical snapshots | retained for history |
| `raw_phi_dockets` | `docket` | docket history (append per run) |
| `raw_llm_spend` | Dagster `llm_spend` (from `llm-spend.jsonl`) | ad hoc queries |
| `int_phi_user_profiles` | retired | last stored relation preserved |
| `hub_action_items` (from the `int_*_scored` models) | dbt | on-demand `brief`, hub export |
| `raw_fastmcp_items` | `fastmcp-warehouse` (hourly at :45, GraphQL) | dbt `models/fastmcp` |
| `fastmcp_daily`, `fastmcp_weekly`, `fastmcp_stuck` (from `fastmcp_pr_flow`) | dbt | hub export, `/api/agents/fastmcp-triage`, phi's `inspect_fastmcp_triage` and weekly `fastmcp-watch` |

The hub (`hub.waow.tech`, served from HeavyPad through the Cloudflare tunnel)
reads `hub.duckdb`, which Dagster's `hub_export` writes after dbt. Besides the
page, it serves `/api/agents/discovery-pool` (phi), `/api/agents/fastmcp-triage`
(phi), `/api/costs.json` (cost exports in other repos) and `/api/presence`.
Phi runs on HeavyPad. Keep private assets behind authentication.

Grafana reads a copy refreshed by `prefect-grafana-snapshot` when the file
changes; it never opens the live file.

## keeping it small

DuckDB keeps a deleted or replaced row version in the file until the file is
rewritten. Until 2026-11-01 every writer used `INSERT OR REPLACE` for every
fetched row, and the file reached 5.1 GiB for about 82 MiB of live data
(`raw_phi_observations` held 3.89M row slots for 3.6k rows).

- Writers go through `mps.db._upsert_changed`: new rows are inserted, changed
  rows replaced, unchanged rows left alone (`fetched_at` is not compared).
- `analytics-maintenance` rewrites the file nightly (09:37 UTC) under the
  writer lease with `COPY FROM DATABASE`, checks every table's row count, then
  swaps it in. It also drops relations listed in
  `mps.analytics.OBSOLETE_RELATIONS`; dbt never drops a model removed from
  the project.
- There is no row retention. Live data is small and its history is what
  models are built from; add a retention rule only for data with a reason to
  expire.
- Every DuckDB connection inside the Dagster unit sets `memory_limit` to
  `mps.analytics.DUCKDB_MEMORY_LIMIT`; see the
  [2026-11-01 incident](incidents/2026-11-01-transform-memory-throttle.md).

All read-write opens hold the `analytics-duckdb-writer` lease; readers copy
the file first.

## fastmcp triage

`raw_fastmcp_items` holds every PrefectHQ/fastmcp issue and PR. A maintainer
response is a comment or review by a human OWNER, MEMBER or COLLABORATOR other
than the author, or the merge itself; bot accounts carry contributor-level
`authorAssociation` and are excluded. `fastmcp_weekly` reports merges within 14
days, not closures, because automation (the issue-link gate, auto-close) closes
many contributor PRs. Days are America/Chicago, matching the public status site
at prefecthq.github.io/fastmcp, whose totals the models reproduce.

## memory synthesis retirement

The hourly ingest no longer scans every Phi user namespace. Its only dbt
consumer was the profile model for retired relationship synthesis. The two
staging models and that profile model are out of the build. Existing relations
remain in DuckDB. Never treat these frozen rows as current. Discovery uses
`raw_liked_posts`, which still refreshes independently.


The source and deployment manifest no longer define `phi-memory-synthesis`.
Phi's bot replaces extracted observations and relationship summaries with
authored private notebook pages and a bounded source-checking review. Atlas
already reads original interactions and episodic records directly; docket reads
that projection. Their builders remain, and existing observation/summary rows
remain readable. No Turbopuffer namespace or analytics table is deleted by this
source change.

Nate approved live retirement on November 16. After the bot replacement passed
CI, deployed, and demonstrated persistent notebook reads and writes, automation
`a1d69735-40ed-490e-88c9-715b7d8bb557` and deployment
`a3d785e9-a88f-421d-837f-81e4eb7f535d` were removed. No running or queued jobs
remained. Their configuration was backed up with SOPS encryption in the operator's
`~/.local/state/phi-memory-retirement/2026-11-16.json.enc` before retirement.
Atlas and docket remain readable; sampled interaction and episodic references
still resolve to preserved Turbopuffer source rows. No memory rows or analytics
tables were deleted.
