"""Disposable Zig and real scratch DuckDB. Never open a host database."""

import json
import os
import resource
import subprocess
from pathlib import Path

import duckdb
from verify import api

root = Path.cwd() / "docket"
root.mkdir()
db = root / "analytics.duckdb"
assert not db.exists()
pool = "heavypad-background-pool"
name = "docket"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "work_pool_name": pool, "entrypoint": "blood:" + name},
)["id"]
env = {
    "PATH": os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "UV_CACHE_DIR": subprocess.check_output(["uv", "cache", "dir"], text=True).strip(),
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}


base = "v2/concurrency_limits/"
writer = "analytics-duckdb-writer"
if writer not in [r["name"] for r in api(base + "filter", {})]:
    api(base, {"name": writer, "limit": 1, "active": True})


def trial(mode, expected):
    (root / "mode").write_text(mode)
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {"dry_run": mode == "dry"}})[
        "id"
    ]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(["./fake", "run", rid], env=env, check=True, timeout=40)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    state = api("flow_runs/" + rid)["state"]
    print(
        name,
        mode,
        state["name"],
        state["message"],
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        after.ru_maxrss,
    )
    assert state["name"] == expected
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    synth = [t for t in tasks if t["name"] == "synthesize_cluster"]
    assert len(synth) == 25
    assert all(t["state_name"] == ("Completed" if mode == "dry" else "Cached") for t in synth)
    assert len((root / "calls").read_text().splitlines()) == 25
    if mode == "publish":
        (archived,) = [t for t in tasks if t["name"] == "archive_to_duckdb"]
        assert len(archived["task_inputs"]["docket"]) == 11
        obj = json.loads((root / "written").read_text())
        assert len(obj["candidates"]) == 10
        with duckdb.connect(str(db), read_only=True) as con:
            (raw,) = con.execute("SELECT docket_json FROM raw_phi_dockets").fetchone()
            assert json.loads(raw) == obj
    else:
        assert not db.exists() and not (root / "written").exists()
    assert api(base + writer)["active_slots"] == 0


trial("dry", "Completed")
trial("fail", "Failed")
trial("publish", "Completed")
