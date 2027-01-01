"""Exercise a real child against disposable Zig, never a scheduled deployment."""

import json
import os
import subprocess
import time
import urllib.request
from uuid import UUID


def api(path, data=None):
    req = urllib.request.Request(
        "http://127.0.0.1:24848/api/" + path,
        None if data is None else json.dumps(data).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.loads(response.read() or "null")


def check_mcp():
    name = "mcp-fleet-health"
    flow = api("flows/", {"name": name})
    dep = api(
        "deployments/",
        {
            "flow_id": flow["id"],
            "name": name,
            "work_pool_name": "blood-home",
            "entrypoint": "blood:" + name,
            "parameters": {},
        },
    )["id"]
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {"quiet": ["offline"]}})["id"]
    path = "flow_runs/" + rid
    api(path + "/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    child = subprocess.run(
        ["./worker", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_API_PORT": "24848",
        },
        timeout=60,
        check=True,
        text=True,
        capture_output=True,
    )
    assert child.stderr.splitlines() == ["closed first", "closed last"], child.stderr
    assert api(path)["state_type"] == "COMPLETED"
    for _ in range(50):
        tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        if len(tasks) == 5 and all(t["state_type"] in ("COMPLETED", "FAILED") for t in tasks):
            break
        time.sleep(0.1)
    assert len(tasks) == 5, tasks
    root = next(t for t in tasks if t["name"] == "fetch_fleet")
    mapped = [t for t in tasks if t["name"] == "connect_server"]
    joined = next(t for t in tasks if t["name"] == "discover")
    assert len(mapped) == 3 and joined["state_type"] == root["state_type"] == "COMPLETED"
    for task in mapped:
        assert [edge["id"] for edge in task["task_inputs"]["input"]] == [root["id"]]
    good = {t["id"] for t in mapped if t["state_type"] == "COMPLETED"}
    assert len(good) == 2
    assert {edge["id"] for edge in joined["task_inputs"]["input"]} == good
    failed = next(t for t in mapped if t["state_type"] == "FAILED")
    states = [x["name"] for x in api("task_run_states/?task_run_id=" + failed["id"])]
    assert states == ["Pending", "Running", "AwaitingRetry", "Retrying", "Failed"], states
    rows = next(x["data"] for x in api("artifacts/filter", {}) if x["flow_run_id"] == rid)
    assert "down (quiet)" in rows and rows.count("reachable") == 2, rows
    print("MCP partial success, retry, join, cleanup and artifact passed", flush=True)


