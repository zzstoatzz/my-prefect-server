"""DuckDB and existing Prefect JSON result format. No orchestration imports."""

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps.db import unclassified_emails, write_email_classifications
from mps.email import EmailClassification

root = Path("/home/stoat/prefect-analytics")
db = root / "analytics.duckdb"
cache = root / "storage/email-classify/v4"
kind = "mps.email.EmailClassification"
serializer = {
    "type": "json",
    "jsonlib": "json",
    "object_encoder": "prefect.serializers.prefect_json_object_encoder",
    "object_decoder": "prefect.serializers.prefect_json_object_decoder",
    "dumps_kwargs": {},
    "loads_kwargs": {},
}


def path_for(rows):
    key = hashlib.md5("|".join(r[0] for r in rows).encode()).hexdigest()[:12]
    return cache / key


def verify(rows, values):
    checked = [EmailClassification.model_validate(v) for v in values]
    if [v.message_id for v in checked] != [r[0] for r in rows]:
        raise ValueError("batch mismatch")
    return checked


def lookup(rows):
    path = path_for(rows)
    if path.exists():
        doc = json.loads(path.read_bytes())
        meta = doc["metadata"]
        if meta["storage_key"] != str(path) or meta["serializer"] != serializer:
            raise ValueError("unexpected storage format")
        if dt.datetime.fromisoformat(meta["expiration"]) > dt.datetime.now(dt.UTC):
            values = verify(
                rows, [v["data"] for v in json.loads(doc["result"]) if v["__class__"] == kind]
            )
            return {"cached": True, "metadata": meta, "items": [v.model_dump() for v in values]}
    return {"cached": False, "rows": rows}


def save(rows, items):
    path = path_for(rows)
    values = verify(rows, items)
    data = [{"__class__": kind, "data": v.model_dump()} for v in values]
    return save_json(path, data, dt.timedelta(hours=24))


def save_json(path, data, ttl):
    expiry = dt.datetime.now(dt.UTC) + ttl
    meta = {
        "storage_key": str(path),
        "expiration": expiry.isoformat().replace("+00:00", "Z"),
        "serializer": serializer,
        "prefect_version": "3.9.3",
        "storage_block_id": None,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
        try:
            json.dump({"metadata": meta, "result": json.dumps(data)}, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return meta


def main():
    batches = []
    for line in sys.stdin:
        try:
            cmd = json.loads(line)
            if "load" in cmd:
                with tempfile.TemporaryDirectory(dir="/tmp") as folder:
                    snap = Path(folder) / db.name
                    shutil.copyfile(db, snap)
                    rows = unclassified_emails(str(snap))
                size = cmd["load"]
                batches = [rows[i : i + size] for i in range(0, len(rows), size)]
                value = list(range(len(batches)))
            elif "lookup" in cmd:
                value = lookup(batches[cmd["lookup"]])
            elif "save" in cmd:
                value = save(batches[cmd["save"]], cmd["items"])
            else:
                items = verify(
                    [r for batch in batches for r in batch],
                    [item for batch in cmd["batches"] for item in batch],
                )
                total = write_email_classifications(
                    items, str(db), grant=io.StringIO(json.dumps(cmd["grant"]))
                )
                value = {
                    "total": total,
                    "count": len(items),
                    "low": sum(c.confidence is not None and c.confidence < 0.5 for c in items),
                }
            print(json.dumps({"ok": True, "value": value}, ensure_ascii=False), flush=True)
        except Exception as e:
            print(
                json.dumps({"ok": False, "error": type(e).__name__, "permanent": True}), flush=True
            )


if __name__ == "__main__":
    main()
