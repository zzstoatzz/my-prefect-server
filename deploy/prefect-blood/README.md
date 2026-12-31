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
It never checks out flow code, interprets job variables or executes a command
from a run. The scheduled path needs no Python runtime.

## Execution

One process polls blood-home and verifies heartbeats. After Pending is accepted,
it journals the UUID and supervises a separate process group for up to 300 s.
Cancellation stops that group. systemd stops the whole cgroup on restart.
The next poll reconciles a saved nonterminal run without repeating its effects.
One instance per host and a pool limit of one are required. An ambiguous Pending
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
this contract on the unscheduled canary. External execution is disabled in
the installed unit.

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
* mcp-atlas, strata-hourly, ingest, classify-emails, fleet-health and mcp-fleet-health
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
