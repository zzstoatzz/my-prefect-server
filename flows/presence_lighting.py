"""Store private presence and optionally apply the agreed lighting preset."""

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

from mps.atproto_oauth import AuthorizationRequired
from mps.lighting import UNREACHABLE_STATE, unreachable_notice
from mps.presence import (
    PresenceRecord,
    PresenceUpdate,
    apply_presence_update,
    presence_client,
    presence_session,
    proposed_action,
    read_presence,
)
from prefect import flow, task
from prefect.concurrency.sync import concurrency
from prefect.states import Completed, State


def worth_retrying(task, task_run, state) -> bool:
    """A lapsed grant needs its owner; trying again only delays telling them."""
    try:
        state.result()
    except AuthorizationRequired:
        return False
    except Exception:
        return True
    return True


@task(
    retries=3,
    retry_delay_seconds=[2, 5, 10],
    retry_jitter_factor=1,
    retry_condition_fn=worth_retrying,
    persist_result=False,
)
def store_presence(report: PresenceUpdate) -> PresenceRecord:
    with presence_client() as client, presence_session(client) as session:
        return apply_presence_update(session, report, datetime.now(UTC))


@flow(name="report-presence", timeout_seconds=300, log_prints=True)
def report_presence(report: PresenceUpdate, apply_lighting: bool = False) -> str | State:
    """record the phone's home/away report and, when enabled, apply the lighting preset."""
    with concurrency("home-presence-writer", strict=True):
        record = store_presence(report)
        if record.value.observedAt != report.observedAt:
            return "NO_CHANGE"
        if apply_lighting:
            action, unreachable = apply_presence_lighting(record)
            if unreachable:
                return Completed(name=UNREACHABLE_STATE, message=unreachable_notice(unreachable))
            return action
        return presence_lighting()


@task(
    retries=3,
    retry_delay_seconds=[2, 5, 10],
    retry_jitter_factor=1,
    retry_condition_fn=worth_retrying,
    persist_result=False,
)
def current_presence() -> PresenceRecord:
    return read_presence()


@flow(name="presence-lighting", timeout_seconds=240, log_prints=True)
def presence_lighting() -> str:
    record = current_presence()
    action = proposed_action(record.value, datetime.now(UTC))
    print(f"presence record {record.cid}: {action}; no actuation")
    return action


def write_marker(marker: Path, value: str) -> None:
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(value + "\n")
    temporary.replace(marker)


@task(retries=3, retry_delay_seconds=[2, 5, 10], retry_jitter_factor=1, persist_result=False)
def apply_presence_lighting(record: PresenceRecord) -> tuple[str, list[str]]:
    """Called only under the writer lock; returns the action and the lights that did not respond."""
    marker = Path(os.environ["PRESENCE_LIGHTING_STATE_FILE"])
    state = record.value.state
    if state == "unknown":
        return "NO_CHANGE", []
    if marker.exists() and marker.read_text().strip() == state:
        return "NO_CHANGE", []
    from mps.lighting import apply_lighting

    # A failed attempt may have changed some lights, so the old state no longer holds.
    write_marker(marker, "applying")
    result = asyncio.run(apply_lighting(state))
    write_marker(marker, state)
    print(f"{state}: verified {result.verified} lights; unreachable: {result.unreachable}")
    return ("ARRIVAL_LOOK" if state == "home" else "LIGHTS_OFF"), result.unreachable
