"""A confidential atproto OAuth client for one unattended worker.

The worker holds two keys and a rotating refresh token in files only it reads.
A person authorizes it once in a browser (`begin`, then `complete`); after that
`OAuthSession` refreshes on its own.
"""

import base64
import fcntl
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from pydantic import BaseModel, Field

ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
REFRESH_MARGIN_SECONDS = 60


class AuthorizationRequired(RuntimeError):
    """The stored grant is missing, expired or revoked; only its owner can renew it."""


class Client(BaseModel):
    """What the hosted client metadata document says about this client."""

    client_id: str
    redirect_uri: str
    scope: str


class Server(BaseModel):
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    pushed_authorization_request_endpoint: str


class Pending(BaseModel):
    server: Server
    state: str
    verifier: str = Field(repr=False)
    dpop_jwk: dict[str, str] = Field(repr=False)


class Tokens(BaseModel):
    server: Server
    sub: str
    scope: str
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    expires_at: float
    dpop_jwk: dict[str, str] = Field(repr=False)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def new_private_jwk() -> dict[str, str]:
    return ECAlgorithm.to_jwk(ec.generate_private_key(ec.SECP256R1()), as_dict=True)


def public_jwk(private: dict[str, str]) -> dict[str, str]:
    """The public half, with its RFC 7638 thumbprint as `kid`."""
    members = {name: private[name] for name in ("crv", "kty", "x", "y")}
    canonical = json.dumps(members, separators=(",", ":"), sort_keys=True).encode()
    return {**members, "kid": b64url(hashlib.sha256(canonical).digest()), "use": "sig"}


