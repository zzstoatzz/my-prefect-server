"""Single-use DuckDB binding. Only the parent process can acquire the lease."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps.analytics import compact_database
from mps.lock import analytics_write_slot

database = Path(json.loads(sys.stdin.readline())["database"])
print(json.dumps({"ok": True, "value": "ready"}), flush=True)
with analytics_write_slot(grant=sys.stdin):
    result = compact_database(database)
print(json.dumps({"ok": True, "value": result}), flush=True)
