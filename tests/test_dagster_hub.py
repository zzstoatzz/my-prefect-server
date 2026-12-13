import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import dagster as dg
import duckdb
import pytest
from mps.analytics import HUB_TABLES, export_hub_db
from prefect.settings import PREFECT_API_URL, temporary_settings

from hub_dagster.assets import build_definitions
from hub_dagster.bridge import submit_and_wait


def test_export_failure_preserves_last_good_database(tmp_path):
    source, published = tmp_path / "source.duckdb", tmp_path / "hub.duckdb"
    with duckdb.connect(str(source)) as db:
        db.execute("CREATE TABLE unrelated AS SELECT 1 AS n")
    published.write_bytes(b"previous export")
    with pytest.raises(duckdb.Error):
        export_hub_db(source, published)
    assert published.read_bytes() == b"previous export"


@pytest.mark.integration
@pytest.mark.parametrize("status", [dg.DagsterRunStatus.SUCCESS, dg.DagsterRunStatus.FAILURE])
def test_bridge_reuses_terminal_run_and_propagates_failure(tmp_path, monkeypatch, status):
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path))
    (tmp_path / "dagster.yaml").write_text("telemetry:\n  enabled: false\n")
    run_id = str(uuid4())
    with dg.DagsterInstance.get() as instance:
        instance.create_run_for_job(
            dg.GraphDefinition(name="hub_transform").to_job(), run_id=run_id, status=status
        )
    if status == dg.DagsterRunStatus.SUCCESS:
        submit_and_wait(run_id, timeout=1)
    else:
        with pytest.raises(RuntimeError, match="FAILURE"):
            submit_and_wait(run_id, timeout=1)
    with dg.DagsterInstance.get() as instance:
        assert len(instance.get_runs()) == 1


