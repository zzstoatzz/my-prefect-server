"""Disposable Zig, local tool doubles, synthetic block values and no remote repositories."""

import json
import subprocess
from pathlib import Path

from verify import api

home = Path.cwd() / "snapshot-home"
tools = home / ".local/bin"
tools.mkdir(parents=True)
handoff = home / "prefect-analytics/pub-search-snapshot"
handoff.mkdir(parents=True)
current = handoff / "replica.db"


def tool(name, body):
    path = tools / name
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(0o700)


tool(
    "git",
    """
test -z "${TURSO_TOKEN:-}${PREFECT_API_AUTH_STRING:-}"
if [ "$1" = rev-parse ]; then echo abc123; exit 0; fi
test "$4" = --branch && test "$5" = preview
mkdir -p "$7/backend"
if [ "$6" = /nonexistent/primary ]; then touch "$7/stale"; exit 1; fi
test "$6" = /nonexistent/fallback
test ! -e "$7/stale"
""",
)
tool(
    "zig",
    """
test -z "${TURSO_TOKEN:-}${PREFECT_API_AUTH_STRING:-}"
test "$*" = "build -Doptimize=ReleaseSafe"
mkdir -p zig-out/bin
cp "$HOME/.local/bin/builder" zig-out/bin/pub-search
echo built
printf final-line
""",
)
tool(
    "builder",
    """
test "$TURSO_TOKEN" = turso-token
test "$INDEX_R2_BUCKET" = leaflet-index-r2-bucket
test -z "${PREFECT_API_AUTH_STRING:-}"
test "$BUILDER_VERSION" = abc123
test "$RCLONE_BWLIMIT" = 10M
test "$BUILDER_TIMEOUT_SECS" = 6000
test "$BUILDER_STALL_SECS" = 600
test "$(cat "$HOME/prefect-analytics/pub-search-snapshot/replica.db")" = previous
echo "$BUILD_DIR" >> "$HOME/calls"
echo next > "$BUILD_DIR/replica.db"
echo progress >&2
case "$(cat "$HOME/mode")" in
    failed) exit 1 ;;
    retry) test "$(wc -l < "$HOME/calls")" -gt 1 ;;
    staging) test "$BUILDER_CHANNEL" = staging && test -z "${BUILDER_ALLOW_PROD:-}" ;;
    skip) test "$SKIP_UPLOAD" = 1 ;;
    prod) test "$BUILDER_CHANNEL" = prod && test "$BUILDER_ALLOW_PROD" = 1 ;;
esac
""",
)
name = "pub-search-snapshot"
pool = "heavypad-build-pool"
flow = api("flows/", {"name": name})
api("work_pools/", {"name": pool, "type": "process", "base_job_template": {}})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "entrypoint": "blood:" + name, "work_pool_name": pool},
)["id"]
for mode, count in [("failed", 3), ("retry", 2), ("skip", 1), ("staging", 1), ("prod", 1)]:
    current.write_text("previous")
    (home / "mode").write_text(mode)
    (home / "calls").write_text("")
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {"ref": "preview"}})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    env = {
        "HOME": str(home),
        "PATH": f"{tools}:/usr/bin:/bin",
        "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
        "BLOOD_POOL": pool,
        "BLOOD_API_PORT": "24970",
        "PREFECT_API_AUTH_STRING": "offline",
    }
    if mode != "staging":
        env["PUB_SEARCH_CHANNEL"] = "prod"
    if mode == "skip":
        env["SKIP_UPLOAD"] = "1"
    subprocess.run(["./fake", "run", rid], env=env, timeout=15, check=True)
    run = api("flow_runs/" + rid)
    assert run["state_type"] == ("FAILED" if mode == "failed" else "COMPLETED"), run["state"]
    calls = (home / "calls").read_text().splitlines()
    assert len(calls) == count and all(not Path(path).exists() for path in calls), run["state"]
    assert current.read_text().strip() == ("next" if mode in {"prod", "retry"} else "previous")
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    assert {task["name"] for task in tasks} == {"clone_repo", "build_binary", "run_builder"}
    logs = api("logs/filter", {"logs": {"flow_run_id": {"any_": [rid]}}})
    messages = [log["message"] for log in logs]
    assert "built" in messages and "final-line" in messages
    assert messages.count("progress") == count
    print("snapshot", mode, rid)
