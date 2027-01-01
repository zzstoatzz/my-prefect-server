"""Disposable Zig and real scratch DuckDB. Never open a host database."""

import json
import os
import resource
import socketserver
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

import duckdb
from verify import api

root = Path.cwd() / "sweep"
root.mkdir()
db = root / "analytics.duckdb"
assert not db.exists()
pool = "heavypad-background-pool"
name = "email-sweep"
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


INBOX = {
    11: b"From: Shop <noreply@shop.example>\r\nMessage-ID: <a@x>\r\n\r\n",
    12: b"From: Alice <alice@example.com>\r\nMessage-ID: <b@x>\r\n\r\n",
    13: b"From: News <hi@list.example>\r\nList-ID: <l.example>\r\nMessage-ID: <c@x>\r\n\r\n",
    14: b"From: Bob <bob@example.com>\r\nList-ID: <l.example>\r\nMessage-ID: <d@x>\r\n\r\n",
}
SENT = b"To: Bob <bob@example.com>\r\n\r\n"


@contextmanager
def bridge():
    commands, state = [], {"box": None, "inbox": dict(INBOX)}

    class Handler(socketserver.StreamRequestHandler):
        def send(self, data: bytes):
            self.wfile.write(data)

        def handle(self):
            self.send(b"* OK test bridge\r\n")
            while line := self.rfile.readline():
                text = line.decode().strip()
                commands.append(text)
                tag, command, *args = text.split()
                if command == "CAPABILITY":
                    self.send(b"* CAPABILITY IMAP4rev1 MOVE\r\n")
                elif command in ("EXAMINE", "SELECT"):
                    state["box"] = args[0].strip('"')
                    self.send(b"* 4 EXISTS\r\n* OK [UIDVALIDITY 42] stable\r\n")
                elif command == "UID" and args[0] == "SEARCH":
                    box = state["inbox"] if state["box"] == "INBOX" else {1: SENT}
                    if args[1] == "UID":
                        wanted = {int(u) for u in args[2].split(",")}
                        box = {u: v for u, v in box.items() if u in wanted}
                    self.send(b"* SEARCH " + " ".join(map(str, box)).encode() + b"\r\n")
                elif command == "UID" and args[0] == "FETCH":
                    box = state["inbox"] if state["box"] == "INBOX" else {1: SENT}
                    for uid in map(int, args[1].split(",")):
                        raw = box[uid]
                        self.send(
                            f'* {uid} FETCH (UID {uid} FLAGS () INTERNALDATE "01-Oct-2026 10:00:00 +0000" '
                            f"BODY[HEADER] {{{len(raw)}}}\r\n".encode()
                            + raw
                            + b")\r\n"
                        )
                elif command == "UID" and args[0] == "MOVE":
                    for uid in map(int, args[1].split(",")):
                        state["inbox"].pop(uid)
                elif command == "LOGOUT":
                    self.send(b"* BYE done\r\n" + f"{tag} OK logout\r\n".encode())
                    break
                elif command != "LOGIN":
                    self.send(f"{tag} BAD unexpected\r\n".encode())
                    continue
                self.send(f"{tag} OK done\r\n".encode())

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        Path("sweep-port").write_text(str(server.server_address[1]))
        yield commands, state
        server.shutdown()
        thread.join()


def trial(params):
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(["./fake", "run", rid], env=env, check=True, timeout=20)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    state = api("flow_runs/" + rid)["state"]
    print(
        name,
        params,
        state["name"],
        state["message"],
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        after.ru_maxrss,
    )
    assert state["name"] == "Completed"
    tasks = {t["name"]: t for t in api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})}
    assert tasks["sweep"]["task_inputs"]["categories"][0]["id"] == tasks["load_categories"]["id"]
    assert "<a@x>" not in json.dumps(tasks)


with bridge() as (commands, state):
    trial({"dry_run": True})
    assert not any(" MOVE " in c or " SELECT " in c for c in commands)
    assert len(state["inbox"]) == 4
    with duckdb.connect(str(db)) as con:
        con.execute(
            "CREATE TABLE raw_email_classifications AS SELECT '<b@x>' AS message_id,'promotional' AS category,0.9 AS confidence"
        )
    trial({"min_age_days": 999999999})
    assert len(state["inbox"]) == 4
    trial({})
    assert sorted(state["inbox"]) == [14]
    assert any(c.endswith('UID MOVE 11,12,13 "Archive"') for c in commands)
    trial({})
    assert len([c for c in commands if " MOVE " in c]) == 1
