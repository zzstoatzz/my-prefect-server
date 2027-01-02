"""Replay a round with graph, feed, posting, and object-store failures."""

import gzip
import hashlib
import json
import os
import random
import resource
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from verify import api

dave = "did:plc:hovt6k22s64dq63jjmoyibk3"
actor = "did:plc:actor"
excluded = "did:plc:excluded"
winner = "at://" + actor + "/app.bsky.feed.post/winner"
deleted = "at://" + actor + "/app.bsky.feed.post/gone"
stamp = "2027-01-01T11:00:00Z"
writes = []
pages = []
mode = ""


class Fixture(ThreadingHTTPServer):
    request_queue_size = 100


actors = [f"did:plc:test{i:04d}" for i in range(781)]
ports = set()
lock = threading.Lock()
active = peak = 0
feeds = set()
# Identical text in every post compresses unrealistically well. Vary the
# text deterministically so the decoder also has to do meaningful work.
rng = random.Random(73)
texts = [rng.randbytes(420).hex()[:512] for _ in range(60)]
feed_sizes = []
refilled = threading.Condition(lock)
stalled = threading.Event()


class Server(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def send(self, data, status=200):
        payload = json.dumps(data).encode()
        # Keep the other endpoints on identity to exercise mixed responses.
        feed = mode == "scale" and status == 200 and "feed" in data
        if feed:
            encoded = gzip.compress(payload, compresslevel=4, mtime=0)
            negotiated = self.headers.get_all("Accept-Encoding", []) == ["gzip"]
            raw_bytes = len(payload)
            if negotiated:
                payload = encoded
            with lock:
                feed_sizes.append((raw_bytes, len(payload)))
        self.send_response(status)
        if feed and negotiated:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        global active, peak
        url = urlsplit(self.path)
        method = url.path.split(".")[-1]
        params = parse_qs(url.query)
        assert "bisk-snapshot (zzstoatzz.io)" in self.headers.get_all("User-Agent", [])
        if method == "resolveMiniDoc":
            return self.send({"pds": "http://127.0.0.1:24976"})
        if method == "getBacklinks":
            pages.append(params.get("cursor", [""])[0])
            if not pages[-1]:
                return self.send({"records": [{"did": actor}], "cursor": "a+b="})
            assert pages[-1] == "a+b="
            if mode == "failed" or len(pages) == 2:
                return self.send({}, 502)
            extra = actors if mode == "scale" else []
            return self.send({"records": [{"did": d} for d in [excluded, *extra]]})
        if method == "listRecords":
            if params["repo"] == [dave]:
                return self.send({"records": [{"value": {"subject": actor}}]})
            return self.send(
                {
                    "records": [
                        {
                            "value": {
                                "text": "New Top Chicken got 1,234 likes",
                                "createdAt": stamp,
                                "embed": {"record": {"uri": uri}},
                            }
                        }
                        for uri in (winner, deleted)
                    ]
                }
            )
        if method == "getProfiles":
            return self.send(
                {
                    "profiles": [
                        {
                            "did": did,
                            "handle": did.split(":")[-1],
                            "followersCount": 10000 if did == excluded else 9999,
                        }
                        for did in params["actors"]
                    ]
                }
            )
        if method == "getAuthorFeed":
            if mode == "scale" and params["actor"][0] in actors:
                did = params["actor"][0]
                with lock:
                    ports.add(self.client_address[1])
                    feeds.add(did)
                    refilled.notify_all()
                    active += 1
                    peak = max(peak, active)
                try:
                    # Hold a straggler every 40 inputs until a later feed starts.
                    index = int(did[-4:])
                    if index % 40 == 0 and index + 40 < len(actors) and not stalled.is_set():
                        with refilled:
                            if not refilled.wait_for(lambda: len(feeds) > index + 40, timeout=3):
                                stalled.set()
                    time.sleep(0.02)
                    post = {
                        "uri": f"at://{did}/post/a",
                        "author": {"did": did},
                        "record": {"createdAt": stamp, "text": "x" * 512},
                        "likeCount": 1,
                    }
                    # Nested fields dominate allocations when materializing a whole feed.
                    post["author"].update(
                        handle="fixture.test", viewer={"followedBy": did}, labels=[]
                    )
                    post["record"].update(
                        langs=["en"],
                        facets=[
                            {
                                "index": {"byteStart": 0, "byteEnd": 5},
                                "features": [{"uri": "z" * 110}],
                            }
                        ],
                    )
                    post["embed"] = {
                        "images": [
                            {
                                "thumb": "x" * 200,
                                "fullsize": "y" * 180,
                                "alt": "alt text",
                                "aspectRatio": {"width": 400, "height": 300},
                            }
                        ]
                        * 3
                    }
                    post["viewer"] = {"like": True, "pinned": False}
                    items = []
                    for i, text in enumerate(texts):
                        row = {**post, "likeCount": int(i == 0)}
                        row["record"] = {**post["record"], "text": text}
                        items.append({"post": row})
                    return self.send({"feed": items})
                finally:
                    with lock:
                        active -= 1
            if params["actor"] == [dave]:
                return self.send({}, 503)
            assert params["actor"] == [actor]
            assert params["filter"] == ["posts_no_replies"] and params["limit"] == ["60"]
            return self.send(
                {
                    "feed": [
                        {
                            "post": {
                                "uri": winner,
                                "author": {"did": actor},
                                "record": {"createdAt": stamp},
                                "likeCount": 3,
                            }
                        }
                    ]
                }
            )
        if method == "getPosts":
            assert params["uris"] == [winner, deleted]
            return self.send(
                {
                    "posts": [
                        {
                            "uri": winner,
                            "author": {"avatar": "fallback"},
                            "record": {"createdAt": stamp},
                        }
                    ]
                }
            )
        self.send({}, 404)

    def do_PUT(self):
        assert urlsplit(self.path).path == "/bisk/bisk.json"
        assert self.headers["Content-Type"] == "application/json"
        assert self.headers["Cache-Control"] == "public, max-age=60"
        assert "Credential=test/" in self.headers["Authorization"]
        data = self.rfile.read(int(self.headers["Content-Length"]))
        writes.append(data)
        if len(writes) == 1:
            return self.send({}, 403)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.send_header("ETag", '"' + hashlib.md5(data, usedforsecurity=False).hexdigest() + '"')
        self.end_headers()


name = "bisk-snapshot"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {
        "name": name,
        "entrypoint": "blood:" + name,
        "flow_id": flow["id"],
        "work_pool_name": "heavypad-pool",
    },
)["id"]


