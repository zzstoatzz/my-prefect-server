"""Replace all PDS I/O with deterministic local reports."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from mps.atproto_oauth import AuthorizationRequired


def presence_client():
    return nullcontext()


def presence_session(_):
    return nullcontext()


def apply_presence_update(session, report, now):
    with Path("stores").open("a") as f:
        print("store", file=f)
    mode = Path("mode").read_text()
    if mode == "expired":
        raise AuthorizationRequired("private text")
    if mode == "transient" and len(Path("stores").read_text().splitlines()) == 1:
        raise OSError()
    when = report.observedAt + timedelta(seconds=int(mode == "stale"))
    return SimpleNamespace(value=SimpleNamespace(state=report.state, observedAt=when))


def read_presence():
    return SimpleNamespace(
        cid="fixture", value=SimpleNamespace(state="home", observedAt=datetime.now(UTC))
    )
