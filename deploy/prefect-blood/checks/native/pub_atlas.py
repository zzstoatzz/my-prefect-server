"""Simulate the Pages CLI and a changing live map. Never run a real deploy."""

import json
import sqlite3
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from verify import api

home = Path.cwd() / "map-home"
tools = home / "bin"
tools.mkdir(parents=True)
history = home / "prefect-analytics/pub-search-atlas/history.sqlite3"
history.parent.mkdir(parents=True)
with sqlite3.connect(history) as db:
    db.execute(
        "CREATE TABLE snapshots(id,atlas_generated_at,summary_generated_at,status,archived_at)"
    )
    db.execute("INSERT INTO snapshots VALUES ('correct','map','old','ready',1)")
    db.execute("INSERT INTO snapshots VALUES ('wrong','map','new','ready',2)")


def tool(name, script):
    path = tools / name
    path.write_text('#!/bin/sh\nset -eu\nmode=$(cat "$HOME/mode")\n' + script)
    path.chmod(0o700)


tool(
    "git",
    """
test "$4" = /nonexistent/atlas
test -z "${PREFECT_API_AUTH_STRING:-}${CLOUDFLARE_API_TOKEN:-}"
mkdir -p "$5/site"
test ! -e "$5/stale"
if [ ! -e "$HOME/cloned" ]; then touch "$HOME/cloned" "$5/stale"; exit 1; fi
""",
)
tool(
    "uv",
    """
test -z "${UV_PYTHON:-}${PREFECT_API_AUTH_STRING:-}${CLOUDFLARE_API_TOKEN:-}"
case "$*" in
  *build-atlas*)
    test "$OMP_NUM_THREADS" = 1
    test "$TURBOPUFFER_API_KEY" = tpuf-token
    test "$PREFECT_LOCAL_STORAGE_PATH" = "$HOME/prefect-analytics/storage"
    truncate -s 30000000 "$5" ;;
  *atlas_summaries.py*)
    test "$OPENAI_API_KEY" = pub-search-atlas-openai-api-key
    if [ "$mode" = degraded ]; then exit 2; fi
    mark=snapshot
    if [ "$mode" = empty ]; then mark=""; fi
    printf '{"atlasGeneratedAt":"map","status":"ready","evidenceWatermark":"%s"}' "$mark" | gzip >site/atlas-summaries.json.gz ;;
  *build-facts*)
    if [ "$mode" = degraded ]; then exit 3; fi
    echo '{}' >site/facts.json ;;
  *restore*)
    test "$7" = correct
    echo old >site/atlas.json.gz ;;
  *save*)
    test -s "$7"
    if [ "$mode" = archive-fail ]; then exit 4; fi
    truncate -s 26214400 site/atlas-view.json.gz
    if [ "$mode" = oversized ]; then truncate -s 26214401 site/atlas-view.json.gz; fi
    touch "$HOME/archived"
    echo archived ;;
  *) exit 9 ;;
esac
""",
)
tool(
    "npm",
    """
test -f "$HOME/archived"
test ! -e atlas.json.gz
test -z "${CLOUDFLARE_API_TOKEN:-}"
""",
)
tool(
    "node",
    """
case "$1" in
 --version) echo v22.22.2 ;;
 *workbox) touch service-worker ;;
 *wrangler)
    test "$CLOUDFLARE_API_TOKEN" = cloudflare-api-token
    test -f service-worker
    test ! -e atlas.json.gz
    test "$3" = deploy
    echo attempt >> "$HOME/uploads"
    if [ "$mode" != noop ]; then echo 'Deployment complete https://example.invalid'; fi ;;
 *) exit 11 ;;
esac
""",
)


class Live(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert "pub-search-atlas" in self.headers.get_all("User-Agent")[-1]
        global reads
        if self.path == "/atlas-summaries-lite.json":
            reads += 1
        summary = "new" if mode == "changed" and reads > 1 else "old"
        data = json.dumps({"atlasGeneratedAt": "map", "generatedAt": summary}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = HTTPServer(("127.0.0.1", 24976), Live)
threading.Thread(target=server.serve_forever, daemon=True).start()
name = "pub-search-atlas"
pool = "heavypad-build-pool"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "entrypoint": "blood:" + name, "work_pool_name": pool},
)["id"]
env = {
    "HOME": str(home),
    "TMPDIR": str(home),
    "PATH": f"{tools}:/usr/bin:/bin",
    "UV_PYTHON": "invalid",
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}
for mode in [
    "fresh",
    "degraded",
    "restore",
    "empty",
    "changed",
    "oversized",
    "archive-fail",
    "noop",
]:
    reads = 0
    (home / "mode").write_text(mode)
    (home / "archived").unlink(missing_ok=True)
    (home / "uploads").write_text("")
    reuse = mode in {"restore", "empty", "changed"}
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {"reuse_published_map": reuse}})[
        "id"
    ]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(["./fake", "run", rid], env=env, timeout=20, check=True)
    saved = api("flow_runs/" + rid)
    success = mode in {"fresh", "degraded", "restore"}
    assert saved["state_type"] == ("COMPLETED" if success else "FAILED"), (mode, saved["state"])
    assert len((home / "uploads").read_text().splitlines()) == (
        1 if success else 3 if mode == "noop" else 0
    )
    assert not list(home.glob("atlas-*"))
    assert (home / "archived").exists() == (success or mode in {"oversized", "noop"})
    if reuse:
        assert reads == (1 if mode == "empty" else 2)
    print("pub-search-atlas", mode, rid)
server.shutdown()
# Re-register while paused on the real Zig API and check the resulting hold.
policy = {
    "name": name,
    "paused": True,
    "parameters": {},
    "tags": [],
    "schedules": [{"active": True, "schedule": {"cron": "0 */6 * * *"}}],
}
api("deployments/" + dep + "/pause_deployment", {})
subprocess.run(["./fake", "register", "abcdef12", json.dumps(policy)], env=env, check=True)
assert api("deployments/" + dep)["paused"] is True
