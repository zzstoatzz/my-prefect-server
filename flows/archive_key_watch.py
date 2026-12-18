"""Alert when a stream archive key starts or stops pulling.

stream.waow.tech counts every archive request and byte per key on its public
/metrics (`stream_archive_key_requests_total`, `..._served_bytes_total`).
This flow reads those counters every few minutes and emits one event when a
watched key goes from idle to pulling and one when it has been quiet for
IDLE_AFTER. The `archive key usage -> discord` automation turns them into
alert incidents, which the claude bridge forwards.

On 2026-12-17 the makeworld key pulled 46.7 GB overnight while a hand-run
watcher reported it quiet; the counters are the source of truth here.

Counters reset when stream restarts. A drop is taken as a new baseline, not as
activity. State advances only after the Prefect API accepts the events.
"""

import re
import time
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import httpx
from prefect import flow, task
from prefect.client.orchestration import get_client
from prefect.variables import Variable

STATE = "archive-key-watch"
METRICS = "https://stream.waow.tech/metrics"
IDLE_AFTER = 15 * 60
SERIES = re.compile(
    r'^stream_archive_key_(requests_total|served_bytes_total)\{key="([^"]+)"\}\s+(\d+)', re.M
)


def parse(text: str) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for metric, key, value in SERIES.findall(text):
        name = "requests" if metric == "requests_total" else "bytes"
        out.setdefault(key, {})[name] = int(value)
    return out


def _gb(n: int) -> str:
    return f"{n / 1e9:.2f} GB"


def _at(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M UTC")


def step(state: dict, counters: dict, keys: list[str], now: float) -> tuple[dict, list[dict]]:
    """Next state and the started/stopped events for each watched key."""
    following = dict(state)
    events = []
    for key in keys:
        current = counters.get(key)
        if current is None or "requests" not in current:
            continue
        reqs, sent = current["requests"], current.get("bytes", 0)
        previous = state.get(key)
        if previous is None or reqs < previous["requests"]:
            following[key] = {
                "requests": reqs,
                "bytes": sent,
                "status": previous["status"] if previous else "idle",
                "last_change": now,
                "start_requests": reqs,
                "start_bytes": sent,
                "started": previous.get("started") if previous else None,
            }
            continue
        entry = dict(previous)
        moved = reqs > previous["requests"]
        entry["requests"], entry["bytes"] = reqs, sent
        name = summary = None
        if moved:
            entry["last_change"] = now
            if previous["status"] == "idle":
                entry.update(
                    status="active",
                    started=now,
                    start_requests=previous["requests"],
                    start_bytes=previous["bytes"],
                )
                name = "stream.archive-key.started"
                summary = (
                    f"archive key {key} started pulling from stream: "
                    f"{reqs - previous['requests']} requests, "
                    f"{_gb(sent - previous['bytes'])} since {_at(previous['last_change'])} "
                    f"(lifetime {reqs} requests, {_gb(sent)})."
                )
        elif previous["status"] == "active" and now - previous["last_change"] >= IDLE_AFTER:
            entry["status"] = "idle"
            name = "stream.archive-key.stopped"
            summary = (
                f"archive key {key} stopped pulling: no requests since "
                f"{_at(previous['last_change'])}. this session "
                f"{reqs - previous['start_requests']} requests, "
                f"{_gb(sent - previous['start_bytes'])} "
                f"(lifetime {reqs} requests, {_gb(sent)})."
            )
        following[key] = entry
        if name:
            seed = entry["started"] if name.endswith("started") else entry["last_change"]
            resource = f"stream.archive-key.{key}"
            events.append(
                {
                    "id": str(uuid5(NAMESPACE_URL, f"{resource}:{name}:{seed}")),
                    "occurred": datetime.fromtimestamp(now, UTC).isoformat(),
                    "event": name,
                    "resource": {"prefect.resource.id": resource, "prefect.resource.name": key},
                    "related": [],
                    "payload": {"summary": summary, "requests": reqs, "bytes": sent},
                }
            )
    return following, events


@task(retries=3, retry_delay_seconds=[2, 5, 10], retry_jitter_factor=1)
async def read_metrics() -> str:
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(METRICS)
        response.raise_for_status()
        return response.text


@task(retries=3, retry_delay_seconds=[2, 5, 10], retry_jitter_factor=1)
async def deliver(events: list[dict]) -> None:
    async with get_client() as client:
        response = await client.request("POST", "/events", json=events)
        response.raise_for_status()


@flow(name="archive-key-watch", log_prints=True, timeout_seconds=120)
async def archive_key_watch(keys: list[str] | None = None) -> dict[str, Any]:
    keys = keys or ["makeworld"]
    state = await Variable.aget(STATE, default={})
    if not isinstance(state, dict):
        raise ValueError("invalid archive key watch state")
    counters = parse(await read_metrics())
    missing = [k for k in keys if k not in counters]
    if missing:
        print(f"no counters on stream for {missing}")
    state, events = step(state, counters, keys, time.time())
    if events:
        await deliver(events)
    await Variable.aset(STATE, state, overwrite=True)
    report = {"state": state, "emitted": [e["payload"]["summary"] for e in events]}
    print(report)
    return report
