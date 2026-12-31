"""Compare an installed process worker with Blood against a disposable Zig server."""

import contextlib
import json
import os
import resource
import signal
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path.cwd()
API = "http://127.0.0.1:24848/api/"
PY = Path(os.environ["REFERENCE"])
CMD = str(ROOT / "launch.sh")
TERMINAL = {"COMPLETED", "FAILED", "CRASHED", "CANCELLED"}


def api(path, data=None):
    req = urllib.request.Request(
        API + path,
        None if data is None else json.dumps(data).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read() or "null")


def setup():
    template = json.loads(
        subprocess.check_output(
            [
                str(PY.parent / "python"),
                "-c",
                "from prefect.workers.process import ProcessWorker;import json;print(json.dumps(ProcessWorker.get_default_base_job_template()))",
            ]
        )
    )
    for name, kind in [("blood-canary", "blood"), ("py-test", "process")]:
        api("work_pools/", {"name": name, "type": kind, "base_job_template": template})
    Path(CMD).write_text("""#!/bin/sh
set -eu
echo "$$" >> "$SPAWNS"
case "$CASE" in
crash) exit 41 ;;
cancel|restart) exec sleep 50 ;;
cancel-stubborn) trap '' TERM; sleep 50 & wait ;;
esac
export PREFECT_API_URL=http://127.0.0.1:24853/api
exec "$HOME/.local/bin/uv" run --offline --no-project --with prefect==3.9.3 --with fastmcp==4.1.3 --with fastmcp-slim==4.1.3 prefect flow-run execute
""")
    Path(CMD).chmod(0o700)
    return api("flows/", {"name": "gate-probe"})["id"]


