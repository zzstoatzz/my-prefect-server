"""Check the real native flow with inert lighting and a loopback Zig instance."""

import datetime as dt
import json
import os
import subprocess
from pathlib import Path

from verify import api

pool = "heavypad-pool"
api("work_pools/" + pool + "/queues/", {"name": "presence"})
flow = api("flows/", {"name": "lighting"})
dep = api(
    "deployments/",
    {
        "flow_id": flow["id"],
        "name": "home",
        "work_pool_name": pool,
        "work_queue_name": "presence",
        "entrypoint": "blood:home",
    },
)["id"]
env = {
    "PATH": os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: "home"}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}
base = "v2/concurrency_limits/"
writer = "home-presence-writer"
api(base, {"name": writer, "limit": 1, "active": True})
for mode, params, expected, calls in [
    ("invalid", {"changes": [{}]}, "Failed", 0),
    ("invalid", {"changes": [], "wind_down": {}}, "Failed", 0),
    ("retry", {"changes": [{"state": {"on": False}}]}, "Completed", 2),
    ("unreachable", {"changes": [{"state": {"on": False}}]}, "LightsUnreachable", 1),
    ("unowned", {"wind_down": {"override": True}}, "Completed", 0),
    ("normal", {"wind_down": {}}, "Completed", 1),
    ("error", {"wind_down": {}}, "Failed", 1),
]:
    Path("mode").write_text(mode)
    Path("calls").write_text("")
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(["./fake", "run", rid], env=env, timeout=20, check=True)
    run = api("flow_runs/" + rid)
    assert run["state_name"] == expected, (mode, run["state"])
    assert api(base + writer)["active_slots"] == 0
    ops = Path("calls").read_text().splitlines()
    assert len(ops) == calls, (mode, ops)
    if mode == "unreachable":
        assert run["state_type"] == "COMPLETED" and "lamp (office)" in run["state"]["message"]
    if mode == "retry":
        (task,) = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        assert task["state_type"] == "COMPLETED" and task["run_count"] == 2, task
    if mode == "normal":
        start = dt.datetime.fromisoformat(run["expected_start_time"])
        assert abs(float(ops[0].split()[1]) - start.timestamp() - 1200) < 1
    print("lighting", mode, expected, ops)
