"""Only run from run.sh against disposable Zig and the loopback-only test build."""

import json
import os
import subprocess
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen = []
mode = "success"


class Phi(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assert self.path == "/health" and "Authorization" not in self.headers
        seen.append(("health", b""))
        self.reply(503 if mode == "unhealthy" else 200, {"status": "healthy"})

    def do_POST(self):
        assert self.headers["Authorization"] == "Bearer test-token"
        assert self.path.startswith("/api/control/trigger/")
        slot = self.path.split("/")[-1]
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if body:
            assert self.headers["Content-Type"] == "application/json"
        seen.append((slot, body))
        if slot == "__prefect_validate__":
            self.reply(401 if mode == "denied" else 404, {"slots": ["curation"]})
        elif mode == "failure" or (mode == "retry" and len(seen) == 1):
            self.reply(503, {})
        else:
            self.reply(200, {"triggered": slot})


def api(path, body=None):
    req = urllib.request.Request(
        "http://127.0.0.1:24970/api/" + path,
        json.dumps(body).encode() if body is not None else None,
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.loads(response.read() or "null")


def run(dep, case, slot="curation", material="", errors=0, terminal="Completed"):
    global mode
    mode = case
    seen.clear()
    validation = case in {"validate", "denied", "missing", "unhealthy"}
    params = {"slot": slot, "material": material, "validate_only": validation}
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    path = "flow_runs/" + rid
    api(path + "/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(
        ["./fake", "run", rid],
        env={
            "HOME": os.environ["HOME"],
            "PREFECT_API_AUTH_STRING": "offline",
            "BLOOD_NATIVE_ROUTES": json.dumps({dep: "phi-curation"}),
            "BLOOD_API_PORT": "24970",
        },
        timeout=20,
        check=True,
    )
    states = [s["name"] for s in api("flow_run_states/?flow_run_id=" + rid)]
    expected = ["Scheduled", "Pending", "Running"] + ["AwaitingRetry", "Running"] * errors
    assert states == [*expected, terminal], states
    run = api(path)
    assert run["run_count"] == errors + 1 and run["empirical_policy"]["retries"] == 2
    if validation:
        requests = [("health", b"")]
        if mode != "unhealthy":
            requests.append(("__prefect_validate__", b""))
        assert seen == requests * (errors + 1), seen
    elif material:
        assert len(seen) == 1 and seen[0][0] == slot
        assert json.loads(seen[0][1]) == {"material": material}
    else:
        assert seen == [(slot, b"")] * (errors + 1), seen
    print(case, states, flush=True)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 24971), Phi) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        flow = api("flows/", {"name": "phi-trigger"})
        api("work_pools/", {"name": "heavypad-pool", "type": "process", "base_job_template": {}})
        deployment = api(
            "deployments/",
            {
                "flow_id": flow["id"],
                "name": "phi-curation",
                "entrypoint": "blood:phi-curation",
                "work_pool_name": "heavypad-pool",
                "parameters": {"slot": "curation"},
            },
        )["id"]
        run(deployment, "success")
        run(deployment, "material", "pull-review", 'text "quoted"\nnext')
        run(deployment, "validate", terminal="Validated")
        run(deployment, "retry", errors=1)
        for failure in ("failure", "denied", "unhealthy", "missing"):
            run(deployment, failure, "unknown", errors=2, terminal="Failed")
