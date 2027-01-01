"""Validated inputs, local time and Hue MCP bindings. Blood chooses when to write."""

import asyncio
import json
import os
import sys
from contextlib import redirect_stdout
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps import lighting
from mps.home_lighting import LightChange
from mps.wind_down import HOME_TIMEZONE, WindDown, override_name
from pydantic import BaseModel, ConfigDict


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[LightChange] | None = None
    wind_down: WindDown | None = None


def schema():
    model = Parameters.model_json_schema(ref_template="#/definitions/{model}")
    model["definitions"] = model.pop("$defs")
    model.pop("additionalProperties")
    for i, (name, field) in enumerate(model["properties"].items()):
        field.update(title=name, position=i)
    return model


def call(request):
    op = request["op"]
    params = Parameters.model_validate(request["params"])
    if (params.changes is None) == (params.wind_down is None):
        raise ValueError("expected one lighting plan")
    if op == "validate":
        if params.wind_down is None:
            return {}
        local = datetime.fromisoformat(request["start"]).astimezone(HOME_TIMEZONE)
        return dict(params.wind_down.model_dump(), variable=override_name(local.date()))
    os.environ["PRESENCE_HUE_ENV_FILE"] = "/home/stoat/.config/presence/hue-env.json"
    if op == "changes" and params.changes is not None:
        result = asyncio.run(lighting.apply_changes(params.changes))
        notice = lighting.unreachable_notice(result.unreachable) if result.unreachable else ""
        return dict(asdict(result), notice=notice)
    if op == "fade" and params.wind_down is not None:
        end = datetime.fromisoformat(request["end"])
        accepted = asyncio.run(lighting.apply_wind_down(end, params.wind_down.brightness))
        return dict(asdict(accepted), end=str(end.astimezone(HOME_TIMEZONE)))
    raise ValueError("unknown lighting action")


if __name__ == "__main__":
    if sys.argv[1:] == ["schema"]:
        print(json.dumps(schema(), separators=(",", ":")))
    else:
        for line in sys.stdin:
            try:
                with redirect_stdout(sys.stderr):
                    answer = {"ok": True, "value": call(json.loads(line))}
            except Exception as exc:
                answer = {"ok": False, "error": type(exc).__name__}
            print(json.dumps(answer), flush=True)
