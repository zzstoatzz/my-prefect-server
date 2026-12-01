import base64
import hashlib
import json
import time
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from jwt.algorithms import ECAlgorithm
from mps import atproto_oauth as oauth

ISSUER = "https://as.test"
ACCOUNT = "did:plc:owner"
CLIENT = oauth.Client(
    client_id="https://app.test/client-metadata.json",
    redirect_uri="https://app.test/callback",
    scope="atproto space:x.y.z?authority=did:plc:owner&action=read",
)
METADATA = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/oauth/authorize",
    "token_endpoint": f"{ISSUER}/oauth/token",
    "pushed_authorization_request_endpoint": f"{ISSUER}/oauth/par",
}


class Server:
    """An authorization and resource server that checks every proof it is sent."""

    def __init__(self, client_key, *, scope=CLIENT.scope, sub=ACCOUNT):
        self.client_public = ECAlgorithm.from_jwk(oauth.public_jwk(client_key))
        self.scope, self.sub = scope, sub
        self.nonce = "nonce-1"
        self.refresh_tokens = ["refresh-0"]
        self.challenge = None
        self.forms = []
        self.resource_calls = []
        self.jkt = None

    def proof(self, request, access_token=None):
        proof = request.headers["DPoP"]
        header = jwt.get_unverified_header(proof)
        assert header["typ"] == "dpop+jwt"
        claims = jwt.decode(
            proof, ECAlgorithm.from_jwk(header["jwk"]), algorithms=["ES256"], leeway=5
        )
        assert claims["htm"] == request.method
        assert claims["htu"] == str(request.url.copy_with(query=None))
        if access_token:
            digest = hashlib.sha256(access_token.encode()).digest()
            assert claims["ath"] == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        jkt = oauth.public_jwk(header["jwk"])["kid"]
        assert self.jkt in (None, jkt), "one DPoP key for the whole session"
        self.jkt = jkt
        return claims

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/oauth-protected-resource":
            return httpx.Response(200, json={"authorization_servers": [ISSUER]})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json=METADATA)
        if path.startswith("/xrpc/"):
            token = request.headers["Authorization"].removeprefix("DPoP ")
            claims = self.proof(request, token)
            self.resource_calls.append((token, claims.get("nonce")))
            if claims.get("nonce") != self.nonce:
                return httpx.Response(
                    401,
                    headers={
                        "DPoP-Nonce": self.nonce,
                        "WWW-Authenticate": 'DPoP error="use_dpop_nonce"',
                    },
                )
            return httpx.Response(200, json={"ok": True})
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        claims = self.proof(request)
        if claims.get("nonce") != self.nonce:
            return httpx.Response(
                400, headers={"DPoP-Nonce": self.nonce}, json={"error": "use_dpop_nonce"}
            )
        assertion = jwt.decode(
            form["client_assertion"], self.client_public, algorithms=["ES256"], audience=ISSUER
        )
        assert assertion["iss"] == assertion["sub"] == form["client_id"] == CLIENT.client_id
        assert form["client_assertion_type"] == oauth.ASSERTION_TYPE
        self.forms.append(form)
        if path == "/oauth/par":
            self.challenge = form["code_challenge"]
            return httpx.Response(201, json={"request_uri": "urn:request:1", "expires_in": 600})
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == self.challenge
        elif form["refresh_token"] != self.refresh_tokens[-1]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        self.refresh_tokens.append(f"refresh-{len(self.refresh_tokens)}")
        return httpx.Response(
            200,
            json={
                "access_token": f"access-{len(self.refresh_tokens)}",
                "refresh_token": self.refresh_tokens[-1],
                "expires_in": 900,
                "scope": self.scope,
                "sub": self.sub,
            },
        )


@pytest.fixture
def client_key():
    return oauth.new_private_jwk()


def http(server):
    return httpx.Client(base_url="https://pds.test", transport=httpx.MockTransport(server.handle))


def authorize(server, client_key, **changes):
    with http(server) as client:
        url, pending = oauth.begin(client, "https://pds.test", CLIENT, client_key, ACCOUNT)
        assert url == (
            f"{ISSUER}/oauth/authorize?client_id=https%3A%2F%2Fapp.test%2Fclient-metadata.json"
            "&request_uri=urn%3Arequest%3A1"
        )
        query = {"code": "code-1", "state": pending.state, "iss": ISSUER, **changes}
        callback = str(httpx.URL(CLIENT.redirect_uri, params=query))
        return oauth.complete(client, CLIENT, client_key, pending, callback, ACCOUNT)


