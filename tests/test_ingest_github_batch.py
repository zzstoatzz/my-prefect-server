"""ingest checks every GitHub issue inside one task run.

One task run per issue made the Prefect server commit ~680 runs and their events
each hour; on 2026-12-26 that kept the server's boot drive over 80% busy for 75s.
"""

import datetime as dt
from functools import partial

import httpx
import pytest
from mps.github import IssueRef
from prefect.logging import disable_run_logger

from flows import ingest
from flows.ingest import fetch_issues, gh_client, record_checks, refs_due

NOW = dt.datetime(2026, 12, 26, 7, tzinfo=dt.UTC)


def _refs(n: int) -> list[IssueRef]:
    return [IssueRef(repo="o/r", number=i, subject_type="Issue") for i in range(n)]


def _run(monkeypatch, handler, refs):
    monkeypatch.setattr(ingest, "ISSUE_RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr(
        ingest, "gh_client", partial(gh_client, transport=httpx.MockTransport(handler))
    )
    with disable_run_logger():
        return fetch_issues.fn(refs, "t")


def test_retries_only_the_failures_and_reports_what_stays_down(monkeypatch):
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
        return httpx.Response(200, json={"title": str(number), "state": "open"})

    items, unfetched = _run(monkeypatch, handler, _refs(5))

    assert sorted(i.number for i in items) == [0, 1, 4]
    assert [r.number for r in unfetched] == [2]
    assert calls == {0: 1, 1: 2, 2: 4, 3: 1, 4: 1}


def test_a_rejected_token_fails_the_task(monkeypatch):
    with pytest.raises(httpx.HTTPStatusError):
        _run(monkeypatch, lambda r: httpx.Response(401), _refs(2))


def test_checked_refs_are_skipped_until_the_recheck_window_passes(tmp_path):
    path = tmp_path / "checks.json"
    refs = _refs(3)
    assert refs_due(refs, path, NOW) == refs

    record_checks(refs[:2], path, NOW)
    assert refs_due(refs, path, NOW + dt.timedelta(hours=3)) == refs[2:]
    assert refs_due(refs, path, NOW + dt.timedelta(hours=4)) == refs


def test_recording_drops_expired_checks(tmp_path):
    path = tmp_path / "checks.json"
    record_checks(_refs(3), path, NOW)
    later = NOW + dt.timedelta(hours=5)
    record_checks(_refs(1), path, later)
    assert path.read_text() == f'{{"o/r/0": {later.timestamp()}}}'
