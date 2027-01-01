"""Lifecycle, retry, marker and provenance assertions on disposable Zig only."""

import json
import os
import resource
import subprocess
from pathlib import Path

from verify import api

pool = "heavypad-pool"
flow = api("flows/", {"name": "report-presence"})
dep = api(
    "deployments/",
    {
        "flow_id": flow["id"],
        "name": "phone-presence",
        "work_pool_name": pool,
        "work_queue_name": "presence",
        "entrypoint": "blood:phone-presence",
    },
)["id"]
env = {
    "PATH": os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: "phone-presence"}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}
marker = Path("lighting-state")
marker.write_text("away\n")
for mode, state, expected, count, saved in [
    ("stale", "home", "Completed", 0, "away"),
    ("expired", "home", "Failed", 0, "away"),
    ("preview", "home", "Completed", 0, "away"),
    ("transient", "home", "Completed", 1, "home"),
    ("repeat", "home", "Completed", 0, "home"),
    ("error", "away", "Failed", 4, "applying"),
    ("arrival", "home", "Completed", 1, "home"),
    ("unreachable", "away", "LightsUnreachable", 1, "away"),
]:
    Path("mode").write_text(mode)
    Path("calls").write_text("")
    Path("stores").write_text("")
    params = {
        "report": {"state": state, "observedAt": "2026-12-01T00:00:00Z"},
        "apply_lighting": mode != "preview",
    }
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(["./fake", "run", rid], env=env, timeout=12, check=True)
    run = api("flow_runs/" + rid)
    assert run["state_name"] == expected, (mode, run["state"])
    assert api("v2/concurrency_limits/home-presence-writer")["active_slots"] == 0
    assert Path("stores").read_text().splitlines() == ["store"] * (2 if mode == "transient" else 1)
    assert Path("calls").read_text().splitlines() == [state] * count
    assert marker.read_text().strip() == saved
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    (store,) = [t for t in tasks if t["name"].startswith("store_presence")]
    if mode == "expired":
        assert store["run_count"] == 1 and "just presence-authorize" in run["state"]["message"]
        assert "private text" not in run["state"]["message"]
    if mode == "preview":
        (link,) = [t for t in tasks if t["id"] != store["id"]]
        (child,) = api(
            "flow_runs/filter", {"flow_runs": {"parent_task_run_id": {"any_": [link["id"]]}}}
        )
        assert child["state_type"] == "COMPLETED"
        (read,) = api("task_runs/filter", {"flow_runs": {"id": {"any_": [child["id"]]}}})
        assert read["name"].startswith("current_presence")
    if mode == "unreachable":
        assert run["state_type"] == "COMPLETED" and "office" in run["state"]["message"]
    if count:
        (apply,) = [t for t in tasks if t["name"].startswith("apply_presence_lighting")]
        assert store["id"] in json.dumps(apply["task_inputs"]), apply["task_inputs"]
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    print("phone", mode, expected, count, f"CPU {cpu:.3f}s")
print(f"phone largest child across trials {after.ru_maxrss} KiB")
