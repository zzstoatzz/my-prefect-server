"""Bindings for the dashboard schema, DuckDB query and Pydantic AI transport."""

import asyncio
import datetime as dt
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps.briefing import SYSTEM_PROMPT, Briefing
from result_store import save_json

root = Path("/home/stoat/prefect-analytics")
kind = "mps.briefing.Briefing"


def reply(value):
    print(json.dumps({"ok": True, "value": value}), flush=True)


def make_agent(api_key: str):
    from pydantic_ai import Agent
    from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
    from pydantic_ai.models.wrapper import WrapperModel
    from pydantic_ai.providers.anthropic import AnthropicProvider

    class ManagedModel(WrapperModel):
        async def request(self, *args, **kwargs):
            reply("request")
            while json.loads(sys.stdin.readline()) == "attempt":
                try:
                    response = await super().request(*args, **kwargs)
                except Exception as e:
                    print(json.dumps({"ok": False, "error": type(e).__name__}), flush=True)
                    continue
                reply("received")
                if json.loads(sys.stdin.readline()) != "resume":
                    raise ValueError
                return response
            raise ValueError

    model = AnthropicModel("claude-haiku-5-5", provider=AnthropicProvider(api_key=api_key))
    agent = Agent[None, Briefing](
        ManagedModel(model),
        output_type=Briefing,
        system_prompt=SYSTEM_PROMPT,
        name="hub-curator",
        # cache the constant SYSTEM_PROMPT — input cache reads are 0.1× input
        # price; net win whenever a flow run does ≥2 agent.run() calls or two
        # runs land within the 5m TTL window.
        model_settings=AnthropicModelSettings(
            anthropic_cache_instructions="5m", anthropic_effort="low"
        ),
    )
    return agent


def load_items(db_path: str, snap: str) -> str:
    """Read scored items from hub_action_items, format as text for the LLM."""
    # snapshot to bypass exclusive flock (same pattern as hub frontend)
    shutil.copy2(db_path, snap)
    db = duckdb.connect(snap, read_only=True)
    rows = db.execute(
        "SELECT source, repo, identifier, kind, title, url, "
        "author, labels, importance_score, updated "
        "FROM hub_action_items ORDER BY importance_score DESC LIMIT 200"
    ).fetchall()
    db.close()

    lines = []
    for r in rows:
        source, repo, ident, kind, title, _url, author, labels, score, updated = r
        item_id = f"{source}:{repo}#{ident}"
        label_str = ", ".join(labels) if labels else ""
        lines.append(
            f"- [{item_id}] {kind}: {title} "
            f"(repo={repo}, author={author}, score={score:.2f}, "
            f"updated={updated}, labels=[{label_str}])"
        )
    return "\n".join(lines)


def render(briefing):
    lines = [f"# {briefing.title}", "", briefing.headline, ""]
    for section in briefing.sections:
        lines.append(f"## {section.title}")
        lines.append(section.summary)
        for item in section.items:
            marker = "**" if item.highlight else ""
            lines.append(f"- {marker}{item.item_id}{marker} — {item.note}")
        lines.append("")
    return "\n".join(lines)


async def serve():
    init = json.loads(sys.stdin.readline())
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        text = load_items(str(root / "analytics.duckdb"), str(Path(folder) / "snapshot.duckdb"))
    n = len(text.splitlines())
    reply(n)
    cmd = json.loads(sys.stdin.readline())
    key = hashlib.md5((SYSTEM_PROMPT + text).encode()).hexdigest()[:12]
    path = root / "storage/briefing/haiku-5-5" / key
    hit = False
    usage = []
    if path.exists():
        record = json.loads(path.read_bytes())
        meta = record["metadata"]
        if dt.datetime.fromisoformat(meta["expiration"]) > dt.datetime.now(dt.UTC):
            obj = json.loads(record["result"])
            if obj["__class__"] != kind:
                raise ValueError
            briefing = Briefing.model_validate(obj["data"])
            hit = True
    if not hit:
        from mps.spend import _usage_from_pydantic_result, record_usage
        from pydantic_ai.messages import ModelResponse

        agent = make_agent(cmd["key"])
        result = await agent.run(f"curate these items:\n\n{text}")
        for response in result.new_messages():
            if isinstance(response, ModelResponse):
                event = record_usage(
                    run=("brief", init["run"]),
                    task_name="generate_briefing",
                    model="claude-haiku-5-5",
                    provider="anthropic",
                    usage=_usage_from_pydantic_result(response),
                    metadata={"item_count": n},
                    log_path=str(root / "llm-spend.jsonl"),
                )
                if event:
                    usage.append(event)
        briefing = result.output
        meta = save_json(
            path,
            {"__class__": kind, "data": briefing.model_dump(mode="json")},
            dt.timedelta(hours=4),
        )
    reply({"cached": hit, "metadata": meta, "usage": usage})
    if json.loads(sys.stdin.readline()) != "render":
        raise ValueError
    briefing.generated_at = dt.datetime.now(dt.UTC).isoformat()
    reply({"document": briefing.model_dump_json(indent=2), "markdown": render(briefing)})


try:
    asyncio.run(serve())
except Exception as e:
    print(json.dumps({"ok": False, "error": type(e).__name__}), flush=True)
