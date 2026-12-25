import pytest

from flows.spindle_ci_watch import (
    HELD_LIMIT,
    QUIET_DEFAULT,
    STALLED_LIMIT,
    fold,
    last_words,
    longest_silence,
    problems,
    quiet_limit,
    step,
)

T0 = 1_798_182_613.0
CORAL = "3n5i23qr5pc22"


def engine(at, what, job, pipeline, repo="coral", workflow="deploy.yml", extra=""):
    return (
        f"{at} 2026/12/25 01:10:13 INFO spindle/job/engine: {what} job_id={job} "
        f"owner_did=did:plc:o repo_did=did:plc:r repo={repo} pipeline_id={pipeline} "
        f"workflow_id={pipeline}-{workflow} workflow={workflow} {extra}"
    )


def begin(at, job, pipeline):
    return (
        f"{at} 2026/12/25 01:10:13 INFO spindle/job/engine: starting all workflows in "
        f"parallel job_id={job} pipeline={pipeline}"
    )


def enqueue(at, pipeline):
    return (
        f"{at} 2026/12/25 01:10:01 INFO spindle: pipeline enqueued successfully to db id={pipeline}"
    )


CORAL_RUNNING = [
    enqueue(T0 - 8, CORAL),
    begin(T0, 2749, CORAL),
    engine(T0, "workflow started", 2749, CORAL, extra="engine=nixery"),
    enqueue(T0 + 155, "3n5i2ako65q22"),
]


def check(board, now, output=T0, limit=600.0):
    return problems(board, now, lambda run: output, lambda run: limit)


def test_the_coral_run_of_2026_12_25_fires_and_the_plyr_runs_beside_it_do_not():
    board = fold(
        [
            *CORAL_RUNNING,
            engine(T0 + 610, "workflow started", 2744, "3n5hzehynjd22", "plyr.fm", "web.yml"),
        ]
    )
    last = {f"{CORAL}-deploy.yml": T0 + 153, "3n5hzehynjd22-web.yml": T0 + 740}

    def stuck(now):
        return problems(board, now, lambda run: last[run.id], lambda run: 600.0)

    assert stuck(T0 + 700) == {}
    found = stuck(T0 + 760)
    assert list(found) == [f"spindle.run.{CORAL}-deploy.yml"]
    summary = found[f"spindle.run.{CORAL}-deploy.yml"]
    assert "coral deploy.yml has printed nothing for 10 min" in summary
    assert "1 pipelines waiting" in summary


def test_a_chatty_run_fires_once_it_has_held_its_job_too_long():
    board = fold(CORAL_RUNNING[:3])
    assert check(board, T0 + HELD_LIMIT - 1, output=T0 + HELD_LIMIT - 2) == {}
    found = check(board, T0 + HELD_LIMIT, output=T0 + HELD_LIMIT - 2)
    assert "has been running for 45 min" in next(iter(found.values()))


def test_queue_fires_only_when_runs_wait_and_nothing_finishes():
    now = T0 + 155 + STALLED_LIMIT
    board = fold(CORAL_RUNNING)
    assert "spindle.queue" in check(board, now, output=now)
    finished = engine(now - 60, "workflow finished", 1, "p", extra="result=success")
    assert check(fold([*CORAL_RUNNING, finished]), now, output=now) == {}
    assert check(fold(CORAL_RUNNING[:3]), now, output=now) == {}


@pytest.mark.parametrize(
    "ending",
    [
        engine(T0 + 9, "workflow finished", 2749, CORAL, extra='result=cancelled error="x y"'),
        f"{T0 + 9} 2026/12/25 01:28:38 INFO spindle/job/engine: all workflows completed job_id=2749",
        f"{T0 + 9} Stopped tangled spindle (CI runner, microVM engine).",
    ],
)
def test_a_run_ends_when_it_finishes_its_job_completes_or_spindle_stops(ending):
    board = fold([*CORAL_RUNNING, ending])
    assert board.running == {}
    assert list(board.waiting) == ["3n5i2ako65q22"]


def test_quiet_limit_follows_the_workflows_own_passing_runs():
    assert quiet_limit([30, 40]) == QUIET_DEFAULT
    assert quiet_limit([30, 40, 50]) == 600
    assert quiet_limit([300, 400, 350]) == 800
    assert quiet_limit([700, 780, 863]) == 1200


def test_longest_silence_skips_lines_it_cannot_read():
    lines = [
        '{"kind":"data","time":"2026-12-25T01:12:46.124399079-06:00"}',
        "not json",
        '{"kind":"control"}',
        '{"kind":"data","time":"2026-12-25T01:28:38.760699539-06:00"}',
    ]
    assert longest_silence(lines) == pytest.approx(952.6, abs=0.1)
    assert longest_silence([]) == 0


def test_last_words_name_the_step_and_its_last_line():
    lines = [
        '{"kind":"control","content":"deploy to fly.io","step_status":"start"}',
        '{"kind":"data","content":"fetching  dep","time":"2026-12-25T01:12:46.124-06:00"}',
        '{"kind":"data","content":"","time":"2026-12-25T01:12:47.124-06:00"}',
    ]
    assert last_words(lines) == (
        "step: deploy to fly.io. last output: fetching dep (at 2026-12-25T01:12:46 heavypad time)"
    )
    assert last_words(lines[:1]) == "step: deploy to fly.io. last output: none in this step"


def test_an_incident_opens_once_and_recovers_once():
    key = f"spindle.run.{CORAL}-deploy.yml"
    state, events = step({}, {key: "stuck"}, T0)
    assert [e["event"] for e in events] == ["spindle.ci.stuck"]
    state, again = step(state, {key: "still stuck"}, T0 + 300)
    assert again == [] and state == {key: T0}
    state, closed = step(state, {}, T0 + 600)
    assert state == {} and [e["event"] for e in closed] == ["spindle.ci.recovered"]
    assert closed[0]["resource"]["prefect.resource.id"] == key
    assert closed[0]["id"] != events[0]["id"]
