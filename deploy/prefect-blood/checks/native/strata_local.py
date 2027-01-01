"""Disposable Zig and real scratch SQLite. Never open a host database."""

import fcntl
import gzip
import json
import os
import resource
import sqlite3
import struct
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import zstandard
from verify import api

sys.path.insert(0, str(Path.cwd() / "adapters"))
from mps.strata_snapshot import connect

root = Path.cwd() / "strata"
root.mkdir()
db = root / "checkpoint.sqlite"
assert not db.exists()
pool = "heavypad-background-pool"
name = "strata-hourly"
flow = api("flows/", {"name": "ingest-segment-collections"})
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


seed = root / "seed"
connect(seed).close()
calls = []
retry = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, data):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):
        global retry
        assert self.headers["Authorization"] == "Bearer write"
        body = self.rfile.read(int(self.headers["Content-Length"]))
        calls.append(self.path)
        if self.path == "/snapshot/checkpoint":
            assert gzip.decompress(body).startswith(b"SQLite")
        if self.path == "/snapshot/manifest" and retry:
            retry = False
            return self.respond(500, b"")
        self.respond(200, b"{}")

    def do_GET(self):
        if self.path == "/snapshot/checkpoint":
            assert self.headers["Authorization"] == "Bearer write"
            calls.append("restore")
            return self.respond(200, gzip.compress(seed.read_bytes()))
        assert self.headers["Authorization"] == "Bearer read"
        if "listSegments" in self.path:
            calls.append("list")
            return self.respond(
                200,
                json.dumps(
                    {
                        "segments": [
                            {
                                "index": 5,
                                "name": "seg",
                                "sizeBytes": 1024,
                                "checksum": "0000000000000001",
                                "eventCount": 8,
                                "blockCount": 1,
                                "minSeq": 1,
                                "maxSeq": 8,
                                "minWitnessedAt": 100,
                                "maxWitnessedAt": 200,
                            }
                        ]
                    }
                ).encode(),
            )
        assert "getSegment" in self.path
        byte_range = self.headers["Range"]
        calls.append(byte_range)
        if byte_range == "bytes=0-255":
            raw = bytearray(256)
            struct.pack_into("<4sQHII", raw, 0, b"jss0", 1, 1, 1, 8)
            struct.pack_into("<Q", raw, 82, 800)
            return self.respond(206, raw)
        assert byte_range == "bytes=800-"
        data = struct.pack("<BI", 13, 8) + b"fm.teal.track"
        self.respond(
            206,
            struct.pack("<IIII", 1, 1, 0, len(data)) + zstandard.ZstdCompressor().compress(data),
        )


def trial(params, expected):
    calls.clear()
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(["./fake", "run", rid], env=env, check=True, timeout=30)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    state = api("flow_runs/" + rid)["state"]
    print(
        name,
        params,
        state["name"],
        state["message"],
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        after.ru_maxrss,
        calls,
    )
    assert state["name"] == expected
    if expected == "Completed":
        assert any(
            a["key"] == "strata" and a["flow_run_id"] == rid for a in api("artifacts/filter", {})
        )


with ThreadingHTTPServer(("127.0.0.1", 24992), Handler) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    trial({}, "Failed")
    assert calls == [] and not db.exists()
    with db.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        trial({"restore_checkpoint": True}, "Failed")
        assert calls == [] and not db.exists()
    trial({"restore_checkpoint": True}, "Completed")
    assert calls[:4] == ["restore", "list", "bytes=0-255", "bytes=800-"]
    assert calls.count("/snapshot/manifest") == 2
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT nsid,count FROM segment_collections").fetchall() == [
            ("fm.teal.track", 8)
        ]
    trial({"restore_checkpoint": True, "max_segments": 0}, "Completed")
    assert calls == ["list"]
    server.shutdown()
