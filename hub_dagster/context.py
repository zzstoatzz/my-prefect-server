"""Durable Hub inputs. Personalization and credentials stay with each reader."""

import hashlib
import json
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import dagster as dg
import httpx
from mps.alerts.projections import discovery_pool, outcomes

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
BINDINGS["fastmcp_triage"] = "contributor_history"


def version(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def fetch(path: str):
    response = httpx.get("http://127.0.0.1:13000/api/agents/" + path, timeout=10, trust_env=False)
    return response.raise_for_status().json()


def history():
    rows = fetch("fastmcp-triage?days=364&weeks=52&stuck_limit=50")
    if rows["repo"] != "PrefectHQ/fastmcp":
        raise ValueError("Unexpected repository")
    keys = {
        "days": "day kind opened merged closed_unmerged open_end open_lt_7d open_7_30d open_30_90d open_gt_90d",
        "weeks": "week triage_reviewed prs merged still_open old_enough_7d responded_7d old_enough_14d merged_14d median_hours_to_first_response median_hours_to_merge",
        "stuck": "number title author created_at age_days triage_reviewed reason last_maintainer_activity_at url",
    }
    return {
        "repo": rows["repo"],
        "as_of": rows["as_of"],
        **{
            k: [{field: r[field] for field in fields.split()} for r in rows[k]]
            for k, fields in keys.items()
        },
    }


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
        deps=["hub_export"],
        io_manager_key="context_io",
        description="Bounded daily, cohort and outstanding contributor evidence.",
        tags={"access": "restricted"},
    )
    def contributor_history():
        data = history()
        return dg.Output(
            data, data_version=dg.DataVersion(version(data)), metadata={"as_of": data["as_of"]}
        )

    @dg.asset_check(asset=contributor_history, blocking=True)
    def valid_cohorts(contributor_history):
        data = contributor_history
        lag = (datetime.now(UTC).date() - date.fromisoformat(data["as_of"])).days
        return dg.AssetCheckResult(
            passed=0 <= lag <= 1
            and bool(data["days"])
            and len(data["stuck"]) <= 50
            and bool(outcomes(data)["weeks"])
        )

    @dg.asset(
        group_name="context",
        tags={"access": "restricted"},
        description="Atomic reader snapshot and source bindings. No prompts or notebook contents.",
    )
    def context_snapshot(discovery_candidates, contributor_history):
        values = {"discovery_pool": discovery_candidates, "fastmcp_triage": contributor_history}
        catalog = publish(path, values, datetime.now(UTC).isoformat())
        return dg.MaterializeResult(
            data_version=dg.DataVersion(
                version({"assets": catalog["assets"], "bindings": BINDINGS})
            ),
            metadata={"bindings": len(BINDINGS), "bytes": path.stat().st_size},
        )

    return [discovery_candidates, contributor_history, context_snapshot], [
        readable_people,
        valid_cohorts,
    ]