def test_authorization_answers_the_nonce_challenge_and_binds_one_key(client_key):
    server = Server(client_key)
    tokens = authorize(server, client_key)
    assert tokens.sub == ACCOUNT
    assert tokens.refresh_token == "refresh-1"
    par, exchange = server.forms
    assert par["scope"] == CLIENT.scope
    assert par["login_hint"] == ACCOUNT
    assert exchange["code"] == "code-1"
    assert "d" in tokens.dpop_jwk and "refresh" not in repr(tokens)


@pytest.mark.parametrize(
    ("changes", "server_changes", "message"),
    [
        ({"state": "other"}, {}, "different authorization attempt"),
        ({"iss": "https://evil.test"}, {}, "different authorization server"),
        ({"error": "access_denied"}, {}, "refused"),
        ({}, {"sub": "did:plc:other"}, "another account"),
        ({}, {"scope": "atproto"}, "dropped part of the grant"),
    ],
)
def test_authorization_refuses_a_redirect_or_grant_it_did_not_ask_for(
    client_key, changes, server_changes, message
):
    with pytest.raises(ValueError, match=message):
        authorize(Server(client_key, **server_changes), client_key, **changes)


def stored(tmp_path, server, client_key, *, expires_in):
    tokens = authorize(server, client_key).model_copy(
        update={"expires_at": time.time() + expires_in}
    )
    key_path, session_path = tmp_path / "client-key.json", tmp_path / "session.json"
    oauth.write_private(key_path, json.dumps(client_key))
    oauth.write_private(session_path, tokens.model_dump_json())
    assert session_path.stat().st_mode & 0o777 == 0o600
    return key_path, session_path


def test_requests_carry_a_proof_bound_to_the_token_and_reuse_the_nonce(tmp_path, client_key):
    server = Server(client_key)
    paths = stored(tmp_path, server, client_key, expires_in=900)
    with http(server) as client:
        session = oauth.OAuthSession(client, CLIENT, *paths)
        assert session.request("GET", "/xrpc/a.b.c", params={"q": "1"}).json() == {"ok": True}
        assert session.request("POST", "/xrpc/a.b.d", json={}).status_code == 200
    # the first call learns the nonce from a 401; the second already has it
    assert [nonce for _token, nonce in server.resource_calls] == [None, "nonce-1", "nonce-1"]


def test_an_expiring_token_is_rotated_and_saved_before_use(tmp_path, client_key):
    server = Server(client_key)
    key_path, session_path = stored(tmp_path, server, client_key, expires_in=30)
    with http(server) as client:
        session = oauth.OAuthSession(client, CLIENT, key_path, session_path)
        session.request("GET", "/xrpc/a.b.c")
        saved = oauth.Tokens.model_validate_json(session_path.read_text())
        assert saved.refresh_token == server.refresh_tokens[-1] == "refresh-2"
        assert server.resource_calls[-1][0] == saved.access_token
        session.request("GET", "/xrpc/a.b.c")
    assert len(server.refresh_tokens) == 3, "a fresh token is not rotated again"


def test_a_spent_or_revoked_grant_asks_for_its_owner(tmp_path, client_key):
    server = Server(client_key)
    paths = stored(tmp_path, server, client_key, expires_in=30)
    server.refresh_tokens.append("rotated-elsewhere")
    with http(server) as client, pytest.raises(oauth.AuthorizationRequired):
        oauth.OAuthSession(client, CLIENT, *paths).request("GET", "/xrpc/a.b.c")


def test_missing_files_ask_for_authorization(tmp_path):
    with httpx.Client() as client, pytest.raises(oauth.AuthorizationRequired):
        oauth.OAuthSession(client, CLIENT, tmp_path / "client-key.json", tmp_path / "session.json")


def test_signing_rejects_a_public_key():
    public = oauth.public_jwk(oauth.new_private_jwk())
    with pytest.raises(ValueError, match="private JWK"):
        oauth.sign(public, {}, {})
