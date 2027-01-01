# HeavyPad flows in Blood

The [deployment manifest](../../prefect.heavypad.yaml) schedules diagnostics, backup freshness and [fleet health](FLEET.md). [MCP fleet health](pilot/mcp.blood) uses a native parallel connection sweep. It joins successful connections for discovery and closes them on scope exit. A failed connection stays visible in the report even when muted.

The client and process worker live in [prefect-blood](https://knotless.dev/zzstoatzz.io/prefect-blood). Its README has a runnable hello world. This application [imports the package](pilot/package.blood) and supplies [flow definitions](pilot/definitions.blood), [routing policy](ops/prefect-blood.service) and [registration](pilot/register.blood).

The [default process pool](PROCESS.md) runs watch-stream, relay-health and archive-key-watch natively alongside the remaining Python deployments.

[Transform](pilot/transform.blood) runs on the background worker when `classify-emails` completes. Blood passes the Prefect run ID to Dagster’s existing Python bridge so a retry can reattach. Registration checks the original automation before and after updating the deployment. Install [the background routes](ops/background-native.conf) alongside `special-worker.conf` only on `prefect-heavypad-worker@background.service`. Keep the old process route until registration verifies the native entrypoint.

[Stream admission](pilot/admission.blood) stays manual on the build worker. Its deployment selects `unit-debug` with image building off. The full gate delegates to the checkout’s own `scripts/admit run`, which owns suite results and receipts. Keep [build-native.conf](ops/build-native.conf) on the build instance only. Before a real run, check that the dedicated checkout is clean apart from receipts. A symlink named `.zig-cache` can count as untracked even when the repository ignores the directory.

To test without running admission, build the worker below and run `bash checks/native/admission.sh` on Linux with bubblewrap, a cached Zig server image and free ports 24970 and 7777. It uses fake tools and a temporary home. It checks suite selection, success, failure, timeout, cancellation and refusal to touch an unrelated listener.

[Energy reporting](pilot/energy.blood) reads the same checkpoint and upserts the same closed-hour record as the Python flow. The DID and file path are pinned to the account and checkpoint on HeavyPad. An early reading retains the prior sample. A rejected write leaves the checkpoint unchanged so a retry targets the same record key. These estimates model the Stream service’s energy consumption.

[Bufo traffic](pilot/traffic.blood) rolls up UTC days from Logfire and publishes the table artifact before writing records. An omitted or null config defaults to a dry run. The deployment explicitly enables publication. A response at the 10,000-row limit fails before any writes. Retries reuse the same UTC day keys and generation timestamp. The [PDS session](pilot/pds.blood) checks the operator identity and keeps the energy and traffic credentials separate.

## check a build

On HeavyPad, use Blood 0.0.19 with Clang and LLD. The package manifest pins a Knotless commit and the lockfile verifies its contents.

```sh
blood pkg fetch --frozen
blood test pilot
blood build pilot -o worker
./worker schema fleet-health
```

The schema command prints the form Prefect uses for manual runs. With cached packages, add `--offline` to the fetch command. To upgrade, update the revision in the package manifest, run `blood pkg lock` and commit both files together. Keep older pins available for rollback.

Run the [fixture sweep](FLEET.md) before changing alerts. Follow [release and rollback](OPERATIONS.md#release-and-rollback) for live changes.

See [ecosystem monitoring](ECOSYSTEM.md) for the private project watcher and its backfill policy.

## Phi and migration checks

[Phi](pilot/phi.blood) runs one definition for seven slots. Six use their original UTC clocks. Pull review is trigger-only. Use `bash checks/native/run.sh` with cached packages and the local Zig image to exercise actual retry decisions and a loopback control endpoint. Never probe a real slot by sending a regular trigger. The live validation parameter checks health and a reserved nonexistent slot, returning Validated without starting a pass.

The same check runs the [manual home canary](pilot/home_canary.blood) and [Tangled reconciliation](pilot/pulls.blood). It inspects the saved table, feeds comments from two loopback PDSes and runs reconciliation twice. The first run recovers missed comments. The second should emit nothing. Production shares a 300-entry history with the [stream bridge](../pull-comment-bridge/README.md) and leaves comments younger than ten minutes to it.

[MCP Atlas](pilot/atlas.blood) unions two relays, fetches up to twelve publishers concurrently, and probes the resulting servers before one authenticated upload. An exhausted repository retry stops publication. The [local suite](checks/native/atlas.py) covers partial and total outages, authentication challenges, pagination and upload retries. It never uses the live token. The [layout](pilot/atlas_layout.blood) uses stable vocabulary order. The Python reference can mirror an axis between processes because it builds the vocabulary from sets.

The [migration order and safety checks](MIGRATIONS.md) cover the remaining pools. The older Python Phi function remains available to offline reference tests and direct callers including the drift audit.

[Email classification](pilot/classify.blood) follows Completed or Degraded ingest runs. Blood takes the analytics lease for the snapshot and again for persistence. Each group of 25 gets its own task, cache reference and retry history. TypeSafe HTTP 402 stops immediately. The offline Python bindings provide DuckDB, the TypeSafe SDK and the existing JSON cache format under `storage/email-classify/v4`. Keep the cache when rolling back. Only classification metadata goes into task state. Run `checks/native/run.sh` on a prepared Linux host to test against disposable Zig, synthetic mail and a loopback TypeSafe endpoint.

[Ingest](pilot/ingest.blood) runs hourly. Blood starts the four sources concurrently, then serializes commits under the analytics lease. One local process holds the SDK objects and DuckDB bindings. Local completion checks use its private pipe. GitHub issue fetches stay batched to bound server writes. A failed recheck leaves its cache cold. Other GitHub authorization failures fail the flow. Exhausted optional sources yield Degraded so classification can continue.

[Email sweep](pilot/mail.blood) retains the daily 12:47 UTC Archive policy. The adapter uses the existing IMAP rules and returns only aggregates, matching the previous unpersisted task and flow state on HeavyPad. Use the disposable IMAP server in the native checks for write tests. A dry run selects the inbox read-only.

[Strata](pilot/strata.blood) keeps the checkpoint and exclusive file lock in the existing location. Restoration is explicit and never overwrites a checkpoint. The archive reader fetches only headers and footers. The batch limit is evaluated at the start of each 50-segment group, as before. Publication backs up SQLite before sending objects and then the manifest. The isolated test uses a local Range server and a disposable checkpoint.

[Docket](pilot/docket.blood) follows the existing Atlas completion automation. It evaluates up to 25 clusters sequentially, replays accepted and rejected judgments, and caps the final docket at ten. Dry runs skip publication and archiving. The archive requires a successful PDS response and the analytics lease. Existing cache entries use the three original Docket data classes. New entries use JSON at the same rubric and content key.

[Phi Atlas and tag maintenance](pilot/memory.blood) each run at 13:00 UTC. Blood owns the task graph, retries, deadlines, cache reporting and publication order. The [local adapter](adapters/phi_memory.py) uses cached Python 3.13 packages for model calls, vector math and storage. Tag decisions reuse the four-hour JSON keys. Atlas keeps vectors in memory and archives the same bytes it published. Atlas completion triggers Docket even when the Atlas form requests a dry run. Use the disposable server in [the native checks](checks/native/run.sh) for rehearsals.
