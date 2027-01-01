"""Disposable Zig only. The atlas and tag fixtures have no outbound sockets."""

import gzip
import json
import os
import resource
import subprocess
from pathlib import Path

from verify import api

root = Path.cwd() / "memory"
root.mkdir()
pool = "heavypad-background-pool"


def deployment(name):
    flow = api("flows/", {"name": name})
    return api(
        "deployments/",
        {
            "flow_id": flow["id"],
            "name": name,
            "entrypoint": "blood:" + name,
            "work_pool_name": pool,
        },
    )["id"]


tags = deployment("phi-tag-maintenance")
atlas = deployment("phi-atlas")
env = {
    "PATH": os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
    "BLOOD_NATIVE_ROUTES": json.dumps({tags: "phi-tag-maintenance", atlas: "phi-atlas"}),
}


def trial(dep, mode):
    (root / "mode").write_text(mode)
    params = {} if dep == tags else {"dry_run": mode == "dry"}
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(["./fake", "run", rid], env=env, check=True, timeout=150)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    state = api("flow_runs/" + rid)["state"]
    print(
        mode,
        state["name"],
        state["message"],
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        after.ru_maxrss,
        flush=True,
    )
    assert state["name"] == ("Failed" if mode == "fail" else "Completed")
    return {t["name"]: t for t in api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})}


assert set(trial(tags, "empty")) == {"collect_all_tags"}
assert len(trial(tags, "merge")) == 6
cached = trial(tags, "repeat")
assert {n for n, t in cached.items() if t["state_name"] == "Cached"} == {
    "identify_tag_merges",
    "discover_tag_relationships",
}
assert (root / "calls").read_text().splitlines() == [
    "merges",
    "apply",
    "edges",
    "store",
    "apply",
    "store",
]
archives = root / "storage/phi-atlas-runs"
assert trial(atlas, "dry")["fetch_tpuf_points"]["run_count"] == 2
assert not archives.exists() and not (root / "published").exists()
assert "archive_atlas_json" not in trial(atlas, "fail")
assert not archives.exists()
assert "archive_atlas_json" in trial(atlas, "publish")
(path,) = archives.glob("*.gz")
raw = (root / "published").read_bytes()
assert gzip.decompress(path.read_bytes()) == raw
assert json.loads(raw)["point_count"] == 32 and b"redacted evidence" not in raw
