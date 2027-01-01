# operating the Blood worker

The existing Zig API owns schedules, admission, flow state and the UI.
The [flow definitions](pilot/definitions.blood) use typed defaults for
both run parameters and the UI schema. Steps return typed values and
`after` records their dependency automatically. Context attaches log lines and artifacts
to the current task. The compiled worker also supplies the CLI.

* `worker schema NAME` works offline for all native flows.
* `worker plan VERSION POLICY_JSON` resolves an existing HeavyPad deployment
  and prints its proposed registration. `worker register VERSION POLICY_JSON`
  upserts that deployment by name and flow ID. A paused deployment requires a matching explicit pause in the manifest. The CLI validates pool ownership. These commands target the local Zig API on HeavyPad.
* The trusted host passes each blood_deployments policy from prefect.heavypad.yaml
  through scripts/register_blood.py after green CI. This bridge checks the installed
  source pin and translates YAML to JSON. It imports no flow or Prefect SDK.
  Native registration currently requires preprovisioned IDs in the service unit.
  New field kinds need explicit schema and binding rules in the standalone prefect package and pilot/definitions.blood.
  The separate Cloud recovery rehearsal retains a standalone Python probe.

The worker uses a local deployment-ID allowlist.
The worker never passes a server-provided command to a shell. Diagnostics and backup freshness need no Python runtime. [Fleet health](FLEET.md) and the three stream monitors run entirely in Blood. Python deployments use an operator-approved process route.

## Execution

