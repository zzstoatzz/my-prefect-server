"""Compile approved process routes from the reviewed manifest, never from API commands."""

import argparse
import base64
import json
import os
import re
import shlex
import tempfile
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "deploy/prefect-blood/ops"
POOL = "heavypad-pool"
SPECIAL = json.loads((OPS / "special-deployments.json").read_text())
DAGSTER = "/home/stoat/dagster-hub/current/.venv/bin/prefect"


def native_routes(kind):
    path = OPS / ("process-worker.conf" if kind == "default" else f"{kind}-native.conf")
    if kind in SPECIAL and not path.exists():
        return {}
    (line,) = [
        line
        for line in path.read_text().splitlines()
        if line.startswith("Environment='BLOOD_NATIVE_ROUTES=")
    ]
    return json.loads(line.removeprefix("Environment='BLOOD_NATIVE_ROUTES=").removesuffix("'"))


NATIVE = native_routes("default")
UV = "/home/stoat/.local/bin/uv"
EXTERNAL = "evergreen-timeline"
# Separately registered by evergreen. Only authorize its reviewed launch contract.
EVERGREEN = {
    "name": EXTERNAL,
    "entrypoint": "flows/timeline.py:evergreen_timeline",
    "work_pool": {
        "name": POOL,
        "job_variables": {
            "command": (
                "uv run --no-project --with prefect==3.8.2 --with atproto==0.0.73 "
                "--with playwright==1.64.1 --with 'mps @ git+https://github.com/zzstoatzz/"
                "my-prefect-server.git@759896319d07207d8d75133ab001a7cb9bb4a548"
                "#subdirectory=packages/mps' prefect flow-run execute"
            ),
            "env": {"EVERGREEN_PIN": None, "PREFECT_LOCAL_STORAGE_PATH": None},
        },
    },
}


def validate_pin(pin):
    if not re.fullmatch(r"@[0-9a-f]{40}", pin):
        raise ValueError("expected a full release pin")


def compile_route(job, pin, *, transform=False):
    validate_pin(pin)
    command = job["command"].replace("{{ $MPS_PIN }}", pin)
    if "{{" in command or set(job) != {"command", "env"}:
        raise ValueError("unsupported job variables")
    argv = shlex.split(command)
    if transform:
        if argv != [DAGSTER, "flow-run", "execute"]:
            raise ValueError("unexpected Dagster launcher")
        program = DAGSTER
    elif argv[0] == "env":
        program = "/usr/bin/env"
        index = argv.index("uv")
        for entry in argv[1:index]:
            if entry.partition("=")[0] not in {
                "PREFECT_PLUGINS_ENABLED",
                "PREFECT_PLUGINS_ALLOW",
                "PREFECT_LOCAL_STORAGE_PATH",
            }:
                raise ValueError("unexpected environment prefix")
        argv[index] = UV
    elif argv[0] == "uv":
        program = UV
        index = 0
    else:
        raise ValueError("expected uv or env")
    if not transform and (
        argv[index + 1] != "run"
        or argv[-3:]
        not in (
            ["prefect", "flow-run", "execute"],
            ["-I", "-m", "prefect.engine"],
        )
    ):
        raise ValueError("unexpected flow launcher")
    return {
        "command": command,
        "program": program,
        "args": argv[1:],
        "env_keys": sorted(job["env"]),
        "working_dir": "",
        "stream_output": True,
        "append_id": False,
        "timeout_seconds": 0,
    }


def pool_name(kind):
    return POOL if kind == "default" else f"heavypad-{kind}-pool"


def contracts(pin, kind="default"):
    validate_pin(pin)
    config = yaml.safe_load((ROOT / "prefect.heavypad.yaml").read_text())
    ids = (
        json.loads((OPS / "default-deployments.json").read_text())
        if kind == "default"
        else SPECIAL[kind].copy()
    )
    native = native_routes(kind)
    policies = {d["name"] for d in config["blood_deployments"]}
    for key, name in native.items():
        if name not in policies or ids.pop(name, None) != key:
            raise ValueError("native route differs from approved deployment")
    rows = [d for d in config["deployments"] if d["work_pool"]["name"] == pool_name(kind)]
    if kind == "default":
        rows.append(EVERGREEN)
    if (
        len(ids) != len(rows)
        or len(set(ids.values())) != len(ids)
        or set(ids) != {d["name"] for d in rows}
    ):
        raise ValueError(f"review the {kind} pool deployment allowlist")
    return {
        ids[d["name"]]: (
            d,
            compile_route(
                d["work_pool"]["job_variables"],
                pin,
                transform=kind == "background" and d["name"] == "transform",
            ),
        )
        for d in rows
    }


def native_queue(name):
    return "presence" if name in {"home", "phone-presence"} else "default"


def check_live(expected, rows, kind="default"):
    native = native_routes(kind)
    live = {d["id"]: d for d in rows if d["work_pool_name"] == pool_name(kind)}
    if live.keys() != expected.keys() | native.keys():
        raise ValueError(f"{kind} pool membership changed")
    for key, name in native.items():
        d = live[key]
        if (
            d["name"] != name
            or d["entrypoint"] != "blood:" + name
            or d["work_queue_name"] != native_queue(name)
            or d["job_variables"] != {}
            or d["pull_steps"] != []
        ):
            raise ValueError(f"native launch contract differs for {name}")
    for key, (definition, route) in expected.items():
        d = live[key]
        job = d["job_variables"]
        if (
            d["name"] != definition["name"]
            or d["entrypoint"] != definition["entrypoint"]
            or d["work_queue_name"] != definition["work_pool"].get("work_queue_name", "default")
            or set(job) != {"command", "env"}
            or job["command"] != route["command"]
            or sorted(job["env"]) != route["env_keys"]
        ):
            raise ValueError(f"launch contract differs for {definition['name']}")


