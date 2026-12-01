"""The private home-presence record and its owner-authorized read and write path."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from mps.atproto import resolve_pds
from mps.atproto_oauth import AuthorizationRequired, Client, OAuthSession

OWNER = "did:plc:xbtmt2zjwlrfegqvch7fboei"
SPACE_TYPE = "io.zzstoatzz.home.space"
COLLECTION = "io.zzstoatzz.home.presence"
SPACE = f"at:space/{OWNER}/{SPACE_TYPE}/home"


class PresenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["home", "away"]
    observedAt: AwareDatetime


class Presence(BaseModel):
    record_type: Literal["io.zzstoatzz.home.presence"] = Field(default=COLLECTION, alias="$type")
    state: Literal["home", "away", "unknown"]
    observedAt: AwareDatetime


class PresenceRecord(BaseModel):
    uri: str
    cid: str
    value: Presence


# ZDS answers an app password with 401 on every space method, so the worker holds
# an OAuth grant instead, and the grant names this one record and nothing else.
OAUTH_CLIENT = Client(
    client_id="https://prefect-server.waow.tech/oauth/presence/client-metadata.json",
    redirect_uri="https://prefect-server.waow.tech/oauth/presence/callback",
    scope=(
        f"atproto space:{SPACE_TYPE}?authority={OWNER}&skey=home&collection={COLLECTION}"
        "&action=read&action=create&action=update"
    ),
)
PARAMS = {"space": SPACE, "repo": OWNER, "collection": COLLECTION, "rkey": "self"}


def presence_client() -> httpx.Client:
    """A client for the owner's PDS, which is also the space host."""
    return httpx.Client(base_url=resolve_pds(OWNER), timeout=10)


def oauth_files() -> tuple[Path, Path]:
    """The client key and the stored grant, both private to the worker."""
    directory = Path(os.environ["PRESENCE_OAUTH_DIR"])
    return directory / "client-key.json", directory / "session.json"


REAUTHORIZE = (
    "Presence cannot read or write its record until zzstoatzz.io approves it again: "
    "run `just presence-authorize` and open the link it prints."
)


@contextmanager
def presence_session(client: httpx.Client) -> Generator[OAuthSession]:
    """The worker's grant; a lapsed one is reported with what the owner has to do."""
    try:
        session = OAuthSession(client, OAUTH_CLIENT, *oauth_files())
        if session.account != OWNER:
            raise ValueError("presence grant belongs to another account")
        yield session
    except AuthorizationRequired as error:
        raise AuthorizationRequired(f"{error}. {REAUTHORIZE}") from error


def read_presence() -> PresenceRecord:
    with presence_client() as client, presence_session(client) as session:
        response = session.request("GET", "/xrpc/com.atproto.space.getRecord", params=PARAMS)
        response.raise_for_status()
        return PresenceRecord.model_validate(response.json())


def proposed_action(presence: Presence, now: datetime) -> str:
    age = (now - presence.observedAt).total_seconds()
    if age < 0 or presence.state == "unknown":
        return "NO_CHANGE"
    return "LIGHTS_OFF" if presence.state == "away" else "ARRIVAL_LOOK"


class Requester(Protocol):
    def request(
        self, method: str, url: str, *, params: Any = None, json: Any = None
    ) -> httpx.Response: ...


def apply_presence_update(
    session: Requester, update: PresenceUpdate, now: datetime
) -> PresenceRecord:
    """Apply a report with the worker's grant, under the presence writer lock."""
    if update.observedAt > now:
        raise ValueError("presence observation is in the future")
    response = session.request("GET", "/xrpc/com.atproto.space.getRecord", params=PARAMS)
    response.raise_for_status()
    current = PresenceRecord.model_validate(response.json())
    if update.observedAt <= current.value.observedAt:
        return current
    record = Presence(state=update.state, observedAt=update.observedAt)
    response = session.request(
        "POST",
        "/xrpc/com.atproto.space.putRecord",
        json={**PARAMS, "record": record.model_dump(mode="json", by_alias=True)},
    )
    response.raise_for_status()
    response = session.request("GET", "/xrpc/com.atproto.space.getRecord", params=PARAMS)
    response.raise_for_status()
    observed = PresenceRecord.model_validate(response.json())
    if observed.value != record:
        raise ValueError("presence readback did not match the update")
    return observed
