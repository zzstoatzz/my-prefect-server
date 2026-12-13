import json
from datetime import UTC, datetime, timedelta

import pytest
from mps.alerts.hub import create_hub
from mps.alerts.projections import discovery_pool, outcomes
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


def reader(path):
    return create_hub(DESKTOP, TOKEN, path).http_app(
        stateless_http=True, json_response=True, allowed_hosts=[HOST]
    )


def test_catalog_and_reads_agree_and_do_not_leak_across_requests(tmp_path):
    path = tmp_path / "context.json"
    path.write_text(
        json.dumps(
            {
                "context_catalog": {"checked_at": datetime.now(UTC).isoformat()},
                "fastmcp_triage": sample(),
                "discovery_pool": {
                    "authors": [
                        {"handle": "private", "sample_posts": [{"uri": "at://p", "text": "hi"}]}
                    ]
                },
            }
        )
    )
    app = reader(path)
    with TestClient(app, base_url=f"http://{HOST}", client=(OTHER, 1)) as c:
        assert set(call(c, "list_hub_assets")["structuredContent"]) == {"fastmcp_outcomes"}
        assert set(call(c, "list_hub_assets", token=TOKEN)["structuredContent"]) == {
            "fastmcp_outcomes",
            "discovery_samples",
            "discovery_pool",
            "fastmcp_triage",
            "context_catalog",
        }
        assert call(c, "read_hub_asset", {"asset": "hub_reads"}, TOKEN)["isError"]
        assert call(c, "read_hub_asset", {"asset": "discovery_samples"}, TOKEN)[
            "structuredContent"
        ] == {"posts": [{"uri": "at://p", "text": "hi"}]}
        assert call(c, "read_hub_asset", {"asset": "discovery_samples"})["isError"]
        assert call(c, "read_hub_asset", {"asset": "fastmcp_outcomes"}, "wrong")["isError"]
        for key in ("discovery_pool", "fastmcp_triage", "context_catalog"):
            assert call(c, "read_hub_asset", {"asset": key})["isError"]
        assert c.get("/outcomes.json").json() == outcomes(sample())
    with TestClient(app, base_url=f"http://{HOST}", client=(DESKTOP, 1)) as c:
        assert "hub_reads" in call(c, "list_hub_assets")["structuredContent"]
        assert call(c, "read_hub_asset", {"asset": "email"})["isError"]
        assert call(c, "read_hub_asset", {"asset": "hub_reads"})["structuredContent"]["reads"] == [
            {"reader": "floor", "asset": "fastmcp_outcomes", "count": 1},
            {"reader": "phi", "asset": "discovery_samples", "count": 1},
        ]


@pytest.mark.parametrize("state", ["missing", "invalid", "stale"])
def test_upstream_failure_is_not_empty_success_or_a_read(tmp_path, state):
    path = tmp_path / "context.json"
    if state == "invalid":
        path.write_text("private error")
    if state == "stale":
        path.write_text(
            json.dumps(
                {
                    "context_catalog": {
                        "checked_at": (datetime.now(UTC) - timedelta(hours=4)).isoformat()
                    },
                    "fastmcp_triage": sample(),
                }
            )
        )
    app = reader(path)
    with TestClient(app, base_url=f"http://{HOST}", client=(DESKTOP, 1)) as c:
        assert c.get("/outcomes.json").status_code == 503
        result = call(c, "read_hub_asset", {"asset": "fastmcp_outcomes"})
        assert result["isError"] and "private error" not in str(result)
        assert not call(c, "read_hub_asset", {"asset": "hub_reads"})["structuredContent"]["reads"]


def test_discovery_reserves_backfill_candidates_without_exposing_extra_fields():
    def post(text, did="did:plc:a"):
        return {
            "text": text,
            "uri": f"at://{did}/app.bsky.feed.post/{len(text)}",
            "liked_at": "today",
        }

    row = {"did": "did:plc:a", "handle": "a.test", "last_liked_at": "today", "likes_in_window": 8}

    rows = [
        {**row, "sample_posts": [post(" "), post("wrong", "other")]},
        {
            **row,
            "secret": 1,
            "sample_posts": [
                post("hi"),
                {**post("a longer sample"), "secret": 2},
                post(""),
                post("outside cap"),
            ],
        },
        {**row, "sample_posts": [post("duplicate")]},
    ]
    assert discovery_pool(rows) == {
        "authors": [{**row, "sample_posts": [post("a longer sample"), post("hi")]}]
    }