def write_private(path: Path, content: str) -> None:
    """Replace atomically, so a crash never leaves a spent refresh token as the only copy."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def sign(private: dict[str, str], claims: dict[str, Any], headers: dict[str, Any]) -> str:
    key = ECAlgorithm.from_jwk(private)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise ValueError("signing needs a private JWK")
    return jwt.encode(claims, key, algorithm="ES256", headers=headers)


def dpop_proof(
    private: dict[str, str],
    method: str,
    url: str,
    nonce: str | None,
    access_token: str | None = None,
) -> str:
    parts = urlsplit(url)
    claims: dict[str, Any] = {
        "jti": secrets.token_urlsafe(16),
        "htm": method.upper(),
        "htu": f"{parts.scheme}://{parts.netloc}{parts.path}",
        "iat": int(time.time()),
    }
    if nonce:
        claims["nonce"] = nonce
    if access_token:
        claims["ath"] = b64url(hashlib.sha256(access_token.encode()).digest())
    jwk = {name: value for name, value in public_jwk(private).items() if name not in ("kid", "use")}
    return sign(private, claims, {"typ": "dpop+jwt", "jwk": jwk})


def client_assertion(client_key: dict[str, str], client_id: str, issuer: str) -> str:
    now = int(time.time())
    claims = {
        "iss": client_id,
        "sub": client_id,
        "aud": issuer,
        "jti": secrets.token_urlsafe(16),
        "iat": now,
        "exp": now + 60,
    }
    return sign(client_key, claims, {"kid": public_jwk(client_key)["kid"]})


def wants_nonce(response: httpx.Response) -> bool:
    if response.status_code not in (400, 401) or "DPoP-Nonce" not in response.headers:
        return False
    if "use_dpop_nonce" in response.headers.get("WWW-Authenticate", ""):
        return True
    try:
        return response.json().get("error") == "use_dpop_nonce"
    except ValueError:
        return False


def discover(http: httpx.Client, pds: str) -> Server:
    resource = http.get(f"{pds}/.well-known/oauth-protected-resource")
    resource.raise_for_status()
    issuer = resource.json()["authorization_servers"][0]
    metadata = http.get(f"{issuer}/.well-known/oauth-authorization-server")
    metadata.raise_for_status()
    server = Server.model_validate(metadata.json())
    if server.issuer != issuer:
        raise ValueError("authorization server metadata names a different issuer")
    return server


def token_request(
    http: httpx.Client,
    server: Server,
    client: Client,
    client_key: dict[str, str],
    dpop_jwk: dict[str, str],
    endpoint: str,
    form: dict[str, str],
) -> httpx.Response:
    """POST to the authorization server, answering its one-time DPoP nonce challenge."""
    nonce = None
    for _attempt in range(2):
        response = http.post(
            endpoint,
            data={
                **form,
                "client_id": client.client_id,
                "client_assertion_type": ASSERTION_TYPE,
                "client_assertion": client_assertion(client_key, client.client_id, server.issuer),
            },
            headers={"DPoP": dpop_proof(dpop_jwk, "POST", endpoint, nonce)},
        )
        if not wants_nonce(response):
            break
        nonce = response.headers["DPoP-Nonce"]
    return response


def begin(
    http: httpx.Client, pds: str, client: Client, client_key: dict[str, str], account: str
) -> tuple[str, Pending]:
    """Push the authorization request; returns the URL the account owner opens."""
    server = discover(http, pds)
    verifier = secrets.token_urlsafe(48)
    pending = Pending(
        server=server,
        state=secrets.token_urlsafe(24),
        verifier=verifier,
        dpop_jwk=new_private_jwk(),
    )
    response = token_request(
        http,
        server,
        client,
        client_key,
        pending.dpop_jwk,
        server.pushed_authorization_request_endpoint,
        {
            "response_type": "code",
            "redirect_uri": client.redirect_uri,
            "scope": client.scope,
            "state": pending.state,
            "code_challenge": b64url(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
            "login_hint": account,
        },
    )
    response.raise_for_status()
    query = urlencode(
        {"client_id": client.client_id, "request_uri": response.json()["request_uri"]}
    )
    return f"{server.authorization_endpoint}?{query}", pending


def complete(
    http: httpx.Client,
    client: Client,
    client_key: dict[str, str],
    pending: Pending,
    callback_url: str,
    account: str,
) -> Tokens:
    """Trade the code in the redirect for tokens, and refuse a grant narrower than asked."""
    query = {name: values[0] for name, values in parse_qs(urlsplit(callback_url).query).items()}
    if "error" in query:
        raise ValueError(f"authorization was refused: {query['error']}")
    if not secrets.compare_digest(query.get("state", ""), pending.state):
        raise ValueError("the redirect belongs to a different authorization attempt")
    if query.get("iss") != pending.server.issuer:
        raise ValueError("the redirect names a different authorization server")
    response = token_request(
        http,
        pending.server,
        client,
        client_key,
        pending.dpop_jwk,
        pending.server.token_endpoint,
        {
            "grant_type": "authorization_code",
            "code": query["code"],
            "redirect_uri": client.redirect_uri,
            "code_verifier": pending.verifier,
        },
    )
    response.raise_for_status()
    tokens = tokens_from(response.json(), pending.server, pending.dpop_jwk)
    if tokens.sub != account:
        raise ValueError("the grant belongs to another account")
    missing = set(client.scope.split()) - set(tokens.scope.split())
    if missing:
        raise ValueError(f"the server dropped part of the grant: {sorted(missing)}")
    return tokens


def tokens_from(body: dict[str, Any], server: Server, dpop_jwk: dict[str, str]) -> Tokens:
    return Tokens(
        server=server,
        sub=body["sub"],
        scope=body["scope"],
        access_token=body["access_token"],
        refresh_token=body["refresh_token"],
        expires_at=time.time() + body["expires_in"],
        dpop_jwk=dpop_jwk,
    )


class OAuthSession:
    """Signed requests to the account's PDS from a grant stored in `session_path`."""

    def __init__(
        self, http: httpx.Client, client: Client, client_key_path: Path, session_path: Path
    ) -> None:
        self.http = http
        self.client = client
        self.session_path = session_path
        self.nonce: str | None = None
        try:
            self.client_key = json.loads(client_key_path.read_text())
            self.tokens = Tokens.model_validate_json(session_path.read_text())
        except FileNotFoundError as error:
            raise AuthorizationRequired(f"no stored authorization: {error.filename}") from error

    @property
    def account(self) -> str:
        return self.tokens.sub

    def refresh(self) -> None:
        """Rotate the refresh token, under a lock so two processes never spend the same one."""
        with self.session_path.open() as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.tokens = Tokens.model_validate_json(self.session_path.read_text())
            if self.tokens.expires_at - time.time() > REFRESH_MARGIN_SECONDS:
                return
            response = token_request(
                self.http,
                self.tokens.server,
                self.client,
                self.client_key,
                self.tokens.dpop_jwk,
                self.tokens.server.token_endpoint,
                {"grant_type": "refresh_token", "refresh_token": self.tokens.refresh_token},
            )
            if response.status_code == 400 and response.json().get("error") == "invalid_grant":
                raise AuthorizationRequired(
                    "the authorization server no longer honors the stored grant"
                )
            response.raise_for_status()
            self.tokens = tokens_from(response.json(), self.tokens.server, self.tokens.dpop_jwk)
            write_private(self.session_path, self.tokens.model_dump_json())

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        if self.tokens.expires_at - time.time() <= REFRESH_MARGIN_SECONDS:
            self.refresh()
        for _attempt in range(2):
            token = self.tokens.access_token
            full_url = str(self.http.build_request(method, url).url)
            response = self.http.request(
                method,
                url,
                headers={
                    "Authorization": f"DPoP {token}",
                    "DPoP": dpop_proof(self.tokens.dpop_jwk, method, full_url, self.nonce, token),
                },
                **kwargs,
            )
            self.nonce = response.headers.get("DPoP-Nonce", self.nonce)
            if not wants_nonce(response):
                break
        return response
