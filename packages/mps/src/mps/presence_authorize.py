"""Authorize the presence worker once, on the machine that keeps its grant.

python -m mps.presence_authorize            # print the link, wait for the redirect
python -m mps.presence_authorize begin      # print the link and exit
python -m mps.presence_authorize complete   # reads that page's address from stdin
python -m mps.presence_authorize public-key # the JWK the client metadata publishes
"""

import json
import sys

import httpx

from mps.atproto import resolve_pds
from mps.atproto_oauth import (
    Pending,
    begin,
    complete,
    new_private_jwk,
    public_jwk,
    write_private,
)
from mps.presence import OAUTH_CLIENT, OWNER, oauth_files


def client_key() -> dict[str, str]:
    key_path, _session_path = oauth_files()
    if not key_path.exists():
        write_private(key_path, json.dumps(new_private_jwk()))
    return json.loads(key_path.read_text())


def main(arguments: list[str]) -> None:
    command = arguments[0] if arguments else "both"
    key_path, session_path = oauth_files()
    pending_path = key_path.with_name("pending.json")
    key = client_key()
    if command == "public-key":
        print(json.dumps(public_jwk(key)))
        return
    with httpx.Client(timeout=20) as http:
        if command in ("both", "begin"):
            url, pending = begin(http, resolve_pds(OWNER), OAUTH_CLIENT, key, OWNER)
            write_private(pending_path, pending.model_dump_json())
            print(f"Open this as zzstoatzz.io and approve:\n\n{url}\n")
            if command == "begin":
                return
            callback = input("Paste the address of the page you land on: ").strip()
        else:
            callback = sys.stdin.readline().strip()
        pending = Pending.model_validate_json(pending_path.read_text())
        tokens = complete(http, OAUTH_CLIENT, key, pending, callback, OWNER)
    write_private(session_path, tokens.model_dump_json())
    pending_path.unlink()
    print(f"Stored a grant for {tokens.sub}: {tokens.scope}")


if __name__ == "__main__":
    main(sys.argv[1:])
