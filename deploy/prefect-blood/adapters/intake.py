"""Process-local handles for blocking source libraries and a single DuckDB writer."""

import datetime as dt
import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps import db, ingest
from mps.lock import analytics_write_slot
from result_store import save_json

root = Path("/home/stoat/prefect-analytics")
database = str(root / "analytics.duckdb")
# Existing TASK_SOURCE key. Change only if the meaning of the recheck changes.
cache = root / "storage/31501bbc6b365e894f6333d769aef33a"
records = {}
pending = {}
writers = {
    "github": db.write_github_issues,
    "email": db.write_emails,
    "likes": db.write_liked_posts,
    "tangled": db.write_tangled_items,
}


def fetch(name, cmd):
    if name == "tangled":
        rows = ingest.fetch_all_tangled_items()
    elif name == "likes":
        rows = ingest.fetch_nate_likes()
    elif name == "email":
        rows = ingest.fetch_emails(cmd["creds"])
    elif name == "notifications":
        rows = ingest.fetch_notifications(cmd["key"], cmd["unread"])
    elif name == "authored":
        rows = ingest.fetch_authored_items(cmd["key"])
    elif name == "posts":
        rows = ingest.fetch_posts(records["unresolved"]) if records["unresolved"] else []
    elif name in ("github", "recheck"):
        batch = ingest.fetch_batch(records["refs" if name == "github" else "open"], cmd["key"])
        records[name] = batch.items if name == "github" else batch
        return {"n": len(batch.items), "partial": bool(batch.unreachable)}
    else:
        raise ValueError
    records[name] = rows
    return {"n": len(rows)}


def request(pool, cmd):
    if "fetch" in cmd:
        name = cmd["fetch"]
        if name in pending:
            raise RuntimeError
        pending[name] = pool.submit(fetch, name, cmd)
        return {"waiting": True}
    if "poll" in cmd:
        name = cmd["poll"]
        if pending[name].done():
            return pending.pop(name).result()
        return {"waiting": True}
    if "combine" in cmd:
        records["refs"] = list(
            {(r.repo, r.number): r for r in records["notifications"] + records["authored"]}.values()
        )
        return {"n": len(records["refs"])}
    if "cached" in cmd:
        if cache.exists():
            doc = json.loads(cache.read_bytes())
            meta = doc["metadata"]
            if dt.datetime.fromisoformat(meta["expiration"]) > dt.datetime.now(dt.UTC):
                return {"cached": True, "metadata": meta, "counts": json.loads(doc["result"])}
        return {}
    with analytics_write_slot(grant=io.StringIO(json.dumps(cmd["grant"]))):
        what = cmd["write"]
        if what == "open":
            records["open"] = ingest.stored_open_refs(database)
            return {}
        if what == "recheck":
            counts = ingest.apply_recheck(records["open"], records["recheck"], database)
            return {"counts": counts, "metadata": save_json(cache, counts, ingest.ISSUE_RECHECK)}
        if what == "resolve":
            records["unresolved"] = ingest.unresolved(records["likes"], database)
            return {}
        rows = records["posts" if what == "likes" else what]
        return {"n": writers[what](rows, database)}


with ThreadPoolExecutor(max_workers=4) as pool:
    for line in sys.stdin:
        try:
            value = request(pool, json.loads(line))
            print(json.dumps({"ok": True, "value": value}), flush=True)
        except Exception as e:
            print(json.dumps({"ok": False, "error": type(e).__name__}), flush=True)
