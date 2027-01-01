# Presence-driven lighting

The iPhone's Arrive and Leave Shortcuts automations send only `home` or `away`
and an observation timestamp. The home geofence stays on the phone. A dedicated
bearer token authorizes reports to `https://prefect-server.waow.tech/api/presence`;
the phone receives neither the PDS credential nor Prefect administration access.

## Current behavior

The endpoint queues `report-presence/phone-presence`. Under the strict
`home-presence-writer` concurrency limit (one slot), the flow stores the report
in the private ATProto record, verifies the stored value, and applies the preset:

- Home: recall Sahara in the living room; set all other lights to steady soft
  amber at 15% brightness.
- Away: turn every light off, including lights outside rooms.

The entire plan and expected state are validated before writing. Commands to
remaining lights continue if a bulb reports an error. Readback must verify every
light the bridge can reach before the persistent marker advances; failures are
visible in Prefect and retry. Lights the bridge cannot reach are reported by the
`LightsUnreachable` state described in [lighting](lighting.md), and the marker
advances, because the rest of the home did change. A repeated state preserves manual lighting adjustments after a
successful application. An incomplete application retries the preset, so it can
reapply settings to lights that already succeeded. The marker reads `applying`
from the first write until readback passes, so after a failed attempt the next
report of either state applies its preset in full. Older reports cannot actuate.

The marker is a small file on the single home worker, protected by the same
writer lock. It survives flow processes and worker restarts. Deleting it makes
the next report reapply its preset. This is deliberately a single-worker setup.
The last reported presence persists until a newer report; silence does not mean
away. Setting `apply_lighting=false` disables writes and returns the deterministic
policy decision. No LLM is needed for this fixed policy.

A bulb that rejects a command logs `Command not confirmed: <tool> <light>:
<the bridge's own error>`, and the run fails only if a reachable light's
readback disagrees with the plan. Until 2026-09-28 the bridge's text was dropped (and the older
subprocess version surfaced only a truncated Rich traceback), so the 2026-09
failures — bulbs switched off at the wall, Zigbee "communication issues" — were
inferred by autofix rather than shown in the log.

## Code

- `web/src/routes/api/presence/+server.ts`: authenticated JSON ingress, queuing
  only. HTTP 202 means queued, not that storage or lighting succeeded.
- `packages/mps/src/mps/presence.py`: private record validation and storage.
- `packages/mps/src/mps/atproto_oauth.py`: the worker's OAuth client and stored grant.
- `deploy/prefect-blood/pilot/presence.blood`: serialized orchestration, retries, and marker.
- `packages/mps/src/mps/home_lighting.py`: preset planning and readback contract.
- `packages/mps/src/mps/lighting.py`: asynchronous smart-home MCP execution.

The Blood worker launches an offline adapter for the existing private PDS and
smart-home clients. Both home deployments use FastMCP 4.2.6 and the same
smart-home revision. No Prefect SDK runs inside the adapter.

## Deployment

`phone-presence` is declared in [prefect.heavypad.yaml](../prefect.heavypad.yaml).
The worker installs the domain modules from the immutable release. Their
checksums in `deploy/prefect-blood/ops/presence.sha256` require explicit review
when the shared OAuth, presence or lighting code changes. There is no per-run
Git checkout. Keep the OAuth directory and marker under the existing
`~/.config/presence` on HeavyPad. The ingress still targets the same UUID.

`just presence-deploy` invokes normal green-main registration on HeavyPad and
checks that the registered revision matches this checkout. Install the matching
worker first. See [worker operations](../deploy/prefect-blood/OPERATIONS.md).
The isolated test suite substitutes the PDS transport and lighting module and
uses a scratch marker. Never replay real arrival or departure events to test it.

The `presence` queue uses the home process worker. Preserve the existing marker
and the `home-presence-writer` global limit of one when changing delivery.
The hub receives requests through the edge configuration. `just presence-ingress`
and `just edge-secrets` check their respective consumers; read their changes
before using `--apply`. HTTP 202 proves queuing only, so verify a real deployment
run, private record and light readback when changing this path.

