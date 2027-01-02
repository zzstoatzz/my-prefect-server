# publication checks

## Pub-search snapshot

The build worker runs the native clone, build and publish tasks. The existing Zig builder owns validation, upload and channel promotion. Only the builder receives Turso and R2 secrets. The build unit selects production explicitly with `PUB_SEARCH_CHANNEL=prod`. An unset channel selects staging. Staging and `SKIP_UPLOAD` runs never replace the Atlas input.

The fixture in `checks/native/run.sh` uses a temporary home, fake tools and synthetic credentials. It exercises fallback after an incomplete clone, a failed publication, a successful retry, staging, skipped upload and atomic replacement. On the next normal run, check the three task states, upload completion and the new replica under `~/prefect-analytics/pub-search-snapshot`. Keep the 10M bandwidth limit and the private Zig cache on the build volume.

## Pub-search Atlas

Keep the deployment paused, including when re-registering its active six-hour schedule. Its two paths share the history archive, asset checks and Pages deployment. The Blood flow orchestrates the external repository's Python scripts through uv and uses HeavyPad's installed Node 22.22.2. Only the Wrangler command receives the Cloudflare token. The build pool has no Python Prefect routes after this switch.

The offline fixtures cover a failed first clone, optional summary and fact failures, exact and oversized assets, canonical archive exclusion, refreshed evidence, a changed public version, a failed archive, a silent Wrangler exit and re-registration under pause. Never trigger a production publication for validation.

## ATProto docs

The Blood parent creates a linked `Refresh atproto docs` run. Blood owns source iteration, retries, batches, the stale-row deletion decision and manifest updates. The pinned ingestion package supplies extractors, chunking and manifest functions. One short-lived Python adapter holds pages and rows in memory and calls the SDK. It imports no Prefect code. Its dependencies still install Prefect transitively. The adapter receives the API key over stdin and never serializes it in run parameters.

The normal path still refreshes the source manifest when all upstream versions match. Empty sources, incomplete acknowledgements or exhausted write retries prevent pruning. A manifest failure after pruning fails both runs. Use the offline fixture for forced refresh, partial writes and retries. Inspect the next scheduled child run before making throughput claims.
