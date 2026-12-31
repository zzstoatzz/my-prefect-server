# prefect in blood

Write a flow as a [Blood](https://github.com/anomalyco/blood) function. Give a call a name with `step` and [Prefect](https://docs.prefect.io/) can show its state, logs and dependencies. This client grew out of running scheduled jobs on HeavyPad against a [Zig implementation of the Prefect API](https://tangled.org/zzstoatzz.io/prefect-server).

## hello world

Use Linux with Blood 0.0.19, Clang and LLD on your path. From the repository root, run

```sh
cd deploy/prefect-blood
blood pkg fetch --frozen
blood build pilot -o worker
./worker hello
```

You should see `Hello, world!`. The example runs locally without credentials, Python or a server. With the locked packages cached, add `--offline` to the fetch command.

Here's the [flow you just ran](pilot/hello.blood).

```blood
fn greet(name: str) -> str { "Hello, $name!" }

fn hello(name: str) -> str needs { Report, std.sys.Clock, std.sys.Random } fails { Problem } {
    let greeting = step("greet", { => .Ok(greet(name)) })?
    greeting.value
}
```

`step` returns the value and the ID of the task that produced it. Pass the whole result to `after` for a dependent task. The local example keeps events in memory. Deployed flows send them to Prefect over WebSocket.

## next steps

- Read [two small flows](pilot/definitions.blood) and inspect a form with `./worker schema diagnostics`.
- Follow [fleet health](FLEET.md) through concurrent checks, retries and a partial failure.
- Run `blood test pilot` or see [operations](OPERATIONS.md) for integration tests and the HeavyPad worker.

The client and worker share one package in this repository. The worker only launches explicitly configured deployments.

[MIT license](../../LICENSE)
