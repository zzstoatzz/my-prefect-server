"""Exercise billing, overlapping retries and publication against disposable Zig."""

import hashlib
import json
import os
import resource
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from verify import api

did = "did:plc:xbtmt2zjwlrfegqvch7fboei"
origin = "http://127.0.0.1:24974"
writes = []
queries = []
mode = ""
guest = {"cpu_kind": "shared", "cpus": 1, "memory_mb": 1024}
inventory = [
    {
        "name": "test",
        "resources": [{"provider": "neon"}],
        "costKeys": [
            "fly:a",
            "fly:gone",
            "hetzner:web",
            "cloudflare:plyr.fm",
            "cloudflare:b",
            "voyage:find-bufo",
            "anthropic:coral",
        ],
    }
]


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        url = urlsplit(self.path)
        p = url.path
        queries.append(p)
        if p == "/doc/" + did:
            return self.send(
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
        if p == "/v1/apps":
            return self.send({"apps": [{"name": "a"}]})
        if p == "/v1/apps/a/machines":
            return self.send([{"id": "alive", "state": "started", "config": {"guest": guest}}])
        if p == "/v1/apps/a/volumes":
            return self.send([{"id": "vol-1", "state": "waiting_for_detach"}])
        if p == "/v1/apps/a/volumes/vol-1":
            return self.send({"id": "vol-1", "size_gb": 1})
        if p.endswith("/snapshots"):
            return self.send([{"size": 11000000000}])
        if p.startswith("/prometheus/"):
            assert self.headers["Authorization"] == "FlyV1 test-token"
            q = parse_qs(url.query)["query"][0]
            metric = {"instance": "alive"}
            count = "2016"
            if "fly_instance_info" in q:
                assert "[43200s]" in q
                metric = {
                    "instance": "deleted",
                    "app": "gone",
                    "region": "iad",
                    "cpu_count": "1",
                    "cpu_kind": "shared",
                    "memory_mb": "1024",
                }
                count = "2880"
            return self.send(
                {
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [{"metric": metric, "value": [0, count]}],
                    },
                }
            )
        if p.endswith("/r2/buckets"):
            return self.send({"result": {"buckets": [{"name": "b"}]}})
        if p == "/v1/servers":
            return self.send(
                {
                    "servers": [
                        {
                            "id": 1,
                            "name": "web",
                            "server_type": {"prices": [{"price_monthly": {"gross": "4.25"}}]},
                        }
                    ]
                }
            )
        if p in ("/v1/volumes", "/v1/images", "/v1/primary_ips"):
            return self.send({p.split("/")[-1]: []})
        if p.endswith("/organizations"):
            return self.send({"organizations": [{"name": "test"}]})
        if p == "/stats":
            return self.send(
                {
                    "usage_since_ms": 1798761600000,
                    "curator_llm": {"usd_since_start": 0.1},
                    "jev": {"usd_since_start": 0},
                }
            )
        if p == "/api/v1/key":
            if mode == "failed" or (mode == "retry" and queries.count(p) == 1):
                return self.send({}, 503)
            return self.send({"data": {"usage_monthly": "1.005"}})
        if p == "/services.json":
            return self.send(inventory)
        self.send({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        queries.append(self.path)
        if self.path == "/client/v4/graphql":
            return self.send(
                {
                    "data": {
                        "viewer": {
                            "accounts": [
                                {
                                    "r2StorageAdaptiveGroups": [
                                        {
                                            "dimensions": {"bucketName": "b"},
                                            "max": {"payloadSize": 12000000000},
                                        }
                                    ]
                                }
                            ]
                        }
                    }
                }
            )
        if self.path == "/v2/query":
            assert body["limit"] == 100 and "embedding.generate" in body["sql"]
            return self.send(
                {
                    "data": [
                        {
                            "day": "2027-01-01T00:00:00Z",
                            "spans": 10,
                            "calls": 2,
                            "text_tokens": 1000000,
                            "image_pixels": 0,
                            "unmetered": 0,
                        }
                    ]
                }
            )
        if self.path.endswith(".createSession"):
            assert body["password"] == "fixture"
            return self.send({"did": did, "accessJwt": "local"})
        assert self.path.endswith(".putRecord") and self.headers["Authorization"] == "Bearer local"
        assert body["repo"] == did and body["rkey"] == "2027-01-01"
        assert body["collection"] == "io.zzstoatzz.cost.snapshot"
        writes.append(body["record"])
        self.send({"uri": "at://" + did + "/" + body["collection"] + "/" + body["rkey"]})


name = "costs"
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


def run(case):
    global mode
    mode = case
    queries.clear()
    params = {} if case == "dry" else {"config": {"dry_run": False}}
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    result = subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.getcwd(),
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
            "BLOOD_POOL": "heavypad-pool",
            "BLOOD_API_PORT": "24970",
            "HCLOUD_TOKEN": "fixture",
        },
        timeout=45,
        check=False,
    )
    state = api("flow_runs/" + rid)["state"]
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    print(
        "costs",
        case,
        rid,
        state["name"],
        f"{cpu:.3f} child CPU seconds including rclone",
        flush=True,
    )
    assert state["name"] == ("Failed" if case == "failed" else "Incomplete"), state
    assert result.returncode == 0 or case == "failed"
    assert queries.count("/api/v1/key") == {"dry": 1, "failed": 4, "retry": 2}[case]
    assert queries.count("/v2/query") == 1
    assert queries.count("/services.json") == int(case != "failed")
    for _ in range(30):
        tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        if len(tasks) == 8 + int(case == "retry") and all(
            t["state_type"] in ("COMPLETED", "FAILED") for t in tasks
        ):
            break
        time.sleep(0.1)
    assert sorted(t["name"] for t in tasks) == ["collect_connector"] * 8 + ["write_snapshot"] * int(
        case == "retry"
    ), [(t["name"], t["state_type"]) for t in tasks]
    assert sum(t["state_type"] == "FAILED" for t in tasks) == int(case == "failed")


with ThreadingHTTPServer(("127.0.0.1", 24974), Server) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run("dry")
    original = {p: p.stat().st_mtime_ns for p in Path("archive").rglob("*.json")}
    assert len(original) == 2, original
    for p in original:
        assert p.stem == hashlib.sha256(p.read_bytes()).hexdigest()
    run("failed")
    assert not writes
    run("retry")
    assert original == {p: p.stat().st_mtime_ns for p in Path("archive").rglob("*.json")}
    assert len(writes) == 1
    record = writes[0]
    assert record["total"] == sum([592, 15, 8, 10, 3, 100, 500, 425, 599, 600, 600, 100, 12]), (
        record
    )
    assert sum(row["amount"] for row in record["byProject"]) == record["total"]
    assert {row["key"]: row["amount"] for row in record["byProvider"]} == {
        "fly": 625,
        "cloudflare": 603,
        "hetzner": 425,
        "turso": 1199,
        "anthropic": 600,
        "openrouter": 100,
        "voyage": 12,
    }
    assert {
        row["service"] for row in record["lineItems"] if row.get("basis") == "month_to_date"
    } == {
        "gone:ad-hoc-compute",
        "deepseek:api-key",
        "find-bufo:embeddings",
    }
    assert record["periodStart"].startswith("2026-12-02T12:00:00")
    assert record["periodEnd"].startswith("2027-01-01T12:00:00")
    assert any("neon:" in issue for issue in record["coverageIssues"])
    artifacts = api("artifacts/filter", {"artifacts": {"key": {"any_": ["cost-snapshot"]}}})
    assert len(artifacts) == 2
    assert all(len(json.loads(a["data"])) == 13 for a in artifacts)
    server.shutdown()
