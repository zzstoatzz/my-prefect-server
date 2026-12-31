"""Replace network observations only in the disposable integration test."""

from pathlib import Path

from flows import real_probe


def sample(name, link, notified, token):
    scenario = Path("scenario").read_text()
    if name == "evergreen":
        if scenario == "broken":
            raise RuntimeError("stale inventory")
        if not Path("retried").exists():
            Path("retried").touch()
            raise TimeoutError("transient")
        return []
    if name == "zds":
        if notified == "1.2.3":
            return {"row": "| zds follow | ok | current |", "events": [], "update": None}
        return {
            "row": "| zds follow | **ROLL AVAILABLE** | behind |",
            "events": [
                {
                    "event": "zds.behind",
                    "resource": {"prefect.resource.id": "zds-follow"},
                    "payload": {"summary": "fixture", "version": "1.2.3"},
                }
            ],
            "update": "1.2.3",
        }
    if name == "fly":
        raise RuntimeError("optional collection unavailable")
    return {"name": name, "healthy": name != "hub", "detail": "test"}


real_probe.probe = sample
real_probe.main()
