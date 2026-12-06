"""atevals-daily — rerun the atevals evals whose inputs changed and push the history.

The evals live in tangled.org/zzstoatzz.io/evals and run from a checkout on
heavypad. `scripts/daily.py` plans first: a run (one eval on one model, without
or with the atproto docs MCP) is due only when an input changed since its last
run, or when that run is a month old, and the plan stops at the monthly budget
in the checkout's `daily.md`. Most days nothing is due and no model is called.
This flow brings up the atmosphere-in-a-box sandbox the sandbox evals need,
runs the plan, stops the sandbox again, and pushes any new history lines.
"""

import datetime
import json
import os
import subprocess
import tempfile
from pathlib import Path

from mps.blocks import secret_sync
from prefect import flow, get_run_logger, task


def _run(*args: str, cwd: Path, env: dict | None = None) -> str:
    result = subprocess.run(args, check=False, cwd=cwd, env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(
            f"{' '.join(args[:3])} failed: {(result.stderr or result.stdout)[-800:]}"
        )
    return result.stdout


def _sandbox_projects() -> list[str]:
    names = _run("docker", "compose", "ls", "--all", "--format", "json", cwd=Path.home())
    return [
        p["Name"]
        for p in json.loads(names or "[]")
        if p["Name"] == "atproto-sandbox" or p["Name"].startswith("atevals-")
    ]


@task(retries=3, retry_delay_seconds=[30, 120, 300], retry_jitter_factor=0.5)
def pull(checkout: Path) -> str:
    _run("git", "pull", "--quiet", "--rebase", cwd=checkout)
    return _run("git", "rev-parse", "--short", "HEAD", cwd=checkout).strip()


@task
def sandbox_up(sandbox: Path) -> None:
    _run("docker", "compose", "-f", "compose.yaml", "up", "-d", "--wait", cwd=sandbox)


@task
def sandbox_stop() -> None:
    for project in _sandbox_projects():
        _run("docker", "compose", "-p", project, "stop", cwd=Path.home())


@task
def daily(checkout: Path, env: dict) -> int:
    logger = get_run_logger()
    before = (checkout / "history" / "runs.jsonl").read_text().count("\n")
    with subprocess.Popen(
        ["uv", "run", "scripts/daily.py"],
        cwd=checkout,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as proc:
        for line in proc.stdout or ():
            logger.info(line.rstrip())
    if proc.returncode:
        raise RuntimeError(f"daily.py exited {proc.returncode}")
    return (checkout / "history" / "runs.jsonl").read_text().count("\n") - before


@task(retries=3, retry_delay_seconds=[30, 120, 300], retry_jitter_factor=0.5)
def push(checkout: Path, runs: int, ssh_key: str | None = None) -> str:
    """commit the new history lines and push them; ssh_key, when given, is the only key git offers."""
    with tempfile.TemporaryDirectory() as keys:
        env = None
        if ssh_key:
            key = Path(keys) / "id"
            key.touch(mode=0o600)
            key.write_text(ssh_key.rstrip("\n") + "\n")
            env = {
                **os.environ,
                "GIT_SSH_COMMAND": f"ssh -i {key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new",
            }
        return _commit_and_push(checkout, runs, env)


def _commit_and_push(checkout: Path, runs: int, env: dict | None) -> str:
    if _run("git", "status", "--porcelain", "history/runs.jsonl", cwd=checkout).strip():
        _run("git", "add", "history/runs.jsonl", cwd=checkout)
        day = datetime.datetime.now(datetime.UTC).date().isoformat()
        _run(
            "git",
            "commit",
            "--quiet",
            "-m",
            f"history: daily pass, {day} ({runs} runs)",
            cwd=checkout,
        )
    _run("git", "pull", "--quiet", "--rebase", cwd=checkout, env=env)
    _run("git", "push", "--quiet", "origin", "HEAD:main", cwd=checkout, env=env)
    return _run("git", "rev-parse", "--short", "HEAD", cwd=checkout).strip()


@flow(name="atevals-daily", log_prints=True)
def atevals_daily(
    checkout: str, sandbox: str, pi_bin: str, push_key_block: str | None = None
) -> str:
    """run the atevals evals whose inputs changed, within the monthly budget, and push the history."""
    checkout_path, sandbox_path = Path(checkout).expanduser(), Path(sandbox).expanduser()
    env = {
        **{k: v for k, v in os.environ.items() if k != "UV_PYTHON"},
        "PATH": f"{Path(pi_bin).expanduser()}:{os.environ['PATH']}",
        "ATEVALS_SANDBOX": str(sandbox_path),
    }
    rev = pull(checkout_path)
    print(f"atevals at {rev}")
    sandbox_up(sandbox_path)
    try:
        runs = daily(checkout_path, env)
    finally:
        sandbox_stop()
    key = secret_sync(push_key_block) if push_key_block else None
    pushed = push(checkout_path, runs, key)
    print(f"{runs} runs recorded, history at {pushed}")
    return pushed
