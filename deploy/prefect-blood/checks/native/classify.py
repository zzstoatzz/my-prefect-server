"""Disposable Zig and real scratch DuckDB. Never open a host database."""

import json
import os
import resource
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
from compression import zstd
from verify import api

root = Path.cwd() / "mail"
root.mkdir()
db = root / "analytics.duckdb"
assert not db.exists()
pool = "heavypad-background-pool"
name = "classify-emails"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "work_pool_name": pool, "entrypoint": "blood:" + name},
)["id"]
env = {
    "PATH": os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "UV_CACHE_DIR": subprocess.check_output(["uv", "cache", "dir"], text=True).strip(),
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}
base = "v2/concurrency_limits/"
writer = "analytics-duckdb-writer"


def start():
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {}})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    return rid, subprocess.Popen(["./fake", "run", rid], env=env)


def finish(rid, process, expected, reason=""):
    assert process.wait(timeout=45) == 0
    state = api("flow_runs/" + rid)["state"]
    assert state["type"] == expected, state
    assert not reason or reason in state["message"], state
    print(name, expected, state["message"])


requests = []
status = 200


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        req = json.loads(zstd.decompress(payload) if payload.startswith(b"\x28\xb5") else payload)
        requests.append(req)
        answers = {
            k: {
                "type": "choice",
                "choice": "personal",
                "confidence": 0.4,
                "probabilities": {"personal": 0.4, "work": 0.3, "notification": 0.3},
            }
            for k in req["questions"]
        }
        data = {
            "model": "jev-1.13.0",
            "usage": {"input_tokens": 13, "output_tokens": 5},
            "answers": answers,
        }
        body = json.dumps(data if status == 200 else {"message": "unavailable"}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def trial(expected, calls, terminal):
    requests.clear()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    rid, proc = start()
    finish(rid, proc, expected)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(
        "child CPU",
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        "max child KiB",
        after.ru_maxrss,
        "requests",
        len(requests),
    )
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    assert "private-mail" not in json.dumps(tasks)
    batch = [t for t in tasks if t["name"] == "classify_email_batch"]
    assert len(requests) == calls
    assert [t["state"]["name"] for t in batch] == terminal, [
        (t["name"], t["state"]["name"]) for t in tasks
    ]
    if terminal and expected == "COMPLETED":
        assert all(
            Path(t["state"]["data"]["storage_key"]).resolve().is_relative_to(root) for t in batch
        )
        assert all(
            t["task_inputs"]["api_key"] == [] and len(t["task_inputs"]["batch"]) == 1 for t in batch
        )
        persist = next(t for t in tasks if t["name"] == "persist_email_classifications")
        assert sorted(p["id"] for p in persist["task_inputs"]["items"]) == sorted(
            t["id"] for t in batch
        )
    return rid


if writer not in [r["name"] for r in api(base + "filter", {})]:
    api(base, {"name": writer, "limit": 1, "active": True})
with ThreadingHTTPServer(("127.0.0.1", 24991), Handler) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with duckdb.connect(str(db)) as con:
        con.execute(
            "CREATE TABLE raw_emails(message_id VARCHAR,sender_address VARCHAR,subject VARCHAR,snippet VARCHAR)"
        )
    trial("COMPLETED", 0, [])
    with duckdb.connect(str(db)) as con:
        con.execute("INSERT INTO raw_emails VALUES ('0','sender','private-mail','snippet')")
    for code, calls in [(402, 1), (400, 4)]:
        status = code
        trial("FAILED", calls, ["Failed"])
    status = 200
    with duckdb.connect(str(db)) as con:
        con.execute(
            "INSERT INTO raw_emails SELECT range::VARCHAR, 'sender','private-mail','snippet' FROM range(1,26)"
        )
    paid = trial("COMPLETED", 2, ["Completed"] * 2)
    with duckdb.connect(str(db)) as con:
        assert con.execute("SELECT count(*) FROM raw_email_classifications").fetchone() == (26,)
        con.execute("DROP TABLE raw_email_classifications")
    trial("COMPLETED", 0, ["Cached"] * 2)
    events = [json.loads(line) for line in (root / "llm-spend.jsonl").read_text().splitlines()]
    assert len(events) == 2 and all(e["flow_run_id"] == paid for e in events)
    assert api(base + writer)["active_slots"] == 0
    server.shutdown()
