"""Grafana's container must survive bursts of requests for missing pages."""

import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/run_prefect_edge.py"


def grafana_args(tmp_path: Path) -> list[str]:
    docker = tmp_path / "bin/docker"
    docker.parent.mkdir()
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    docker.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{docker.parent}:{os.environ['PATH']}"}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "grafana"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def test_grafana_runs_without_gzip_and_with_a_go_limit_below_the_container_limit(
    tmp_path: Path,
) -> None:
    args = grafana_args(tmp_path)
    image = next(i for i, arg in enumerate(args) if arg.startswith("grafana/grafana@"))
    options = args[:image]
    env = dict(options[i + 1].split("=", 1) for i, arg in enumerate(options[:-1]) if arg == "--env")
    assert env["GF_SERVER_ENABLE_GZIP"] == "false"

    memory = options[options.index("--memory") + 1]
    assert memory.endswith("m")
    assert env["GOMEMLIMIT"].endswith("MiB")
    assert int(env["GOMEMLIMIT"].removesuffix("MiB")) < int(memory.removesuffix("m"))
