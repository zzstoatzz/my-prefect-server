from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from genai_prices.types import Usage
from mps.analytics import import_spend_log
from mps.spend import RAW_LLM_SPEND_SCHEMA, record_usage


def test_record_usage_appends_jsonl(tmp_path: Path) -> None:
    log_path = tmp_path / "llm-spend.jsonl"

    record_usage(
        log_path=str(log_path),
        task_name="smoke",
        provider="anthropic",
        model="claude-haiku-4-5",
        usage=Usage(input_tokens=1000, output_tokens=100),
        metadata={"kind": "test"},
    )

    [line] = log_path.read_text(encoding="utf-8").splitlines()
    event = json.loads(line)
    assert event["task_name"] == "smoke"
    assert event["model"] == "claude-haiku-4-5"
    assert event["input_tokens"] == 1000
    assert event["output_tokens"] == 100
    assert event["total_cost_usd"] > 0
    assert event["metadata"] == {"kind": "test"}


def test_record_usage_prices_aliased_model(tmp_path: Path) -> None:
    # claude-sonnet-5 isn't in genai-prices yet; it must still record (with the
    # real model string) and be priced via its alias, not silently dropped.
    log_path = tmp_path / "llm-spend.jsonl"

    record_usage(
        log_path=str(log_path),
        task_name="smoke",
        provider="anthropic",
        model="claude-sonnet-5",
        usage=Usage(input_tokens=1_000_000, output_tokens=1_000_000),
    )

    [line] = log_path.read_text(encoding="utf-8").splitlines()
    event = json.loads(line)
    assert event["model"] == "claude-sonnet-5"  # real model preserved
    assert event["total_cost_usd"] > 0  # priced via alias, row not dropped


def test_record_usage_unknown_model_records_unknown_cost(tmp_path: Path) -> None:
    # A truly unknown model must still preserve token usage rather than drop the
    # row — the dashboard should never silently lose volume.
    log_path = tmp_path / "llm-spend.jsonl"

    record_usage(
        log_path=str(log_path),
        task_name="smoke",
        provider="anthropic",
        model="claude-nonexistent-99",
        usage=Usage(input_tokens=1000, output_tokens=100),
    )

    [line] = log_path.read_text(encoding="utf-8").splitlines()
    event = json.loads(line)
    assert event["model"] == "claude-nonexistent-99"
    assert event["input_tokens"] == 1000
    assert event["total_cost_usd"] is None
    assert event["cost_basis"] == "unknown"


def test_import_spend_log_materializes_raw_llm_spend(tmp_path: Path) -> None:
    log_path = tmp_path / "llm-spend.jsonl"
    db_path = tmp_path / "analytics.duckdb"
    event = {
        "id": "abc123",
        "recorded_at": "2026-06-10T00:00:00+00:00",
        "flow_name": "brief",
        "flow_run_id": "flow-run-id",
        "task_name": "generate_briefing",
        "provider": "anthropic",
        "model": "claude-haiku-4-5",
        "request_count": 1,
        "input_tokens": 10,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 5,
        "total_tokens": 15,
        "input_cost_usd": 0.1,
        "output_cost_usd": 0.2,
        "total_cost_usd": 0.3,
        "metadata": {"item_count": 4},
    }
    log_path.write_text(json.dumps(event) + "\n", encoding="utf-8")

    count = import_spend_log(log_path, db_path)

    assert count == 1
    con = duckdb.connect(str(db_path))
    try:
        con.execute(RAW_LLM_SPEND_SCHEMA)
        row = con.execute(
            "SELECT id, flow_name, task_name, total_cost_usd, metadata_json FROM raw_llm_spend"
        ).fetchone()
    finally:
        con.close()
    assert row == ("abc123", "brief", "generate_briefing", 0.3, '{"item_count":4}')


def test_null_cost_survives_analytics_import(tmp_path):
    log = tmp_path / "spend.jsonl"
    record_usage(
        log_path=str(log),
        task_name="pi",
        provider="aperture",
        model="unknown",
        usage=Usage(input_tokens=10, output_tokens=2),
    )
    db = tmp_path / "analytics.duckdb"
    import_spend_log(log, db)
    with duckdb.connect(str(db)) as con:
        assert con.execute("SELECT total_cost_usd FROM raw_llm_spend").fetchone() == (None,)


def test_remote_usage_survives_local_write_failure(monkeypatch, caplog):
    import logging

    import mps.spend as spend

    def fail(*args):
        raise OSError("unwritable")

    monkeypatch.setattr(spend, "_append_jsonl", fail)
    with caplog.at_level(logging.INFO):
        event = record_usage(
            task_name="pi_judge",
            provider="anthropic",
            model="claude-haiku-4-5",
            usage=Usage(input_tokens=10),
            metadata={"secret": "sentinel"},
        )
    assert event is not None
    assert "llm_usage " in caplog.text
    assert "sentinel" not in caplog.text
    assert "persistence failed" in caplog.text


