import httpx
import pytest
from mps.alerts.claude_bridge import (
    Retry,
    State,
    handle,
    logfire_base,
    make_write,
    poll_once,
    wanted,
)
from mps.alerts.server import Prefect, create_server
from opentelemetry.sdk.trace.export import SpanExportResult

from tests.test_alerts_mcp import KEY, Server, fired


@pytest.fixture
def server():
    return Server()


@pytest.fixture
def mcp(server):
    client = httpx.Client(transport=httpx.MockTransport(server))
    return create_server(Prefect("https://prefect.test/api", client), "https://ui.test")


class Exporter:
    def __init__(self, results):
        self.results = list(results)
        self.spans = []

    def export(self, spans):
        result = self.results.pop(0)
        if result is SpanExportResult.SUCCESS:
            self.spans.extend(spans)
        return result


def test_keys_match_whole_prefixes():
    assert wanted("relay-health/zlay.waow.tech", ["relay-health"])
    assert wanted("relay-health", ["relay-health"])
    assert not wanted("relay-healthy/x", ["relay-health"])
    assert not wanted(KEY, ["relay-health", "fleet-unhealthy"])


def test_token_region_picks_the_ingest_host():
    assert logfire_base("pylf_v1_eu_abc") == "https://logfire-eu.pydantic.dev"
    assert logfire_base("pylf_v1_us_abc") == "https://logfire-us.pydantic.dev"
    assert logfire_base("weird") == "https://logfire-us.pydantic.dev"


async def test_writes_each_wanted_alert_once_and_keeps_the_cursor_on_failure(mcp, server, tmp_path):
    server.triggered = [
        fired("2026-11-07T08:12:00Z", "e1"),
        fired("2026-11-07T09:12:00Z", "e2", "r2"),
    ]
    state = State(cursor="2026-11-07T07:00:00+00:00")
    events, cursor, _ = await poll_once(mcp, state)
    assert [e["eventId"] for e in events] == ["e1", "e2"]

    exporter = Exporter([SpanExportResult.SUCCESS, SpanExportResult.FAILURE])
    write = make_write("pylf_v1_us_x", exporter)
    with pytest.raises(Retry):
        await handle(events, state, ["flow-run-failure"], write)
    assert state.seen == ["e1"] and state.cursor == "2026-11-07T07:00:00+00:00"

    exporter.results = [SpanExportResult.SUCCESS]
    await handle(events, state, ["flow-run-failure"], write)
    state.cursor = cursor
    path = tmp_path / "state.json"
    state.save(path)
    assert [s.attributes["alert.event_id"] for s in exporter.spans] == ["e1", "e2"]
    first = exporter.spans[0]
    assert first.name == "alert fired"
    assert first.attributes["alert.key"] == KEY
    assert first.attributes["logfire.msg"] == "alert fired: flow-run failure: mcp-fleet-health"
    assert first.resource.attributes["service.name"] == "claude-bridge"

    await handle(events, State.load(path), ["flow-run-failure"], write)
    assert len(exporter.spans) == 2


async def test_unwanted_alerts_are_skipped(mcp, server):
    server.triggered = [fired("2026-11-07T08:12:00Z", "e1")]
    events, _, _ = await poll_once(mcp, State(cursor="2026-11-07T07:00:00+00:00"))
    exporter = Exporter([])
    await handle(events, State(), ["relay-health"], make_write("t", exporter))
    assert exporter.spans == []
