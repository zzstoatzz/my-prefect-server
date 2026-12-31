# HeavyPad Blood worker

The existing Zig API owns schedules, admission, flow state and the UI.
Each flow's typed defaults in pilot/definitions.blood supply both run
parameters and its UI schema. Steps return typed values and after records
their dependency automatically. Context attaches log lines and artifacts
to the current task. The compiled worker also supplies the CLI.

* `worker schema diagnostics` and `worker schema backup-freshness` work offline.
* `worker plan VERSION POLICY_JSON` resolves an existing HeavyPad deployment
  and prints its proposed registration. `worker register VERSION POLICY_JSON`
  upserts that deployment by name and flow ID. Both refuse paused or foreign
  deployments. These commands target the local Zig API on HeavyPad.
* The trusted host passes each blood_deployments policy from prefect.heavypad.yaml
  through scripts/register_blood.py after green CI. This bridge checks the installed
  source pin and translates YAML to JSON. It imports no flow or Prefect SDK.
  Native registration currently requires preprovisioned IDs in the service unit.
  New field kinds need explicit schema and binding rules in pilot/schema.blood.
  The separate Cloud recovery rehearsal retains a standalone Python probe.

The worker uses a local deployment-ID allowlist.
The worker never passes a server-provided command to a shell. The two native paths need no Python runtime. Python deployments use an operator-approved process route.

## Execution

One control connection negotiates worker.hello.v1, heartbeats and pool
snapshots over WebSocket. Disconnects use HTTP heartbeats and a pool read
until reconnection. Slots query the default queue via HTTP with ten seconds
of lookahead. Slots wait on the first positive capacity snapshot before polling.
Each claim carries the pool ID from discovery and the refreshed run and local
route configuration into launch. The worker still rechecks for cancellation
after Submitting. A paused pool closes admission.
Native and approved process routes can prepare early. The worker proposes
Pending, journals the claim, and proposes Submitting before spawn. Submitting
carries the scheduled time for the current attempt so the server can delay
Running. Only the legacy executor waits until the deadline to spawn.
The service uses one slot. BLOOD_SLOTS accepts 1–8, subject to the pool limit.
A local lock serializes claims. After Pending is accepted, each slot journals
its UUID, starts an isolated group and records the PID. Native jobs have a
300-second budget. Process routes configure their own limit. Worker start,
stop, submission and execution events are distinct from task state events.
Cancellation stops that group. systemd stops the whole cgroup on restart.
The next poll reconciles a saved nonterminal run without repeating its effects.
Keep one service instance and drain all slots before reducing their count. An ambiguous Pending
response or a crash between acceptance and journaling needs operator inspection.

The child proposes Running and terminal flow states over HTTP. Plain Blood
functions return typed values. A task boundary attaches an ID to a value so
the next task can record its input. A scoped sender drains a bounded channel
while the flow runs. It checkpoints client-orchestrated WebSocket events every
32 events and at close, replaying retained IDs on reconnect. Logs are batched,
and an ambiguous POST may repeat a line. The child waits for delivery before
reporting completion. Backpressure overflow or exhausted delivery attempts
fail closed. The in-memory queue cannot survive a hard kill.

Python reference points are workers/base.py, flow_engine.py, task_engine.py,
utilities/engine and events/clients.py. The optional BLOOD_EXTERNAL deployment
uses a trusted absolute BLOOD_EXECUTOR with one UUID argument. That executor
owns flow state and environment setup. checks/python_canary.py demonstrates
this contract on the unscheduled canary. That legacy route is disabled in the installed unit.

## Python process route

mcp-fleet-health retains its Python client, concurrency limit and hourly
schedule. ops/routes.json binds the deployment UUID to a trusted absolute uv
binary and argument vector. The deployment command must match. The worker
merges approved environment keys, sets Prefect run identity, creates a private
temporary working directory and controls output streaming. Python's
`prefect flow-run execute` handles pull steps and flow execution. Its first
step extracts the flows subtree at MPS_PIN from the trusted registration Git
clone. Its second selects flow-source. Keep that clone and the uv cache
available. Treat deployment edits as code execution privileges.

To return just this flow to Python's worker, restore the mcp-fleet-health
block from 4096785, push both mirrors and verify the next scheduled runs
on heavypad-pool after green registration. The old route is then inert.
Never change a pool while the affected flow is running.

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
  Verify both IDs in ops/prefect-blood.service against the live deployments.
* From a clean archive of the pushed main revision's deploy/prefect-blood on
  HeavyPad with Blood 0.0.19, the locked packages, clang and LLD available,
  run `bash ops/install.sh FULL_SHA`. Inspect the unit, heartbeats and logs.
  For upgrades drain the pool first. Use the trusted green-main registration
  procedure for the manifest. Check queued runs as well as the deployment pool.
* Use `just prefect deployment run diagnostics/diagnostics` and the analogous
  backup-freshness command. Verify both task histories, the input edge, logs,
  and the host-diagnostics artifact. Diagnostics observes the original process
  worker cgroup and omits command arguments. Backup paths are pinned to the
  installed defaults. Cache scans accept 1–180 seconds.
* To revert, pause blood-home, drain in-flight work, restore flows/diagnostics.py,
  flows/backup_freshness.py and both original Python deployment blocks from
  316c192. Remove the corresponding blood_deployments policies. If reverting
  both, revert the native registration bridge in the source and installed
  registration script too. Push both mirrors and wait for green registration.
  Check the same IDs, schedules and next runs on heavypad-pool before
  disabling prefect-blood.service. Reconcile outstanding old-queue runs
  individually. Never create a second schedule or blindly replay an effect.

## Remaining coverage

The December inventory comprised 45 managed deployments, external evergreen-timeline
and a manual Blood canary. These are the main capabilities to add by workload.

* phone-presence and home need serialized effects, concurrency and event triggers.
* The phi jobs, stream-admission, watch-tangled-pulls, merge-approved and pi-agent
  need secrets, remote execution, idempotency and trigger payloads.
* archive-key-watch, relay-health, watch-stream, spindle-ci-watch, albedo-alert-check,
  status-page-bluesky and energy-report need durable checkpoints, HTTP retries,
  variables and event publication.
* mcp-atlas, strata-hourly, ingest, classify-emails, fleet-health and the Python mcp-fleet-health client
  motivate concurrent submission, fan-out, joins and partial failure handling.
* analytics-maintenance, transform, costs, bufo-traffic, brief, docket and the email
  jobs need data access, leases, snapshots and external clients. Dagster retains dbt.
* atproto-docs, atevals-daily, pub-search-atlas, pub-search-snapshot and bisk-snapshot
  need pinned builds or artifact delivery. Retain paused schedules.
* Leave the original canary and externally managed timeline with their owners.

## Measurement

Run `uv run --no-project python ops/sample.py 721 5` to capture one hour of
JSON lines. Match UTC windows and run mix. Sum per-service CPU deltas and
simultaneous anonymous bytes, recording cache-inclusive current separately.
Split at inode changes and account for restarts via the journal. Never sum
lifetime peaks as a concurrent peak. The energy_report model uses 3 W per
busy core and 0.392 W per decimal GB. Anonymous memory is a proxy. Report
these estimates separately from measured energy.
