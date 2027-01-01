"""Range-reader, SQLite and object-store handles. Retain the lock until EOF."""

import fcntl
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps.strata import Archive, Strata, ingest_batch, restore_snapshot_checkpoint, stale_or_new

path = Path("/home/stoat/prefect-analytics/strata/checkpoint.sqlite")
url = "https://strata.zat.dev"


def reply(value):
    print(json.dumps({"ok": True, "value": value}), flush=True)


def serve():
    init = json.loads(sys.stdin.readline())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        reply(True)
        archive = Archive(init["key"])
        store = None
        try:
            for line in sys.stdin:
                cmd = json.loads(line)
                op = cmd["op"]
                try:
                    if op == "restore":
                        restore_snapshot_checkpoint(path, url, init["token"])
                        reply(True)
                    elif op == "list":
                        store = Strata(path, url, init["token"])
                        listing = archive.list_all()
                        bad = store.quarantine()
                        known = store.checksums()
                        todo = stale_or_new(listing, known)
                        reply(
                            {
                                "sealed": len(listing),
                                "held": len(known),
                                "needed": len(todo),
                                "bad": len(bad),
                            }
                        )
                    elif op == "batch":
                        start = cmd["start"]
                        rows = todo[start : start + cmd["size"]]
                        n, skipped = ingest_batch(archive, store, rows, len(listing))
                        reply({"done": n, "skipped": skipped, "through": rows[-1].idx})
                    elif op == "checkpoint":
                        store.ingest([], len(listing))
                        reply(True)
                    elif op == "publish":
                        reply(store.publish())
                    else:
                        raise ValueError
                except Exception as e:
                    error = (
                        "missing checkpoint, explicit restore required"
                        if op == "list" and not path.exists()
                        else type(e).__name__
                    )
                    print(json.dumps({"ok": False, "error": error}), flush=True)
        finally:
            if store is not None:
                store.db.close()


try:
    serve()
except Exception as e:
    print(json.dumps({"ok": False, "error": type(e).__name__}), flush=True)
