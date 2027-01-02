# my-prefect-server

The flows behind [hub.waow.tech](https://hub.waow.tech), fleet monitoring and
home automation. HeavyPad runs a [Zig Prefect server](https://tangled.org/zzstoatzz.io/prefect-server)
and [Blood process workers](https://knotless.dev/zzstoatzz.io/prefect-blood).
This repo owns the flows, deployment policy and host configuration.

## check a deployment change

With [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/) installed,
run this from the repo root. It checks the manifest locally without credentials
or a running server.

```sh
just validate-deployments
```

## find a flow

- [Home manifest](prefect.heavypad.yaml) sets schedules, triggers and concurrency.
- [Blood definitions](deploy/prefect-blood/pilot/definitions.blood) map deployment names
  to functions. Some call [Python adapters](deploy/prefect-blood/adapters/).
- [Build and test](deploy/prefect-blood/README.md) explains how to inspect a flow's
  parameter schema without starting a run.

See [testing](docs/testing.md) before contributing and [operations](docs/operations.md)
before touching a live deployment. [MIT license](LICENSE).
