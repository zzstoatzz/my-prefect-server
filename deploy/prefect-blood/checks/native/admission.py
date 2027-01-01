"""Run only with disposable Zig, a temporary checkout, and local tool doubles."""

import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

from verify import api

root = Path.cwd() / "sandbox"
tree = root / "stream"
upstream = root / "jetstream"
tools = root / "bin"
for path in [
    tools,
    tree / ".git",
    tree / "docs",
    tree / "scripts",
    tree / "receipts",
    upstream / ".git",
]:
    path.mkdir(parents=True)
pin = "a" * 40
(tree / "docs/upstream-harness.md").write_text(f"**Upstream pin: `{pin}`**\n")


def executable(file, text):
    file.write_text("#!/bin/bash\nset -eu\n" + text)
    file.chmod(0o700)


executable(
    tools / "git",
    """
echo "$*" >> "$HOME/calls"
if [ "$1" = rev-parse ]; then echo 12abcde; fi
""",
)
executable(
    tools / "go",
    """
echo "$*" >> "$HOME/calls"
if [ "$1" = run ]; then
  exec python3 -m http.server 7777 --bind 127.0.0.1
fi
""",
)
for name in ["uv", "just", "docker"]:
    executable(tools / name, f'echo "{name} $*" >> "$HOME/calls"')
executable(
    tree / "scripts/admit",
    """
test "$1" = run
test -z "${PREFECT_API_AUTH_STRING:-}"
test "$STREAM_UPSTREAM_REPO" = "$HOME/jetstream"
test "$DOCKER_HOST" = unix:///var/run/docker.sock
echo "${STREAM_ADMIT_SKIP:-}" > "$HOME/skipped"
echo 'fixture suite log' >&2
if [ -e "$HOME/fail" ]; then exit 5; fi
if [ -e "$HOME/cancel" ]; then echo "$$" > "$HOME/gate-pid"; exec sleep 30; fi
if [ -e "$HOME/stall" ]; then sleep 30; fi
if [ -z "${STREAM_ADMIT_NO_BUILD:-}" ]; then
    echo '{"suites":{"unit-debug":"passed"},"image":{"tag":"test:12abcde"}}' > receipts/12abcde.json
fi
""",
)
name = "stream-admission"
pool = "heavypad-build-pool"
flow = api("flows/", {"name": name})
api("work_pools/", {"name": pool, "type": "process", "base_job_template": {}})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "entrypoint": "blood:" + name, "work_pool_name": pool},
)["id"]
env = {
    "PATH": "/usr/bin:/bin",
    "HOME": str(root),
    "STREAM_GATE_DIR": str(tree),
    "STREAM_UPSTREAM_REPO": str(upstream),
    "STREAM_GATE_PATH": str(tools),
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}


def idle():
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", 7777)) != 0


def run(mode, params, expected):
    assert idle()
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    flag = root / mode
    flag.touch()
    try:
        subprocess.run(["./fake", "run", rid], env=env, timeout=25, check=True)
    finally:
        flag.unlink()
    saved = api("flow_runs/" + rid)
    assert saved["state_type"] == expected, saved["state"]
    for _ in range(30):
        tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        if len(tasks) == 6 and idle():
            break
        time.sleep(0.1)
    assert idle()
    assert {t["name"] for t in tasks if t["state_type"] == "COMPLETED"} == {
        "checkout",
        "ensure_upstream",
        "ensure_uv_cache",
        "ensure_simulator",
        "ensure_powerloss_image",
        "stop_simulator",
    }, tasks
    print(mode, expected, rid, flush=True)


run("debug", {"build_image": False, "only": ["unit-debug"]}, "COMPLETED")
skipped = (root / "skipped").read_text().strip().split(",")
assert len(skipped) == 20 and skipped == sorted(set(skipped)) and "unit-debug" not in skipped
assert not list((tree / "receipts").iterdir())
calls = (root / "calls").read_text()
assert f"checkout --force {pin}" in calls and "mod download all" in calls
assert "just powerloss-image" in calls and "uv run --no-project" in calls
run("fail", {}, "FAILED")
run("stall", {"timeout_s": 1}, "FAILED")
run("full", {"sha": "12abcde"}, "COMPLETED")
assert "checkout --force 12abcde" in (root / "calls").read_text()
assert not (root / "skipped").read_text().strip()
assert (tree / "receipts/12abcde.json").exists()

# Kill the flow process group as the worker does. Both the gate and simulator
# have their own groups and must terminate even if no flow cleanup can run.

(root / "cancel").touch()
rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
with subprocess.Popen(["./fake", "run", rid], env=env, start_new_session=True) as child:
    try:
        for _ in range(100):
            if (root / "gate-pid").exists():
                break
            time.sleep(0.1)
        pid = int((root / "gate-pid").read_text())
        assert not idle()
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
for _ in range(120):
    if idle() and not Path(f"/proc/{pid}").exists():
        break
    time.sleep(0.1)
assert idle() and not Path(f"/proc/{pid}").exists()
print("cancel released simulator and gate", flush=True)

with socket.socket() as unrelated:
    unrelated.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    unrelated.bind(("127.0.0.1", 7777))
    unrelated.listen()
    rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(["./fake", "run", rid], env=env, timeout=15, check=True)
    saved = api("flow_runs/" + rid)
    assert saved["state_type"] == "FAILED" and any(
        reason in saved["state"]["message"]
        for reason in ("unrelated process", "unidentified listener")
    ), saved["state"]
    assert not idle()
print("foreign listener untouched", flush=True)
