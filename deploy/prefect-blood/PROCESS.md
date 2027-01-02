# HeavyPad process pools

HeavyPad runs one process worker in `heavypad-pool` alongside the existing worker in `blood-home`. Keep both capacity budgets. The four specialized pools retain their own service units, queues and capacity. The [drop-in](ops/process-worker.conf) replaces the default worker executable in the existing systemd unit. The Python launcher alone cannot handle native entrypoints. Keep the Python CLI and runtime installed for registration and flow execution.

## policy

The [default routes](ops/process-worker.conf) and [specialized routes](ops/)
bind deployment IDs to native entrypoints. The [route compiler](../../scripts/process_routes.py)
checks them against the reviewed IDs and live deployments. An empty process
policy is normal when all deployments are native. Keep the policy files in
place for the systemd preflight. Never copy commands from the API into them.

Use the trusted host's registration environment and checkout. After green registration, set MPS_PIN to @ followed by its full revision and run `uv run scripts/process_routes.py` to check the live deployments. With `--output ~/.local/share/prefect-home/registration/default-routes.json` the command also enables management of this policy during future registrations. Install the matching [registration script](../../scripts/register_heavypad_main.py) first. Under the registration lock, it stages old and new commands before deployment updates and verifies the API before dropping old commands. A partial update retains both versions. Do not edit the file to accept unexpected API commands.

## cutover and rollback

1. Verify both queues, all launch contracts, the exact release, cached dependencies and the previous executable. Pin the tested application release separately at `~/.local/share/prefect-home/blood/process`. Use the same tested revision for both services before registration.
2. Keep the [base service](../heavypad-prefect/worker.service) intact. Wait for an idle window. Hold both queues for the switch, preserving any existing pauses. Check again for Pending, Running or Cancelling runs and child processes after the last poll. Do not interrupt a submitted run.
3. Install the drop-in under `prefect-heavypad-worker.service.d`, reload systemd and restart only that unit. Confirm the worker channel and heartbeat. Restore only the queue states held for the switch. Verify the manual canary, artifact, labels, infrastructure PID and upcoming scheduled runs. Check trigger-only deployments without replaying effects.
4. If verification fails, hold the same queues, drain again and check the
   default.active receipt. Resolve outstanding claims with the owning worker.
   Restore the previous binary with its matching routes and deployment policies.
   Verify the worker before restoring the queues.

## Specialized workers

The [specialized deployment IDs](ops/special-deployments.json) bind each route to one pool. The same registration command stages and verifies separate sibling route files per pool. On first registration the compiler uses registered-sha for the previous pin and checks the live commands against the reviewed manifest under the registration lock. Validate in a scratch directory first. Never derive executable arguments from the server.

| Instance | Slots | Required behavior |
|---|---:|---|
| background | 1 | Use the existing Dagster virtual environment for transform and preserve analytics leases |
| build | 1 | Retain the mount check, private caches, device bandwidth limits and four CPU quota |
| gardener | 2 | No deployments |
| interactive | 2 | No deployments |

For each instance, hold its default queue under the registration lock after checking for imminent runs. Preserve prior pauses. Drain pending, running and cancelling work, check the unit cgroup and both possible slot receipts under ~/.local/state/prefect-home, then check again after a poll interval. Leave resources.conf and the template intact. Install [special-worker.conf](ops/special-worker.conf) as special-worker.conf in the instance's service.d directory. For background and build install [background-native.conf](ops/background-native.conf) and [build-native.conf](ops/build-native.conf) on their respective instances. For gardener and interactive install [two-slots.conf](ops/two-slots.conf) as two-slots.conf too. The lexical order matters. Reload the user manager and restart only that instance. Confirm its executable, worker name, channel, heartbeat, limits and queue state before releasing the hold. Verify normal triggers without repeating business effects.

For rollback, drain the affected instance and restore its last working Blood
release with the corresponding drop-ins. Check the queue and active receipts
before resuming. Leave the disabled gardener-exe worker off.
