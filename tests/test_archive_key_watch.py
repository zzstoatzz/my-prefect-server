from flows.archive_key_watch import IDLE_AFTER, parse, step

METRICS = """\
# TYPE stream_archive_key_served_bytes_total counter
stream_archive_key_served_bytes_total{key="phi"} 17523801
stream_archive_key_served_bytes_total{key="makeworld"} 46680373539
# TYPE stream_archive_key_requests_total counter
stream_archive_key_requests_total{key="phi"} 68
stream_archive_key_requests_total{key="makeworld"} 155551
stream_archive_key_throttled_total{key="makeworld"} 0
"""

T0 = 1_800_000_000.0


def counters(reqs, sent):
    return {"makeworld": {"requests": reqs, "bytes": sent}}


def test_parse_reads_requests_and_bytes_per_key():
    assert parse(METRICS)["makeworld"] == {"requests": 155551, "bytes": 46680373539}
    assert parse(METRICS)["phi"]["requests"] == 68


def test_first_sight_is_silent_even_mid_pull():
    state, events = step({}, counters(100, 10), ["makeworld"], T0)
    assert events == [] and state["makeworld"]["status"] == "idle"


def test_pull_after_idle_starts_once_then_stops_after_quiet():
    state, _ = step({}, counters(100, 10), ["makeworld"], T0)
    state, events = step(state, counters(100, 10), ["makeworld"], T0 + 300)
    assert events == []
    state, events = step(state, counters(150, 5_000_000_010), ["makeworld"], T0 + 600)
    assert [e["event"] for e in events] == ["stream.archive-key.started"]
    assert "5.00 GB" in events[0]["payload"]["summary"]
    started_id = events[0]["id"]
    state, events = step(state, counters(200, 9_000_000_010), ["makeworld"], T0 + 900)
    assert events == []
    state, events = step(
        state, counters(200, 9_000_000_010), ["makeworld"], T0 + 900 + IDLE_AFTER - 1
    )
    assert events == []
    state, events = step(state, counters(200, 9_000_000_010), ["makeworld"], T0 + 900 + IDLE_AFTER)
    assert [e["event"] for e in events] == ["stream.archive-key.stopped"]
    assert "100 requests, 9.00 GB" in events[0]["payload"]["summary"]
    assert events[0]["id"] != started_id
    state, events = step(state, counters(201, 9_000_000_020), ["makeworld"], T0 + 5000)
    assert [e["event"] for e in events] == ["stream.archive-key.started"]


def test_retry_of_the_same_transition_reuses_the_event_id():
    base, _ = step({}, counters(100, 10), ["makeworld"], T0)
    _, a = step(base, counters(150, 20), ["makeworld"], T0 + 300)
    _, b = step(base, counters(150, 20), ["makeworld"], T0 + 300)
    assert a[0]["id"] == b[0]["id"]


def test_counter_reset_on_restart_is_a_new_baseline_not_activity():
    state, _ = step({}, counters(100, 10), ["makeworld"], T0)
    state, events = step(state, counters(3, 1), ["makeworld"], T0 + 300)
    assert events == [] and state["makeworld"]["requests"] == 3
    state, events = step(state, counters(9, 2), ["makeworld"], T0 + 600)
    assert [e["event"] for e in events] == ["stream.archive-key.started"]


def test_missing_key_changes_nothing():
    state, events = step({"x": 1}, {}, ["makeworld"], T0)
    assert events == [] and state == {"x": 1}