@pytest.mark.integration
def test_dbt_build_releases_database_and_publishes_schema_and_export(tmp_path, monkeypatch):
    fake_inputs(monkeypatch)
    project = tmp_path / "dbt"
    (project / "models").mkdir(parents=True)
    (project / "profiles").mkdir()
    (project / "seeds").mkdir()
    (project / "seeds/example.csv").write_text("n\n1\n")
    (project / "dbt_project.yml").write_text(
        "name: failure_check\nversion: '1.0'\nprofile: failure_check\n"
    )
    database = tmp_path / "analytics.duckdb"
    (project / "profiles/profiles.yml").write_text(
        f"failure_check:\n  target: dev\n  outputs:\n    dev:\n      type: duckdb\n      path: '{database}'\n      threads: 1\n"
    )
    (project / "models/hub_action_items.sql").write_text("select 1 as n")
    with duckdb.connect(str(database)) as db:
        db.execute("CREATE TABLE raw_github_issues AS SELECT 1 AS n")
        db.execute("CREATE TABLE raw_liked_posts AS SELECT 1 AS n")
        for table in ("fastmcp_daily", "fastmcp_weekly", "fastmcp_stuck"):
            db.execute(f"CREATE TABLE {table} AS SELECT 1 AS n")
    subprocess.run(
        [
            str(Path(sys.executable).with_name("dbt")),
            "parse",
            "--project-dir",
            project.name,
            "--profiles-dir",
            str(project / "profiles"),
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    monkeypatch.setenv("PREFECT_API_URL", "")
    export = tmp_path / "hub.duckdb"
    defs = build_definitions(project, database, tmp_path / "missing-spend.jsonl", export)
    graph = defs.resolve_asset_graph()
    assert dg.AssetKey("llm_spend") not in graph.get(dg.AssetKey("hub_action_items")).parent_keys
    assert len(graph.get(dg.AssetKey("hub_export")).parent_keys) == len(HUB_TABLES)
    with temporary_settings({PREFECT_API_URL: None}):
        result = defs.resolve_job_def("hub_transform").execute_in_process()
    with duckdb.connect(str(export), read_only=True) as db:
        assert db.execute("SELECT * FROM hub_action_items").fetchall() == [(1,)]
    events = result.get_asset_materialization_events()
    model = next(e for e in events if e.asset_key == dg.AssetKey("hub_action_items"))
    assert "dagster/column_schema" in model.event_specific_data.materialization.metadata


def test_retired_memory_sources_are_not_required_for_a_fresh_hub():
    import yaml

    model_root = Path("analytics/models")
    raw = yaml.safe_load((model_root / "staging/_sources.yml").read_text())
    names = {table["name"] for source in raw["sources"] for table in source["tables"]}
    assert {"raw_liked_posts", "raw_fastmcp_items"} <= names
    assert not any(name.startswith("raw_phi_") for name in names)
    assert not any("stg_phi_" in model.read_text() for model in model_root.rglob("*.sql"))


def test_duckdb_memory_limit_stays_under_daemon_memory_high():
    import yaml
    from mps.analytics import DUCKDB_MEMORY_LIMIT

    root = Path(__file__).resolve().parents[1]
    profile = yaml.safe_load((root / "analytics/profiles/profiles.yml").read_text())
    settings = profile["github_intelligence"]["outputs"]["dev"]["settings"]
    assert settings["memory_limit"] == DUCKDB_MEMORY_LIMIT

    unit = (root / "deploy/dagster/dagster-hub-daemon.service").read_text()
    high = next(
        line.split("=", 1)[1] for line in unit.splitlines() if line.startswith("MemoryHigh=")
    )

    def gib(value: str) -> float:
        return float(value.rstrip("GB").rstrip("G"))

    assert gib(DUCKDB_MEMORY_LIMIT) <= gib(high) / 2


def fake_inputs(monkeypatch, n=30):
    from datetime import UTC, datetime

    from hub_dagster import context

    people = [
        {
            "did": f"did:plc:{i}",
            "handle": f"{i}.test",
            "likes_in_window": 1,
            "last_liked_at": "today",
            "sample_posts": [
                {
                    "uri": f"at://did:plc:{i}/app.bsky.feed.post/a",
                    "text": "test",
                    "liked_at": "today",
                }
            ],
        }
        for i in range(n)
    ]
    monkeypatch.setattr(context, "fetch", lambda _: people)
    monkeypatch.setattr(
        context,
        "history",
        lambda: {
            "repo": "PrefectHQ/fastmcp",
            "as_of": datetime.now(UTC).date().isoformat(),
            "days": [{}],
            "stuck": [],
            "weeks": [
                {
                    "week": "2025-01-06",
                    "prs": 1,
                    "old_enough_14d": 1,
                    "responded_7d": 1,
                    "merged_14d": 0,
                }
            ],
        },
    )


def test_context_check_protects_last_good_snapshot(tmp_path, monkeypatch):
    from hub_dagster.context import context_assets

    path = tmp_path / "context.json"
    assets, checks = context_assets(path)

    @dg.asset
    def hub_export():
        return dg.MaterializeResult()

    defs = dg.Definitions(
        assets=[hub_export, *assets],
        asset_checks=checks,
        resources={"context_io": dg.mem_io_manager},
        jobs=[dg.define_asset_job("trial", executor_def=dg.in_process_executor)],
    )
    job = defs.resolve_job_def("trial")
    fake_inputs(monkeypatch)
    assert job.execute_in_process().success
    before = path.read_bytes()
    fake_inputs(monkeypatch, 29)
    assert not job.execute_in_process(raise_on_error=False).success
    assert path.read_bytes() == before


def test_change_time_tracks_content_not_publication(tmp_path):
    from hub_dagster.context import publish

    path = tmp_path / "context.json"
    publish(path, {"example": {"a": 1}}, "first")
    second = publish(path, {"example": {"a": 1}}, "second")
    assert second["checked_at"] == "second"
    assert second["assets"]["example"]["changed_at"] == "first"
    assert (
        publish(path, {"example": {"a": 2}}, "third")["assets"]["example"]["changed_at"] == "third"
    )
