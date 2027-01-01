"""Run the comment reconciliation twice on isolated Zig with two fake PDSes."""

import datetime as dt
import json
import os
import subprocess
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from verify import Phi, api

operator = "did:plc:xbtmt2zjwlrfegqvch7fboei"
reviewer = "did:plc:65sucjiel52gefhcdcypynsr"
pull = "at://did:plc:7vx7exykq2zfxjxxejovrymi/sh.tangled.repo.pull/3a"
key = "autofix_handled_comments"
base = "http://127.0.0.1:24972"


class PDS(Phi):
    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.path in ["/" + operator, "/" + reviewer]:
            service = {"type": "AtprotoPersonalDataServer", "serviceEndpoint": base}
            self.reply(200, {"service": [service]})
            return
        assert parts.path == "/xrpc/com.atproto.repo.listRecords"
        params = parse_qs(parts.query)
        did = params["repo"][0]
        assert did in [operator, reviewer] and params["limit"] == ["25"]
        assert params["collection"] == ["sh.tangled.feed.comment"]
        now = dt.datetime.now(dt.UTC).isoformat()

        def row(rkey, text, created="2026-09-01T00:00:00Z"):
            return {
                "uri": f"at://{did}/sh.tangled.feed.comment/{rkey}",
                "value": {"subject": {"uri": pull}, "body": {"text": text}, "createdAt": created},
            }

        rows = [row("old", "fix"), row("new", "later", now)]
        if did == reviewer:
            rows = [row("skip", "VERDICT: approve"), row("phi", "Verdict: request-changes")]
        self.reply(200, {"records": rows})


def fire(expected):
    rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: "watch-tangled-pulls"}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
        },
        timeout=15,
        check=True,
    )
    r = api("flow_runs/" + rid)
    assert r["state_name"] == expected, r["state"]


with ThreadingHTTPServer(("127.0.0.1", 24972), PDS) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    flow = api("flows/", {"name": "watch-tangled-pulls"})
    dep = api(
        "deployments/",
        {
            "flow_id": flow["id"],
            "name": "watch-tangled-pulls",
            "entrypoint": "blood:watch-tangled-pulls",
            "work_pool_name": "heavypad-pool",
        },
    )["id"]
    fire("Recovered")
    fire("Completed")
    assert api("variables/name/" + key)["value"] == [
        f"at://{operator}/sh.tangled.feed.comment/old",
        f"at://{reviewer}/sh.tangled.feed.comment/phi",
    ]
    for name in ["old", "phi"]:
        resource = {"id": ["autofix.comment." + name]}
        events = api("events/filter", {"filter": {"resource": resource}, "limit": 20})["events"]
        assert len([e for e in events if e["event"] == "autofix.revise-requested"]) == 1
    print("comment reconciliation and replay passed")
