"""Disposable Zig and a local relay/PDS/probe/ingest server only."""

import datetime as dt
import json
import os
import subprocess
import threading
from collections import Counter
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from verify import Phi, api

base = "http://127.0.0.1:24973"
collection = "tech.waow.mcp.server"
requests = Counter()
uploads = []
mode = "ok"


class Atlas(Phi):
    def do_GET(self):
        assert "Authorization" not in self.headers
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        cursor = query.get("cursor", [""])[0]
        assert cursor in ("", "a&b")
        if parts.path.startswith("/doc/"):
            did = parts.path.split("/")[-1]
            requests[did] += 1
            if mode == "repo-error" and did == "did:plc:b":
                return self.reply(500, {})
            return self.reply(
                200,
                {
                    "service": [{"id": did + "#atproto_pds", "serviceEndpoint": base}],
                    "alsoKnownAs": ["at://owner.example"],
                },
            )
        assert query["collection"] == [collection]
        if "listReposByCollection" in parts.path:
            requests["relay"] += 1
            if mode == "outage" or (mode == "partial" and "second" in parts.path):
                return self.reply(503, {})
            if "second" in parts.path:
                return self.reply(200, {"repos": [{"did": "did:plc:b"}, {"did": "did:plc:c"}]})
            if not cursor:
                return self.reply(200, {"repos": [{"did": "did:plc:a"}], "cursor": "a&b"})
            return self.reply(200, {"repos": [{"did": "did:plc:b"}]})
        assert "listRecords" in parts.path
        did = query["repo"][0]
        name = "d" if cursor else did[-1]
        record = {
            "name": name,
            "description": "sample",
            "tools": ["one", {"name": "two", "description": " text "}],
        }
        if name != "d":
            record["url"] = base + "/probe/" + name
        page = {"records": [{"uri": f"at://{did}/{collection}/{name}", "value": record}]}
        if name == "a":
            page["cursor"] = "a&b"
        return self.reply(200, page)

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.startswith("/probe/"):
            assert "Authorization" not in self.headers and payload["method"] == "initialize"
            return self.reply({"a": 401, "b": 403, "c": 503}[self.path[-1]], {})
        assert self.path == "/ingest" and self.headers["Authorization"] == "Bearer synthetic"
        uploads.append(payload)
        return self.reply(503 if mode == "denied" else 200, {})


def trial(case):
    global mode
    mode = case
    requests.clear()
    uploads.clear()
    rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "MCP_ATLAS_INGEST_TOKEN": "synthetic",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: "mcp-atlas"}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
            "PREFECT_API_AUTH_STRING": "offline",
        },
        timeout=30,
        check=True,
    )
    run = api("flow_runs/" + rid)
    good = case in ("ok", "partial")
    assert run["state_type"] == ("COMPLETED" if good else "FAILED"), run["state"]
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    print(case, [(t["name"], t["state_type"]) for t in tasks], flush=True)
    if case == "outage":
        assert requests["relay"] == 6 and not uploads and len(tasks) == 1
        return
    if case == "repo-error":
        assert requests["did:plc:b"] == 2 and not uploads
        return
    if case == "denied":
        assert len(uploads) == 3 and uploads[0] == uploads[1] == uploads[2]
        return
    assert len(uploads) == 1 and all(t["state_type"] == "COMPLETED" for t in tasks)
    assert len(tasks) == (6 if case == "ok" else 5)
    payload = uploads[0]
    assert (
        payload["collection"] == collection
        and dt.datetime.fromisoformat(payload["generatedAt"]).tzinfo
    )
    rows = payload["servers"]
    assert [r["name"] for r in rows] == list("cbda" if case == "ok" else "bda")
    for row in rows:
        name = row["name"]
        assert row["handle"] == "owner.example" and row["tools"] == [
            {"name": "one", "description": None},
            {"name": "two", "description": "text"},
        ]
        assert row["alive"] is (None if name == "d" else name != "c")
        assert row["authRequired"] is row["alive"]
        assert row["x"] == row["y"] == 0.5


with ThreadingHTTPServer(("127.0.0.1", 24973), Atlas) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    flow = api("flows/", {"name": "mcp-atlas"})
    dep = api(
        "deployments/",
        {
            "flow_id": flow["id"],
            "name": "mcp-atlas",
            "entrypoint": "blood:mcp-atlas",
            "work_pool_name": "heavypad-pool",
        },
    )["id"]
    for case in ["ok", "partial", "outage", "repo-error", "denied"]:
        trial(case)
