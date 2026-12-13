"""Durable Hub inputs. Personalization and credentials stay with each reader."""

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import dagster as dg
import httpx
from mps.alerts.projections import discovery_pool

# Source names describe dependencies. They never carry an address or a query to run.
SOURCES = {
    "account": "identity operator goals persona",
    "operator": "operator_override operator_guidance pause_history",
    "clock": "today",
    "notebook": "notebook",
    "events": "recent_operations notifications recent_encounters",
    "incidents": "alert_watch",
    "discovery_candidates": "discovery_pool",
    "memory": "user_memory episodic",
    "published": "prior_coverage posting_inventory",
    "library": "owned_feeds public_memory operator_notes",
}
BINDINGS = {name: source for source, names in SOURCES.items() for name in names.split()}


def version(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def fetch(path: str):
    response = httpx.get("http://127.0.0.1:13000/api/agents/" + path, timeout=10, trust_env=False)
    return response.raise_for_status().json()


def publish(path: Path, payloads: dict, stamp: str):
    previous = json.loads(path.read_bytes())["context_catalog"]["assets"] if path.exists() else {}
    assets = {}
    for name, value in payloads.items():
        digest = version(value)
        old = previous.get(name, {})
        assets[name] = {
            "version": digest,
            "changed_at": old["changed_at"] if old.get("version") == digest else stamp,
        }
    catalog = {"schema": 1, "checked_at": stamp, "assets": assets, "bindings": BINDINGS}
    data = {**payloads, "context_catalog": catalog}
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(json.dumps(data, allow_nan=False).encode())
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return catalog


def context_assets(path: Path):
    @dg.asset(
        group_name="context",
        deps=["hub_export"],
        io_manager_key="context_io",
        description="DID-verified liked posts before any reader's exclusions.",
        tags={"access": "restricted"},
    )
    def discovery_candidates():
        pool = discovery_pool(fetch("discovery-pool?max_authors=60&samples_per_author=3"))
        return dg.Output(
            pool,
            data_version=dg.DataVersion(version(pool)),
            metadata={"dagster/row_count": len(pool["authors"])},
        )

    @dg.asset_check(asset=discovery_candidates, blocking=True)
    def readable_people(discovery_candidates):
        people = discovery_candidates["authors"]
        return dg.AssetCheckResult(
            passed=30 <= len(people) <= 60
            and len({row["did"] for row in people}) == len(people)
            and all(1 <= len(row["sample_posts"]) <= 3 for row in people)
        )

    @dg.asset(
        group_name="context",
        tags={"access": "restricted"},
        description="Atomic reader snapshot and source bindings. No prompts or notebook contents.",
    )
    def context_snapshot(discovery_candidates):
        values = {"discovery_pool": discovery_candidates}
        catalog = publish(path, values, datetime.now(UTC).isoformat())
        return dg.MaterializeResult(
            data_version=dg.DataVersion(
                version({"assets": catalog["assets"], "bindings": BINDINGS})
            ),
            metadata={"bindings": len(BINDINGS), "bytes": path.stat().st_size},
        )

    return [discovery_candidates, context_snapshot], [readable_people]
