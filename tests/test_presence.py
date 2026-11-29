from datetime import UTC, datetime, timedelta

import pytest
from mps.presence import Presence, proposed_action
from pydantic import ValidationError


@pytest.mark.parametrize(
    "state,seconds_old,expected",
    [
        ("home", 0, "ARRIVAL_LOOK"),
        ("away", 0, "LIGHTS_OFF"),
        ("unknown", 0, "NO_CHANGE"),
        ("away", 301, "LIGHTS_OFF"),
        ("home", 86400, "ARRIVAL_LOOK"),
        ("away", 86400, "LIGHTS_OFF"),
        ("home", -1, "NO_CHANGE"),
    ],
)
def test_presence_policy(state, seconds_old, expected):
    now = datetime.now(UTC)
    presence = Presence(state=state, observedAt=now - timedelta(seconds=seconds_old))
    assert proposed_action(presence, now) == expected


def test_presence_requires_timezone():
    with pytest.raises(ValidationError):
        Presence(state="home", observedAt="2026-09-05T12:00:00")


def test_presence_update_rejects_coordinates():
    from mps.presence import PresenceUpdate

    with pytest.raises(ValidationError):
        PresenceUpdate.model_validate(
            {"state": "home", "observedAt": "2026-09-05T12:00:00Z", "latitude": 41.8}
        )


@pytest.mark.parametrize("seconds_newer,expected_writes", [(-60, 0), (0, 0), (60, 1)])
def test_update_orders_reports_and_verifies_readback(seconds_newer, expected_writes):
    import json

    import httpx
    from mps.presence import COLLECTION, OWNER, SPACE, PresenceUpdate, apply_presence_update

    at = datetime(2026, 9, 5, 12, tzinfo=UTC)
    value = {"$type": COLLECTION, "state": "away", "observedAt": at.isoformat()}
    writes = []

    def handle(request):
        nonlocal value
        if request.method == "POST":
            body = json.loads(request.content)
            assert body["space"] == SPACE
            assert body["repo"] == OWNER
            assert body["collection"] == COLLECTION
            assert body["rkey"] == "self"
            value = body["record"]
            writes.append(value)
        return httpx.Response(
            200,
            json={"uri": f"{SPACE}/{OWNER}/{COLLECTION}/self", "cid": "test-cid", "value": value},
        )

    with httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(handle)) as c:
        report = PresenceUpdate(state="home", observedAt=at + timedelta(seconds=seconds_newer))
        result = apply_presence_update(c, report, at + timedelta(minutes=2))  # ty: ignore[invalid-argument-type]
    assert len(writes) == expected_writes
    assert result.value.state == ("home" if expected_writes else "away")


def test_presence_client_targets_the_owners_resolved_pds(monkeypatch):
    from mps import presence

    resolved = []

    def resolve(did):
        resolved.append(did)
        return "https://pds.test"

    monkeypatch.setattr(presence, "resolve_pds", resolve)
    with presence.presence_client() as client:
        assert client.base_url == "https://pds.test"
    assert resolved == [presence.OWNER]
    assert f"at:space/{presence.OWNER}/io.zzstoatzz.home.space/home" == presence.SPACE


def test_grant_names_only_the_presence_record():
    from mps.presence import OAUTH_CLIENT, OWNER

    scopes = OAUTH_CLIENT.scope.split()
    assert scopes == [
        "atproto",
        f"space:io.zzstoatzz.home.space?authority={OWNER}&skey=home"
        "&collection=io.zzstoatzz.home.presence&action=read&action=create&action=update",
    ]


def test_lapsed_grant_says_what_the_owner_must_do(tmp_path, monkeypatch):
    import httpx
    from mps import presence
    from mps.atproto_oauth import AuthorizationRequired

    monkeypatch.setenv("PRESENCE_OAUTH_DIR", str(tmp_path))
    with (
        httpx.Client(base_url="https://pds.test") as client,
        pytest.raises(AuthorizationRequired, match="just presence-authorize"),
        presence.presence_session(client),
    ):
        pass


def test_edge_publishes_the_metadata_the_worker_authenticates_with():
    import json
    import re
    from pathlib import Path

    from mps.presence import OAUTH_CLIENT

    config = (Path(__file__).parents[1] / "deploy/prefect-edge/nginx.conf").read_text()
    path = OAUTH_CLIENT.client_id.removeprefix("https://prefect-server.waow.tech")
    block = config[config.index(f"location = {path} ") :]
    metadata = json.loads(re.search(r"return 200 '(.*)';", block).group(1))
    assert metadata["client_id"] == OAUTH_CLIENT.client_id
    assert metadata["redirect_uris"] == [OAUTH_CLIENT.redirect_uri]
    assert metadata["scope"] == OAUTH_CLIENT.scope
    assert metadata["token_endpoint_auth_method"] == "private_key_jwt"
    assert metadata["dpop_bound_access_tokens"] is True
    assert all("d" not in key for key in metadata["jwks"]["keys"]), "public keys only"
    callback = OAUTH_CLIENT.redirect_uri.removeprefix("https://prefect-server.waow.tech")
    assert f"location = {callback} " in config
