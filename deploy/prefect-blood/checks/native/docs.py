"""Run the real adapter under fake sources and a local in-memory SDK."""

import json
import subprocess
from pathlib import Path

from verify import api

root = Path.cwd() / "mock-docs"
root.mkdir()
uv = root / "uv"
uv.write_text("""#!/bin/sh
set -eu
test -z "${PREFECT_API_AUTH_STRING:-}"
test "$1" = run
for last; do :; done
exec /usr/bin/python3 -I "$HOME/fixture.py" "$last"
""")
uv.chmod(0o700)
(root / "fixture.py").write_text("""
import sys, runpy, os, types, pathlib
home = pathlib.Path(os.environ['HOME'])
mode = (home / 'mode').read_text()

def log(s):
    with (home / 'ops').open('a') as f: print(s,file=f)

from dataclasses import dataclass
@dataclass
class Source:
    name: str
    repo: str = ""
    url_for: object = None
    def head(self): return 'version'
    def load(self):
        if self.name=='did:plc':
            assert self.repo=='https://github.com/did-method-plc/plc-spec.git'
            assert self.url_for(pathlib.PurePosixPath("plc.md")).endswith("/plc-spec/blob/main/plc.md")
            assert self.url_for(pathlib.PurePosixPath("README.md")) is None
        log('load')
        return ([] if mode=='empty' and self.name=='did:plc' else [self.name]), 'version'

class Client:
    def __init__(self,api_key,region):
        assert api_key == 'fixture' and region=='api'
        self.failed = False
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    def namespace(self,ns):
        assert ns == 'fixture'
        return self
    async def query(self,filters,**kwargs):
        log('check')
        return types.SimpleNamespace(rows=mode=='current' and filters[1][1][1]=='Eq')
    async def write(self,**kwargs):
        if 'delete_by_filter' in kwargs:
            assert kwargs['delete_by_filter']==('run_id','NotEq',self.run)
            log('prune')
            return types.SimpleNamespace(rows_affected=1)
        rows=kwargs['upsert_rows']
        assert 0<len(rows)<=200
        assert kwargs['schema']['text']['embed']['model']=='voyage/voyage-4'
        self.run = rows[0]['run_id']
        assert all(r['run_id']==self.run for r in rows)
        log('write')
        if mode=='partial': return types.SimpleNamespace(rows_affected=1)
        if mode=='retry' and not self.failed:
            self.failed=True
            raise OSError('transient')
        return types.SimpleNamespace(rows_affected=len(rows))

async def manifest(client, name, sources):
    log('manifest')
    if mode=='manifest-error': raise OSError('manifest')
    return sources

sys.modules['atproto_docs_ingest.chunking']=types.SimpleNamespace(chunk_page=lambda *a,**k:[{}]*720)
sys.modules['atproto_docs_ingest.sources']=types.SimpleNamespace(SOURCES=[Source("did:plc" if i==5 else str(i)) for i in range(9)])
sys.modules['atproto_docs_ingest.manifest']=types.SimpleNamespace(write_manifest=manifest)
sys.modules['turbopuffer']=types.SimpleNamespace(AsyncTurbopuffer=Client,NotFoundError=LookupError)
runpy.run_path(sys.argv[1],run_name='__main__')
""")
pool = "heavypad-background-pool"
name = "atproto-docs"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "work_pool_name": pool, "entrypoint": "blood:" + name},
)["id"]
env = {
    "PATH": f"{root}:/usr/bin:/bin",
    "HOME": str(root),
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}
for mode in ["current", "refresh", "retry", "empty", "partial", "manifest-error", "force"]:
    (root / "mode").write_text(mode)
    (root / "ops").write_text("")
    params = {"namespace": "fixture", "force": mode == "force"}
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": params})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    subprocess.run(["./fake", "run", rid], env=env, timeout=15, check=True)
    run = api("flow_runs/" + rid)
    ops = (root / "ops").read_text().splitlines()
    expected = "FAILED" if mode in {"empty", "partial", "manifest-error"} else "COMPLETED"
    assert run["state_type"] == expected, (mode, run["state"], ops[-5:])
    (link,) = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    (child,) = api(
        "flow_runs/filter", {"flow_runs": {"parent_task_run_id": {"any_": [link["id"]]}}}
    )
    assert link["state_type"] == child["state_type"] == expected
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [child["id"]]}}, "limit": 100})
    assert child["name"] == "refreshing fixture"
    assert ("check" in ops) == (mode != "force")
    if mode == "current":
        assert len(tasks) == 2 and ops[-1] == "manifest" and "load" not in ops
    elif mode in {"partial", "empty"}:
        assert "prune" not in ops and "manifest" not in ops
        assert ops.count("write") == (3 if mode == "partial" else 0)
    else:
        assert len(tasks) == (52 if mode == "force" else 53), len(tasks)
        assert ops.count("write") == (34 if mode == "retry" else 33)
        assert ops.count("prune") == 1 and ops.index("prune") < ops.index("manifest")
    print(name, mode, len(tasks), expected)
