import json

import pytest

from scripts.process_routes import (
    NATIVE,
    UV,
    check_live,
    compile_route,
    contracts,
    overlapping,
    publish,
)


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
    rows.extend(
        {
            "id": key,
            "name": name,
            "entrypoint": "blood:" + name,
            "work_pool_name": "heavypad-pool",
            "work_queue_name": "presence" if name in {"home", "phone-presence"} else "default",
            "job_variables": {},
            "pull_steps": [],
        }
        for key, name in NATIVE.items()
    )
    return expected, rows


def test_approved_argv_and_identity(tmp_path):
    expected, rows = fixture("a")
    check_live(expected, rows)
    routes = {d["name"]: r for d, r in expected.values()}
    assert not routes and "evergreen-timeline" in NATIVE.values()
    assert "watch-tangled-pulls" in NATIVE.values() and "watch-tangled-pulls" not in routes
    legacy = compile_route(
        {"command": "uv run --with example.whl python -I -m prefect.engine", "env": {}},
        "@" + "a" * 40,
    )
    assert legacy["args"][-4:] == ["python", "-I", "-m", "prefect.engine"]
    assert "bisk-snapshot" in NATIVE.values() and "bisk-snapshot" not in routes
    prefixed = compile_route(
        {
            "command": "env PREFECT_PLUGINS_ENABLED=true uv run --no-project prefect flow-run execute",
            "env": {},
        },
        "@" + "a" * 40,
    )
    assert prefixed["program"] == "/usr/bin/env"
    assert UV in prefixed["args"]
    assert "home" in NATIVE.values() and "home" not in routes
    assert "phi-curation" in NATIVE.values() and "phi-curation" not in routes
    dest = tmp_path / "routes.json"
    publish(dest, routes)
    assert "redacted" not in dest.read_text()
    assert json.loads(dest.read_text()) == routes
    assert dest.stat().st_mode & 0o077 == 0
    rows[0]["work_queue_name"] = "wrong"
    with pytest.raises(ValueError):
        check_live(expected, rows)


def test_partial_release_keeps_only_known_active_and_next_commands():
    # Keep exercising partial upgrades even after the default pool is native.
    def mixed(pin):
        expected, rows = fixture(pin)
        for i in range(12):
            key = f"legacy-{i}"
            job = {"command": f"uv run --with pkg=={pin} prefect flow-run execute", "env": {}}
            expected[key] = ({"name": key}, compile_route(job, "@" + pin * 40))
            rows.insert(
                0, {"id": key, "name": key, "work_pool_name": "heavypad-pool", "job_variables": job}
            )
        return expected, rows

    first, rows = mixed("a")
    second, next_rows = mixed("b")
    third, _ = mixed("c")
    staged = overlapping(second, {k: v for k, (_, v) in first.items()}, rows)
    partial = rows[:10] + next_rows[10:]
    retry = overlapping(third, staged, partial)
    for row in partial:
        key = row["id"]
        if key in NATIVE:
            assert key not in retry
            continue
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


def test_native_cutover_requires_the_prior_approved_route():
    expected, rows = fixture("a")
    row = rows[-1]
    row.update(
        entrypoint="flows/archive_key_watch.py:archive_key_watch", job_variables={"command": "old"}
    )
    with pytest.raises(ValueError):
        check_live(expected, rows)
    with pytest.raises(ValueError):
        overlapping(expected, {}, rows)
    old = {"command": "old"}
    assert overlapping(expected, {row["id"]: old}, rows)[row["id"]] == old


def test_special_routes_isolated_and_overlap():
    from scripts.process_routes import DAGSTER, SPECIAL, compile_route, native_routes, pool_name

    assert set(SPECIAL) == {"background", "build", "interactive", "gardener"}
    seen = set(NATIVE) | set(contracts("@" + "a" * 40))
    rows = []
    for kind in SPECIAL:
        current = contracts("@" + "a" * 40, kind)
        for key, name in native_routes(kind).items():
            assert key not in seen
            seen.add(key)
            rows.append(
                {
                    "id": key,
                    "name": name,
                    "work_pool_name": pool_name(kind),
                    "work_queue_name": "default",
                    "entrypoint": "blood:" + name,
                    "job_variables": {},
                    "pull_steps": [],
                }
            )
        assert set(current) | set(native_routes(kind)) == set(SPECIAL[kind].values())
        assert not seen.intersection(current)
        seen.update(current)
        for key, (d, route) in current.items():
            rows.append(
                {
                    "id": key,
                    "name": d["name"],
                    "work_pool_name": pool_name(kind),
                    "work_queue_name": "default",
                    "entrypoint": d["entrypoint"],
                    "job_variables": {
                        "command": route["command"],
                        "env": dict.fromkeys(route["env_keys"], "redacted"),
                    },
                }
            )
            if d["name"] == "merge-approved":
                assert d["pull"] == []
                assert route["args"][-4:] == ["python", "-I", "-m", "prefect.engine"]
    for kind in SPECIAL:
        current = contracts("@" + "a" * 40, kind)
        check_live(current, rows, kind)
        new = contracts("@" + "b" * 40, kind)
        staged = overlapping(new, {k: r for k, (_, r) in current.items()}, rows, kind)
        assert staged.keys() == current.keys()
        assert "redacted" not in json.dumps(staged)
        wrong = [r for r in rows if r["id"] != next(iter(current or native_routes(kind)))]
        with pytest.raises(ValueError):
            check_live(current, wrong, kind)
        with pytest.raises(ValueError):
            overlapping(new, staged, wrong, kind)
    transform = SPECIAL["background"]["transform"]
    assert native_routes("background")[transform] == "transform"
    prior = compile_route(
        {"command": DAGSTER + " flow-run execute", "env": {}}, "@" + "a" * 40, transform=True
    )
    assert prior["program"] == DAGSTER and prior["args"] == ["flow-run", "execute"]
    current = contracts("@" + "a" * 40, "background")
    live = next(r for r in rows if r["id"] == transform)
    live["entrypoint"] = "flows/transform.py:transform"
    live["job_variables"] = {"command": prior["command"], "env": {}}
    assert overlapping(current, {transform: prior}, rows, "background")[transform] == prior
    with pytest.raises(ValueError, match="unapproved migration"):
        overlapping(current, {}, rows, "background")
    for cmd in [DAGSTER + " flow-run execute --extra", "/tmp/prefect flow-run execute"]:
        with pytest.raises(ValueError):
            compile_route({"command": cmd, "env": {}}, "@" + "a" * 40, transform=True)


def test_bootstrap_special_routes_only_from_verified_pin(tmp_path):
    from scripts.process_routes import previous_routes

    path = tmp_path / "build-routes.json"
    receipt = tmp_path / "registered-sha"
    with pytest.raises(FileNotFoundError):
        previous_routes(path, "build")
    receipt.write_text("bad")
    with pytest.raises(ValueError):
        previous_routes(path, "build")
    receipt.write_text("a" * 40 + "\n")
    assert previous_routes(path, "build") == {
        k: r for k, (_, r) in contracts("@" + "a" * 40, "build").items()
    }
    publish(path, {"saved": []})
    assert previous_routes(path, "build") == {"saved": []}
