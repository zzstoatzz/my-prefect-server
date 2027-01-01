"""Presence uses only the installed release and its dedicated queue."""

import json
import runpy
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
BASE = ROOT / "deploy/prefect-blood"


def test_presence_run_uses_installed_release():
    config = yaml.safe_load((ROOT / "prefect.heavypad.yaml").read_text())
    dep = next(d for d in config["blood_deployments"] if d["name"] == "phone-presence")
    assert not any(d["name"] == "phone-presence" for d in config["deployments"])
    assert dep["schedules"] == [] and dep["parameters"] == {"apply_lighting": True}
    assert dep["work_queue_name"] == "presence"
    assert dep["concurrency_limit"] == 1 and dep["concurrency_options"] == {
        "collision_strategy": "ENQUEUE"
    }
    assert not {"entrypoint", "pull", "job_variables"}.intersection(dep)
    registration = (ROOT / "scripts/register_blood.py").read_text()
    for name in ("presence", "atproto", "atproto_oauth", "lighting", "home_lighting"):
        assert f"packages/mps/src/mps/{name}.py" in registration
        assert name in (BASE / "ops/install.sh").read_text()


def test_phone_schema_carries_the_private_record_contract():
    model = runpy.run_path(str(BASE / "adapters/phone.py"))["Parameters"].model_json_schema(
        ref_template="#/definitions/{model}"
    )
    model["definitions"] = model.pop("$defs")
    model.pop("additionalProperties")
    for i, (name, field) in enumerate(model["properties"].items()):
        field.update(title=name, position=i)
    compiled = (BASE / "pilot/phone_schema.blood").read_text().split('r##"')[1].split('"##')[0]
    assert json.loads(compiled) == model
    assert model["required"] == ["report"] and not model["properties"]["apply_lighting"]["default"]


def test_presence_domain_modules_are_independently_pinned():
    import hashlib

    pins = (BASE / "ops/presence.sha256").read_text().splitlines()
    assert len(pins) == 5
    for pin in pins:
        digest, relative = pin.split()
        assert hashlib.sha256((BASE / relative).read_bytes()).hexdigest() == digest
