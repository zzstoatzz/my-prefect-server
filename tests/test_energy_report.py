import asyncio
import datetime as dt
import json
import logging

import httpx
import pytest

from flows import energy_report as module
from flows.energy_report import COLLECTION, TARGETS, Target, gauges, kept, record

TARGET = Target(
    service="https://stream.example",
    role="jetstream",
    metrics="https://stream.example/metrics",
    software="stream",
)
# 2026-11-30T05:03:00Z
NOW = 1_796_014_980.0
PREV = {"at": NOW - 3600, "start": NOW - 86400, "cpu_s": 100.0, "rss": 1e9, "stored": 0.0}
READING = {"at": NOW, "start": NOW - 86400, "cpu_s": 460.0, "rss": 1e9, "stored": 1e12}


def test_gauges_reads_unlabelled_samples():
    page = """# HELP process_cpu_seconds_total cpu
# TYPE process_cpu_seconds_total counter
process_cpu_seconds_total 12.5
process_resident_memory_bytes 1.5e+09
requests_total{code="200"} 7
broken nope
"""
    assert gauges(page) == {
        "process_cpu_seconds_total": 12.5,
        "process_resident_memory_bytes": 1.5e9,
    }


def test_gauges_keeps_the_first_value():
    assert gauges("up 1\nup 2\n") == {"up": 1.0}


def test_scheduled_pair_labels_the_previous_hour():
    out = record(TARGET, PREV, READING)
    assert out is not None
    rkey, value = out
    assert rkey == "2026-11-30T04~stream.example"
    assert value["$type"] == COLLECTION
    assert value["hour"] == "2026-11-30T04:00:00Z"
    assert value["seconds"] == 3600
    assert value["parts"] == {"cpu": 1080, "memory": 1411, "storage": 4320}
    assert value["joules"] == sum(value["parts"].values())


def test_record_after_restart_counts_only_the_new_process():
    restarted = {**READING, "start": NOW - 600, "cpu_s": 20.0}
    out = record(TARGET, PREV, restarted)
    assert out is not None
    assert out[0] == "2026-11-30T04~stream.example"
    assert out[1]["seconds"] == 600
    assert out[1]["parts"]["cpu"] == 60


@pytest.mark.parametrize("elapsed", [0, -1, 1799, 7201])
def test_record_needs_a_recent_earlier_reading(elapsed):
    assert record(TARGET, {**PREV, "at": NOW - elapsed}, READING) is None


def test_run_before_the_hour_closes_keeps_the_earlier_reading():
    # 05:03 then 05:40: far enough apart, but hour 05 is still open
    early = {**READING, "at": NOW + 2220}
    assert record(TARGET, READING, early) is None
    assert kept(READING, early) == READING

    scheduled = {**READING, "at": NOW + 3600}
    out = record(TARGET, kept(READING, early), scheduled)
    assert out is not None
    assert out[0] == "2026-11-30T05~stream.example"
    assert out[1]["seconds"] == 3600
    assert kept(READING, scheduled) == scheduled


def test_short_first_gap_waits_for_the_next_scheduled_run():
    # baseline 04:50, then 05:03 and 06:03
    baseline = {**PREV, "at": NOW - 780}
    assert record(TARGET, baseline, READING) is None
    assert kept(baseline, READING) == baseline
    out = record(TARGET, baseline, {**READING, "at": NOW + 3600})
    assert out is not None
    assert out[0] == "2026-11-30T05~stream.example"


def test_long_gap_and_first_reading_start_over():
    assert kept(None, READING) == READING
    assert kept({**PREV, "at": NOW - 7201}, READING) == READING


def test_rerun_five_minutes_after_the_baseline_publishes_nothing(monkeypatch, tmp_path):
    now = dt.datetime.now(dt.UTC).timestamp()
    state = {TARGETS[0].service: {**PREV, "at": now - 300}}
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.method)
        return httpx.Response(
            200,
            text="process_start_time_seconds 1\n"
            "process_cpu_seconds_total 500\n"
            "process_resident_memory_bytes 1e9\n",
        )

    async def fake_secret(name: str) -> str:
        return "unused"

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(module, "secret", fake_secret)
    monkeypatch.setattr(module, "get_run_logger", lambda: logging.getLogger("test"))

    assert asyncio.run(module.energy_report.fn(state_path=str(path))) == []
    assert requests == ["GET"]
    assert json.loads(path.read_text()) == state
