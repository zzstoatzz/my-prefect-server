"""Publish hourly energy records (`tech.waow.unspecced.energy`) for services that
expose a Prometheus /metrics page but do not publish their own, starting with
stream.waow.tech.

Each run reads the target's process CPU and memory, takes the change since the
kept reading (in a small state file), and writes the record for the closed UTC
hour that holds the midpoint of the two readings. A run too soon to publish
keeps the earlier reading, so it does not disturb the next one. Watts come from
the same coefficients zds uses (Cloud Carbon Footprint averages), so the numbers
compare: see zds docs/energy.md and the lexicon in the energy-map repo.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path

import httpx
from mps.atproto import create_session, resolve_pds
from mps.blocks import secret
from prefect import flow, get_run_logger

COLLECTION = "tech.waow.unspecced.energy"
STATE = Path("/home/stoat/.local/state/prefect-home/energy-report.json")

# zds's defaults (src/internal/energy.zig): watts per busy core, per resident
# GB, and watt-hours per stored TB per hour.
CORE_W = 3.0
MEMORY_W_PER_GB = 0.392
STORAGE_WH_PER_TB_HOUR = 1.2

MIN_GAP_S = 1800
MAX_GAP_S = 7200


@dataclass(frozen=True)
class Target:
    service: str
    role: str
    metrics: str
    software: str
    # the volume the service's data lives on; used bytes = this minus the
    # free-bytes gauge, when the service exports one
    volume_bytes: int = 0
    free_bytes_metric: str = ""
    location: tuple[str, str] | None = None


TARGETS = [
    Target(
        service="https://stream.waow.tech",
        role="jetstream",
        metrics="https://stream.waow.tech/metrics",
        software="stream",
        volume_bytes=3_000_000_000_000,
        free_bytes_metric="jetstream_data_dir_free_bytes",
        location=("60.2", "24.9"),  # hetzner hel1, Helsinki
    ),
]

SAMPLE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+(\S+)")


def gauges(text: str) -> dict[str, float]:
    """Unlabelled samples from a Prometheus text page (first value per name)."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        m = SAMPLE.match(line)
        if m and m.group(1) not in out and "{" not in line:
            try:
                out[m.group(1)] = float(m.group(2))
            except ValueError:
                continue
    return out


def reading(target: Target, page: dict[str, float], at: float) -> dict:
    used = 0.0
    if target.volume_bytes and target.free_bytes_metric in page:
        used = max(0.0, target.volume_bytes - page[target.free_bytes_metric])
    return {
        "at": at,
        "start": page["process_start_time_seconds"],
        "cpu_s": page["process_cpu_seconds_total"],
        "rss": page["process_resident_memory_bytes"],
        "stored": used,
    }


def iso(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def closed_hour(prev: dict, now: dict) -> int | None:
    """Start of the UTC hour holding the readings' midpoint, or None when they
    are too close, too far apart, or that hour is still open."""
    elapsed = now["at"] - prev["at"]
    if not MIN_GAP_S <= elapsed <= MAX_GAP_S:
        return None
    hour = int((prev["at"] + now["at"]) / 2 // 3600) * 3600
    return hour if hour + 3600 <= now["at"] else None


def kept(prev: dict | None, now: dict) -> dict:
    """The reading the next run compares against: the earlier one while it can
    still close an hour, otherwise this one."""
    if prev and 0 <= now["at"] - prev["at"] <= MAX_GAP_S and closed_hour(prev, now) is None:
        return prev
    return now


def record(target: Target, prev: dict, now: dict) -> tuple[str, dict] | None:
    """The record for the hour the readings cover, or None (see `closed_hour`)."""
    hour = closed_hour(prev, now)
    if hour is None:
        return None
    elapsed = now["at"] - prev["at"]
    if now["start"] != prev["start"]:
        # restarted: only the new process's time is known
        cpu = now["cpu_s"]
        covered = max(1.0, now["at"] - now["start"])
    else:
        cpu = now["cpu_s"] - prev["cpu_s"]
        covered = elapsed
    seconds = int(min(3600, round(covered)))
    scale = seconds / covered  # the readings span about an hour; charge one hour's worth
    rss_gb = (prev["rss"] + now["rss"]) / 2 / 1e9
    stored_tb = now["stored"] / 1e12
    cpu_j = round(cpu * scale * CORE_W)
    memory_j = round(rss_gb * MEMORY_W_PER_GB * seconds)
    storage_j = round(stored_tb * STORAGE_WH_PER_TB_HOUR * seconds)
    host = httpx.URL(target.service).host
    value = {
        "$type": COLLECTION,
        "service": target.service,
        "role": target.role,
        "hour": iso(hour),
        "joules": cpu_j + memory_j + storage_j,
        "seconds": max(1, seconds),
        "basis": "model",
        "parts": {"cpu": cpu_j, "memory": memory_j, "storage": storage_j},
        "software": target.software,
        "method": "https://tangled.org/zat.dev/zds/blob/main/docs/energy.md",
        "createdAt": iso(now["at"]),
    }
    if target.location:
        value["location"] = {"latitude": target.location[0], "longitude": target.location[1]}
    return f"{iso(hour)[:13]}~{host}", value


@flow(name="energy-report", log_prints=True, timeout_seconds=120)
async def energy_report(
    did: str = "did:plc:xbtmt2zjwlrfegqvch7fboei", state_path: str = str(STATE)
) -> list[str]:
    logger = get_run_logger()
    path = Path(state_path)
    state = json.loads(path.read_text()) if path.exists() else {}
    password = await secret("atproto-zzstoatzz-io-energy-app-password")
    session = None
    written = []
    now_s = dt.datetime.now(dt.UTC).timestamp()
    async with httpx.AsyncClient(timeout=20) as http:
        for target in TARGETS:
            page = gauges((await http.get(target.metrics)).raise_for_status().text)
            now = reading(target, page, now_s)
            prev = state.get(target.service)
            state[target.service] = kept(prev, now)
            out = record(target, prev, now) if prev else None
            if out is None:
                logger.info("%s: no closed hour to publish yet", target.service)
                continue
            rkey, value = out
            if session is None:
                session = create_session(did, password)
            resp = await http.post(
                f"{resolve_pds(did)}/xrpc/com.atproto.repo.putRecord",
                headers={"Authorization": f"Bearer {session['accessJwt']}"},
                json={"repo": did, "collection": COLLECTION, "rkey": rkey, "record": value},
            )
            resp.raise_for_status()
            written.append(f"at://{did}/{COLLECTION}/{rkey}")
            logger.info("%s: %s J over %ss", rkey, value["joules"], value["seconds"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))
    return written
