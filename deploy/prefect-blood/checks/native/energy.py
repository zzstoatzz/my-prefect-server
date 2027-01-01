"""Exercise atomic energy checkpoints against loopback PDS and metrics fixtures."""

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from verify import api

did = "did:plc:xbtmt2zjwlrfegqvch7fboei"
service = "https://stream.waow.tech"
base = "http://127.0.0.1:24974"
collection = "tech.waow.unspecced.energy"
checkpoint = Path("energy-report.json")
now = 1796014980
before = {"at": now - 3600, "start": now - 86400, "cpu_s": 100, "rss": 1e9, "stored": 0}
calls = []
writes = []
mode = ""


class Energy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200):
        text = body if isinstance(body, str) else json.dumps(body)
        self.send_response(status)
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        calls.append(self.path)
        if self.path == "/metrics":
            self.reply(
                f"""# HELP ignored
process_start_time_seconds {now - 86400}
process_cpu_seconds_total{{core="0"}} 98
process_cpu_seconds_total 460
process_resident_memory_bytes 1e9
jetstream_data_dir_free_bytes 2e12
""",
                503 if mode == "outage" else 200,
            )
        else:
            assert self.path == "/doc/" + did
            self.reply(
                {
                    "id": did,
                    "service": [
                        {
                            "id": "#atproto_pds",
                            "type": "AtprotoPersonalDataServer",
                            "serviceEndpoint": base,
                        }
                    ],
                }
            )

    def do_POST(self):
        calls.append(self.path)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.headers["Content-Type"] == "application/json"
        if self.path == "/xrpc/com.atproto.server.createSession":
            assert body == {"identifier": did, "password": "local-test"}
            self.reply({"accessJwt": "local-jwt", "did": did})
        else:
            assert self.path == "/xrpc/com.atproto.repo.putRecord"
            assert self.headers["Authorization"] == "Bearer local-jwt"
            writes.append(body)
            self.reply({"uri": "at://test"}, 403 if mode == "reject" else 200)


name = "energy-report"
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


def run(case, expected):
    global mode
    mode = case
    calls.clear()
    rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
        },
        check=True,
        timeout=15,
    )
    state = api("flow_runs/" + rid)["state"]
    assert state["type"] == expected, state
    print("energy", case, expected, flush=True)


with ThreadingHTTPServer(("127.0.0.1", 24974), Energy) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run("first", "COMPLETED")
    assert calls == ["/metrics"] and json.loads(checkpoint.read_text())[service]["at"] == now
    original = json.dumps({service: before, "other": {"kept": True}})
    checkpoint.write_text(original)
    for case in ["outage", "reject"]:
        run(case, "FAILED")
        assert checkpoint.read_text() == original
    run("publish", "COMPLETED")
    assert len(writes) == 2 and writes[0] == writes[1]
    expected = {
        "$type": collection,
        "service": service,
        "role": "jetstream",
        "hour": "2026-11-30T04:00:00Z",
        "joules": 6811,
        "seconds": 3600,
        "basis": "model",
        "parts": {"cpu": 1080, "memory": 1411, "storage": 4320},
        "software": "stream",
        "method": "https://tangled.org/zat.dev/zds/blob/main/docs/energy.md",
        "createdAt": "2026-11-30T05:03:00Z",
        "location": {"latitude": "60.2", "longitude": "24.9"},
    }
    assert writes[0] == {
        "repo": did,
        "collection": collection,
        "rkey": "2026-11-30T04~stream.waow.tech",
        "record": expected,
    }, writes
    saved = json.loads(checkpoint.read_text())
    assert saved[service]["at"] == now and saved["other"] == {"kept": True}
    run("repeat", "COMPLETED")
    assert calls == ["/metrics"] and len(writes) == 2
    server.shutdown()
