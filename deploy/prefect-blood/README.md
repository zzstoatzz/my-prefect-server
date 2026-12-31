# HeavyPad flows in Blood

The [deployment manifest](../../prefect.heavypad.yaml) schedules diagnostics, backup freshness and [fleet health](FLEET.md). The same service launches the Python MCP fleet check through [uv](ops/routes.json).

The client and process worker live in the separate `prefect-blood` repository. Its README has a runnable hello world. This application [imports the package](pilot/package.blood) and supplies [flow definitions](pilot/definitions.blood), [routing policy](ops/prefect-blood.service) and [registration](pilot/register.blood).

## check a build

On HeavyPad, use Blood 0.0.19 with Clang and LLD. The pinned Git source is a private bare mirror. To bootstrap it on a replacement host, restore the standalone repo from a trusted copy with `git clone --bare -b main prefect-blood.bundle /home/stoat/.local/share/prefect-home/prefect-blood.git`.

```sh
blood pkg fetch --frozen --offline
blood test pilot
blood build pilot -o worker
./worker schema fleet-health
```

The schema command prints the form Prefect uses for manual runs. The offline build requires cached packages. To upgrade, fetch the reviewed commit into the mirror, update the revision in the package manifest, run `blood pkg lock` and commit both files together. Keep older pins available for rollback.

Run the [fixture sweep](FLEET.md) before changing alerts. Follow [release and rollback](OPERATIONS.md#release-and-rollback) for live changes.
