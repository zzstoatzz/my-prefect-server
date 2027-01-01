"""One TypeSafe SDK invocation. Only the private pipe carries mail and credentials."""

import json
import sys
from pathlib import Path

from genai_prices.types import Usage
from typesafe_sdk import TypeSafeAPIError, TypeSafeClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps.email import classification_request, classifications_from_answers
from mps.spend import record_usage


def invoke(cmd):
    rows = cmd["rows"]
    state, questions = classification_request(rows)
    with TypeSafeClient(api_key=cmd["key"], model="jev-latest") as client:
        response = client.system_one(state=state, questions=questions)
    event = record_usage(
        log_path="/home/stoat/prefect-analytics/llm-spend.jsonl",
        run=("classify-emails", cmd["run"]),
        task_name="classify_email_batch",
        provider="typesafe",
        model=response.model,
        usage=Usage(
            input_tokens=response.usage.input_tokens or 0,
            output_tokens=response.usage.output_tokens or 0,
        ),
        metadata={"email_count": len(rows)},
    )
    return {
        "items": [c.model_dump() for c in classifications_from_answers(rows, response.choices)],
        "usage": event,
    }


try:
    print(json.dumps({"ok": True, "value": invoke(json.loads(sys.stdin.readline()))}))
except TypeSafeAPIError as e:
    print(
        json.dumps(
            {"ok": False, "error": f"TypeSafe HTTP {e.status}", "permanent": e.status == 402}
        )
    )
except Exception as e:
    print(json.dumps({"ok": False, "error": type(e).__name__}))
