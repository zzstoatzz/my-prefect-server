# home Prefect operations

HeavyPad owns the production Zig Prefect control plane, PostgreSQL, Redis and
process workers. Public routing reaches `https://prefect-server.waow.tech`.
The original Hetzner node is deleted; its [retirement receipt](../../docs/audits/2026-10-27-prefect-retirement.md)
and [migration records](../../docs/migrations/) are historical evidence.

## access and server rollout

```sh
just prefect deployment ls
just kubectl -n prefect-home get pods
just heavypad-status
just prefect-secrets
```

[targets.toml](../targets.toml) selects the endpoint, SOPS credential and SSH
host. The kubectl wrapper uses the host Docker socket and the k3d server
container. It never uses the laptop's current Kubernetes context. The private
Tailscale Serve API is on port 10443; containers use the separately configured
host proxy because bridge-network containers cannot reach that Serve listener.

Land source on main before applying. [cluster.sh](cluster.sh) creates the home
k3d cluster with explicit loopback port bindings and the pinned k3s image. Run
it only on HeavyPad with the installed k3d tool. Persistent volumes live under
`~/.local/share/prefect-home/storage`; deleting the cluster or that directory is
not a rollout procedure. The Kubernetes API binds to loopback 16443 and the
application to loopback 14200. Preserve existing Tailscale mappings.

[stack.yaml](stack.yaml) owns image pins, resources, server settings and replica
counts. For an API-only change, inspect the diff and apply only the API Deployment
through `just kubectl -n prefect-home apply -f -`. Do not restart background
services unnecessarily. Verify rollout, a real deployment run and output.

API and services each have two replicas on one k3d node. Redis consumer groups
coordinate background work; delivery is at least once. This covers a pod
restart, not loss of the host. Preserve the qualified handler counts in the
manifest; see the [HTTP pool qualification](../../docs/audits/2026-11-06-http-thread-pools.md)
and [services replica qualification](../../docs/audits/2026-11-14-two-services-replicas.md).

## Tagged server releases

