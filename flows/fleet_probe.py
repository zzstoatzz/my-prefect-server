"""Read-only fleet probes and report formatting for the Blood flow.

One JSON request on stdin, one JSON result on stdout. No Prefect runtime.
Only the Blood parent publishes events, artifacts and the notification cursor.
"""

import json
import sys
from dataclasses import asdict

from flows.fleet_events import RUN_URL, unhealthy_payload
from flows.fleet_health import (
    EVERGREEN,
    STREAM_DEEP,
    SUPPLEMENTAL_CHECKS,
    BrokenCheck,
    CheckResult,
    broken_sweep_message,
    check_stream_deep,
    check_url,
    summarize,
)


def probe(name: str, link: str, notified: str | None, token: str):
    if name == "stream":
        return asdict(check_stream_deep())
    if name == "evergreen":
        from flows.evergreen_checks import check_evergreen

        return [asdict(x) for x in check_evergreen()]
    if name == "fly":
        from flows.fly_observations import observe_fly

        return [x.model_dump(mode="json") for x in observe_fly(token=token)]
    if name == "zds":
        from flows.zds_follow import zds_follow

        follow, events, update = zds_follow(token=token, notified=notified, link=link)
        return {"row": follow.row(), "events": events, "update": update}
    return asdict(check_url(name, dict(SUPPLEMENTAL_CHECKS)[name]))


def report(checks: dict, link: str) -> dict:
    from pydantic import TypeAdapter

    from flows.evergreen_checks import Finding
    from flows.fly_observations import Observation, observation_rows
    from flows.recovery_events import exhausted_recovery

    results: list[CheckResult | BrokenCheck] = []
    for key, name in [("stream", STREAM_DEEP), *((key, key) for key, _ in SUPPLEMENTAL_CHECKS)]:
        item = checks[key]
        results.append(BrokenCheck(name, item["error"]) if "error" in item else CheckResult(**item))
    inventory = checks["evergreen"]
    findings = None
    if isinstance(inventory, list):
        findings = TypeAdapter(list[Finding]).validate_python(inventory)
        results.extend(CheckResult(f"{x.project}/{x.name}", x.healthy, x.detail) for x in findings)
    else:
        results.append(BrokenCheck(EVERGREEN, inventory["error"]))
    rows, unhealthy, broken = summarize(results)
    follow = checks["zds"]
    rows.append(
        follow["row"]
        if "row" in follow
        else f"| zds follow | **CHECK ERRORED** | {follow['error']} |"
    )
    fly = checks["fly"]
    observations = (
        TypeAdapter(list[Observation]).validate_python(fly) if isinstance(fly, list) else None
    )
    rows.extend(observation_rows(observations))
    events = list(follow.get("events", []))
    if recovery := exhausted_recovery(findings, observations, link):
        events.append(recovery)
    if unhealthy:
        events.append(
            {
                "event": "fleet-health.unhealthy",
                "resource": {"prefect.resource.id": "fleet-health"},
                "payload": unhealthy_payload(unhealthy, link),
            }
        )
    return {
        "rows": rows,
        "warnings": unhealthy,
        "events": events,
        "update": follow.get("update"),
        "failure": broken_sweep_message(broken) if broken else "",
    }


def main():
    request = json.load(sys.stdin)
    link = RUN_URL.format(id=request["run"])
    name = request["name"]
    token = request.get("token", "")
    try:
        value = (
            report(request["checks"], link)
            if name == "report"
            else probe(name, link, request.get("notified"), token)
        )
    except Exception as exc:
        # Validation errors may include response bodies. Keep those out of events.
        detail = str(exc).splitlines()[0] if str(exc) else ""
        if token:
            detail = detail.replace(token, "[redacted]")
        value = {"error": f"{type(exc).__name__}: {detail[:400]}"}
    print(json.dumps(value, default=str, allow_nan=False))


if __name__ == "__main__":
    main()
