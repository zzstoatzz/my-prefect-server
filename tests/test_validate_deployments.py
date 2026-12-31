"""Regression cases for delivery semantics, without importing any flows."""

import copy
import importlib.util
import json
import shlex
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


def test_no_exe_deployments(config):
    assert all(d["work_pool"]["name"] != "gardener-exe" for d in config["deployments"])


@pytest.mark.parametrize("name", ["watch-tangled-pulls", "merge-approved"])
def test_reconciliation_regression(config, name):
    dep = deployment(config, name)
    module, function = dep["entrypoint"].rsplit(".", 1)
    dep["entrypoint"] = module.replace(".", "/") + ".py:" + function
    errors, _ = check(config)
    assert any(
        f"{name}:" in error and ("wheel-only" in error or "image mode" in error) for error in errors
    )


def test_explicit_empty_pull_overrides_global(config):
    dep = deployment(config, "watch-tangled-pulls")
    dep["entrypoint"] = "flows/watch_tangled_pulls.py:watch_tangled_pulls"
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


def test_missing_package_and_unshipped_module(config):
    dep = deployment(config, "watch-tangled-pulls")
    dep["entrypoint"] = "flows.ingest.ingest"  # exists locally, absent from mps wheel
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
def test_image_mode_rejects_mutable_or_runtime_installed_code(config, field, value):
    dep = deployment(config, "watch-tangled-pulls")
    job = dep["work_pool"]["job_variables"] = {
        "environment_mode": "image",
        "image": "registry/app@sha256:" + "a" * 64,
        "requirements": [],
        "local_packages": [],
    }
    assert not check(config)[0]
    job[field] = value
    assert any("watch-tangled-pulls: image mode" in error for error in check(config)[0])


@pytest.mark.parametrize("pin", [None, "@main", "@" + "a" * 40])
def test_checkout_must_match_installed_package(config, pin):
    env = deployment(config, "ingest")["work_pool"]["job_variables"]["env"]
    env["MPS_PIN"] = pin
    assert any("ingest: job env.MPS_PIN" in e for e in check(config)[0])


def test_explicit_legacy_pins_remain_valid(config):
    assert not check(config, release_pin="@" + "a" * 40)[0]


@pytest.mark.parametrize("pin", ["", "@main", "abc", "@1234567"])
def test_release_requires_full_pin(config, pin):
    assert any("release:" in e for e in check(config, release_pin=pin)[0])


def test_anchors_do_not_supply_implicit_job_environment(config):
    dep = deployment(config, "ingest")
    del dep["work_pool"]["job_variables"]["env"]
    assert any("ingest:" in e for e in check(config)[0])


def test_validation_never_rewrites(config):
    before = copy.deepcopy(config)
    check(config)
    assert config == before


@pytest.mark.parametrize("bad", [None, [], {"deployments": "wrong"}, {"deployments": [None]}])
def test_malformed_config(bad):
    assert check(bad)[0]


def test_explicit_worker_path_with_wheel_is_unverified(config):
    dep = deployment(config, "watch-tangled-pulls")
    dep["entrypoint"] = "flows/watch_tangled_pulls.py:watch_tangled_pulls"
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
    config["deployments"].append({**config["deployments"][0], "name": "diagnostics"})
    assert any("duplicate" in e for e in check(config)[0])


def test_blood_rejects_a_second_schedule_or_python_entrypoint(config):
    dep = config["blood_deployments"][0]
    dep["schedules"] *= 2
    dep["entrypoint"] = "flows/diagnostics.py:diagnostics"
    errors, _ = check(config)
    assert any("single explicit Blood schedule" in e for e in errors)
    assert any("unexpected Blood policy field" in e for e in errors)


def test_blood_process_route_matches_the_live_python_environment(config):
    dep = deployment(config, "mcp-fleet-health")
    routes = json.loads((ROOT / "deploy/prefect-blood/ops/routes.json").read_text())
    route = routes["05b19ef0-225e-4a4e-96af-e28971d5f91a"]
    pool = dep["work_pool"]
    assert pool["name"] == "blood-home"
    variables = pool["job_variables"]
    assert route["command"] == variables["command"]
    assert [Path(route["program"]).name, *route["args"]] == shlex.split(variables["command"])
    assert set(route["env_keys"]) == set(variables["env"])
    assert "fastmcp==4.1.3" in route["args"] and "fastmcp-slim==4.1.3" in route["args"]
    assert route["args"][-3:] == ["prefect", "flow-run", "execute"]
    assert dep["concurrency_limit"] == {"limit": 1, "collision_strategy": "CANCEL_NEW"}
    assert dep["schedules"] == [{"cron": "12 * * * *", "timezone": "UTC", "active": True}]
    checkout, cd = dep["pull"]
    script = checkout["prefect.deployments.steps.run_shell_script"]["script"]
    assert 'archive "${MPS_PIN#@}" flows' in script
    assert cd["prefect.deployments.steps.set_working_directory"]["directory"] == "flow-source"