def run():
    api("work_pools/", {"name": "blood-home", "type": "blood", "base_job_template": {}})
    check_mcp()
    flow = api("flows/", {"name": "fleet-health"})
    dep = api(
        "deployments/",
        {
            "flow_id": flow["id"],
            "name": "fleet-health",
            "work_pool_name": "blood-home",
            "entrypoint": "blood:fleet-health",
            "parameters": {},
        },
    )
    archive = api("flows/", {"name": "archive-key-watch"})
    route = api(
        "deployments/",
        {
            "flow_id": archive["id"],
            "name": "archive-key-watch",
            "work_pool_name": "blood-home",
            "entrypoint": "blood:archive-key-watch",
            "parameters": {},
        },
    )["id"]
    api(
        "variables/",
        {
            "name": "fixture-metrics",
            "value": 'stream_archive_key_requests_total{key="makeworld"} 2',
        },
    )
    api(
        "variables/",
        {
            "name": "archive-key-watch",
            "value": {
                "makeworld": {
                    "status": "idle",
                    "last_change": 1000,
                    "started": None,
                    "bytes": 0,
                    "requests": 1,
                    "start_requests": 1,
                    "start_bytes": 0,
                }
            },
        },
    )
    for attempt in range(3):
        rid = api(f"deployments/{route}/create_flow_run", {"parameters": {"keys": ["makeworld"]}})[
            "id"
        ]
        path = "flow_runs/" + rid
        api(path + "/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
        subprocess.run(
            ["./worker", "run", rid],
            env={
                "HOME": os.environ["HOME"],
                "PREFECT_API_AUTH_STRING": "offline",
                "BLOOD_NATIVE_ROUTES": json.dumps({route: "archive-key-watch"}),
                "BLOOD_API_PORT": "24848",
            },
            timeout=60,
            check=attempt > 0,
        )
        states = api(f"flow_run_states/?flow_run_id={rid}")
        running = [s for s in states if s["type"] == "RUNNING"]
        assert len(running) == 1
        assert UUID(running[0]["state_details"]["transition_id"]).version == 4
        if attempt == 0:
            assert api(path)["state_type"] == "FAILED"
            assert api("variables/name/archive-key-watch")["value"]["makeworld"]["status"] == "idle"
            api("variables/", {"name": "block-events", "value": "no"})
            continue
        assert api(path)["state_type"] == "COMPLETED", api(path)["state"]["message"]
        assert api("variables/name/archive-key-watch")["value"]["makeworld"]["status"] == "active"
    result = api(
        "events/filter",
        {"filter": {"event": {"name": ["stream.archive-key.started"]}}, "limit": 50},
    )
    assert len([e for e in result["events"] if e["event"] == "stream.archive-key.started"]) == 1
    print("archive delivery and checkpoint passed", flush=True)
    for scenario in ("down", "broken"):
        if scenario == "broken":
            api("variables/", {"name": "broken", "value": "yes"})
        rid = api("deployments/" + dep["id"] + "/create_flow_run", {"parameters": {}})["id"]
        path = "flow_runs/" + rid
        api(path + "/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
        subprocess.run(
            ["./worker", "run", rid],
            env={
                "HOME": os.environ["HOME"],
                "PREFECT_API_AUTH_STRING": "offline",
                "BLOOD_NATIVE_ROUTES": json.dumps({dep["id"]: "fleet-health"}),
                "BLOOD_API_PORT": "24848",
            },
            timeout=60,
            check=True,
        )
        state = api(path)["state_type"]
        assert state == ("FAILED" if scenario == "broken" else "COMPLETED"), api(path)["state"][
            "message"
        ]
        assert api("variables/name/zds-follow-notified")["value"] == "1.2.3"
        for _ in range(50):
            tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
            if len(tasks) == 9 and all(t["state_type"] in ("FAILED", "COMPLETED") for t in tasks):
                break
            time.sleep(0.1)
        assert len(tasks) == 9, tasks
        failed = sorted(t["name"] for t in tasks if t["state_type"] == "FAILED")
        assert failed == (["evergreen", "fly"] if scenario == "broken" else ["fly"]), failed
        inventory = next(t for t in tasks if t["name"] == "evergreen")
        states = [x["name"] for x in api("task_run_states/?task_run_id=" + inventory["id"])]
        assert states.count("AwaitingRetry") == (3 if scenario == "broken" else 1), states
        rows = next(x["data"] for x in api("artifacts/filter", {}) if x["flow_run_id"] == rid)
        assert "**DOWN**" in rows and "**UNKNOWN**" in rows
        assert ("**CHECK ERRORED**" in rows) == (scenario == "broken")
        for _ in range(50):
            events = api(
                "events/filter",
                {
                    "filter": {"event": {"name": ["fleet-health.unhealthy", "zds.behind"]}},
                    "limit": 200,
                },
            )["events"]
            names = [e["event"] for e in events]
            if names.count("fleet-health.unhealthy") == (1 if scenario == "down" else 2):
                break
            time.sleep(0.1)
        assert names.count("zds.behind") == 1, names
        assert names.count("fleet-health.unhealthy") == (1 if scenario == "down" else 2), names
        assert any(
            e["event"] == "fleet-health.unhealthy" and rid in e["payload"]["summary"]
            for e in events
        )
        print(scenario, state, len(tasks), states, flush=True)


if __name__ == "__main__":
    run()
