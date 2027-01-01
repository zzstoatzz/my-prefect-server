"""Local inventory, mirror script, JPEG and PDS. No production publishing."""

import json
import resource
import subprocess
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from verify import api

root = Path.cwd() / "mock-evergreen"
root.mkdir()
scripts = root / "scripts"
scripts.mkdir()
(scripts / "build-streams.py").write_text("""
import json, os, sys
from pathlib import Path
def mirror(inv, root):
    assert inv == [{"name":"test"}]
    mode = (Path.home()/"mode").read_text()
    return {"repos":2,"failed":["a","b"] if mode=="empty" else ["a"]}
if __name__=="__main__":
    Path(sys.argv[-1]).write_text(json.dumps(dict(projects=[1],contentHash="a"*64,generatedAt="2026-11-01T00:00:00Z")))
    print("built")
""")
(scripts / "render-og.py").write_text("raise AssertionError('fixture renderer only')")
with tarfile.open(root / "scripts.tar", "w") as archive:
    archive.add(scripts, arcname="scripts")
for name, command in {
    "git": """test "$3" = archive
test "$5" = 8c923dd50b618b8fad3b98a0eb2fd3435c2aae76
cp "$HOME/scripts.tar" "${4#--output=}"
""",
    "uv": """test "$2" = --offline
if test "$4" = --python; then
    test "$5" = 3.14
    shift 6
    exec /usr/bin/python3 "$@"
fi
test "$9" = --url
test "${10}" = 'http://127.0.0.1:24974/og/?v=aaaaaaaaaaaa'
printf 'jpeg' > "${12}"
""",
}.items():
    path = root / name
    path.write_text('#!/bin/sh\nset -eu\ntest -z "${PREFECT_API_AUTH_STRING:-}"\n' + command)
    path.chmod(0o700)

did = "did:plc:xbtmt2zjwlrfegqvch7fboei"
writes, uploads = [], []
base = "http://127.0.0.1:24974"


class PDS(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/services.json":
            self.reply([{"name": "test"}])
        elif self.path == "/doc/" + did:
            self.reply(
                {
                    "id": did,
                    "alsoKnownAs": ["at://zzstoatzz.io"],
                    "service": [
                        {
                            "id": "#atproto_pds",
                            "type": "AtprotoPersonalDataServer",
                            "serviceEndpoint": base,
                        }
                    ],
                }
            )
        else:
            assert "getRecord" in self.path and did in self.path
            if mode == "current" or (mode == "preview" and ".timeline" in self.path):
                self.reply({"value": {"contentHash": "a" * 64}})
            else:
                self.reply({"error": "RecordNotFound"}, 400)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path.endswith("createSession"):
            assert json.loads(raw)["password"] == "fixture"
            return self.reply({"accessJwt": "fixture", "did": did})
        assert self.headers["Authorization"] == "Bearer fixture"
        if self.path.endswith("uploadBlob"):
            assert raw == b"jpeg" and self.headers["Content-Type"] == "image/jpeg"
            uploads.append(raw)
            return self.reply(
                {
                    "blob": {
                        "$type": "blob",
                        "mimeType": "image/jpeg",
                        "size": 4,
                        "ref": {"$link": "cid"},
                    }
                }
            )
        assert self.path.endswith("putRecord")
        body = json.loads(raw)
        assert body["rkey"] == "self" and body["repo"] == did
        assert body["collection"] == body["record"]["$type"]
        writes.append(body["record"])
        self.reply({"uri": "at://test"}, 503 if mode == "reject" else 200)


name = "evergreen-timeline"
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
env = {
    "PATH": f"{root}:/usr/bin:/bin",
    "HOME": str(root),
    "BLOOD_POOL": "heavypad-pool",
    "BLOOD_API_PORT": "24970",
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "PREFECT_API_AUTH_STRING": "offline",
}
with ThreadingHTTPServer(("127.0.0.1", 24974), PDS) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for mode, expected, count, blobs in [
        ("current", "COMPLETED", 0, 0),
        ("empty", "FAILED", 0, 0),
        ("reject", "FAILED", 4, 0),
        ("preview", "COMPLETED", 1, 1),
        ("both", "COMPLETED", 2, 1),
    ]:
        (root / "mode").write_text(mode)
        writes.clear()
        uploads.clear()
        rid = api(f"deployments/{dep}/create_flow_run", {})["id"]
        api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
        subprocess.run(["./fake", "run", rid], env=env, timeout=15, check=True)
        run = api("flow_runs/" + rid)
        assert run["state_type"] == expected, (mode, run["state"], writes)
        assert (len(writes), len(uploads)) == (count, blobs), (mode, writes)
        if blobs:
            assert writes[-1]["image"]["ref"] == {"$link": "cid"}
            assert writes[-1]["width"] == 2400 and writes[-1]["height"] == 1260
        tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
        assert len(tasks) == {"empty": 2, "reject": 4}.get(mode, 5)
        print(name, mode, expected, len(tasks))
    server.shutdown()
print("timeline largest child KiB", resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