def test_spend_import_rolls_back_the_batch_on_bad_row(tmp_path):
    database = tmp_path / "analytics.duckdb"
    with duckdb.connect(str(database)) as db:
        db.execute(
            RAW_LLM_SPEND_SCHEMA.replace(
                "id VARCHAR PRIMARY KEY", "id VARCHAR PRIMARY KEY CHECK (id <> 'bad')"
            )
        )
    log = tmp_path / "spend.jsonl"
    log.write_text("\n".join(json.dumps({"id": identifier}) for identifier in ["good", "bad"]))
    with pytest.raises(duckdb.ConstraintException):
        import_spend_log(log, database)
    with duckdb.connect(str(database)) as db:
        assert db.execute("SELECT count(*) FROM raw_llm_spend").fetchone()[0] == 0


def test_bulk_spend_import_last_duplicate_wins_and_replay_is_idempotent(tmp_path):
    log = tmp_path / "spend.jsonl"
    database = tmp_path / "analytics.duckdb"
    events = [
        {"id": "duplicate", "input_tokens": 1, "total_cost_usd": 0.25},
        {"id": "other", "input_tokens": 2},
        {"id": "duplicate", "input_tokens": 3, "metadata": {"text": "東京"}},
    ]
    log.write_text("\n".join(json.dumps(event) for event in events))
    assert import_spend_log(log, database) == 3
    assert import_spend_log(log, database) == 3
    with duckdb.connect(str(database)) as db:
        assert db.execute(
            "SELECT id, input_tokens, total_cost_usd FROM raw_llm_spend ORDER BY id"
        ).fetchall() == [("duplicate", 3, None), ("other", 2, None)]
        metadata = db.execute(
            "SELECT metadata_json FROM raw_llm_spend WHERE id = 'duplicate'"
        ).fetchone()[0]
        assert json.loads(metadata) == {"text": "東京"}
    log.write_text(json.dumps({"id": "duplicate", "input_tokens": 4}))
    assert import_spend_log(log, database) == 1
    with duckdb.connect(str(database)) as db:
        assert db.execute("SELECT id, input_tokens FROM raw_llm_spend ORDER BY id").fetchall() == [
            ("duplicate", 4),
            ("other", 2),
        ]


def test_import_writes_only_new_and_corrected_events(tmp_path, monkeypatch):
    log = tmp_path / "spend.jsonl"
    database = tmp_path / "analytics.duckdb"

    def event(identifier: str, recorded_at: str, tokens: int = 1) -> str:
        return json.dumps({"id": identifier, "recorded_at": recorded_at, "input_tokens": tokens})

    same = event("same", "2026-12-26T01:00:00+00:00")
    log.write_text("\n".join([same, event("corrected", "2026-01-01T01:00:00.123456+00:00")]))
    assert import_spend_log(log, database) == 2

    written: list[str] = []
    dump = json.dump
    monkeypatch.setattr(
        "mps.analytics.json.dump", lambda row, fp: (written.append(row["id"]), dump(row, fp))
    )
    corrected = event("corrected", "2026-01-01T01:00:00.123456+00:00", 7)
    late = event("late", "2025-12-26T00:00:00+00:00")
    log.write_text("\n".join([same, corrected, late]))
    assert import_spend_log(log, database) == 3
    assert written == ["corrected", "late"]
    assert import_spend_log(log, database) == 3
    assert written == ["corrected", "late"]
    with duckdb.connect(str(database)) as db:
        assert db.execute("SELECT id, input_tokens FROM raw_llm_spend ORDER BY id").fetchall() == [
            ("corrected", 7),
            ("late", 1),
            ("same", 1),
        ]


@pytest.mark.parametrize(
    ("input_tokens", "expected"),
    [(100_000, 0.004525), (100_001, 0.0226255)],
)
def test_haiku55_prompt_tier_includes_cached_tokens(tmp_path, input_tokens, expected):
    event = record_usage(
        log_path=str(tmp_path / "spend.jsonl"),
        task_name="tier",
        provider="anthropic",
        model="claude-haiku-5-5",
        usage=Usage(
            input_tokens=input_tokens,
            cache_read_tokens=90_000,
            cache_write_tokens=5_000,
            output_tokens=5_000,
        ),
    )
    assert event is not None
    assert event["total_cost_usd"] == pytest.approx(expected)


def test_import_validates_overwritten_duplicate_timestamps(tmp_path):
    log = tmp_path / "spend.jsonl"
    database = tmp_path / "analytics.duckdb"
    log.write_text(
        json.dumps({"id": "duplicate", "recorded_at": "invalid"})
        + "\n"
        + json.dumps({"id": "duplicate", "recorded_at": "2026-10-09T00:00:00Z"})
    )
    with pytest.raises(duckdb.ConversionException):
        import_spend_log(log, database)
    with duckdb.connect(str(database)) as db:
        assert db.execute("SELECT count(*) FROM raw_llm_spend").fetchone() == (0,)
