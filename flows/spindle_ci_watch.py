"""Alert when CI on heavypad's spindle is stuck, for any repo.

Spindle runs two jobs at a time, so one hung run halves CI for every repo and two
stop it. Nothing noticed on 2026-12-25 when a coral deploy went silent and held
a job for 16 minutes. This flow runs on heavypad, reads spindle's journal and its
per-workflow logs, and emits `spindle.ci.stuck` when

- a running workflow has printed nothing for longer than it ever does when it
  passes (`quiet_limit`),
- a running workflow has held its job for HELD_LIMIT, or
- runs are waiting and none has finished for STALLED_LIMIT.

`spindle.ci.recovered` follows when the condition clears. The `spindle ci stuck ->
discord` automation turns them into alert incidents. An unreachable spindle is
the heavypad watchdog's job, not this flow's. State advances only after the
Prefect API accepts the events.
"""

import json
import re
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from prefect import flow, task
from prefect.client.orchestration import get_client
from prefect.variables import Variable

STATE = "spindle-ci-watch"
LOGS = Path("/var/log/spindle")
HISTORY = "14 days ago"
JOBS = 2

# From 1739 runs, 2026-12-05 to 2026-12-25: the longest passing run took 27
# minutes, the longest silence in one was 14.4 minutes (zds armv6.yml, every
# time), and the longest wait for any run to finish while others queued was 13.
HELD_LIMIT = 45 * 60
STALLED_LIMIT = 20 * 60
QUIET_DEFAULT = 15 * 60
QUIET_MIN = 10 * 60
QUIET_MAX = 20 * 60
QUIET_SAMPLES = 10

MATCH = (
    r"job/engine: (starting all workflows|waiting for slot|workflow started|"
    r"workflow finished|all workflows completed)|pipeline enqueued successfully|"
    r"^(Started|Stopped) tangled spindle"
)
FIELD = re.compile(r'(\w+)=("[^"]*"|\S+)')


@dataclass
class Run:
    id: str
    repo: str
    workflow: str
    job: str
    since: float


@dataclass
class Board:
    """What spindle is doing, folded from its journal."""

    running: dict[str, Run] = field(default_factory=dict)
    waiting: dict[str, float] = field(default_factory=dict)
    jobs: dict[str, str] = field(default_factory=dict)
    passed: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    last_finish: float | None = None

    def apply(self, line: str) -> None:
        stamp, _, message = line.partition(" ")
        try:
            at = float(stamp)
        except ValueError:
            return
        f = {k: v.strip('"') for k, v in FIELD.findall(message)}
        run_id, job = f.get("workflow_id", ""), f.get("job_id", "")
        if "tangled spindle (" in message:
            # queued jobs survive a restart in spindle's database, running ones do not
            self.running.clear()
            self.waiting = {k: v for k, v in self.waiting.items() if k not in self.jobs.values()}
            self.jobs.clear()
        elif "enqueued successfully" in message:
            self.waiting[f["id"]] = at
        elif "starting all workflows" in message:
            self.waiting.pop(f["pipeline"], None)
            self.jobs[job] = f["pipeline"]
        elif "workflow started" in message:
            self.running[run_id] = Run(run_id, f["repo"], f["workflow"], job, at)
        elif "workflow finished" in message:
            self.running.pop(run_id, None)
            self.last_finish = at
            if f.get("result") == "success":
                self.passed.setdefault((f["repo"], f["workflow"]), []).append(run_id)
        elif "all workflows completed" in message:
            self.jobs.pop(job, None)
            self.running = {k: r for k, r in self.running.items() if r.job != job}


def fold(lines: Iterable[str]) -> Board:
    board = Board()
    for line in lines:
        board.apply(line)
    return board


def longest_silence(lines: Iterable[str]) -> float:
    times = []
    for line in lines:
        try:
            times.append(datetime.fromisoformat(json.loads(line)["time"]).timestamp())
        except (ValueError, KeyError, TypeError):
            continue
    return max((b - a for a, b in pairwise(times)), default=0.0)


def last_words(lines: Iterable[str]) -> str:
    """The step a run is in and the last line it printed."""
    step_name = said = ""
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = " ".join(str(entry.get("content", "")).split())
        if entry.get("kind") == "control" and entry.get("step_status") == "start":
            step_name, said = content, ""
        elif entry.get("kind") == "data" and content:
            said = f"{content[:200]} (at {entry.get('time', '')[:19]} heavypad time)"
    return f"step: {step_name or 'unknown'}. last output: {said or 'none in this step'}"


def quiet_limit(silences: list[float]) -> float:
    """Twice the longest silence in this workflow's recent passing runs, bounded."""
    if len(silences) < 3:
        return QUIET_DEFAULT
    return min(max(2 * max(silences), QUIET_MIN), QUIET_MAX)


