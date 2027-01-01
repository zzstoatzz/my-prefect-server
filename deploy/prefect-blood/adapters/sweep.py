"""Snapshot classifier labels and use the existing IMAP MOVE implementation."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps.email_sweep import sweep_inbox


def load_categories(database) -> dict[str, tuple[str, float | None]]:
    """Classifier labels by Message-ID, read from a snapshot of the analytics db."""
    if not os.path.exists(database):
        return {}
    with tempfile.TemporaryDirectory(prefix="email-sweep-") as tmp:
        snapshot = os.path.join(tmp, "analytics.duckdb")
        shutil.copyfile(database, snapshot)
        con = duckdb.connect(snapshot, read_only=True)
        try:
            rows = con.execute(
                "SELECT message_id, category, confidence FROM raw_email_classifications"
            ).fetchall()
        except duckdb.CatalogException:
            rows = []
        finally:
            con.close()
    return {r[0]: (r[1], r[2]) for r in rows}


database = "/home/stoat/prefect-analytics/analytics.duckdb"
if json.loads(sys.stdin.readline()) != "load":
    raise ValueError
categories = load_categories(database)
print(json.dumps({"ok": True, "value": len(categories)}), flush=True)
for line in sys.stdin:
    try:
        cmd = json.loads(line)
        creds = cmd["creds"]
        result = sweep_inbox(
            "127.0.0.1",
            1143,
            creds["username"],
            creds["password"],
            categories,
            cmd["min_age_days"],
            cmd["dry_run"],
        )
        result.pop("message_ids")
        reasons = result["reasons"]
        result["summary"] = ", ".join(f"{k} {v}" for k, v in sorted(reasons.items())) or "none"
        print(json.dumps({"ok": True, "value": result}), flush=True)
    except Exception as e:
        print(json.dumps({"ok": False, "error": type(e).__name__}), flush=True)
