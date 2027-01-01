"""Disposable Zig and real scratch DuckDB. Never open a host database."""

import json
import os
import resource
import subprocess
from pathlib import Path

import duckdb
from verify import api

root = Path.cwd() / "curate"
root.mkdir()
db = root / "analytics.duckdb"
assert not db.exists()
pool = "heavypad-background-pool"
name = "brief"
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


def trial(mode, expected, requests):
    (root / "mode").write_text(mode)
    (root / "calls").write_text("")
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {}})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(["./fake", "run", rid], env=env, check=True, timeout=40)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    state = api("flow_runs/" + rid)["state"]
    print(
        mode,
        state["name"],
        state["message"],
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        after.ru_maxrss,
    )
    assert state["name"] == expected
    assert len((root / "calls").read_text().splitlines()) == requests
    tasks = {t["name"]: t for t in api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})}
    assert "private-title" not in json.dumps(tasks)
    assert tasks["generate_briefing"]["state_name"] == ("Cached" if mode == "cached" else expected)
    if requests:
        assert tasks["Model Request: claude-haiku-5-5"]["run_count"] == requests
    path = root / "briefing.json"
    if expected == "Failed":
        assert not path.exists()
        return
    doc = json.loads(path.read_bytes())
    assert len(doc["sections"]) == 4 and doc["generated_at"] != "placeholder"
    (artifact,) = [r for r in api("artifacts/filter", {}) if r["flow_run_id"] == rid]
    assert artifact["key"] == "briefing" and "**github:fixture#1**" in artifact["data"]
    assert len((root / "llm-spend.jsonl").read_text().splitlines()) == 1
    return doc["generated_at"]


with duckdb.connect(str(db)) as con:
    con.execute(
        """CREATE TABLE hub_action_items AS SELECT 'github' AS source,'fixture' AS repo,1 AS identifier,'issue' AS kind,'private-title' AS title,'url' AS url,'author' AS author, ['label'] AS labels,2.0 AS importance_score,'date' AS updated"""
    )
trial("down", "Failed", 3)
assert trial("retry", "Completed", 2) != trial("cached", "Completed", 0)
