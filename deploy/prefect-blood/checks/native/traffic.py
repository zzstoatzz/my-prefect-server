"""Verify the traffic flow using the disposable server and loopback-only doubles."""

import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from verify import api

did = "did:plc:xbtmt2zjwlrfegqvch7fboei"
origin = "http://127.0.0.1:24974"
collection = "com.find-bufo.traffic"
writes = []
queries = []
logins = []
case = ""
rows = [
    {
        "hour": "2026-09-01T00:00:00Z",
        "path": "/api/search",
        "status": 503,
        "requests": 2,
        "client": "bot",
    },
    {"hour": "2026-09-01T01:00:00+02:00", "path": "/e/example.png", "status": 200, "requests": "7"},
    {"hour": "2026-09-01T00:00:00Z", "requests": 4},
]


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        assert self.path == "/doc/" + did
        self.send(
            {
                "id": did,
                "alsoKnownAs": ["at://zzstoatzz.io"],
                "service": [
                    {
                        "id": "#atproto_pds",
                        "type": "AtprotoPersonalDataServer",
                        "serviceEndpoint": origin,
                    }
                ],
            }
        )

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/query":
            assert self.headers["Authorization"] == "Bearer fake-read"
            assert body["limit"] == 10000 and "GROUP BY 1, 2, 3, 4" in body["sql"]
            queries.append(body)
            if case == "retry" and len(queries) == 1:
                self.send({}, 503)
            else:
                self.send({"data": [] if case == "empty" else rows})
        elif self.path.endswith(".createSession"):
            assert body == {"identifier": "zzstoatzz.io", "password": "fixture"}
            logins.append(body["identifier"])
            self.send({"did": did, "accessJwt": "local"})
        else:
            assert self.path == "/xrpc/com.atproto.repo.putRecord"
            assert self.headers["Authorization"] == "Bearer local"
            assert body["repo"] == did and body["collection"] == collection
            writes.append(body)
            status = 503 if case == "retry" and len(writes) == 2 else 200
            self.send({"uri": "at://" + did + "/" + collection + "/" + body["rkey"]}, status)


name = "bufo-traffic"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {
        "flow_id": flow["id"],
        "name": name,
        "entrypoint": "blood:" + name,
        "work_pool_name": "heavypad-pool",
    },
)["id"]


def run(mode, params):
    global case
    case = mode
    queries.clear()
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
            "LOGFIRE_READ_TOKEN": "fake-read",
        },
        check=True,
        timeout=25,
    )
    state = api("flow_runs/" + rid)["state"]
    assert state["type"] == "COMPLETED", state
    assert queries and queries[0]["min_timestamp"] == "2026-08-30T00:00:00+00:00"
    for _ in range(20):
        tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        if len(tasks) == (2 if case == "retry" else 1) and all(
            t["state_type"] == "COMPLETED" for t in tasks
        ):
            break
        time.sleep(0.1)
    assert sorted(t["name"] for t in tasks if t["state_type"] == "COMPLETED") == (
        ["query_logfire", "write_days"] if case == "retry" else ["query_logfire"]
    )
    print("traffic", case, rid, flush=True)


with ThreadingHTTPServer(("127.0.0.1", 24974), Server) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run("dry", {})
    run("empty", {"config": {"dry_run": False}})
    assert not writes and not logins
    run("retry", {"config": {"dry_run": False, "days_back": 2}})
    assert len(queries) == 2 and len(logins) == 2 and len(writes) == 4 and writes[:2] == writes[2:]
    assert [w["rkey"] for w in writes[:2]] == ["2026-08-31", "2026-09-01"]
    assert writes[0]["record"]["hours"] == [0] * 23 + [7]
    assert writes[1]["record"]["byClient"] == {"bot": 2, "unknown": 4}
    assert writes[1]["record"]["byStatus"] == {"5xx": 2, "unknown": 4}
    assert writes[1]["record"]["total"] == 6
    # Frozen output of mps.bufo_traffic.rollup for the rows above.
    assert [w["record"] for w in writes[:2]] == [
        {
            "$type": "com.find-bufo.traffic",
            "day": "2026-08-31",
            "total": 7,
            "hours": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7],
            "byRoute": {"/e/{name}": 7},
            "byStatus": {"2xx": 7},
            "byClient": {"unknown": 7},
            "generatedAt": "2026-09-01T00:30:00Z",
        },
        {
            "$type": "com.find-bufo.traffic",
            "day": "2026-09-01",
            "total": 6,
            "hours": [6, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            "byRoute": {"unmatched": 4, "/api/search": 2},
            "byStatus": {"5xx": 2, "unknown": 4},
            "byClient": {"unknown": 4, "bot": 2},
            "generatedAt": "2026-09-01T00:30:00Z",
        },
    ]
    artifacts = api("artifacts/filter", {"artifacts": {"key": {"any_": ["bufo-traffic"]}}})
    assert len(artifacts) == 2
    for a in artifacts:
        assert a["type"] == "table" and json.loads(a["data"]) == [
            {"day": "2026-08-31", "requests": 7, "search": 0, "images (/e/)": 7, "5xx": 0},
            {"day": "2026-09-01", "requests": 6, "search": 2, "images (/e/)": 0, "5xx": 2},
        ]
    server.shutdown()
