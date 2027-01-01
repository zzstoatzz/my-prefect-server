"""Atomic Prefect JSON result records at existing storage keys."""

import datetime as dt
import json
import os
import tempfile
from pathlib import Path

serializer = {
    "type": "json",
    "jsonlib": "json",
    "object_encoder": "prefect.serializers.prefect_json_object_encoder",
    "object_decoder": "prefect.serializers.prefect_json_object_decoder",
    "dumps_kwargs": {},
    "loads_kwargs": {},
}


def save_json(path, data, ttl):
    expiry = dt.datetime.now(dt.UTC) + ttl if ttl is not None else None
    meta = {
        "storage_key": str(path),
        "expiration": expiry.isoformat().replace("+00:00", "Z") if expiry else None,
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
