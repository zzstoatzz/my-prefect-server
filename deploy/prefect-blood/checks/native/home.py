"""Check the manual home deployment against the same disposable server as Phi."""

import datetime as dt
import json
import os
import socket
import subprocess

from verify import api

flow = api("flows/", {"name": "prefect-home-canary"})
dep = api(
    "deployments/",
    {
        "flow_id": flow["id"],
        "name": "canary",
        "entrypoint": "blood:canary",
        "work_pool_name": "heavypad-pool",
    },
)["id"]
rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
start = dt.datetime.now(dt.UTC)
subprocess.run(
    ["./fake", "run", rid],
    env={
        "HOME": os.environ["HOME"],
        "PREFECT_API_AUTH_STRING": "offline",
        "BLOOD_NATIVE_ROUTES": json.dumps({dep: "canary"}),
        "BLOOD_POOL": "heavypad-pool",
        "BLOOD_API_PORT": "24970",
    },
    timeout=15,
    check=True,
)
saved = api(f"flow_runs/{rid}")
assert saved["state_type"] == "COMPLETED"
assert saved["empirical_policy"] == {"retries": 0, "retry_delay": 0}
(task,) = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
assert task["state_type"] == "COMPLETED" and task["name"].startswith("sample_host")
(artifact,) = api("artifacts/filter", {"artifacts": {"key": {"any_": ["prefect-home-canary"]}}})
assert artifact["type"] == "table" and artifact["flow_run_id"] == rid
assert not artifact.get("task_run_id")
(sample,) = json.loads(artifact["data"])
assert sample["host"] == socket.gethostname()
assert start <= dt.datetime.fromisoformat(sample["at"]) <= dt.datetime.now(dt.UTC)
print("home canary task and table passed")
