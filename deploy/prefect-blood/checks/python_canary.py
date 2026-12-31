"""A fixed, unscheduled test executor for the external run-ID interface."""

import sys
from uuid import UUID

from prefect import flow, task
from prefect.client.orchestration import get_client
from prefect.flow_engine import run_flow


@task
def read_load() -> float:
    with open("/proc/loadavg") as f:
        return float(f.read().split()[0])


@flow(name="blood-diagnostics", persist_result=False)
def sample():
    return read_load()


if __name__ == "__main__":
    with get_client(sync_client=True) as client:
        run = client.read_flow_run(UUID(sys.argv[1]))
    if str(run.deployment_id) != "b2cf3184-17ac-48df-85c2-625ac0914eb5":
        raise ValueError("expected the manual canary deployment")
    run_flow(sample, flow_run=run)
