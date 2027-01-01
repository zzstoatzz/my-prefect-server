"""Private PDS bindings. Never expose the session, tokens or PDS response bodies."""

import asyncio
import json
import os
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps import lighting, presence
from mps.atproto_oauth import AuthorizationRequired
from pydantic import BaseModel, ConfigDict


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report: presence.PresenceUpdate
    apply_lighting: bool = False


def call(request):
    op = request["op"]
    if op == "validate":
        return Parameters.model_validate(request["params"]).apply_lighting
    if op == "store":
        report = presence.PresenceUpdate.model_validate(request["report"])
        with presence.presence_client() as client, presence.presence_session(client) as session:
            record = presence.apply_presence_update(session, report, datetime.now(UTC))
        return {
            "state": record.value.state,
            "current": record.value.observedAt == report.observedAt,
        }
    if op == "read":
        record = presence.read_presence()
        return {
            "cid": record.cid,
            "action": presence.proposed_action(record.value, datetime.now(UTC)),
        }
    if op == "lights" and request["state"] in ("home", "away"):
        result = asyncio.run(lighting.apply_lighting(request["state"]))
        notice = lighting.unreachable_notice(result.unreachable) if result.unreachable else ""
        return {"verified": result.verified, "unreachable": result.unreachable, "notice": notice}
    raise ValueError("unknown operation")


if __name__ == "__main__":
    os.environ["PRESENCE_OAUTH_DIR"] = "/home/stoat/.config/presence/oauth"
    os.environ["PRESENCE_HUE_ENV_FILE"] = "/home/stoat/.config/presence/hue-env.json"
    for line in sys.stdin:
        try:
            with redirect_stdout(sys.stderr):
                answer = {"ok": True, "value": call(json.loads(line))}
        except AuthorizationRequired:
            answer = {"ok": False, "permanent": True, "error": presence.REAUTHORIZE}
        except Exception as exc:
            answer = {"ok": False, "error": type(exc).__name__}
        print(json.dumps(answer), flush=True)
