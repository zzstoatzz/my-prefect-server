"""Alert payloads shared by fleet-health and mcp-fleet-health.

mcp-fleet-health runs with only prefect and fastmcp installed, so this module
must not import mps or another flow module.
"""

INVENTORY_URL = "https://nate.tngl.io/services.json"
STATUS_URL = "https://evergreen-proxy.n8-3e9.workers.dev/status"


RUN_URL = "https://prefect-server.waow.tech/runs/flow-run/{id}"


def run_link() -> str:
    from prefect.runtime import flow_run
    from prefect.settings import PREFECT_UI_URL

    if not flow_run.id:
        return ""
    base = PREFECT_UI_URL.value()
    return (
        f"{base.rstrip('/')}/runs/flow-run/{flow_run.id}"
        if base
        else RUN_URL.format(id=flow_run.id)
    )


def unhealthy_payload(unhealthy: list[str], link: str | None = None) -> dict[str, object]:
    """`fleet unhealthy -> discord` renders `summary`; discord caps a message at 2000."""
    if link is None:
        link = run_link()
    tail = f"\nrun: {link}" if link else ""
    return {"unhealthy": unhealthy, "summary": "\n".join(unhealthy)[: 1800 - len(tail)] + tail}
