"""Two dependent tasks with an observable result and deterministic failure modes."""

import os
import time
from pathlib import Path

from prefect import flow, task


@task
def sample():
    return 41


@task
def check(n):
    return n + 1


@flow(
    name="gate-probe",
    persist_result=False,
    retries=1 if os.environ["CASE"] == "retry" else 0,
    retry_delay_seconds=0,
)
def probe():
    path = Path(os.environ["OBSERVATION"])
    value = check(sample())
    retry = not path.exists() and os.environ["CASE"] == "retry"
    with path.open("a") as f:
        print(value, os.environ["REVISION"], file=f)
    if os.environ["CASE"] in ("cancel-running", "restart-running"):
        time.sleep(45)
    if retry:
        raise RuntimeError("intentional first attempt")
    if os.environ["CASE"] == "failure":
        raise RuntimeError("intentional terminal failure")
    return value
