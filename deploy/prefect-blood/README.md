# HeavyPad flows in Blood

The [deployment manifest](../../prefect.heavypad.yaml) schedules diagnostics, backup freshness and [fleet health](FLEET.md). The same service launches the Python MCP fleet check through [uv](ops/routes.json).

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
