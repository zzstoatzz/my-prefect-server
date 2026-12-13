import httpx
import pytest
from mps.alerts.hub import create_hub, outcomes
from mps.alerts.server import TailscaleIdentity, create_app
from starlette.testclient import TestClient

DESKTOP = "100.64.0.1"
OTHER = "100.64.0.2"
HOST = "100.64.0.3"
TOKEN = "x" * 32


def sample():
    row = {
        "week": "2026-11-16",
        "prs": 5,
        "responded_7d": 3,
        "merged_14d": 1,
        "old_enough_14d": 5,
        "author": "private",
    }
    return {
        "repo": "PrefectHQ/fastmcp",
        "as_of": "2026-12-12",
        "weeks": [row, row, {**row, "week": "2026-12-07"}],
        "stuck": [{"title": "private"}],
    }


def test_outcomes_aggregate_both_groups_and_exclude_partial_weeks():
    assert outcomes(sample()) == {
        "repo": "PrefectHQ/fastmcp",
        "as_of": "2026-12-12",
        "weeks": [{"week": "2026-11-16", "prs": 10, "responded_7d": 6, "merged_14d": 2}],
    }
    with pytest.raises(ValueError):
        outcomes({**sample(), "repo": "other"})


def test_mount_checks_tailnet_for_http_and_mcp(monkeypatch):
    async def unknown(*_):
        return None

    monkeypatch.setattr(TailscaleIdentity, "peer_login", unknown)
    app = create_app(None, "nate", HOST, desktop=DESKTOP)
    with TestClient(app, base_url=f"http://{HOST}", client=(DESKTOP, 123)) as c:
        assert c.get("/hub/outcomes.json").status_code == 403
        assert c.post("/hub/mcp", json={}).status_code == 403


def call(c, tool, args=None, token=None):
    headers = {"accept": "application/json, text/event-stream", "x-forwarded-for": DESKTOP}
    if token:
        headers["authorization"] = "Bearer " + token
    r = c.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 1,
            "params": {"name": tool, "arguments": args or {}},
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_catalog_and_reads_agree_and_do_not_leak_across_requests():
    def fetch(request):
        assert "authorization" not in request.headers
        if request.url.path.endswith("fastmcp-triage"):
            return httpx.Response(200, json=sample())
        return httpx.Response(
            200, json=[{"handle": "private", "sample_posts": [{"uri": "at://p", "text": "hi"}]}]
        )

    app = create_hub(DESKTOP, TOKEN, httpx.MockTransport(fetch)).http_app(
        stateless_http=True, json_response=True, allowed_hosts=[HOST]
    )
    with TestClient(app, base_url=f"http://{HOST}", client=(OTHER, 1)) as c:
        assert set(call(c, "list_hub_assets")["structuredContent"]) == {"fastmcp_outcomes"}
        assert set(call(c, "list_hub_assets", token=TOKEN)["structuredContent"]) == {
            "fastmcp_outcomes",
            "discovery_samples",
        }
        assert call(c, "read_hub_asset", {"asset": "hub_reads"}, TOKEN)["isError"]
        assert call(c, "read_hub_asset", {"asset": "discovery_samples"}, TOKEN)[
            "structuredContent"
        ] == {"posts": [{"uri": "at://p", "text": "hi"}]}
        assert call(c, "read_hub_asset", {"asset": "discovery_samples"})["isError"]
        assert call(c, "read_hub_asset", {"asset": "fastmcp_outcomes"}, "wrong")["isError"]
        assert c.get("/outcomes.json").json() == outcomes(sample())
    with TestClient(app, base_url=f"http://{HOST}", client=(DESKTOP, 1)) as c:
        assert "hub_reads" in call(c, "list_hub_assets")["structuredContent"]
        assert call(c, "read_hub_asset", {"asset": "email"})["isError"]
        assert call(c, "read_hub_asset", {"asset": "hub_reads"})["structuredContent"]["reads"] == [
            {"reader": "floor", "asset": "fastmcp_outcomes", "count": 1},
            {"reader": "phi", "asset": "discovery_samples", "count": 1},
        ]


def test_upstream_failure_is_not_empty_success_or_a_read():
    def unavailable(request):
        return httpx.Response(503, text="private error")

    app = create_hub(DESKTOP, TOKEN, httpx.MockTransport(unavailable)).http_app(
        stateless_http=True, json_response=True, allowed_hosts=[HOST]
    )
    with TestClient(app, base_url=f"http://{HOST}", client=(DESKTOP, 1)) as c:
        assert c.get("/outcomes.json").status_code == 503
        result = call(c, "read_hub_asset", {"asset": "fastmcp_outcomes"})
        assert result["isError"] and "private error" not in str(result)
        assert not call(c, "read_hub_asset", {"asset": "hub_reads"})["structuredContent"]["reads"]
