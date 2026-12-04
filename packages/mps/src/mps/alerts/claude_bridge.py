"""Copy alert.fired events from the alerts MCP into Logfire, where Claude reads them.

Claude can't subscribe to MCP events yet, and nothing on heavypad can wake a
Claude session directly. Logfire is the one place both sides already reach:
heavypad writes to it with the existing `logfire-server-write-token` block,
and Claude's sessions read it through the Logfire connector. So this
subscriber polls `alert.fired` with a cursor kept on disk and writes each
firing it hasn't handled as one Logfire span (project `infra`, service
`claude-bridge`, span `alert fired`). A Claude check in the
relay-and-jetstream project reads those records after its own cursor.

When Claude can take events itself, point it at the alerts MCP and delete
this file and its unit.

The cursor only moves past a batch once every firing in it was written, and
handled event ids are remembered, so a crash between a write and the cursor
save writes nothing twice. The reader dedupes by `alert.event_id` as well.

Environment: claude-bridge.env plus the prod-worker env
(PREFECT_API_URL, PREFECT_API_AUTH_STRING).
  ALERTS_MCP_URL         the alerts MCP, e.g. http://100.96.216.23:9012/mcp
  CLAUDE_BRIDGE_KEYS     comma-separated incident key prefixes to forward
  CLAUDE_BRIDGE_STATE    state file path
"""

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("claude-bridge")

EVENT = "alert.fired"
SERVICE = "claude-bridge"
TOKEN_BLOCK = "logfire-server-write-token"
SEEN_LIMIT = 500
MIN_POLL_S = 15.0
MAX_SUMMARY = 8_000


@dataclass
class State:
    cursor: str | None = None
    seen: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "State":
        try:
            raw = json.loads(path.read_text())
        except FileNotFoundError:
            return cls()
        return cls(cursor=raw.get("cursor"), seen=list(raw.get("seen") or []))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"cursor": self.cursor, "seen": self.seen[-SEEN_LIMIT:]}))
        tmp.replace(path)

    def mark(self, event_id: str) -> None:
        self.seen.append(event_id)
        del self.seen[:-SEEN_LIMIT]


class Retry(Exception):
    """Logfire did not confirm the write; try again later."""

    def __init__(self, after: float):
        super().__init__(f"retry after {after}s")
        self.after = after


def wanted(key: str, prefixes: Iterable[str]) -> bool:
    return any(key == p or key.startswith(p + "/") for p in prefixes)


def logfire_base(token: str) -> str:
    """Write tokens name their region: pylf_v1_us_..., pylf_v1_eu_..."""
    match = re.match(r"pylf_v\d+_([a-z]+)_", token)
    return f"https://logfire-{match.group(1) if match else 'us'}.pydantic.dev"


def alert_attributes(event_id: str, data: dict[str, Any]) -> dict[str, Any]:
    title = str(data.get("title", ""))
    return {
        "logfire.msg": f"alert fired: {title}",
        "logfire.level_num": 13,  # warn
        "alert.event_id": event_id,
        "alert.key": str(data.get("key", "")),
        "alert.title": title,
        "alert.event": str(data.get("event", "")),
        "alert.at": str(data.get("at", "")),
        "alert.summary": str(data.get("summary", ""))[:MAX_SUMMARY],
    }


def make_write(token: str, exporter: Any = None):
    """One span per alert, exported synchronously so a failure keeps the cursor."""
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SpanExportResult, SpanProcessor

    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(
            endpoint=f"{logfire_base(token)}/v1/traces",
            headers={"Authorization": token},
            timeout=30,
        )

    ended: list[Any] = []

    class Collect(SpanProcessor):
        def on_end(self, span):
            ended.append(span)

    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
    provider.add_span_processor(Collect())
    tracer = provider.get_tracer(SERVICE)

    async def write(event_id: str, data: dict[str, Any]) -> None:
        ended.clear()
        with tracer.start_as_current_span(
            "alert fired", attributes=alert_attributes(event_id, data)
        ):
            pass
        result = await asyncio.to_thread(exporter.export, list(ended))
        if result is not SpanExportResult.SUCCESS:
            raise Retry(30)
        log.info("wrote %s (%s)", data.get("key"), event_id)

    return write


async def handle(
    events: list[dict[str, Any]],
    state: State,
    prefixes: Iterable[str],
    write: Callable[[str, dict[str, Any]], Awaitable[None]],
) -> None:
    """Write each wanted, unseen event; raises with the rest unhandled."""
    prefixes = list(prefixes)
    for event in events:
        event_id = event["eventId"]
        data = event.get("data") or {}
        if event_id in state.seen or not wanted(str(data.get("key", "")), prefixes):
            continue
        await write(event_id, data)
        state.mark(event_id)


async def poll_once(target: Any, state: State) -> tuple[list[dict[str, Any]], str | None, float]:
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    async with Client(target, mode="auto", extensions=[EventsClientExtension()]) as client:
        result = await poll_events_mcp(client, EVENT, cursor=state.cursor, max_events=20)
    events = [e.model_dump(by_alias=True, mode="json") for e in result.events]
    wait = 0.0 if result.has_more else max(result.next_poll_ms / 1000, MIN_POLL_S)
    return events, result.cursor, wait


async def write_token(client: httpx.AsyncClient) -> str:
    """The Logfire write token, from the same Prefect secret block the watchdog reads."""
    base = os.environ["PREFECT_API_URL"].rstrip("/")
    user, _, password = os.environ["PREFECT_API_AUTH_STRING"].partition(":")
    r = await client.get(
        f"{base}/block_types/slug/secret/block_documents/name/{TOKEN_BLOCK}",
        params={"include_secrets": "true"},
        auth=(user, password),
    )
    r.raise_for_status()
    return r.json()["data"]["value"]


async def run() -> None:
    mcp_url = os.environ["ALERTS_MCP_URL"]
    prefixes = [p.strip() for p in os.environ["CLAUDE_BRIDGE_KEYS"].split(",") if p.strip()]
    path = Path(os.environ["CLAUDE_BRIDGE_STATE"]).expanduser()
    state = State.load(path)
    log.info("bridging %s for %s from cursor %s", EVENT, prefixes, state.cursor)

    backoff = 5.0
    async with httpx.AsyncClient(timeout=30.0) as http:
        write = make_write(await write_token(http))
        while True:
            try:
                events, cursor, wait = await poll_once(mcp_url, state)
                await handle(events, state, prefixes, write)
                state.cursor = cursor
                state.save(path)
                backoff = 5.0
            except Retry as e:
                state.save(path)  # keep what was written; the cursor stays put
                wait = min(e.after, 300.0)
                log.warning("logfire busy; waiting %.0fs", wait)
            except Exception:
                state.save(path)
                log.exception("bridge pass failed; retrying in %.0fs", backoff)
                wait, backoff = backoff, min(backoff * 2, 300.0)
            await asyncio.sleep(wait)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(run())