def _min(seconds: float) -> str:
    return f"{seconds / 60:.0f} min"


def problems(
    board: Board,
    now: float,
    last_output: Callable[[Run], float],
    limit: Callable[[Run], float],
    tail: Callable[[Run], str] = lambda run: "",
) -> dict[str, str]:
    """Resource ID to one-sentence summary, for everything stuck right now."""
    found = {}
    waiting = len(board.waiting)
    for run in board.running.values():
        age, quiet, allowed = now - run.since, now - last_output(run), limit(run)
        if quiet >= allowed:
            what = f"has printed nothing for {_min(quiet)} (limit {_min(allowed)})"
        elif age >= HELD_LIMIT:
            what = f"has been running for {_min(age)} (limit {_min(HELD_LIMIT)})"
        else:
            continue
        found[f"spindle.run.{run.id}"] = (
            f"CI run {run.repo} {run.workflow} {what} and holds one of {JOBS} jobs on "
            f"heavypad's spindle; {waiting} pipelines waiting. pipeline "
            f"{run.id.partition('-')[0]}, started {_at(run.since)}. {tail(run)}"
        ).strip()
    if board.waiting:
        oldest = min(board.waiting.values())
        stalled = now - max(oldest, board.last_finish or 0.0)
        if stalled >= STALLED_LIMIT:
            names = ", ".join(f"{r.repo} {r.workflow}" for r in board.running.values())
            found["spindle.queue"] = (
                f"heavypad's spindle has {waiting} pipelines waiting and has finished "
                f"nothing for {_min(stalled)}. running: {names or 'nothing'}."
            )
    return found


def _at(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M UTC")


def step(open_: dict[str, float], found: dict[str, str], now: float) -> tuple[dict, list[dict]]:
    """Next state, with one event per incident opened or closed."""
    following = {k: open_.get(k, now) for k in found}
    changes = [(k, "stuck", s, now) for k, s in found.items() if k not in open_]
    changes += [
        (k, "recovered", f"{k} is no longer stuck, after {_min(now - since)}.", since)
        for k, since in open_.items()
        if k not in found
    ]
    return following, [
        {
            "id": str(uuid5(NAMESPACE_URL, f"{resource}:{kind}:{seed}")),
            "occurred": datetime.fromtimestamp(now, UTC).isoformat(),
            "event": f"spindle.ci.{kind}",
            "resource": {"prefect.resource.id": resource, "prefect.resource.name": resource},
            "related": [],
            "payload": {"summary": summary},
        }
        for resource, kind, summary, seed in changes
    ]


def _log(run_id: str) -> Path:
    return LOGS / f"{run_id}.log"


@task
def read_board() -> Board:
    command = ["journalctl", "-u", "spindle", "-o", "short-unix", "--no-pager"]
    raw = subprocess.run(
        [*command, "--since", HISTORY, "--grep", MATCH],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
    ).stdout
    # "<epoch> <host> <unit>: <message>"
    board = fold(re.sub(r"^(\S+) \S+ \S+: ", r"\1 ", line) for line in raw.splitlines())
    if board.last_finish is None:
        raise RuntimeError("no finished runs in spindle's journal; its log format may have changed")
    return board


def last_output(run: Run) -> float:
    try:
        return max(run.since, _log(run.id).stat().st_mtime)
    except FileNotFoundError:
        return run.since


@task(retries=3, retry_delay_seconds=[2, 5, 10], retry_jitter_factor=1)
async def deliver(events: list[dict]) -> None:
    async with get_client() as client:
        response = await client.request("POST", "/events", json=events)
        response.raise_for_status()


@flow(name="spindle-ci-watch", log_prints=True, timeout_seconds=120)
async def spindle_ci_watch() -> dict[str, Any]:
    state = await Variable.aget(STATE, default={})
    if not isinstance(state, dict):
        raise ValueError("invalid spindle ci watch state")
    board = read_board()

    def limit(run: Run) -> float:
        silences = []
        for run_id in board.passed.get((run.repo, run.workflow), [])[-QUIET_SAMPLES:]:
            if _log(run_id).exists():
                with _log(run_id).open(errors="replace") as log:
                    silences.append(longest_silence(log))
        return quiet_limit(silences)

    def tail(run: Run) -> str:
        if not _log(run.id).exists():
            return "no log yet"
        with _log(run.id).open(errors="replace") as log:
            return last_words(log)

    now = time.time()
    found = problems(board, now, last_output, limit, tail)
    state, events = step(state, found, now)
    if events:
        await deliver(events)
    await Variable.aset(STATE, state, overwrite=True)
    report = {
        "running": [f"{r.repo} {r.workflow}" for r in board.running.values()],
        "waiting": len(board.waiting),
        "stuck": found,
        "emitted": [e["event"] for e in events],
    }
    print(report)
    return report