def live_rows(collection="deployments"):
    token = base64.b64encode(os.environ["PREFECT_API_AUTH_STRING"].encode()).decode()
    request = urllib.request.Request(
        f"http://127.0.0.1:14200/api/{collection}/filter",
        data=b'{"limit":200}',
        headers={"Authorization": "Basic " + token, "Content-Type": "application/json"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        request, timeout=10
    ) as r:
        return json.load(r)


def check_triggers(policies, automations):
    """Keep existing server automations intact. No delete/recreate gap."""
    ids = {name: key for kind in ("default", *SPECIAL) for key, name in native_routes(kind).items()}
    for policy in policies:
        if not policy.get("triggers"):
            continue
        name = policy["name"]
        target = ids[name]
        matches = [
            a
            for a in automations
            if a["enabled"]
            and any(action.get("deployment_id") == target for action in a["actions"])
        ]
        if len(matches) != 1 or len(matches[0]["actions"]) != 1:
            raise ValueError(f"{name}: expected exactly one active automation and action")
        action = matches[0]["actions"][0]
        trigger = matches[0]["trigger"]
        (expected,) = policy["triggers"]
        if (
            action.get("type") != "run-deployment"
            or action.get("parameters")
            or action.get("job_variables")
            or action.get("schedule_after")
            or trigger.get("posture") != "Reactive"
            or trigger.get("threshold") != 1
            or trigger.get("match")
            or trigger.get("after")
            or trigger.get("for_each")
            or trigger.get("within")
            or any(trigger.get(key) != expected[key] for key in ("type", "match_related", "expect"))
        ):
            raise ValueError(f"{name}: automation differs from deployment policy")


def overlapping(expected, previous, rows, kind="default"):
    """Only carry forward the approved version actually live at registration time."""
    native = native_routes(kind)
    live = {d["id"]: d for d in rows if d["work_pool_name"] == pool_name(kind)}
    if live.keys() != expected.keys() | native.keys():
        raise ValueError(f"review {kind} pool membership before registration")
    # Keep the reviewed Python route until the native upsert is verified.
    result = {}
    for key, name in native.items():
        d = live[key]
        if d["name"] != name or d["work_queue_name"] != native_queue(name):
            raise ValueError(f"unexpected native deployment for {name}")
        if d["entrypoint"] != "blood:" + name:
            old = previous.get(key, [])
            choices = old if isinstance(old, list) else [old]
            if not any(p["command"] == d["job_variables"].get("command") for p in choices):
                raise ValueError(f"unapproved migration for {name}")
            result[key] = old
    for key, (definition, candidate) in expected.items():
        old = previous.get(key, [])
        choices = old if isinstance(old, list) else [old]
        current = live[key]["job_variables"]
        match = next(
            (
                p
                for p in [candidate, *choices]
                if p["command"] == current["command"] and set(current["env"]) <= set(p["env_keys"])
            ),
            None,
        )
        if match is None or live[key]["name"] != definition["name"]:
            raise ValueError(f"unapproved current release for {definition['name']}")
        if match["command"] == candidate["command"]:
            # Environment-only changes need both sets of keys until registration finishes.
            result[key] = {
                **candidate,
                "env_keys": sorted(set(match["env_keys"] + candidate["env_keys"])),
            }
        else:
            result[key] = [match, candidate]
    return result


def publish(path, routes):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(routes, f, sort_keys=True)
    Path(f.name).replace(path)


def previous_routes(path, kind):
    if path.exists():
        return json.loads(path.read_text())
    # Bootstrap the specialized pools from the last successful registration.
    # Only the local reviewed manifest can supply argv, never the API.
    if kind != "default":
        pin = "@" + (path.parent / "registered-sha").read_text().strip()
        return {key: route for key, (_, route) in contracts(pin, kind).items()}
    return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--stage", action="store_true")
    args = parser.parse_args()
    if args.stage and not args.output:
        parser.error("--stage requires --output")
    rows = live_rows()
    policies = yaml.safe_load((ROOT / "prefect.heavypad.yaml").read_text())["blood_deployments"]
    check_triggers(policies, live_rows("automations"))
    pending = {}
    for kind in ("default", *SPECIAL):
        expected = contracts(os.environ["MPS_PIN"], kind)
        path = args.output
        if path and kind != "default":
            path = path.with_name(f"{kind}-routes.json")
        if args.stage:
            previous = previous_routes(path, kind)
            pending[path] = overlapping(expected, previous, rows, kind)
        else:
            check_live(expected, rows, kind)
            print(f"Verified {len(expected)} {kind} process routes")
            if path:
                pending[path] = {key: route for key, (_, route) in expected.items()}
    if args.output and len(pending) != 1 + len(SPECIAL):
        parser.error("default output collides with a specialized route file")
    for path, routes in pending.items():
        publish(path, routes)


if __name__ == "__main__":
    main()