def stop(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def usage():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime


def clean_engines(observation, rid):
    # The Python CLI starts its engine in a separate session. Kill only this
    # trial's descendants, including those no longer in the launcher group.
    markers = {f"OBSERVATION={observation}".encode(), f"PREFECT__FLOW_RUN_ID={rid}".encode()}
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(ProcessLookupError, FileNotFoundError, PermissionError):
            if proc.stat().st_uid != os.getuid():
                continue
            fd = os.pidfd_open(int(proc.name))
            try:
                if markers.issubset((proc / "environ").read_bytes().split(b"\0")):
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                    found.append(proc.name)
            finally:
                os.close(fd)
    return found


def trial(flow, kind, case):
    blood = kind == "blood"
    folder = ROOT / (kind + "-" + case)
    folder.mkdir()
    pool = "blood-canary" if blood else "py-test"
    dep = api(
        "deployments/",
        dict(
            name=folder.name,
            flow_id=flow,
            entrypoint=str(HERE / "probe.py") + ":probe",
            work_pool_name=pool,
            work_queue_name="default",
            job_variables={"command": CMD, "env": {"REVISION": "old"}},
            pull_steps=[],
            parameters={},
            **(
                {
                    "concurrency_limit": 1,
                    "concurrency_options": {
                        "collision_strategy": "ENQUEUE" if case == "enqueue" else "CANCEL_NEW"
                    },
                }
                if case in ("limit", "enqueue")
                else {}
            ),
        ),
    )["id"]
    policy = folder / "routes.json"
    policy.write_text(
        json.dumps(
            {
                dep: {
                    "command": CMD,
                    "program": CMD,
                    "args": [],
                    "env_keys": ["REVISION"],
                    "working_dir": str(folder),
                    "stream_output": True,
                    "append_id": False,
                    "timeout_seconds": 90,
                }
            }
        )
    )
    journal = folder / "active"
    spawns = folder / "spawns"
    observation = folder / "result"
    env = dict(
        os.environ,
        CASE=case,
        TEST_DEP=dep,
        LAUNCHER=CMD,
        OBSERVATION=str(observation),
        SPAWNS=str(spawns),
        PREFECT_API_AUTH_STRING="local:local",
        PREFECT_API_URL="http://127.0.0.1:24852/api",
        PREFECT_SERVER_ANALYTICS_ENABLED="false",
        PREFECT_HOME=str(ROOT / "home"),
        BLOOD_POOL=pool,
        BLOOD_PROCESS_ROUTES=str(policy),
        BLOOD_ACTIVE=str(journal),
    )
    args = (
        [str(ROOT / "worker"), "serve"]
        if blood
        else [
            str(PY),
            "worker",
            "start",
            "--pool",
            pool,
            "--type",
            "process",
            "--name",
            "gate-worker",
            "--limit",
            "1",
        ]
    )

    def create():
        return api("deployments/" + dep + "/create_flow_run", {"parameters": {}})["id"]

    if case in ("limit", "enqueue"):
        held = create()
        assert (
            api(
                "flow_runs/" + held + "/set_state",
                {"state": {"type": "PENDING", "name": "Pending"}},
            )["status"]
            == "ACCEPT"
        )
    rid = create()
    path = "flow_runs/" + rid
    trace = folder / "trace"
    rss = 0
    with (
        (folder / "log").open("w") as log,
        trace.open("w") as events,
        contextlib.ExitStack() as stack,
    ):
        meter = subprocess.Popen(
            [sys.executable, "-u", str(HERE / "meter.py")], stdout=events, stderr=log, env=env
        )
        stack.callback(stop, meter)
        stack.callback(clean_engines, observation, rid)
        for _ in range(100):
            if trace.read_text().startswith("READY"):
                break
            assert meter.poll() is None
            time.sleep(0.05)
        else:
            raise TimeoutError("meter")

        def start():
            p = subprocess.Popen(args, stdout=log, stderr=log, env=env, start_new_session=True)
            stack.callback(stop, p)
            return p

        before = usage()
        worker = start()
        changed = False
        for _ in range(350):
            assert worker.poll() is None, folder.name
            stat = Path(f"/proc/{worker.pid}/status").read_text()
            rss = max(rss, int(stat.split("VmRSS:")[1].split()[0]))
            r = api(path)
            if r["state_type"] in TERMINAL:
                break
            if case == "enqueue" and r["state_name"] == "AwaitingConcurrencySlot":
                break
            if case == "compete-cancel" and r["state_type"] == "CANCELLING":
                time.sleep(1)
                r = api(path)
                break
            if case == "compete" and r["state_type"] == "PENDING":
                time.sleep(1)
                break
            if (
                (
                    case in ("cancel", "restart", "cancel-stubborn")
                    or (case in ("cancel-running", "restart-running") and observation.exists())
                )
                and not changed
                and r.get("infrastructure_pid")
                and spawns.exists()
            ):
                changed = True
                if case.startswith("cancel"):
                    api(
                        path + "/set_state", {"state": {"type": "CANCELLING", "name": "Cancelling"}}
                    )
                else:
                    os.killpg(worker.pid, signal.SIGKILL)
                    worker.wait()
                    # Mirror systemd KillMode=control-group for the detached test process.
                    with contextlib.suppress(ProcessLookupError):
                        leader = int(spawns.read_text().strip())
                        assert os.getpgid(leader) == leader
                        os.killpg(leader, signal.SIGKILL)
                    clean_engines(observation, rid)
                    worker = start()
            time.sleep(0.1)
        time.sleep(1)
        stop(worker)
        survivors = clean_engines(observation, rid)
        cpu = usage() - before
    r = api(path)
    history = [x["name"] for x in api("flow_run_states/?flow_run_id=" + rid)]
    logs = api("logs/filter", {"logs": {"flow_run_id": {"any_": [rid]}}, "limit": 100})
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    # Verify that server-side records agree with the observed wire transitions.
    task_states = [
        [state["name"] for state in api("task_run_states/?task_run_id=" + task["id"])]
        for task in tasks
    ]
    lines = [json.loads(x) for x in trace.read_text().splitlines()[1:]]
    traffic = Counter(
        ("child" if port == 24853 else "parent") + "." + (d if k == "frame" else k)
        for _, port, k, _, d, _ in lines
    )
    result = {
        "case": case,
        "run_id": rid,
        "worker": kind,
        "state": r["state_type"],
        "history": history,
        "labels": r.get("labels"),
        "pid": r.get("infrastructure_pid"),
        "logs": [x["name"] for x in logs if "worker" in x["name"] or "runner" in x["name"]],
        "task_states": task_states,
        "tasks": [x["state_type"] for x in tasks],
        "spawns": spawns.read_text().splitlines() if spawns.exists() else [],
        "output": observation.read_text().splitlines() if observation.exists() else [],
        "cpu": round(cpu, 3),
        "peak_parent_rss_kib": rss,
        "traffic": traffic,
        "journal": journal.exists(),
        "survivors": survivors,
    }
    print(folder.name, result["state"], history, result["output"], flush=True)
    with Path("results.jsonl").open("a") as out:
        print(json.dumps(result), file=out)
    return result


PAIRED = [
    "success",
    "edit",
    "deleted",
    "failure",
    "retry",
    "crash",
    "cancel",
    "cancel-running",
    "compete",
    "limit",
    "enqueue",
]
FAULTS = [
    "lost",
    "restart",
    "restart-running",
    "late-delete",
    "cancel-before",
    "transient",
    "labels-lost",
    "cancel-stubborn",
    "lost-cancel",
    "compete-cancel",
]


def verify(r):
    case = r["case"]
    expected = {
        "success": "COMPLETED",
        "edit": "COMPLETED",
        "retry": "COMPLETED",
        "transient": "COMPLETED",
        "labels-lost": "COMPLETED",
        "failure": "FAILED",
        "compete": "PENDING",
        "compete-cancel": "CANCELLING",
        "enqueue": "SCHEDULED",
        "crash": "CRASHED",
        "restart": "CRASHED",
        "restart-running": "CRASHED",
        "lost": "CRASHED",
    }.get(case, "CANCELLED")
    assert r["state"] == expected, r
    assert not r["journal"], r
    if r["worker"] == "blood":
        assert not r["survivors"], r
    if case == "enqueue":
        assert r["history"][-1] == "AwaitingConcurrencySlot", r
    if case in (
        "deleted",
        "late-delete",
        "compete",
        "cancel-before",
        "limit",
        "enqueue",
        "lost",
        "lost-cancel",
        "compete-cancel",
    ):
        assert not r["pid"] and not r["spawns"] and not r["output"], r
        return
    assert r["spawns"] == [r["pid"]], r
    assert r["logs"], r
    assert all(
        r["labels"].get(k)
        for k in [
            "prefect.worker.name",
            "prefect.worker.type",
            "prefect.work-pool.name",
            "prefect.work-pool.id",
        ]
    ), r
    if not case.startswith("restart"):
        for action in ("submitted", "executed"):
            assert r["traffic"].get("parent.prefect.worker." + action + "-flow-run") == 1, r
    if case in ("success", "edit", "retry", "failure", "transient", "labels-lost"):
        attempts = 2 if case == "retry" else 1
        assert r["output"] == (["42 new"] if case == "edit" else ["42 old"] * attempts), r
        assert r["tasks"] == ["COMPLETED"] * (attempts * 2), r
        assert r["task_states"] == [["Pending", "Running", "Completed"]] * (attempts * 2), r
        for state in ("Pending", "Running", "Completed"):
            assert r["traffic"].get("child.prefect.task-run." + state) == attempts * 2, r
        if case == "retry":
            assert "AwaitingRetry" in r["history"]
    if case in ("cancel", "cancel-running", "cancel-stubborn"):
        assert r["traffic"].get("parent.prefect.runner.cancelled-flow-run") == 1, r
    if case in ("restart-running", "cancel-running"):
        assert r["output"] == ["42 old"], r


if __name__ == "__main__":
    flow_id = setup()
    for case in sys.argv[1:] or PAIRED + FAULTS:
        assert case in PAIRED + FAULTS
        left = trial(flow_id, "blood", case)
        verify(left)
        if case in PAIRED:
            right = trial(flow_id, "python", case)
            verify(right)
            for key in ("history", "output", "tasks"):
                assert left[key] == right[key], (left, right)
    print("All requested scenarios passed")
