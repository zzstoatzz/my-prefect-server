"""Docket data bindings. Keep private evidence inside the process."""

import asyncio
import base64
import datetime as dt
import io
import json
import logging
import pickle
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps import docket as model
from mps.lock import analytics_write_slot
from mps.observability import configure_logfire
from mps.spend import _request_count, _usage_from_pydantic_result, record_usage
from result_store import save_json

root = Path("/home/stoat/prefect-analytics")


class LegacyResult(pickle.Unpickler):
    """Accept only the three original data classes. New records are JSON."""

    def find_class(self, module, name):
        if module in {"docket", "flows.docket"} and name in {
            "DocketCandidate",
            "EvidenceRef",
            "AnchorRef",
        }:
            return getattr(model, name)
        raise pickle.UnpicklingError("unsupported docket type")


def cached(path):
    record = json.loads(path.read_bytes())
    meta = record["metadata"]
    if meta["serializer"]["type"] == "pickle":
        raw = base64.b64decode(record["result"])
        value = LegacyResult(io.BytesIO(raw)).load()
        if value is not None:
            value = model.DocketCandidate.model_validate(value.model_dump())
    else:
        obj = json.loads(record["result"])
        value = model.DocketCandidate.model_validate(obj["data"]) if obj is not None else None
    return value, meta


class Notices(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(
            {
                "level": record.levelno,
                "message": record.getMessage()
                if record.levelno < 30
                else "cluster synthesis unavailable",
            }
        )


async def serve():
    configure_logfire("prefect-flow-docket")
    notices = Notices()
    logger = logging.getLogger(model.__name__)
    logger.addHandler(notices)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    candidates = []
    for line in sys.stdin:
        cmd = json.loads(line)
        op = cmd["op"]
        notices.messages.clear()
        if op == "atlas":
            atlas = model.fetch_atlas()
            value = {"cid": atlas["_record_cid"], "points": len(atlas.get("points") or [])}
        elif op == "pool":
            clusters = model.extract_pressure_pool(atlas)
            value = {"n": len(clusters), "cap": model.MAX_CANDIDATES}
        elif op == "synth":
            ctx = model.context_for(clusters[cmd["index"]])
            path = root / "storage" / model.cluster_key(ctx)
            hit = path.exists()
            usage = []
            if hit:
                item, meta = cached(path)
            else:

                def report(*, task_name, model, result, metadata, run=cmd["run"], usage=usage):
                    event = record_usage(
                        run=("docket", run),
                        task_name=task_name,
                        model=model,
                        provider="anthropic",
                        usage=_usage_from_pydantic_result(result),
                        request_count=_request_count(result),
                        metadata=metadata,
                        log_path=str(root / "llm-spend.jsonl"),
                    )
                    if event:
                        usage.append(event)

                item = await model.synthesize_cluster(ctx, cmd["key"], report)
                payload = (
                    None
                    if item is None
                    else {
                        "__class__": "docket.DocketCandidate",
                        "data": item.model_dump(mode="json"),
                    }
                )
                meta = save_json(path, payload, None)
            if item is not None:
                candidates.append(item)
            value = {"usage": usage, "cached": hit, "metadata": meta, "emitted": item is not None}
        elif op == "seal":
            docket = model.Docket(
                generated_at=dt.datetime.now(dt.UTC).isoformat(),
                atlas_record_cid=atlas["_record_cid"],
                atlas_point_count=len(atlas.get("points") or []),
                candidates=candidates[: cmd["count"]],
            )
            value = {
                "count": len(docket.candidates),
                "shapes": [c.suggested_shape for c in docket.candidates],
            }
        elif op == "upload":
            model.upload_docket_to_pds(docket, cmd["handle"], cmd["password"])
            value = {}
        elif op == "archive":
            with analytics_write_slot(grant=io.StringIO(json.dumps(cmd["grant"]))):
                model.archive_to_duckdb(docket, str(root / "analytics.duckdb"))
            value = {}
        else:
            raise ValueError
        value["messages"] = notices.messages
        print(json.dumps({"ok": True, "value": value}), flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(serve())
    except Exception as e:
        print(json.dumps({"ok": False, "error": type(e).__name__}), flush=True)
