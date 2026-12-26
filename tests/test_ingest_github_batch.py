"""ingest checks GitHub issues in one task run, and re-checks stored ones every 4h.

One task run per issue made the Prefect server commit ~680 runs and their events
each hour; on 2026-12-26 that kept the server's boot drive over 80% busy for 75s.
"""

from contextlib import nullcontext
from functools import partial

import duckdb
import httpx
import pytest
from mps.db import write_github_issues
from mps.github import IssueOrPR, IssueRef
from prefect import flow
from prefect.logging import disable_run_logger
from prefect.settings import PREFECT_LOCAL_STORAGE_PATH, temporary_settings

from flows import ingest
from flows.ingest import fetch_batch, gh_client, recheck_open_issues
from tests.harness import prefect_test_harness


def _ref(number: int, repo: str = "o/r") -> IssueRef:
    return IssueRef(repo=repo, number=number, subject_type="Issue")


def _stored(number: int, repo: str = "o/r") -> IssueOrPR:
    return IssueOrPR(
        repo=repo,
        number=number,
        type="Issue",
        title="old",
        state="open",
        body="",
        url="",
        labels=[],
        created_at="",
        updated_at="",
        user="someone",
        comments=0,
        reactions_total=0,
    )


def _open(number: str, repo: str = "o/r", state: str = "open") -> httpx.Response:
    url = f"https://github.com/{repo}/issues/{number}"
    return httpx.Response(200, json={"title": "new", "state": state, "html_url": url})


@pytest.fixture
def github(monkeypatch):
    def use(handler):
        monkeypatch.setattr(ingest, "ISSUE_RETRY_DELAYS", (0, 0, 0))
        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(ingest, "gh_client", partial(gh_client, transport=transport))

    return use


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "analytics.duckdb")
    monkeypatch.setenv("ANALYTICS_DB_PATH", path)
    monkeypatch.setattr(ingest, "analytics_write_slot", nullcontext)
    monkeypatch.setattr("mps.db.analytics_write_slot", nullcontext)
    return path


def _states(path: str) -> dict[tuple[str, int], str]:
    with duckdb.connect(path, read_only=True) as con:
        rows = con.execute("SELECT repo, number, state FROM raw_github_issues").fetchall()
    return {(repo, number): state for repo, number, state in rows}


def test_retries_only_the_failures_and_reports_what_stays_down(github):
    calls: dict[int, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        number = int(request.url.path.rsplit("/", 1)[1])
        calls[number] = calls.get(number, 0) + 1
        if number == 1 and calls[number] == 1:
            raise httpx.ReadTimeout("blip")
        if number == 2:
            return httpx.Response(502)
        if number == 3:
            return httpx.Response(410)
        return _open(str(number))

    github(handler)
    with disable_run_logger():
        batch = fetch_batch([_ref(n) for n in range(5)], "t")

    assert sorted(i.number for i in batch.items) == [0, 1, 4]
    assert batch.missing == [_ref(3)]
    assert batch.unreachable == [_ref(2)]
    assert calls == {0: 1, 1: 2, 2: 4, 3: 1, 4: 1}


def test_a_rejected_token_raises(github):
    github(lambda r: httpx.Response(401))
    with disable_run_logger(), pytest.raises(httpx.HTTPStatusError):
        fetch_batch([_ref(1)], "t")


def test_recheck_closes_what_github_no_longer_has(github, db):
    def handler(request: httpx.Request) -> httpx.Response:
        repo, number = request.url.path.removeprefix("/repos/").split("/issues/")
        if repo == "o/private" or number == "3":
            return httpx.Response(404)
        if repo == "o/old":
            return _open(number, repo="o/new")
        return _open(number, state="closed" if number == "2" else "open")

    github(handler)
    write_github_issues(
        [*(_stored(n) for n in (1, 2, 3)), _stored(4, "o/old"), _stored(5, "o/private")], db
    )
    with disable_run_logger():
        summary = recheck_open_issues.fn("t")

    assert summary == {"checked": 5, "fetched": 3, "gone": 2}
    assert _states(db) == {
        ("o/r", 1): "open",
        ("o/r", 2): "closed",
        ("o/r", 3): "gone",
        ("o/old", 4): "gone",
        ("o/new", 4): "open",
        # every issue in the repo 404s: more likely lost access than deletions
        ("o/private", 5): "open",
    }


def test_recheck_is_cached_across_runs_and_tokens_but_failures_are_not(github, db, tmp_path):
    calls: list[str] = []
    down = True

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(502) if down else _open("1")

    @flow
    def run(token: str) -> str | None:
        return recheck_open_issues(token, return_state=True).name

    github(handler)
    write_github_issues([_stored(1)], db)
    with (
        prefect_test_harness(),
        temporary_settings({PREFECT_LOCAL_STORAGE_PATH: tmp_path / "results"}),
    ):
        assert run("a") == "Failed"
        down = False
        calls.clear()
        assert run("a") == "Completed"
        assert run("rotated") == "Cached"
    assert len(calls) == 1
