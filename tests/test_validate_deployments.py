"""Regression cases for delivery semantics, without importing any flows."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("validator", ROOT / "scripts/validate_deployments.py")
assert spec is not None and spec.loader is not None
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


def check(config, **kwargs):
    return validator.validate_deployments(config, root=ROOT, **kwargs)


@pytest.fixture
def config():
    return yaml.safe_load((ROOT / "prefect.heavypad.yaml").read_text())


def deployment(config, name):
    return next(d for d in config["deployments"] if d["name"] == name)


def test_home_routes_cover_the_manifest_once(config):
    from scripts.process_routes import OPS, SPECIAL, native_routes

    assert config["deployments"] == []
    unit = (OPS / "prefect-blood.service").read_text()
    (line,) = [v for v in unit.splitlines() if "BLOOD_NATIVE_ROUTES=" in v]
    pools = [json.loads(line.split("BLOOD_NATIVE_ROUTES=")[1].rstrip("'"))]
    for kind in ("default", *SPECIAL):
        routes = native_routes(kind)
        approved = (
            json.loads((OPS / "default-deployments.json").read_text())
            if kind == "default"
            else SPECIAL[kind]
        )
        assert routes == {key: name for name, key in approved.items()}
        pools.append(routes)

    ids = [key for pool in pools for key in pool]
    names = [name for pool in pools for name in pool.values()]
    assert len(ids) == len(set(ids))
    assert len(names) == len(set(names))
    assert sorted(names) == sorted(d["name"] for d in config["blood_deployments"])


@pytest.fixture
def wheel_config(config):
    # Keep the wheel regression independent of which flows currently use Python.
    config["deployments"].append(
        {
            "name": "wheel-example",
            "entrypoint": "flows.pi_agent.pi_agent",
            "pull": [],
            "work_pool": {
                "job_variables": {
                    "command": "uv run --with /releases/mps-0.1.0-py3-none-any.whl python -I -m prefect.engine"
                }
            },
        }
    )
    return config


def test_reconciliation_regression(wheel_config):
    name = "wheel-example"
    config = wheel_config
    dep = deployment(config, name)
    module, function = dep["entrypoint"].rsplit(".", 1)
    dep["entrypoint"] = module.replace(".", "/") + ".py:" + function
    errors, _ = check(config)
    assert any(
        f"{name}:" in error and ("wheel-only" in error or "image mode" in error) for error in errors
    )


def test_explicit_empty_pull_overrides_global(wheel_config):
    wheel_config["pull"] = checkout_config(LIGHT)["pull"]
    config = wheel_config
    dep = deployment(config, "wheel-example")
    dep["entrypoint"] = "flows/pi_agent.py:pi_agent"
    assert check(config)[0]
    del dep["pull"]
    assert not check(config)[0]


def test_prebuilt_image_file_is_unverified_not_invalid():
    errors, unverified = check(
        {
            "pull": [],
            "deployments": [
                {
                    "name": "image",
                    "entrypoint": "/app/flow.py:run",
                    "work_pool": {"job_variables": {"image": "example@sha256:abc"}},
                }
            ],
        }
    )
    assert not errors
    assert any("worker path or image" in warning for warning in unverified)


def test_missing_package_and_unshipped_module(wheel_config):
    config = wheel_config
    dep = deployment(config, "wheel-example")
    dep["entrypoint"] = "flows.costs.costs"  # exists locally, absent from mps wheel
    assert any("not declared" in e for e in check(config)[0])
    dep["work_pool"]["job_variables"]["command"] = ""
    dep["work_pool"]["job_variables"]["local_packages"] = ["/releases/other-1.whl"]
    assert any("requires the mps wheel" in e for e in check(config)[0])


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("image", "registry/app:latest"),
        ("requirements", ["prefect"]),
        ("local_packages", ["mps.whl"]),
    ],
)
def test_image_mode_rejects_mutable_or_runtime_installed_code(wheel_config, field, value):
    config = wheel_config
    dep = deployment(config, "wheel-example")
    job = dep["work_pool"]["job_variables"] = {
        "environment_mode": "image",
        "image": "registry/app@sha256:" + "a" * 64,
        "requirements": [],
        "local_packages": [],
    }
    assert not check(config)[0]
    job[field] = value
    assert any("wheel-example: image mode" in error for error in check(config)[0])


@pytest.mark.parametrize("pin", [None, "@main", "@" + "a" * 40])
def test_checkout_must_match_installed_package(config, pin):
    config = checkout_config(GIT_LIGHT)
    env = deployment(config, "light")["work_pool"]["job_variables"]["env"]
    env["MPS_PIN"] = pin
    assert any("light: job env.MPS_PIN" in e for e in check(config)[0])


def test_explicit_legacy_pins_remain_valid(config):
    assert not check(config, release_pin="@" + "a" * 40)[0]


@pytest.mark.parametrize("pin", ["", "@main", "abc", "@1234567"])
def test_release_requires_full_pin(config, pin):
    assert any("release:" in e for e in check(config, release_pin=pin)[0])


def test_anchors_do_not_supply_implicit_job_environment(config):
    config = checkout_config(GIT_LIGHT)
    dep = deployment(config, "light")
    del dep["work_pool"]["job_variables"]["env"]
    assert any("light:" in e for e in check(config)[0])


def test_validation_never_rewrites(config):
    before = copy.deepcopy(config)
    check(config)
    assert config == before


@pytest.mark.parametrize("bad", [None, [], {"deployments": "wrong"}, {"deployments": [None]}])
def test_malformed_config(bad):
    assert check(bad)[0]


def test_explicit_worker_path_with_wheel_is_unverified(wheel_config):
    config = wheel_config
    dep = deployment(config, "wheel-example")
    dep["entrypoint"] = "flows/pi_agent.py:pi_agent"
    dep["work_pool"]["job_variables"]["working_dir"] = "/opt/flows"
    errors, unverified = check(config)
    assert not errors
    assert any("worker path or image" in warning for warning in unverified)


def checkout_config(command):
    return {
        "pull": [{"prefect.deployments.steps.set_working_directory": {"directory": "src"}}],
        "deployments": [
            {
                "name": "light",
                "entrypoint": "flows/light.py:light",
                "work_pool": {
                    "name": "pool",
                    "job_variables": {"command": command, "env": {"MPS_PIN": "{{ $MPS_PIN }}"}},
                },
            }
        ],
    }


def write_flows(root, **modules):
    (root / "flows").mkdir()
    for name, body in modules.items():
        (root / "flows" / f"{name}.py").write_text(body)


LIGHT = "uv run --no-project --with prefect==3.9.3 prefect flow-run execute"
GIT_LIGHT = "uv run --with 'my-prefect-server @ git+https://github.com/zzstoatzz/my-prefect-server.git{{ $MPS_PIN }}' prefect flow-run execute"


def test_light_deployment_rejects_transitive_mps_import(tmp_path):
    # 2026-11-07: mcp-fleet-health imported flows.fleet_health for one helper; a
    # later fleet_health import of mps.blocks crashed every run while loading.
    write_flows(
        tmp_path,
        light="from flows.heavy import helper\n",
        heavy="import json\nfrom flows.observe import rows\n",
        observe="from mps.blocks import secret_sync\n",
    )
    errors, _ = validator.validate_deployments(checkout_config(LIGHT), root=tmp_path)
    assert errors == [
        "light: loading the flow imports mps.blocks via flows/light.py -> flows/heavy.py"
        " -> flows/observe.py, but the command does not install mps"
    ]
    for requirement in (
        "'mps @ git+https://github.com/zzstoatzz/my-prefect-server.git{{ $MPS_PIN }}"
        "#subdirectory=packages/mps'",
        "'my-prefect-server @ git+https://github.com/zzstoatzz/my-prefect-server.git"
        "{{ $MPS_PIN }}'",
    ):
        installed = LIGHT.replace(" prefect flow-run", f" --with {requirement} prefect flow-run")
        assert validator.validate_deployments(checkout_config(installed), root=tmp_path)[0] == []


def test_imports_that_do_not_run_at_load_are_allowed(tmp_path):
    write_flows(
        tmp_path,
        light=(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    from mps.blocks import secret_sync\n"
            "def light():\n"
            "    from mps.blocks import secret_sync\n"
            "    return secret_sync\n"
        ),
    )
    assert validator.validate_deployments(checkout_config(LIGHT), root=tmp_path)[0] == []


def test_blood_is_the_only_owner_of_home_monitors(config):
    native = {d["name"]: d for d in config["blood_deployments"]}
    python = {d["name"] for d in config["deployments"]}
    assert {"diagnostics", "backup-freshness", "fleet-health"} <= native.keys()
    fleet = native["fleet-health"]
    assert fleet["schedules"] == [
        {"schedule": {"cron": "3,18,33,48 * * * *", "timezone": "UTC"}, "active": True}
    ]
    assert fleet["concurrency_limit"] == 1
    assert fleet["concurrency_options"] == {"collision_strategy": "CANCEL_NEW"}
    assert not python.intersection(native)
    assert native["backup-freshness"]["concurrency_limit"] == 1
    assert native["backup-freshness"]["concurrency_options"]["collision_strategy"] == "CANCEL_NEW"
    assert not check(config)[0]
    config["deployments"].append(
        {**checkout_config(LIGHT)["deployments"][0], "name": "diagnostics"}
    )
    assert any("duplicate" in e for e in check(config)[0])


def test_blood_rejects_a_second_schedule_or_python_entrypoint(config):
    dep = next(d for d in config["blood_deployments"] if d["name"] == "diagnostics")
    dep["schedules"] *= 2
    dep["entrypoint"] = "flows/diagnostics.py:diagnostics"
    errors, _ = check(config)
    assert any("single explicit Blood schedule" in e for e in errors)
    assert any("unexpected Blood policy field" in e for e in errors)


def test_trio_keeps_one_native_route_and_schedule(config):
    native = {d["name"]: d for d in config["blood_deployments"]}
    ops = ROOT / "deploy/prefect-blood/ops"
    assert json.loads((ops / "routes.json").read_text()) == {}
    for name in ("spindle-ci-watch", "status-page-bluesky", "mcp-fleet-health"):
        mcp = name == "mcp-fleet-health"
        unit = ops / ("prefect-blood.service" if mcp else "process-worker.conf")
        line = next(v for v in unit.read_text().splitlines() if "BLOOD_NATIVE_ROUTES=" in v)
        routes = json.loads(line.split("BLOOD_NATIVE_ROUTES=")[1].rstrip("'"))
        assert list(routes.values()).count(name) == 1
        dep = native[name]
        assert dep["concurrency_limit"] == 1
        assert dep["concurrency_options"] == {"collision_strategy": "CANCEL_NEW"}
        cron = "12 * * * *" if mcp else "*/5 * * * *"
        assert dep["schedules"] == [{"schedule": {"cron": cron, "timezone": "UTC"}, "active": True}]


def test_phi_slots_preserve_trigger_and_schedule_policies(config):
    policies = {d["name"]: d for d in config["blood_deployments"]}
    for slot, cron in {
        "curation": "0 3 * * 1",
        "likes-review": "0 20 * * 0",
        "editorial": "0 15 * * *",
        "character-retro": "0 17 1 * *",
        "chicken-scout": "0 18 * * *",
        "chicken-precheck": "0 4 * * *",
        "pull-review": None,
    }.items():
        dep = policies["phi-" + slot]
        assert dep["parameters"] == {"slot": slot}
        assert dep["concurrency_limit"] == 1
        assert dep["concurrency_options"]["collision_strategy"] == (
            "CANCEL_NEW" if cron else "ENQUEUE"
        )
        assert dep["schedules"] == (
            [{"schedule": {"cron": cron, "timezone": "UTC"}, "active": True}] if cron else []
        )
    policies["phi-pull-review"]["schedules"] = policies["phi-curation"]["schedules"]
    assert any("trigger-only" in error for error in check(config)[0])


def test_home_canary_stays_manual(config):
    policies = {d["name"]: d for d in config["blood_deployments"]}
    assert policies["canary"]["schedules"] == []
    policies["canary"]["schedules"] = policies["phi-curation"]["schedules"]
    assert any("canary: trigger-only" in error for error in check(config)[0])


def test_transform_requires_one_unchanged_automation(config):
    from scripts.process_routes import SPECIAL, check_triggers

    policy = next(d for d in config["blood_deployments"] if d["name"] == "transform")
    trigger = dict(policy["triggers"][0], posture="Reactive", threshold=1)
    action = {"type": "run-deployment", "deployment_id": SPECIAL["background"]["transform"]}
    row = {"enabled": True, "trigger": trigger, "actions": [action]}
    check_triggers([policy], [row])
    for bad in [
        [],
        [row, row],
        [dict(row, enabled=False)],
        [dict(row, trigger=dict(trigger, expect=["prefect.flow-run.Failed"]))],
        [dict(row, actions=[dict(action, schedule_after=30)])],
    ]:
        with pytest.raises(ValueError):
            check_triggers([policy], bad)
    policy["triggers"] = []
    assert any("classify-emails" in error for error in check(config)[0])


def test_stream_admission_stays_manual_serial_and_no_build(config):
    from scripts.process_routes import SPECIAL, native_routes

    policy = next(d for d in config["blood_deployments"] if d["name"] == "stream-admission")
    key = SPECIAL["build"]["stream-admission"]
    assert native_routes("build")[key] == "stream-admission"
    assert policy["schedules"] == []
    for field, changed in [
        ("parameters", {"only": ["unit-debug"], "build_image": True}),
        ("parameters", {"only": [], "build_image": False}),
        ("concurrency_limit", 2),
        ("concurrency_options", {"collision_strategy": "CANCEL_NEW"}),
        ("schedules", [{"active": True, "schedule": {"cron": "0 * * * *"}}]),
    ]:
        original = policy[field]
        policy[field] = changed
        assert any("stream-admission" in e for e in check(config)[0])
        policy[field] = original


def test_snapshot_runs_on_build_worker_once_daily(config):
    from scripts.process_routes import SPECIAL, contracts, native_routes

    name = "pub-search-snapshot"
    policy = next(d for d in config["blood_deployments"] if d["name"] == name)
    key = SPECIAL["build"][name]
    assert native_routes("build")[key] == name
    assert key not in contracts("@" + "a" * 40, "build")
    assert policy["schedules"] == [
        {"schedule": {"cron": "40 6 * * *", "timezone": "UTC"}, "active": True}
    ]
    assert policy["concurrency_limit"] == 1
    assert policy["concurrency_options"] == {"collision_strategy": "CANCEL_NEW"}
    assert policy["parameters"] == {}


def test_atlas_registration_must_retain_pause(config):
    from scripts.process_routes import contracts

    atlas = next(d for d in config["blood_deployments"] if d["name"] == "pub-search-atlas")
    assert atlas["paused"] is True
    assert contracts("@" + "a" * 40, "build") == {}
    atlas["paused"] = False
    assert any("operator pause" in error for error in check(config)[0])


def test_docs_native_route_and_schedule(config):
    from scripts.process_routes import SPECIAL, native_routes

    name = "atproto-docs"
    policy = next(d for d in config["blood_deployments"] if d["name"] == name)
    assert native_routes("background")[SPECIAL["background"][name]] == name
    assert policy["parameters"] == {"namespace": "atproto-docs-v1"}
    assert policy["schedules"] == [
        {"schedule": {"cron": "27 */2 * * *", "timezone": "UTC"}, "active": True}
    ]
    assert policy["concurrency_limit"] == 1
    assert policy["concurrency_options"] == {"collision_strategy": "CANCEL_NEW"}
