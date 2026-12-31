"""Fleet health: Evergreen's complete inventory, Stream deep checks, and extra data surfaces.

Born 2026-08-12, the morning after a day of diagnosing stream by hand. The
things that needed discovering with ad-hoc probes are exactly what this flow
watches:

  - a live tail that serves but does not advance (seq must move between reads,
    or events must still be arriving while a repair holds the seq)
  - seals that stall ingest (seal duration from /metrics)
  - compaction quietly not running (watermark commit age vs its interval)
  - a wedged consumer-facing surface while /status still says "live"

Design constraints, both learned the hard way:

  - This runs on the home box (heavypad). Everything here is curl-weight HTTP
    GETs — a few KB per run. No websockets, no subscribe windows, no firehose
    sampling from a residential connection.
  - One healthy sample is not proof, and one bad sample is not an incident.
    The stream deep check reads /status twice across a 20s window before
    calling the tail stuck, any shallow check gets one retry before it
    counts as down, and a failure Evergreen's Worker reports is probed again
    from here before it counts as down.

Failure semantics: a failed flow run means the sweep itself could not run
(a check task errored out even after retry). Unhealthy targets are a
*finding*, not a flow failure — they're logged as warnings, recorded in the
markdown artifact, and emitted as a `fleet-health.unhealthy` event for
automations to page on. Both messages are read in discord by a person, so
each names the check, what it saw, and where to look next.

The Evergreen report reader uses the package's existing httpx and pydantic dependencies.
"""

import time
import urllib.request
from dataclasses import dataclass

from prefect import flow, get_run_logger, task
from prefect.artifacts import create_markdown_artifact
from prefect.events import emit_event
from prefect.states import Failed, State

from flows.evergreen_checks import INVENTORY_URL, STATUS_URL, check_evergreen
from flows.fleet_events import unhealthy_payload
from flows.fly_observations import observation_rows, observe_fly
from flows.recovery_events import publish_exhausted_recovery
from flows.zds_follow import Follow, zds_follow

TIMEOUT_S = 10
TAIL_WINDOW_S = 20
SHALLOW_RETRY_DELAY_S = 15

# the watermark lag (tip minus watermark, in seconds of history) oscillates
# between one and ~two 12h intervals plus a pass duration in healthy steady
# state; sustained growth past 48h is the 2026-08-10 drought signature.
COMPACTION_MAX_LAG_S = 48 * 3600
SEAL_MAX_S = 10.0

# stream holds ingest closed at startup until the tombstone rebuild finishes
# (measured ~4 min on 2026-08-16). A non-advancing tail inside this window is
# a deploy booting, not an outage — report it as "starting", don't page. A
# process that is still stuck past the grace pages on the next sweep, and a
# crash-loop keeps failing the shallow site check regardless.
STARTUP_GRACE_S = 6 * 60

# a large account repair holds "upstream seq" until its rows are written, while
# live events keep flowing; this counter goes flat only when they stop too
EVENTS_RECEIVED = "jetstream_livestream_events_received_total"

STREAM_DEEP = "stream (deep)"
EVERGREEN = "Evergreen inventory"

NEXT_STEP = {
    EVERGREEN: (
        f"compare Evergreen's live results ({STATUS_URL}) with its published inventory"
        f" ({INVENTORY_URL}). No Evergreen endpoint was checked this sweep."
    ),
    STREAM_DEEP: (
        "open https://stream.waow.tech/status and /metrics. Tail advance, seals, and"
        " compaction were not checked this sweep."
    ),
}
DEFAULT_NEXT_STEP = "open the run below and read the task's logs."

SUPPLEMENTAL_CHECKS: list[tuple[str, str]] = [
    ("relay-eval", "https://relay-eval.waow.tech/api/latest"),
    ("jetstream.waow.tech", "https://jetstream.waow.tech/"),
    ("hub", "https://hub.waow.tech/api/costs.json"),
    # the autofix revise path (mps.pull_comment_bridge); 503 once its stream
    # subscription has been down past STALE_AFTER_S. localhost: both run on heavypad
    ("pull-comment-bridge", "http://127.0.0.1:8791/health"),
    # 503 when noti's sweep cron stops ticking or its due accounts stop refreshing;
    # the JSON body says which (observe skill in the noti repo)
    ("noti sync", "https://noti.waow.tech/health/sync"),
]


@dataclass
class CheckResult:
    name: str
    healthy: bool
    detail: str