After merging the release commit to [prefect-server](https://tangled.org/zzstoatzz.io/prefect-server)
and pushing its annotated tag, run this from the operator Mac. Substitute the desired version.

```sh
just publish-prefect-server v0.0.35
```

Keep the command running through publication. The operator needs owner access in
`tangled`, the sibling server checkout at `~/tangled.org/zzstoatzz.io/prefect-server`,
the canonical SOPS store and SSH access through the production target. HeavyPad
needs the local Docker socket, buildx, uv with Python 3.14, and access to the
Spindle pilot cluster. The command prints the pipeline URL and a final JSON receipt.
**Publication ends at the registry.** Deploy the returned digest separately.

1. The [operator](../../scripts/publish_prefect_server.py) resolves the remote tag
   and checks ancestry on main. It requests both Kubernetes checks in one
   owner-triggered manual pipeline at the peeled commit with the full tag ref.
   The controller admits reviewed workflow bytes. Coordinate changes with its
   allowlist before updating the server workflows.
2. The [trusted host](../../scripts/prefect_release_host.py) watches the backend
   pod identified by repository DID and workflow ID. During its collection
   window it reads the release binary and checksum into a private temporary
   directory. The executable stays on HeavyPad. Checks have no registry credentials.
3. Before packaging, the operator verifies both workflow sources and successful
   verdicts, then checks the binary against the exact release marker in the public
   backend log. HeavyPad rechecks the bytes, builds the runtime image and runs it
   with networking disabled. The in-container binary digest and build metrics
   must match. This image uses the separate UI volume supplied by this stack.
4. The operator rechecks the tag and pipes the canonical ATCR app password over
   SSH stdin to Docker login in a temporary config. HeavyPad publishes only
   `atcr.io/zzstoatzz.io/prefect-server:<full commit>`. It verifies the remote
   manifest's configuration digest against the tested image before printing a pin.
   A conflicting remote tag or ambiguous lookup stops publication.

If the artifact window was missed or either job failed, correct the cause and
rerun the command. Keep the old deployment until the receipt is verified. Check
for lease-storage changes before applying. Redis-to-SQL changes require a drain
and coordinated replica switch per the server's concurrency documentation.

For an API-only patch, replace only the API image in `stack.yaml`, land that
change on main through both mirrors, and compare the live deployment to the
reviewed manifest. Use the targeted command from the access section. Check both
pod image IDs, build metrics, the original reproduction and a real deployment run.
For rollback, revert the pin in Git and apply the same single Deployment.
Preserve the old local image if it was an emergency build absent from the registry.

## workers and flow interpreters

The [Blood service](../prefect-blood/ops/prefect-blood.service) serves
`blood-home`. The [default](../prefect-blood/ops/process-worker.conf)
and [specialized](../prefect-blood/ops/special-worker.conf) systemd drop-ins
replace the launch commands in the base units with the same Blood executable.
Inspect the merged unit and [pool policy](../prefect-blood/PROCESS.md)
before changing limits or restarting a worker.

```sh
ssh stoat@heavypad 'systemctl --user list-units "prefect-blood.service" "prefect-heavypad-worker*" --all --no-pager'
ssh stoat@heavypad 'journalctl --user -u prefect-heavypad-worker@background -n 100 --no-pager'
just prefect work-pool ls
```

These units use `KillMode=control-group`: drain affected runs before stopping or
replacing a worker. The old system worker's process-survival guard is not the
current restart contract. The separate `gardener-exe` pool's `pi-exe-worker`
is disabled. Keep it off during worker maintenance.

Workers read `~/.config/prefect-home/worker.env`. `UV_PYTHON` in the unit selects
the interpreter inherited by `uv run`; an explicit command `--python` overrides
it. Keep `~/.cargo/bin` ahead of the distribution toolchain for dependencies
that need source builds. Do not remove command-prefix Prefect settings as
redundant: worker settings merging can otherwise override the deployment's
storage path.

Flow checkouts and scratch files go to `TMPDIR=/data/prefect-home/tmp`.
[scratch.tmpfiles.conf](scratch.tmpfiles.conf), installed as
`/etc/tmpfiles.d/prefect-home-scratch.conf`, clears anything older than ten days.

Since 2026-12-26 this state lives on the 4 TB drive, and the old paths are
symlinks into `/data`: `~/.local/share/prefect-home/storage` and `results`,
`~/.local/state/prefect-home/backups` and `host-backups`,
`~/.local/share/dagster-hub`, and `~/prefect-analytics`. Local dumps therefore
share a drive with the database; R2 holds the separate copy.

Persistent analytics and local storage are under `/home/stoat/prefect-analytics`.
Dagster's two user services use [dagster-prefect.conf](dagster-prefect.conf) for
the same server's analytics writer lease. Drain writers before changing that
client. Readers snapshot shared DuckDB files; all read-write opens hold the
`analytics-duckdb-writer` lease.

## persistence, backups and recovery

PostgreSQL and Redis use persistent volumes. Redis uses synchronous AOF and
`noeviction`; at its memory cap, writes and lease acquisition fail. Diagnose
capacity or stalled consumers rather than flushing streams or bypassing the
writer lease. Verify lease acquire/release and real execution after repair.
See the [November 6 incident](../../docs/incidents/2026-11-06-home-internet-autofix-cascade.md).

The backup, offsite and restore-verification units invoke
[prefect-dr](https://github.com/prefectlabs/prefect-dr), installed on the host
from its wheel. [prefect-dr.toml](prefect-dr.toml) is installed at
`~/.config/prefect-dr/heavypad.toml`; the units read bucket credentials from
`~/.config/prefect-dr/env`. The older `offsite.sh` and `offsite-verify.sh`
installers are gone. Read the installed unit and package version before changing
this interface.

- `prefect-home-backup.timer` runs daily at 05:45 UTC with fixed jitter. Dumps
  are age-encrypted and kept under `~/.local/state/prefect-home/backups` for
  seven days, separate from cluster storage.
- A successful backup starts `prefect-home-offsite.service`; its timer retries
  daily at 17:45 UTC. R2 receives ciphertext under `postgres/`, with immutable
  object writes and local/remote verification. Local retention does not delete
  offsite copies. Preserve the bucket's lock and lifecycle policy.
- `prefect-home-offsite-verify.timer` restores the newest offsite dump into an
  isolated throwaway PostgreSQL. It checks expected deployment names and recent
  completed runs, then writes `restore-verified.json`. It starts no Prefect
  scheduler or automation service. Expected names and the restore image are in
  `prefect-dr.toml`.
- [host-backup.sh](host-backup.sh), daily at 06:15 UTC, encrypts host state that
  the database dump does not contain: units, referenced environments, ingress,
  keys, selected local state, the UI archive and Redis AOF. It uploads under
  `host/` and writes `host-backup.json`. This is a selected-path backup:
  root-owned spindle state, Prefect results/storage and edge/Dagster persistent
  state are excluded. See the [recovery coverage](../../docs/heavypad-outage-runbook.md)
  before relying on it to rebuild a service.

Install `snapshot_state.py` beside `host-backup.sh` in
`~/.local/share/prefect-home/` before replacing the script. The helper uses
the installed uv Python 3.14 offline to stage Phi and bandwidth watchdog state
in a private temporary directory. Each SQLite database gets its own online
backup and quick check. Files can represent different instants. Live sockets,
temporary writes and SQLite sidecars are omitted. After a manual
`systemctl --user start prefect-home-host-backup.service`, confirm that
`~/.local/state/prefect-home/host-backup.json` advanced and the restored
archive contains both directories at their original paths.

```sh
just prefect-backup
just prefect-offsite
just prefect-offsite-verify
ssh stoat@heavypad 'systemctl --user list-timers "prefect-home-*" --all'
```

`backup-freshness` checks local dump, offsite and host-snapshot freshness plus
weekly restore verification, and fails when `~/.config/prefect-dr/heavypad.toml`
differs from the pinned revision's `prefect-dr.toml`. Install that file with
`just prefect-dr-config` after changing it on main. Its notification depends on the home server, so
it cannot detect total host loss. Use the [outage runbook](../../docs/heavypad-outage-runbook.md)
for recovery and off-host checks. Never attach a restored database to a second
active scheduler or enable copied automations by default.

`just prefect-secrets` verifies the consumers it renders, including
`~/.config/prefect-home/r2.env`; it does not verify the separately installed
prefect-dr environment. When rotating bucket credentials, reconcile both
consumers before exercising backup/offsite/verify. API auth rotation requires
re-rendering and restarting its consumers. Changing a Kubernetes Secret does
not change an initialized PostgreSQL role's password.

The current UI image is pinned in `stack.yaml`. The old `3c108a1` UI tag is
unavailable in the registry; its recovery archive remains at
`~/.local/share/prefect-home/images/prefect-ui-3c108a1.tar`. A rollback to that
specific version requires importing the archive. Its manifest digest is
`sha256:33a07cc4c10caf78af728e484447620c5c80b4d26e5a40b366cc7fc76cad95c3`.

## host startup

Docker starts at boot, k3d containers use `unless-stopped`, and the user manager
has lingering enabled. `prefect-home-k3s-guard.service` waits for `/readyz` and
can restart the server container at most twice when k3s fails inside it. Inspect
`systemctl --user --failed` if recovery does not complete.

Load `br_netfilter` on the host and persist it in
`/etc/modules-load.d/br_netfilter.conf`. The k3d node cannot load host modules;
without it, pods can fail to reach service IPs even while k3s reports ready.
This remains one host and one disk, not host-level high availability.

## registering main revisions

Spindle microVMs intentionally block private networks, including Tailscale IPs
and MagicDNS answers. CI validates source without Prefect credentials. Deployment
registration runs on the trusted HeavyPad host, using its existing
`~/.config/prefect-home/client.env` derived from canonical SOPS.

`prefect-home-registration.timer` checks every five minutes. Its oneshot service
fetches GitHub main into a dedicated clean clone, requires `check.yml` and
`integration.yml` to pass in the matching Tangled push pipeline, verifies the existing HeavyPad process
pool, then validates and registers `prefect.heavypad.yaml` with the exact
`MPS_PIN=@<SHA>`. The gate skips the Python deploy CLI when `deployments` is empty. It passes
`blood_deployments` to the [Blood worker CLI](../prefect-blood/README.md).
Install the matching pinned worker first when its code or unit changes.
A failed native plan or registration leaves the receipt unchanged.
It records success in
`~/.local/share/prefect-home/registration/registered-sha`. A lock prevents
concurrent registration; the same successful SHA is a no-op. Failed or pending
CI leaves the previous deployed revision in place. Keep GitHub and Tangled main
in sync with `just push`.

Registration does not use the host's Python settings. The unit runs the
script on a uv-managed interpreter, and the `uv run` steps inside the clone use
the repository's `.python-version`, the same minor version CI checks. The
host's global uv pin and the apt `python3` can change without affecting it.

Reconcile or inspect from an operator checkout:

```sh
ssh stoat@heavypad 'systemctl --user start prefect-home-registration.service'
ssh stoat@heavypad 'journalctl --user -u prefect-home-registration.service -n 12 --no-pager'
ssh stoat@heavypad 'systemctl --user list-timers prefect-home-registration.timer'
```

For an intentional manual rollback, stop the registration timer first so it
does not restore main's declarations. Register only the intended rollback
revision against the verified target, keep one scheduler owner, then reconcile
main before re-enabling the timer. Runtime state and secrets are not restored
by checking out source.

Source and units are `scripts/register_heavypad_main.py`,
`deploy/heavypad-prefect/prefect-home-registration.service` and its `.timer`.
The installed script is `~/.local/share/prefect-home/register-main.py`; install
updated source there after landing it on GitHub main. When changing required
workflows, update the installed script before pushing the new workflow layout
to Tangled. Reload the user manager when units change. The oneshot reads freshly rendered credentials on every start.

## Private alert delivery

The notification executor in services uses the Discord webhook protocol with
a custom base URL at ops.waow.tech. The only supported destination is the
`colibri-alerts` notification block with webhook ID `prefect` and its own
token. Existing automation names ending in `-> discord` are identifiers used
by the alerts MCP. Their names do not indicate the current destination.

Keep the base URL and block paired. Never apply the previous Discord block
while the bridge is active or give the new token to Discord. For a cutover,
check every send-notification action and drain services, change the action
block references, then start services with the matching base URL. Verify
a test event and the corresponding private message. Restore the previous
block and base URL together if delivery fails. Leave the API running.

The independent heavypad-watchdog Worker sends the same JSON to a separate
`COLIBRI_WEBHOOK_URL` secret. Both tokens live under atproto.waow-alerts in
the encrypted store. Avoid logging request URLs. Check Colibri, pds.zat.dev
and the Worker separately when troubleshooting a missing notification.

## Build worker storage and limits

Install build-controllers.conf as /etc/systemd/system/user@1000.service.d/prefect-build.conf
on HeavyPad and reload the system manager. Delegate CPU and IO alongside memory
and pids to the running user manager without restarting it. Only the build
worker gets the limits in worker-build.conf, installed as resources.conf under
the instance's user service drop-in directory. Drain the build pool first.

Create /data/prefect-home/build owned by the worker with mode 0700. Keep the
pub-search-snapshot checkout there and symlink ~/pub-search-snapshot to it
for older release pins. The Zig cache is private to the build worker. Seed
its p directory from ~/.cache/zig/p to reuse package downloads. The shared
user cache stays in place for other jobs.

After a user daemon reload and build worker restart, inspect cpu.max and
io.max under the unit's ControlGroup. Expect four CPUs and read/write limits
of 32/16 MiB/s on root and 96/64 MiB/s on /data. Match the device numbers
against lsblk. These limits cover worker descendants. Jobs launched via the
Docker daemon have separate cgroups.
