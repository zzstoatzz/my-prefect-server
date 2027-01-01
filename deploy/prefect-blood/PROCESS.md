# default process pool

HeavyPad runs one process worker in `heavypad-pool` alongside the existing worker in `blood-home`. Keep both capacity budgets. Leave the background, build, gardener and interactive services alone. The [drop-in](ops/process-worker.conf) replaces the default worker executable in the existing systemd unit. The Python launcher alone cannot handle native entrypoints. Keep the Python CLI and runtime installed for registration and flow execution.

## policy

[process_routes.py](../../scripts/process_routes.py) builds argv from reviewed YAML and [deployment IDs](ops/default-deployments.json). The server supplies run inputs. It cannot choose a binary or change argv. The externally registered evergreen-timeline has a separately pinned command. Review its upstream launch changes here before registering them. The wheel-backed watch-tangled-pulls uses an isolated interpreter. Preserve the env prefixes used for secrets and storage. Never put credential values in the routes file.

Use the trusted host's registration environment and checkout. After green registration, set MPS_PIN to @ followed by its full revision and run `uv run scripts/process_routes.py` to check the live deployments. With `--output ~/.local/share/prefect-home/registration/default-routes.json` the command also enables management of this policy during future registrations. Install the matching [registration script](../../scripts/register_heavypad_main.py) first. Under the registration lock, it stages old and new commands before deployment updates and verifies the API before dropping old commands. A partial update retains both versions. Do not edit the file to accept unexpected API commands.

## cutover and rollback

1. Verify both queues, all launch contracts, the exact release, cached dependencies and the previous executable. Pin the tested application release separately at `~/.local/share/prefect-home/blood/process`. Use the same tested revision for both services before registration.
2. Keep the [base service](../heavypad-prefect/worker.service) intact. Wait for an idle window. Hold both queues for the switch, preserving any existing pauses. Check again for Pending, Running or Cancelling runs and child processes after the last poll. Do not interrupt a submitted run.
3. Install the drop-in under `prefect-heavypad-worker.service.d`, reload systemd and restart only that unit. Confirm the worker channel and heartbeat. Restore only the queue states held for the switch. Verify the manual canary, artifact, labels, infrastructure PID and upcoming scheduled runs. Check trigger-only deployments without replaying effects.
4. If verification fails, hold the same queues, drain again and check for the default.active receipt. Resolve outstanding claims with the owning worker before switching. Restore the prior binary and matching drop-in, reload and restart. Before reverting to a Python-only launcher, restore the three Python deployment definitions, commands and pull steps from 018668b and verify all 22 routes under the registration lock. Maintain the same checkpoint variables. Verify the worker before restoring the queues. Retain policy and logs for diagnosis.