One control connection negotiates worker.hello.v1, heartbeats and pool
snapshots over WebSocket. Disconnects use HTTP heartbeats and a pool read
until reconnection. Slots query the default queue via HTTP with ten seconds
of lookahead. Slots wait on the first positive capacity snapshot before polling.
The worker checks for a missing deployment before Pending. This avoids
repeatedly picking up orphaned retries, as in [Prefect issue 16213](https://github.com/PrefectHQ/prefect/issues/16213).
After admission it applies worker and pool labels, proposes Submitting with
the scheduled time and reads the deployment again. An edit during admission
must reach the child. The final run read checks the claim, routing and latest
job overrides before spawning. Changes after that read can still race spawn.
The worker sends launch logs asynchronously and records the PID on the run.

The service uses one slot. BLOOD_SLOTS accepts 1–8, subject to pool capacity.
A local lock serializes claims. Native children default to a 300-second process
deadline. The local unit can set BLOOD_NATIVE_TIMEOUT_SECONDS by flow name.
For example, watch-tangled-pulls has a 300-second flow timeout and a
330-second process deadline so it can finish reporting after cancellation.
Process routes configure their own limit. The worker checks cancellation
every three seconds and stops the process group. Python hooks, ad hoc bundles,
arbitrary templates and multi-host pool admission remain outside this scope.

Each slot atomically saves its transition IDs before proposing Pending and
marks the receipt accepted before launch. If cancellation obscures an unconfirmed claim, the immediately preceding Pending transition must match its token. Only the owning submission can
reconcile Pending. After restart systemd has reaped the service cgroup.
The worker checks the attempt count before reconciling Running or Cancelling.
Recovery preserves terminal states and scheduled retries. It records a crash
for interrupted owned work and never reruns effects from the journal.
This assumes a single service instance and intact local storage. An unreadable
journal closes its slot for inspection. Drain all slots before upgrading,
rolling back or reducing their count. Older versions store only a UUID and
cannot exchange live receipts with this version.

The child proposes Running and terminal flow states over HTTP. Plain Blood
functions return typed values. A task boundary attaches an ID to a value so
the next task can record its input. A scoped sender drains a bounded channel
while the flow runs. It checkpoints client-orchestrated WebSocket events every
32 events and at close, replaying retained IDs on reconnect. Logs are batched,
and an ambiguous POST may repeat a line. The child waits for delivery before
reporting completion. Producers wait for space at 256 queued records.
If delivery exhausts retries, the sender closes the channel to release
waiting producers and fails the run. The in-memory queue cannot survive a hard kill.

Python reference points are workers/base.py, flow_engine.py, task_engine.py,
utilities/engine and events/clients.py. The optional BLOOD_EXTERNAL deployment
uses a trusted absolute BLOOD_EXECUTOR with one UUID argument. That executor
owns flow state and environment setup. checks/python_canary.py demonstrates
this contract on the unscheduled canary. That legacy route is disabled in the installed unit.

## Native monitoring

* `spindle-ci-watch` reads the active spindle-kube journal. A waiting slot counts
  until workflow start. After 15 minutes, check last output using a short-lived
  offline Alpine container reading only file metadata from the private log tree.
  Keep the pinned local image available. Finished logs disappear, so the fixed
  fallback replaces the old history-based silence threshold. The held and
  stalled limits remain 45 and 20 minutes. Missing evidence fails the check.
* `status-page-bluesky` stays under the flow named `status-page`. The Atom
  reader accepts the reviewed Bluesky feed. Checkpoint and event identifiers
  match the previous deployment. Missing updates fail before checkpointing.
* `mcp-fleet-health` probes public Atlas peers in parallel using sessionless discovery and falls back to initialize for older peers. Successful
  connections feed one discovery task. The default quiet list includes
  Atmosphere MCP. An explicit empty list reports every failure. Check the
  markdown artifact, negotiated versions and per-server tool counts.
  Cloud recovery still uses the Python definition.

Use `worker preview-spindle`, `worker preview-status` and `worker preview-mcp`
with the worker environment for live reads without writes to Prefect.
Before rollback, drain both pools and restore the three YAML blocks and
matching units and routes from 2f6f479. The old Spindle source is stale.
Keep the Kubernetes reader or replace that monitor before relying on it.

## Resource samples

To compare releases run `uv run --no-project python ops/profile.py` on the
host before and after. Save stdout outside the checkout. The first record
identifies the binary. Seven samples cover the worker PID alone. Three
fresh inspect probes measure native client CPU microseconds and peak
cgroup bytes with no API writes. Compare equivalent loads, check PID
continuity and report thread churn separately. The 512 MiB service limit
allows room for the Python supervisor and engine and is not reserved RAM.

## Release and rollback

* Provision blood-home once via the targeted `just prefect --script` client
  with type blood, concurrency_limit 1, default queue and an empty job template.
  Verify the IDs in ops/prefect-blood.service against the live deployments.
* From deploy/prefect-blood in an archive of the pushed main revision on
  HeavyPad with Blood 0.0.19, the locked packages, clang, LLD and uv, run `bash ops/install.sh FULL_SHA`. Inspect the unit, heartbeats and logs.
  For upgrades drain the pool first. Upgrade the [process worker](PROCESS.md) to the same binary before registration. Use the trusted green-main registration
  procedure for the manifest. Check queued runs as well as the deployment pool.
* Use `just prefect deployment run diagnostics/diagnostics` and the analogous
  backup-freshness command. Verify both task histories, the input edge, logs,
  and the host-diagnostics artifact. Diagnostics observes the original process
  worker cgroup and omits command arguments. Backup paths are pinned to the
  installed defaults. Cache scans accept 1–180 seconds.
* For a binary rollback, drain the service, verify that no receipt remains,
  and restore the prior release with its matching unit, routes and any matching dependencies.
  Verify that it supports every assigned deployment first.
* To return deployments to the Python pool, follow the [fleet](FLEET.md)
  and [MCP](#native-monitoring) instructions separately. The old
  diagnostics and backup definitions and Python manifest blocks are
  in 316c192. Remove only the corresponding native policies when restoring
  those definitions. Keep the native registration bridge and worker while
  any deployment still uses them. Check the same IDs, schedules and queue
  assignments after registration. Never replay effects blindly.

## Remaining coverage

The December inventory comprised 45 managed deployments, external evergreen-timeline
and a manual Blood canary. These are the main capabilities to add by workload.

* phone-presence and home need serialized effects, concurrency and event triggers.
* Stream-admission, merge-approved and pi-agent
  need secrets, remote execution, idempotency and trigger payloads.
* archive-key-watch, relay-health, watch-stream, spindle-ci-watch, albedo-alert-check,
  status-page-bluesky and energy-report need durable checkpoints, HTTP retries,
  variables and event publication.
* mcp-atlas, strata-hourly, ingest, classify-emails and mcp-fleet-health
  motivate concurrent submission, fan-out, joins and partial failure handling.
* analytics-maintenance, transform, costs, bufo-traffic, brief, docket and the email
  jobs need data access, leases, snapshots and external clients. Dagster retains dbt.
* atproto-docs, pub-search-atlas, pub-search-snapshot and bisk-snapshot
  need pinned builds or artifact delivery. Retain paused schedules.
* Keep the independent diagnostics canary separate from the manual home flow. Coordinate timeline changes with Evergreen.

The worker parity and Hegel recovery suites live in the standalone prefect-blood repository. Test HeavyPad behavior with the [isolated sweep](FLEET.md).

## Measurement

Run `uv run --no-project python ops/sample.py 721 5` to capture one hour of
JSON lines. Match UTC windows and run mix. Sum per-service CPU deltas and
simultaneous anonymous bytes, recording cache-inclusive current separately.
Split at inode changes and account for restarts via the journal. Never sum
lifetime peaks as a concurrent peak. The energy_report model uses 3 W per
busy core and 0.392 W per decimal GB. Anonymous memory is a proxy. Report
these estimates separately from measured energy.

## Native billing and Bisk snapshots

Both flows require the HeavyPad installation of rclone at
`/home/stoat/.local/bin/rclone`. Each child gets only its own remote configuration.
The worker passes object bodies on stdin and keeps the child in the run's process
group for cancellation.

* Costs uses the existing backup remote in `~/.config/prefect-home/r2.env`.
  Preserve the Fly and Voyage daily observations under `billing/` across
  rollbacks. A dry run still retains observations. It skips the PDS publication.
  Check all eight collection tasks. A provider failure after retries blocks the
  write. A successful run named `Incomplete` publishes a lower bound and
  lists the gaps. The deployed Cloudflare account, domain and plan charges
  live in `pilot/cost_cloudflare.blood`.
* Bisk uses the separate `bisk-r2-endpoint`, `bisk-r2-access-key-id` and
  `bisk-r2-secret-access-key` blocks. Its publish task takes all three upstream
  results. Verify the single PUT of `bisk/bisk.json`, JSON content type and
  60-second cache policy. Trading resets at 06:00 UTC. Compare the pool,
  live entries and viewable crownings against recent runs in the same round.

Use `checks/native/run.sh` for replay checks. It builds a disposable worker
with loopback providers and separate storage. Keep the production schedule
as the only source of live publications.

## Analytics maintenance

The Blood flow owns the writer lease, deadline, logging and table artifact.
The isolated adapter loads the same DuckDB rewrite and lock helpers as the other
writers. Install from the full checkout so both modules ship with the worker.
Check the worker account can run
`uv run --offline --no-project --with duckdb==2.0.1 python -I -c 'import duckdb'`.
The adapter receives a database path and a lease grant over stdin, with no API credentials.
The flow verifies an active single-slot limit and its own resource ID before granting access.

The lease covers the 900-second flow deadline and 930-second process watchdog.
An unclean stop can leave the slot occupied for up to 960 seconds. Let the server
expire it. A failed release response triggers a lookup by lease ID. If the release
cannot be confirmed, inspect the slot and database before retrying. A rewrite
can have succeeded even if its artifact failed. Exercise this flow only through
the scratch database in checks/native/run.sh or its regular nightly schedule.

## Lighting

The home deployment stays on the presence queue under home-presence-writer.
Blood checks the schedule, the override for the Chicago calendar day and the
five-minute window after the lease is acquired. Only ad hoc changes use task
retries. Never retry a fade after a missing acknowledgement.

The adapter uses the offline FastMCP and smart-home pins in pilot/hue.blood.
Keep the domain models and the nested form in sync. From the repository root,
`uv run python deploy/prefect-blood/adapters/hue.py schema` emits the JSON for
pilot/hue_schema.blood. The local schema test compares it to the compiled form
source. The native integration suite replaces the entire bridge module and
removes the real configuration path before starting a run.

## Evergreen timeline

HeavyPad's manifest now owns the existing evergreen-timeline deployment.
Do not run the separate Python registration command from Evergreen while the
native route is installed. The old manifest is a rollback reference only.
The ID, self record keys and three-hour UTC schedule stay the same.

The Blood flow reads the inventory, keeps partial mirror successes, runs the
reviewed builder, then compares timeline and preview hashes independently.
Only a changed record is written. It sends JPEG with an explicit content type.
The flow extracts just scripts/build-streams.py and scripts/render-og.py from
the local Evergreen mirror at EVERGREEN_PIN in pilot/timeline.blood. Keep the
mirror, uv Python 3.14, Playwright 1.64.1 and Chromium headless shell 1248
available when provisioning a new host. An absent browser fails the preview
step. Do not install a browser from a scheduled run.

For a smoke test, use a scratch repository and an offline HTML page with an
element named og and documentElement.dataset.ready set to "1". The native
suite intercepts the PDS and both tools locally. Avoid manually triggering a
real publication as an installation check.