def measure(cmd, env):
    # wait4's high-water mark can include the Python fixture before exec.
    # Sample the live Blood executable instead. Only this thread starts children.
    exe = Path(cmd[0]).resolve()
    peak_kib = 0
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    deadline = time.monotonic() + 30
    with subprocess.Popen(cmd, env=env) as proc:
        root = Path(f"/proc/{proc.pid}")
        while proc.poll() is None:
            if time.monotonic() > deadline:
                proc.kill()
                raise subprocess.TimeoutExpired(cmd, 30)
            try:
                if (root / "exe").resolve() == exe:
                    for line in (root / "status").read_text().splitlines():
                        if line.startswith("VmHWM:"):
                            peak_kib = max(peak_kib, int(line.split()[1]))
            except (FileNotFoundError, ProcessLookupError):
                pass
            time.sleep(0.01)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    return proc.returncode, peak_kib, cpu


def run(case):
    global mode
    mode = case
    pages.clear()
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {}})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    code, peak_kib, cpu = measure(
        ["./fake", "run", rid],
        env={
            "HOME": os.getcwd(),
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
        },
    )
    if case == "scale":
        assert peak_kib > 0
        print(f"Bisk flow process: {peak_kib} KiB sampled peak RSS, {cpu:.3f} CPU seconds")
    state = api("flow_runs/" + rid)["state"]
    print("bisk", case, rid, state["name"], pages, len(writes), flush=True)
    assert state["type"] == ("FAILED" if case == "failed" else "COMPLETED"), state
    assert code == 0 or case == "failed"
    assert pages == ["", "a+b="] * (4 if case == "failed" else 2)
    if case == "failed":
        assert not writes
        return
    for _ in range(25):
        tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        if len(tasks) == 4 and all(t["state_type"] == "COMPLETED" for t in tasks):
            break
        time.sleep(0.1)
    by = {t["name"]: t for t in tasks}
    assert len(tasks) == 4 and all(t["state_type"] == "COMPLETED" for t in tasks)
    assert by["build_pool"]["run_count"] == by["publish"]["run_count"] == 2
    assert by["window_bisks"]["task_inputs"]["pool"][0]["id"] == by["build_pool"]["id"]
    parents = {p["id"] for p in by["publish"]["task_inputs"]["snapshot"]}
    assert parents == {by[k]["id"] for k in ("build_pool", "window_bisks", "all_time_coop")}


with Fixture(("127.0.0.1", 24976), Server) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run("failed")
    run("retry")
    assert len(writes) == 2 and writes[0] == writes[1]
    body = json.loads(writes[0])
    assert body["graceLimit"] == 10000 and body["generatedAt"].endswith("+00:00")
    assert body["pool"] == [
        {"did": d, "handle": d.split(":")[-1], "displayName": None} for d in sorted([actor, dave])
    ]
    assert body["live"] == [
        {"did": actor, "handle": "actor", "avatar": None, "uri": winner, "likes": 3}
    ]
    assert body["coop"] == [
        {
            "did": actor,
            "handle": "actor",
            "avatar": "fallback",
            "uri": winner,
            "likes": 1234,
            "postedAt": stamp,
            "crownedAt": stamp,
        }
    ]
    writes.clear()
    start = time.monotonic()
    run("scale")
    print(
        "783 authors",
        round(time.monotonic() - start, 2),
        "seconds, peak",
        peak,
        "concurrent,",
        len(ports),
        "feed sockets",
    )
    assert not stalled.is_set(), "feed requests waited for a whole batch"
    assert feeds == set(actors)
    assert 8 <= peak <= 40 and len(ports) <= 48
    assert len(writes) == 2 and writes[0] == writes[1]
    snapshot = json.loads(writes[0])
    assert len(snapshot["pool"]) == 783
    assert sorted(p["did"] for p in snapshot["live"]) == sorted([actor, *actors])
    raw, wire = map(sum, zip(*feed_sizes, strict=True))
    print(f"Feed bytes: {wire} transmitted, {raw} decoded")
    assert len(feed_sizes) == len(actors) + 1 and wire < raw // 2
    server.shutdown()
