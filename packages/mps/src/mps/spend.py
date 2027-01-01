"""LLM usage and cost tracking for flows."""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
from contextvars import ContextVar
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from genai_prices import calc_price
from genai_prices.types import Usage

logger = logging.getLogger(__name__)
# Adapter processes have a Blood run context and no Python Prefect runtime.
adapter_run: ContextVar[tuple[str, str] | None] = ContextVar("adapter_run", default=None)

# Models genai-prices does not yet know, mapped to a priced sibling. The row
# still records the real model string; only the price lookup uses the alias.
# claude-sonnet-5 shares cache structure and standard ($3/$15) pricing with
# claude-sonnet-4-6, so this is exact post-intro and conservative during the
# introductory window. Drop entries here once genai-prices ships the model.
_PRICING_ALIASES: dict[str, str] = {
    "claude-sonnet-5": "claude-sonnet-4-6",
    "anthropic:claude-sonnet-5": "claude-sonnet-4-6",
}


class _UnknownPrice:
    """Preserve volume without presenting missing pricing as free inference."""

    input_price = None
    output_price = None
    total_price = None


# Providers genai-prices does not cover, priced per input token with free
# output. TypeSafe's Jev models charge $42 per billion input tokens
# (docs.typesafe.ai/models); output tokens are free.
_FLAT_INPUT_USD_PER_TOKEN: dict[str, Decimal] = {
    "typesafe": Decimal("42") / Decimal(10**9),
}


class _FlatInputPrice:
    def __init__(self, usage: Usage, per_token: Decimal) -> None:
        self.input_price = Decimal(_int(usage.input_tokens)) * per_token
        self.output_price = Decimal(0)
        self.total_price = self.input_price


class _Haiku55Price:
    def __init__(self, usage: Usage) -> None:
        rate = Decimal("0.50" if _int(usage.input_tokens) > 100_000 else "0.10") / 1_000_000
        read = _int(usage.cache_read_tokens)
        write = _int(usage.cache_write_tokens)
        uncached = max(0, _int(usage.input_tokens) - read - write)
        self.input_price = rate * (uncached + Decimal("0.1") * read + Decimal("1.25") * write)
        self.output_price = rate * 5 * _int(usage.output_tokens)
        self.total_price = self.input_price + self.output_price


def _calc_price(usage: Usage, model: str, provider: str, ts: dt.datetime) -> Any:
    """calc_price with an alias fallback. Never raises: an unknown model is
    logged with unknown cost so its tokens are still recorded."""
    if provider == "anthropic" and model.removeprefix("anthropic:") == "claude-haiku-5-5":
        return _Haiku55Price(usage)
    if (per_token := _FLAT_INPUT_USD_PER_TOKEN.get(provider)) is not None:
        return _FlatInputPrice(usage, per_token)
    priced_model = _PRICING_ALIASES.get(model, model)
    try:
        return calc_price(usage, priced_model, provider_id=provider, genai_request_timestamp=ts)
    except LookupError:
        logger.warning(
            "no price for model=%r provider=%r; recording unknown cost — add a "
            "_PRICING_ALIASES entry or upgrade genai-prices",
            model,
            provider,
        )
        return _UnknownPrice()


