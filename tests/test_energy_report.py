import pytest

from flows.energy_report import COLLECTION, Target, gauges, record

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


def test_record_covers_the_closed_hour():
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
    assert out[1]["seconds"] == 600
    assert out[1]["parts"]["cpu"] == 60


@pytest.mark.parametrize("elapsed", [0, -1, 7201])
def test_record_needs_a_recent_earlier_reading(elapsed):
    assert record(TARGET, {**PREV, "at": NOW - elapsed}, READING) is None
