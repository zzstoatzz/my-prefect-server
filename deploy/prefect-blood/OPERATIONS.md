# operating the Blood worker

The existing Zig API owns schedules, admission, flow state and the UI.
The [flow definitions](pilot/definitions.blood) use typed defaults for
both run parameters and the UI schema. Steps return typed values and
`after` records their dependency automatically. Context attaches log lines and artifacts
to the current task. The compiled worker also supplies the CLI.

* `worker schema NAME` works offline for diagnostics, backup-freshness and fleet-health.
* `worker plan VERSION POLICY_JSON` resolves an existing HeavyPad deployment
  and prints its proposed registration. `worker register VERSION POLICY_JSON`
  upserts that deployment by name and flow ID. Both refuse paused deployments. The [fleet handoff](FLEET.md) is the only cross-pool exception. These commands target the local Zig API on HeavyPad.
* The trusted host passes each blood_deployments policy from prefect.heavypad.yaml
  through scripts/register_blood.py after green CI. This bridge checks the installed
  source pin and translates YAML to JSON. It imports no flow or Prefect SDK.
  Native registration currently requires preprovisioned IDs in the service unit.
  New field kinds need explicit schema and binding rules in pilot/schema.blood.
  The separate Cloud recovery rehearsal retains a standalone Python probe.

The worker uses a local deployment-ID allowlist.
The worker never passes a server-provided command to a shell. Diagnostics and backup freshness need no Python runtime. [Fleet health](FLEET.md) uses Python for probes. Python deployments use an operator-approved process route.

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
A local lock serializes claims. Native jobs have a 300-second budget and
process routes configure their own limit. The worker checks cancellation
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
  Verify the IDs in ops/prefect-blood.service against the live deployments.
* From deploy/prefect-blood in an archive of the pushed main revision on
  HeavyPad with Blood 0.0.19, the locked packages, clang, LLD, uv and the
  [cached probe dependencies](FLEET.md), run `bash ops/install.sh FULL_SHA`. Inspect the unit, heartbeats and logs.
  For upgrades drain the pool first. Use the trusted green-main registration
  procedure for the manifest. Check queued runs as well as the deployment pool.
* Use `just prefect deployment run diagnostics/diagnostics` and the analogous
  backup-freshness command. Verify both task histories, the input edge, logs,
  and the host-diagnostics artifact. Diagnostics observes the original process
  worker cgroup and omits command arguments. Backup paths are pinned to the
  installed defaults. Cache scans accept 1–180 seconds.
* For a binary rollback, drain the service, verify that no receipt remains,
  and restore the prior release with its matching unit, routes and probes.
  Verify that it supports every assigned deployment first.
* To return deployments to the Python pool, follow the [fleet](FLEET.md)
  and [MCP](#python-process-route) instructions separately. The old
  diagnostics and backup definitions and Python manifest blocks are
  in 316c192. Remove only the corresponding native policies when restoring
  those definitions. Keep the native registration bridge and worker while
  any deployment still uses them. Check the same IDs, schedules and queue
  assignments after registration. Never replay effects blindly.

## Remaining coverage

The December inventory comprised 45 managed deployments, external evergreen-timeline
and a manual Blood canary. These are the main capabilities to add by workload.

* phone-presence and home need serialized effects, concurrency and event triggers.
* The phi jobs, stream-admission, watch-tangled-pulls, merge-approved and pi-agent
  need secrets, remote execution, idempotency and trigger payloads.
* archive-key-watch, relay-health, watch-stream, spindle-ci-watch, albedo-alert-check,
  status-page-bluesky and energy-report need durable checkpoints, HTTP retries,
  variables and event publication.
* mcp-atlas, strata-hourly, ingest, classify-emails and the Python mcp-fleet-health client
  motivate concurrent submission, fan-out, joins and partial failure handling.
* analytics-maintenance, transform, costs, bufo-traffic, brief, docket and the email
  jobs need data access, leases, snapshots and external clients. Dagster retains dbt.
* atproto-docs, atevals-daily, pub-search-atlas, pub-search-snapshot and bisk-snapshot
  need pinned builds or artifact delivery. Retain paused schedules.
* Leave the original canary and externally managed timeline with their owners.

## Process worker parity

On HeavyPad run `bash checks/parity/run.sh` from this package with the
Blood build tools, Docker and cached dependencies available. The script
builds a private copy pointed at loopback, runs the Blood tests and starts a
disposable Zig instance using a cached image. Ports 24848 and 24850–24853
must be free. REFERENCE selects the installed Prefect worker CLI, DRIVER
selects a Python interpreter with aiohttp, and GATE_IMAGE selects the cached
server image. The job itself uses the cached uv environment offline.
The script prints the temporary evidence directory. See results.jsonl for
each state history, PID, local output, labels, logs, task records, traffic
counts, child CPU seconds and sampled parent RSS. CPU includes worker startup,
the launcher and reaped descendants. Use the same host and versions for comparisons.

The paired tests run the same process configuration on both workers.
The meter injects a missing deployment response, a real deployment edit and
a competing proposal at deterministic boundaries. Capacity tests occupy a
real deployment slot with each collision strategy. Additional Blood-only
faults cover interrupted admission, late deletion, cancellation during
submission and simulated service restarts before and during execution.
The harness models cgroup teardown by stopping test groups and detached
engines identified by the exact trial path and flow run ID via Linux pidfds.
It records leftover processes before cleanup and fails if Blood leaves any.
Run a subset by passing case names, for example
`bash checks/parity/run.sh edit compete restart-running`.
Treat traffic as a coverage diagnostic. Different log batches, authentication
and pool initialization costs preclude using request counts as a speed metric.

For receipt recovery, see the [Hegel checks](checks/recovery/README.md).
For live fleet behavior with fixture observations, use [the isolated sweep](FLEET.md).

## Measurement

Run `uv run --no-project python ops/sample.py 721 5` to capture one hour of
JSON lines. Match UTC windows and run mix. Sum per-service CPU deltas and
simultaneous anonymous bytes, recording cache-inclusive current separately.
Split at inode changes and account for restarts via the journal. Never sum
lifetime peaks as a concurrent peak. The energy_report model uses 3 W per
busy core and 0.392 W per decimal GB. Anonymous memory is a proxy. Report
these estimates separately from measured energy.
