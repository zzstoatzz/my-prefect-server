"""Replay a round with graph, feed, posting, and object-store failures."""

import hashlib
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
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
            return self.send({"records": [{"did": excluded}]})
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


def run(case):
    global mode
    mode = case
    pages.clear()
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {}})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    result = subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.getcwd(),
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
        },
        timeout=30,
        check=False,
    )
    state = api("flow_runs/" + rid)["state"]
    print("bisk", case, rid, state["name"], pages, len(writes), flush=True)
    assert state["type"] == ("FAILED" if case == "failed" else "COMPLETED"), state
    assert result.returncode == 0 or case == "failed"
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


with ThreadingHTTPServer(("127.0.0.1", 24976), Server) as server:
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
    server.shutdown()
