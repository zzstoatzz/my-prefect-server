# Native flow migration

Starting inventory at 6bcde45 on HeavyPad was ten native deployments and 37 Python deployments across six Blood workers. The Python deployments have 31 distinct Prefect flow IDs. The separate blood-canary pool is outside these six. Use live IDs, entrypoints and queue assignments for each release. Count work done in subprocesses separately. A Blood launcher around an existing Python flow does not count as a port.

## Order of work

Each row groups implementations that can share evidence or infrastructure. Review the next group as the current one runs. Switch production independently where possible. A single implementation serving multiple deployment IDs needs checks for each ID.

| Group | Flow or deployment names | What to prove first |
|---|---|---|
| 1 | phi-trigger (seven deployments) | Clock versus material payload, validation without starting a pass, in-process retries, no new automation |
| 2 | canary | Manual-only registration, table artifact, result and host identity |
| 3 | watch-tangled-pulls, mcp-atlas | PDS discovery, pagination, pinned wheel behavior, replayed event and ingest payloads |
| 4 | transform, stream-admission | Remove the five-minute child ceiling safely. Preserve specialized pool isolation, Dagster reattachment, timeout and cancellation |
| 5 | energy-report, bufo-traffic, costs | Checkpoints, deterministic records and partial provider failures. Shadow writes against fixtures |
| 6 | bisk-snapshot, pub-search-snapshot, strata-hourly | Compare snapshots, restart and atomic publication, verify build bandwidth and disk limits |
| 7 | brief, classify-emails, ingest, analytics-maintenance | Strict DuckDB leases, snapshot isolation, cost accounting, downstream-first triggers and recovery from interrupted writes |
| 8 | atproto-docs, phi-tag-maintenance, docket, phi-atlas | Include nested Prefect flows, model fixtures, index deletion safety, content equivalence and trigger counts |
| 9 | email-backlog, email-triage, email-sweep | Synthetic mail, UID checks, durable human decisions and archive-only semantics |
| 10 | home, phone-presence | Shared presence queue, lease and overrides. Fake bridge before actuation |
| 11 | albedo-alert-check, pi-agent | Sandboxing, scoped credentials, default read-only behavior and human approval |
| 12 | evergreen-timeline | Coordinate with Evergreen’s own release. Preserve git pins, browser rendering and upload recovery |
| 13 | pub-search-atlas, merge-approved | Keep the paused build paused. Keep merge automation dormant per [retirement policy](../../docs/autofix.md). Verify in isolation without production writes |

## Release evidence

- Capture IDs, current source pins, parameter models, trigger and schedule parameters, concurrency, queues and pauses. Check permissions, deadlines and ongoing work before switching.
- Run the Python reference and Blood against the same fixtures. Compare saved flow and task states, retry counts, artifacts, events, failure behavior and external request count. Never duplicate live effects for a comparison.
- Measure worker PSS and CPU separately from child CPU and peak memory. Report external compute, traffic and disk separately where material. Keep the same input and output contract. Allocation counters do not measure energy.
- Keep prior approved routes through registration. Require green CI, drain each affected worker, check receipts and cgroups, restore only holds taken for this release. Verify heartbeat, installed binary, limits, registered IDs and the next safe run. Keep the previous pin for rollback.
- After each switch record discrepancies before proceeding. Treat schedules, manual jobs and intentionally dormant definitions as separate categories. Never activate a paused deployment to obtain a measurement.

## Pub-search snapshot

The build worker runs the native clone, build and publish tasks. The existing Zig builder owns validation, upload and channel promotion. Only the builder receives Turso and R2 secrets. The build unit selects production explicitly with `PUB_SEARCH_CHANNEL=prod`. An unset channel selects staging. Staging and `SKIP_UPLOAD` runs never replace the Atlas input.

The fixture in `checks/native/run.sh` uses a temporary home, fake tools and synthetic credentials. It exercises fallback after an incomplete clone, a failed publication, a successful retry, staging, skipped upload and atomic replacement. On the next normal run, check the three task states, upload completion and the new replica under `~/prefect-analytics/pub-search-snapshot`. Keep the 10M bandwidth limit and the private Zig cache on the build volume.

## Pub-search Atlas

Keep the deployment paused, including when re-registering its active six-hour schedule. Its two paths share the history archive, asset checks and Pages deployment. The Blood flow orchestrates the external repository's Python scripts through uv and uses HeavyPad's installed Node 22.22.2. Only the Wrangler command receives the Cloudflare token. The build pool has no Python Prefect routes after this switch.

The offline fixtures cover a failed first clone, optional summary and fact failures, exact and oversized assets, canonical archive exclusion, refreshed evidence, a changed public version, a failed archive, a silent Wrangler exit and re-registration under pause. Never trigger a production publication for validation.

## ATProto docs

The Blood parent creates a linked `Refresh atproto docs` run. Blood owns source iteration, retries, batches, the stale-row deletion decision and manifest updates. The pinned ingestion package supplies extractors, chunking and manifest functions. One short-lived Python adapter holds pages and rows in memory and calls the SDK. It imports no Prefect code. Its dependencies still install Prefect transitively. The adapter receives the API key over stdin and never serializes it in run parameters.

The normal path still refreshes the source manifest when all upstream versions match. Empty sources, incomplete acknowledgements or exhausted write retries prevent pruning. A manifest failure after pruning fails both runs. Use the offline fixture for forced refresh, partial writes and retries. Inspect the next scheduled child run before making throughput claims.
