import json

import pytest

from scripts.process_routes import UV, check_live, contracts, overlapping, publish


def fixture(pin):
    expected = contracts("@" + pin * 40)
    rows = [
        {
            "id": key,
            "work_pool_name": "heavypad-pool",
            "name": d["name"],
            "entrypoint": d["entrypoint"],
            "work_queue_name": d["work_pool"].get("work_queue_name", "default"),
            "job_variables": {
                "command": route["command"],
                "env": dict.fromkeys(route["env_keys"], "redacted"),
            },
        }
        for key, (d, route) in expected.items()
    ]
    return expected, rows


def test_approved_argv_and_identity(tmp_path):
    expected, rows = fixture("a")
    check_live(expected, rows)
    routes = {d["name"]: r for d, r in expected.values()}
    assert routes["watch-tangled-pulls"]["args"][-4:] == ["python", "-I", "-m", "prefect.engine"]
    assert routes["bisk-snapshot"]["program"] == "/usr/bin/env"
    assert UV in routes["bisk-snapshot"]["args"]
    assert routes["home"]["program"] == UV
    assert any("mps @ git+" in v and "a" * 40 in v for v in routes["relay-health"]["args"])
    dest = tmp_path / "routes.json"
    publish(dest, routes)
    assert "redacted" not in dest.read_text()
    assert json.loads(dest.read_text()) == routes
    assert dest.stat().st_mode & 0o077 == 0
    rows[0]["work_queue_name"] = "wrong"
    with pytest.raises(ValueError):
        check_live(expected, rows)


def test_partial_release_keeps_only_known_active_and_next_commands():
    first, rows = fixture("a")
    second, next_rows = fixture("b")
    third, _ = fixture("c")
    staged = overlapping(second, {k: v for k, (_, v) in first.items()}, rows)
    partial = rows[:10] + next_rows[10:]
    retry = overlapping(third, staged, partial)
    for row in partial:
        key = row["id"]
        policy = retry[key]
        choices = policy if isinstance(policy, list) else [policy]
        assert {r["command"] for r in choices} == {
            row["job_variables"]["command"],
            third[key][1]["command"],
        }
    partial[0]["job_variables"]["command"] = "not approved"
    with pytest.raises(ValueError):
        overlapping(third, staged, partial)
    with pytest.raises(ValueError):
        overlapping(third, staged, partial[1:])