## iPhone setup and verification

In Shortcuts, attach **Presence Home 2** (renamed “arrive home” on the phone) to
an Arrive personal automation and **Presence Away** (“leave home”) to Leave.
Select Run Immediately. Do not create Home accessory automations or share a
configured shortcut containing its bearer token.

The manual iPhone home report reached the private record and completed Prefect
run `824f929d-6c91-4b98-9ed6-9631940ec31f`. Home actuation completed in
`7b77ec40-16b0-4166-9cdf-95dada5da5d9`, with all 13 lights verified. A repeated
home report completed in `7a9b16b3-f291-4a4a-a145-f89d05c9157c` without advancing
the marker. Both phone automations were shown enabled. Actual geofence delivery
and departure actuation still await a real trip test.

## Private space and future notifications

The record owner is `zzstoatzz.io` (`did:plc:xbtmt2zjwlrfegqvch7fboei`), whose
PDS, `zds.zzstoatzz.io`, is also the space host. The space is
`at:space/did:plc:xbtmt2zjwlrfegqvch7fboei/io.zzstoatzz.home.space/home` with
a `com.atproto.personalspace.policy`, so only the owner reads or writes. The
record is `io.zzstoatzz.home.presence/self`. Anonymous reads are rejected with
401. The code resolves the host from the owner's DID document.

The worker holds an OAuth grant, not a password. ZDS answers an app password
with 401 `InvalidToken` on every space method, which stopped this flow on
2026-11-29. The grant's scope names this space, this collection and the read,
create and update actions, so it cannot touch anything else in the account.

The client is confidential: `https://prefect-server.waow.tech/oauth/presence/client-metadata.json`,
served by the edge proxy with the client's public key inline. Its private key,
the DPoP key and the rotating refresh token live only in
`~/.config/presence/oauth/` on heavypad, mode 600, and are made there; they are
not in the secret store, because each refresh replaces the token. A
confidential client's grant lasts while it is used at least once in three
months, for at most two years.

`just presence-authorize` prints a link. Open it as `zzstoatzz.io`, approve,
and paste the address of the page you land on back into the terminal. Do this
once, and again when a run fails with `AuthorizationRequired`; that failure is
not retried and its message repeats this instruction. Replacing the client key
means publishing the new public key (`just presence-authorize public-key`) in
`deploy/prefect-edge/nginx.conf` before authorizing.

The `presence 2026-11-14` app password and its secret-store entry
`atproto.zzstoatzz-io.presence-app-password` no longer authorize anything this
flow does.

Until 2026-11-14 the record lived in a space of the same type and key owned by
`nate.spaces-alpha.bsky.network` (`did:plc:x5vcg5tj466g64de3jvvkzjg`) on
Bluesky's alpha host. The new record was seeded with that record's last value.
The old space and `~/.config/presence/pds-password` remain for rollback:
re-register revision `0706dd46` with the old credential path.

The phone currently triggers Prefect directly. Editing the private record
independently does **not** trigger lighting. We have not implemented a space
notification subscriber.

Lore's TypeScript implementation in `pi-extensions/extensions/lore/` informed
the private-space design. Its `space.ts` handles delegation, DPoP credentials,
authority resolution, and cross-repo reads. Lore reads on session start and
explicit refresh; `announceWrite` is not a subscription. Lore's OAuth scope
covers its own collections and cannot silently authorize this presence space.
See <https://lore.waow.tech/llms.txt>.

ZDS's `docs/permissioned-data.md` and `src/atproto/space.zig` were inspected on
2026-09-05. `registerNotify` registers a resolvable service DID using a DPoP-bound
space credential; registrations expire after 24 hours in that implementation.
`notifyWrite` carries revision metadata, not record contents. A future receiver
must authenticate the authority, audience, expiry, and method, fetch current
state, renew subscriptions, and reconcile missed notifications. Those
notes predate the move to ZDS and the November 2026 alpha, which replaced
`registerNotify` and `notifyWrite`; read ZDS's current
`docs/permissioned-data.md` before adopting its notification path.
