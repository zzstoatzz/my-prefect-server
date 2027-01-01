# HeavyPad flows in Blood

The [deployment manifest](../../prefect.heavypad.yaml) schedules diagnostics, backup freshness and [fleet health](FLEET.md). [MCP fleet health](pilot/mcp.blood) uses a native parallel connection sweep. It joins successful connections for discovery and closes them on scope exit. A failed connection stays visible in the report even when muted.

The client and process worker live in [prefect-blood](https://knotless.dev/zzstoatzz.io/prefect-blood). Its README has a runnable hello world. This application [imports the package](pilot/package.blood) and supplies [flow definitions](pilot/definitions.blood), [routing policy](ops/prefect-blood.service) and [registration](pilot/register.blood).

The [default process pool](PROCESS.md) runs watch-stream, relay-health and archive-key-watch natively alongside the remaining Python deployments.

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

[Phi](pilot/phi.blood) runs one definition for seven slots. Six use their original UTC clocks. Pull review is trigger-only. Use `bash checks/phi/run.sh` with cached packages and the local Zig image to exercise actual retry decisions and a loopback control endpoint. Never probe a real slot by sending a regular trigger. The live validation parameter checks health and a reserved nonexistent slot, returning Validated without starting a pass.

The same check runs the [manual home canary](pilot/home_canary.blood) and [Tangled reconciliation](pilot/pulls.blood). It inspects the saved table, feeds comments from two loopback PDSes and runs reconciliation twice. The first run recovers missed comments. The second should emit nothing. Production shares a 300-entry history with the [stream bridge](../pull-comment-bridge/README.md) and leaves comments younger than ten minutes to it.

The [migration order and safety checks](MIGRATIONS.md) cover the remaining pools. The older Python Phi function remains available to offline reference tests and direct callers including the drift audit.