RAW_LLM_SPEND_SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_llm_spend (
    id VARCHAR PRIMARY KEY,
    recorded_at TIMESTAMP,
    flow_name VARCHAR,
    flow_run_id VARCHAR,
    task_name VARCHAR,
    provider VARCHAR,
    model VARCHAR,
    request_count INTEGER,
    input_tokens INTEGER,
    cache_write_tokens INTEGER,
    cache_read_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    input_cost_usd DOUBLE,
    output_cost_usd DOUBLE,
    total_cost_usd DOUBLE,
    metadata_json VARCHAR
)
"""


def spend_log_path() -> str:
    if path := os.environ.get("LLM_SPEND_LOG_PATH"):
        return path
    if analytics_db := os.environ.get("ANALYTICS_DB_PATH"):
        return str(Path(analytics_db).with_name("llm-spend.jsonl"))
    return os.environ.get("PREFECT_LOCAL_STORAGE_PATH", "/tmp") + "/llm-spend.jsonl"


def _runtime_value(module_name: str, attr: str) -> str:
    try:
        module = __import__(module_name, fromlist=[attr])
        value = getattr(module, attr)
        return str(value or "")
    except Exception:
        return ""


def current_flow_name() -> str:
    return _runtime_value("prefect.runtime.flow_run", "flow_name")


def current_flow_run_id() -> str:
    return _runtime_value("prefect.runtime.flow_run", "id")


def _int(value: Any) -> int:
    return int(value or 0)


def _money(value: Decimal | float | None) -> float | None:
    return float(value) if value is not None else None


def _usage_from_pydantic_result(result: Any) -> Usage:
    raw_usage = (
        result.usage()
        if callable(getattr(result, "usage", None))
        else getattr(result, "usage", None)
    )
    if raw_usage is None:
        return Usage()
    return Usage(
        input_tokens=getattr(raw_usage, "input_tokens", 0),
        cache_write_tokens=getattr(raw_usage, "cache_write_tokens", 0),
        cache_read_tokens=getattr(raw_usage, "cache_read_tokens", 0),
        output_tokens=getattr(raw_usage, "output_tokens", 0),
        input_audio_tokens=getattr(raw_usage, "input_audio_tokens", 0),
        cache_audio_read_tokens=getattr(raw_usage, "cache_audio_read_tokens", 0),
    )


def _request_count(result: Any) -> int:
    raw_usage = (
        result.usage()
        if callable(getattr(result, "usage", None))
        else getattr(result, "usage", None)
    )
    return _int(getattr(raw_usage, "requests", 1)) or 1


def _row_id(
    *,
    recorded_at: dt.datetime,
    flow_run_id: str,
    task_name: str,
    provider: str,
    model: str,
    usage: Usage,
    metadata: dict[str, Any] | None,
) -> str:
    payload = {
        "recorded_at": recorded_at.isoformat(),
        "flow_run_id": flow_run_id,
        "task_name": task_name,
        "provider": provider,
        "model": model,
        "usage": asdict(usage) if is_dataclass(usage) else str(usage),
        "metadata": metadata or {},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[
        :32
    ]


def _append_jsonl(path: str, event: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, default=str, separators=(",", ":"), sort_keys=True) + "\n"
    with target.open("a", encoding="utf-8") as fp:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
        try:
            fp.write(line)
            fp.flush()
            os.fsync(fp.fileno())
        finally:
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def record_usage(
    *,
    log_path: str | None = None,
    task_name: str,
    provider: str,
    model: str,
    usage: Usage,
    run: tuple[str, str] | None = None,
    request_count: int = 1,
    metadata: dict[str, Any] | None = None,
    invocation_id: str | None = None,
) -> dict[str, Any] | None:
    """Persist one LLM usage/cost row.

    This is intentionally best-effort. Cost telemetry should not turn a
    successful user-facing flow into a failed one.
    """
    try:
        recorded_at = dt.datetime.now(dt.UTC)
        run = run or adapter_run.get()
        flow_name, flow_run_id = run or (current_flow_name(), current_flow_run_id())
        price = _calc_price(usage, model, provider, recorded_at)
        event = {
            "id": _row_id(
                recorded_at=recorded_at,
                flow_run_id=flow_run_id,
                task_name=task_name,
                provider=provider,
                model=model,
                usage=usage,
                metadata=metadata,
            ),
            "recorded_at": recorded_at.isoformat(),
            "flow_name": flow_name,
            "flow_run_id": flow_run_id,
            "task_name": task_name,
            "invocation_id": invocation_id,
            "provider": provider,
            "model": model,
            "request_count": request_count,
            "input_tokens": _int(usage.input_tokens),
            "cache_write_tokens": _int(usage.cache_write_tokens),
            "cache_read_tokens": _int(usage.cache_read_tokens),
            "output_tokens": _int(usage.output_tokens),
            "total_tokens": _int(usage.input_tokens) + _int(usage.output_tokens),
            "input_cost_usd": _money(price.input_price),
            "output_cost_usd": _money(price.output_price),
            "total_cost_usd": _money(price.total_price),
            "cost_basis": "unknown" if price.total_price is None else "catalog_estimate",
            "pricing_model": _PRICING_ALIASES.get(model, model),
            "billed_cost_usd": None,
            "metadata": metadata or {},
        }
        # Remote logs survive deletion of ephemeral workers. Do not forward
        # arbitrary caller metadata: it can contain prompts or identifiers.
        run_logger = logger
        if run is None:
            from prefect import get_run_logger
            from prefect.exceptions import MissingContextError

            try:
                run_logger = get_run_logger()
            except MissingContextError:
                run_logger = logger
        public_event = {key: value for key, value in event.items() if key != "metadata"}
        run_logger.info("llm_usage %s", json.dumps(public_event))
        try:
            _append_jsonl(log_path or spend_log_path(), event)
        except OSError:
            run_logger.warning("LLM usage local persistence failed; usage emitted to run logs")
        return public_event
    except Exception:
        logger.warning("LLM usage recording failed")
        return None


def record_pydantic_ai_result(
    *,
    task_name: str,
    model: str,
    provider: str = "anthropic",
    result: Any,
    metadata: dict[str, Any] | None = None,
    log_path: str | None = None,
) -> None:
    if model.removeprefix("anthropic:") == "claude-haiku-5-5":
        from pydantic_ai.messages import ModelResponse

        for response in result.new_messages():
            if isinstance(response, ModelResponse):
                record_usage(
                    log_path=log_path,
                    task_name=task_name,
                    provider=provider,
                    model=model,
                    usage=_usage_from_pydantic_result(response),
                    metadata=metadata,
                )
        return
    record_usage(
        log_path=log_path,
        task_name=task_name,
        provider=provider,
        model=model,
        usage=_usage_from_pydantic_result(result),
        request_count=_request_count(result),
        metadata=metadata,
    )


def record_openai_embedding_response(
    *,
    task_name: str,
    model: str,
    response: Any,
    item_count: int | None = None,
    metadata: dict[str, Any] | None = None,
    log_path: str | None = None,
) -> None:
    response_usage = getattr(response, "usage", None)
    input_tokens = _int(
        getattr(response_usage, "prompt_tokens", 0) or getattr(response_usage, "total_tokens", 0)
    )
    merged_metadata = dict(metadata or {})
    if item_count is not None:
        merged_metadata["item_count"] = item_count
    record_usage(
        log_path=log_path,
        task_name=task_name,
        provider="openai",
        model=model,
        usage=Usage(input_tokens=input_tokens, output_tokens=0),
        request_count=1,
        metadata=merged_metadata,
    )
