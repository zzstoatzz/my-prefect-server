# Fleet health and stream alerts

[Fleet health](pilot/fleet.blood) runs nine checks concurrently in Blood. The Stream check waits 20 seconds between sequence readings. [Inventory](pilot/inventory.blood), [Fly](pilot/fly.blood) and [ZDS](pilot/zds.blood) feed the [report](pilot/report.blood). Check task histories as well as the Markdown artifact. A reported outage can complete the sweep. A broken required check fails it.

The [default worker](PROCESS.md) also runs three monitors every five minutes. The deployment IDs, default queue, one-run limit and CANCEL_NEW policy stay in place. The Python modules remain as reference implementations for tests.

* [Archive](pilot/watch.blood) and [relay](pilot/relay.blood) verify alert delivery by event ID before advancing their Prefect variables.
* [Stream activity](pilot/activity.blood) persists a pending notification before calling Phi. Retries reuse its ID. Preserve stream-activity-watch, relay-health, archive-key-watch and zds-follow-notified across releases.

## Verify without paging

Run `blood test pilot` and `bash checks/fleet/run.sh` in a prepared Linux build. The fixture uses a local disposable Zig database and synthetic readings. It checks failed delivery, checkpoint recovery, retries, optional outages and failed collection.

With the worker environment and loopback API configured, `./worker preview-fleet` and `./worker preview-watches` read live inputs without posting results or writing variables. Keep checkpoint output private. Compare target names, statuses, task counts and saved cursors on the next scheduled runs. Avoid manual reruns of alerting deployments.

## Rollback

Drain each affected pool before switching versions. Revision 018668b contains the previous hybrid fleet application and its pinned Python checks. Restore the full release directory for that version. Follow the [process rollback](PROCESS.md) for the three default-pool monitors. Confirm a single active schedule per deployment and inspect pending notifications before resuming.