@dataclass
class BrokenCheck:
    """A check task that errored after its retries, so its target went unchecked."""

    name: str
    error: str


def _get(url: str) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "fleet-health/1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return resp.status, resp.read()


def _status_fields(body: str) -> dict[str, str]:
    fields = {}
    for line in body.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            fields[" ".join(parts[0].split())] = parts[1].strip()
    return fields


def _status_int(body: str, label: str) -> int | None:
    for line in body.splitlines():
        if line.strip().startswith(label):
            digits = "".join(c for c in line if c.isdigit())
            if digits:
                return int(digits)
    return None


def _uptime_seconds(raw: str | None) -> int | None:
    """Parse /status uptime strings like '38s', '42m', '1h 3m', '11d 6h'."""
    if not raw:
        return None
    total, num = 0, ""
    units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    for ch in raw:
        if ch.isdigit():
            num += ch
        elif ch in units and num:
            total += int(num) * units[ch]
            num = ""
        elif ch == " ":
            continue
        else:
            return None
    return total if not num else None


def _metric(metrics: str, name: str) -> float | None:
    for line in metrics.splitlines():
        if line.startswith(name) and (line[len(name)] in " {"):
            try:
                return float(line.rsplit(None, 1)[-1])
            except ValueError:
                return None
    return None


def _stream_metrics() -> str:
    return _get("https://stream.waow.tech/metrics")[1].decode()


@task(retries=1, retry_delay_seconds=15)
def check_stream_deep() -> CheckResult:
    """The checks unique to stream: tail advance, seal cost, compaction age."""
    logger = get_run_logger()
    problems: list[str] = []

    st, body_a = _get("https://stream.waow.tech/status")
    if st != 200:
        return CheckResult(STREAM_DEEP, False, f"/status returned {st}")
    seq_a = _status_int(body_a.decode(), "upstream seq")
    events_a = _metric(_stream_metrics(), EVENTS_RECEIVED)

    time.sleep(TAIL_WINDOW_S)
    _, body_b = _get("https://stream.waow.tech/status")
    text_b = body_b.decode()
    seq_b = _status_int(text_b, "upstream seq")
    metrics = _stream_metrics()
    events_b = _metric(metrics, EVENTS_RECEIVED)

    starting = False
    repair_events: float | None = None
    uptime_s = _uptime_seconds(_status_fields(text_b).get("uptime"))
    if seq_a is None or seq_b is None:
        problems.append("could not parse upstream seq from /status")
    elif seq_b <= seq_a:
        if uptime_s is not None and uptime_s < STARTUP_GRACE_S:
            # deploy booting: ingest holds until the tombstone rebuild ends
            starting = True
        elif events_a is not None and events_b is not None and events_b > events_a:
            repair_events = events_b - events_a
        else:
            # "state live" only means the process serves; the tail is alive
            # only if the seq or the event count moved across the window
            events = (
                f"{EVENTS_RECEIVED} unreadable"
                if events_a is None or events_b is None
                else f"events received +{events_b - events_a:.0f}"
            )
            problems.append(
                f"tail not advancing: seq {seq_a} -> {seq_b}, {events} over {TAIL_WINDOW_S}s"
            )

    seal_sum = _metric(metrics, "jetstream_segment_seal_duration_seconds_sum")
    seal_count = _metric(metrics, "jetstream_segment_seal_duration_seconds_count")
    if seal_sum is not None and seal_count:
        mean_seal = seal_sum / seal_count
        if mean_seal > SEAL_MAX_S:
            problems.append(f"mean seal duration {mean_seal:.1f}s (> {SEAL_MAX_S}s) this process")

    wm_lag = _metric(metrics, "jetstream_compaction_watermark_lag_seconds")
    if wm_lag is not None and wm_lag > COMPACTION_MAX_LAG_S:
        problems.append(
            f"compaction watermark lag {wm_lag / 3600:.1f}h (> {COMPACTION_MAX_LAG_S / 3600:.0f}h)"
        )

    fields = _status_fields(text_b)
    detail = (
        f"seq +{(seq_b or 0) - (seq_a or 0)}/{TAIL_WINDOW_S}s, "
        f"phase {fields.get('phase', '?')}, uptime {fields.get('uptime', '?')}"
    )
    if starting:
        detail = f"starting (tail held for startup rebuild): {detail}"
    if repair_events is not None:
        detail = f"seq held, events still arriving (+{repair_events:.0f}): {detail}"
    if problems:
        for p in problems:
            logger.warning("stream: %s", p)
        return CheckResult(STREAM_DEEP, False, "; ".join(problems))
    return CheckResult(STREAM_DEEP, True, detail)


