"""Use a stand-in for the external Dagster release, never a live Dagster job."""

import json
import os
import subprocess
from pathlib import Path

from verify import api

root = Path.cwd() / "fixture"
launcher = root / ".venv/bin/python"
launcher.parent.mkdir(parents=True)
launcher.write_text("""#!/bin/sh
set -eu
test "$1" = "-m"
test "$2" = "hub_dagster.bridge"
test "$3" = "$PREFECT__FLOW_RUN_ID"
test "$PWD" = "$HUB_DAGSTER_ROOT"
test "${PATH%%:*}" = "$PWD/.venv/bin"
test "$DAGSTER_HOME" = /home/stoat/.local/share/dagster-hub
test "$ANALYTICS_DB_PATH" = /home/stoat/prefect-analytics/analytics.duckdb
test "$LLM_SPEND_LOG_PATH" = /home/stoat/prefect-analytics/llm-spend.jsonl
test "$PREFECT_UI_URL" = https://prefect-server.waow.tech
echo "$3" >> invocations
test -f "$3" || exit 19
""")
launcher.chmod(0o700)
name = "transform"
pool = "heavypad-background-pool"
flow = api("flows/", {"name": name})
api("work_pools/", {"name": pool, "type": "process", "base_job_template": {}})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "entrypoint": "blood:transform", "work_pool_name": pool},
)["id"]
for expected in ("COMPLETED", "FAILED"):
    rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
    if expected == "COMPLETED":
        (root / rid).touch()
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "PATH": "/usr/bin:/bin",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_POOL": pool,
            "BLOOD_API_PORT": "24970",
            "PREFECT_API_AUTH_STRING": "offline",
        },
        timeout=10,
        check=True,
    )
    run = api("flow_runs/" + rid)
    assert run["state_type"] == expected, run["state"]
    assert (root / "invocations").read_text().splitlines().count(rid) == 1
    if expected == "FAILED":
        assert "19" in run["state"]["message"]
    print("Dagster bridge", expected, rid)
