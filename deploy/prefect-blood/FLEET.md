# fleet health

[The Blood flow](pilot/fleet.blood) owns nine task runs, retries, the join and publication. The [Python probes](../../flows/fleet_probe.py) use ordinary functions and return JSON. Their pinned environment contains no Prefect SDK. A tenth short-lived process formats the report using the same rules as the original sweep.

## what pages

- Stream samples its tail over 20 seconds. A transport error retries once after 15 seconds. A stalled tail outside startup grace is a finding.
- Five shallow checks each confirm a bad response after 15 seconds. A confirmed outage produces a **DOWN** row and a `fleet-health.unhealthy` event. The sweep can still complete.
- Evergreen, Fly and ZDS retry with jitter on delays of 2, 5 and 10 seconds. A broken Stream, shallow or Evergreen check fails the sweep after publishing available findings. Fly and ZDS failures remain visible without failing the sweep.
- Cellar recovery keeps its deterministic event ID. ZDS notifications use the existing version cursor. Blood advances the cursor after its event sender drains. Event delivery and the cursor write are separate operations, so interruption can repeat a notice.

## verification

Prepare a fresh build directory on HeavyPad from the repository archive. Use uv with Python 3.14 and [these cached packages](ops/fleet-requirements.txt). From deploy/prefect-blood run

```sh
blood pkg fetch --frozen --offline
blood build pilot -o worker
bash ops/prepare-fleet.sh "$PWD/fleet"
bash checks/fleet/run.sh
```

The test needs Docker, the cached [server image](checks/fleet/run.sh) and free loopback port 24848. It replaces the external observations and Fly token in a disposable copy. It checks task histories, retries, an optional failure, a down service, a broken inventory, Markdown and notification state.

On the trusted host with the worker environment, `./worker preview-fleet` makes real reads and prints a proposed report. It skips publication and cursor writes. Compare target and status columns with the latest Python artifact. Sequence numbers and memory readings change between samples.

## ownership and rollback

The [manifest](../../prefect.heavypad.yaml) owns one active schedule and a one-run limit with CANCEL_NEW. [Registration](pilot/register.blood) accepts the previous Python owner only for the matching deployment ID, flow ID, entrypoint and pool. Register between sweeps and check the queue IDs of outstanding runs. Never run a second alert publisher.

To roll back, drain the deployment, restore its Python manifest entry and matching flow modules from cf18426e, remove its Blood policy and ship through the same green-main registration path. Keep the previous worker and its sources together. Verify the original ID, cron and queued runs on heavypad-pool. Do not replay completed sweeps.

## handoff notes

On December 31, 2026 the read-only preview matched all 75 Markdown table
lines by label and status in the [reference sweep](https://prefect-server.waow.tech/runs/flow-run/c544362a-f69d-48bb-b400-92d119b82047).
That comparison includes headers and separators. It excludes changing
measurements such as sequence numbers and memory readings.

Both fixture sweeps produced nine tasks on isolated Zig v0.0.35. A transient
inventory error recovered under the same task ID. With the inventory still
broken after three retries, the run failed and kept the partial report.
Both recorded an unhealthy event with the correct run link. Only the first
recorded the ZDS notice. No real alert destination was attached.

The [last Python sweep](https://prefect-server.waow.tech/runs/flow-run/078a6bab-001a-4a5d-9e1a-babee254df61)
completed before [the release](https://github.com/zzstoatzz/my-prefect-server/commit/ecd88952582d5687d7b1425e69c21516f5266009).
After [CI](https://tangled.org/zzstoatzz.io/my-prefect-server/pipelines/3n5yqielog622/workflow/check.yml),
HeavyPad registered the same deployment ID on blood-home. All five upcoming
starts were distinct and used the new queue. The previous pull steps and
Python launch command were empty. The worker now uses the local immutable
release, including the probe environment, for each run.