def _shallow(name: str, url: str) -> CheckResult:
    try:
        st, _ = _get(url)
    except Exception as exc:
        return CheckResult(name, False, f"{type(exc).__name__}: {exc}")
    return CheckResult(name, st == 200, f"HTTP {st}")


@task
def check_url(name: str, url: str, retry_delay_s: float = SHALLOW_RETRY_DELAY_S) -> CheckResult:
    result = _shallow(name, url)
    if not result.healthy:
        time.sleep(retry_delay_s)
        result = _shallow(name, url)
    return result


def summarize(
    results: list[CheckResult | BrokenCheck],
) -> tuple[list[str], list[str], list[BrokenCheck]]:
    """Split sweep results into table rows, unhealthy findings, and checks
    that themselves failed to run. Only the last group fails the flow."""
    rows = ["| target | state | detail |", "| --- | --- | --- |"]
    unhealthy: list[str] = []
    broken_checks: list[BrokenCheck] = []
    for r in results:
        if isinstance(r, CheckResult):
            mark = "ok" if r.healthy else "**DOWN**"
            rows.append(f"| {r.name} | {mark} | {r.detail} |")
            if not r.healthy:
                unhealthy.append(f"{r.name}: {r.detail}")
        else:
            rows.append(f"| {r.name} | **CHECK ERRORED** | {r.error} |")
            broken_checks.append(r)
    return rows, unhealthy, broken_checks


def broken_sweep_message(broken: list[BrokenCheck]) -> str:
    """The Failed state's message, which `flow-run failure -> discord` posts verbatim."""
    lines = [f"Sweep incomplete: {len(broken)} check(s) errored, so their targets went unchecked."]
    for b in broken:
        lines.append(f"\n{b.name} errored: {b.error}")
        lines.append(f"Next: {NEXT_STEP.get(b.name, DEFAULT_NEXT_STEP)}")
    return "\n".join(lines)[:1600]


def _named(name: str, result: object) -> CheckResult | BrokenCheck:
    if isinstance(result, CheckResult):
        return result
    return BrokenCheck(name, str(result) or type(result).__name__)


@flow(log_prints=True)
def fleet_health() -> State | None:
    logger = get_run_logger()

    deep_future = check_stream_deep.submit()
    evergreen_future = check_evergreen.submit()
    fly_future = observe_fly.submit()
    follow_future = zds_follow.submit()
    shallow_futures = [(name, check_url.submit(name, url)) for name, url in SUPPLEMENTAL_CHECKS]
    results = [_named(STREAM_DEEP, deep_future.result(raise_on_failure=False))]
    results += [_named(name, f.result(raise_on_failure=False)) for name, f in shallow_futures]
    evergreen = evergreen_future.result(raise_on_failure=False)
    if isinstance(evergreen, list):
        results += [CheckResult(f"{f.project}/{f.name}", f.healthy, f.detail) for f in evergreen]
        logger.info("Evergreen inventory: %d endpoints checked", len(evergreen))
    else:
        results.append(_named(EVERGREEN, evergreen))

    rows, unhealthy, broken_checks = summarize(results)
    follow = follow_future.result(raise_on_failure=False)
    if isinstance(follow, Follow):
        rows.append(follow.row())
    else:
        logger.warning("zds follow check errored: %s", follow)
        rows.append(f"| zds follow | **CHECK ERRORED** | {follow} |")
    fly = fly_future.result(raise_on_failure=False)
    operational_rows = observation_rows(fly)
    publish_exhausted_recovery(evergreen, fly)

    create_markdown_artifact(
        key="fleet-health",
        markdown="\n".join([*rows, *operational_rows]),
        description="latest fleet health sweep",
    )

    for line in rows[2:]:
        logger.info(line)
    for line in operational_rows:
        logger.info("operational observation: %s", line)
    if unhealthy:
        logger.warning("%d unhealthy: %s", len(unhealthy), " | ".join(unhealthy))
        emit_event(
            event="fleet-health.unhealthy",
            resource={"prefect.resource.id": "fleet-health"},
            payload=unhealthy_payload(unhealthy),
        )
    if broken_checks:
        return Failed(message=broken_sweep_message(broken_checks))
    return None
