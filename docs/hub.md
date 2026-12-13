# hub

Action item dashboard and intelligence pipeline at [hub.waow.tech](https://hub.waow.tech).
It scores GitHub and Tangled issues, PRs and email, and generates a private briefing on request.

## data sources

a single `ingest` flow runs hourly on cron and fetches all data sources concurrently, then writes to DuckDB sequentially. downstream flows (classify-emails and transform) are event-driven via deployment triggers — they only run when upstream completes.

DuckDB allows one read-write process per file, and flows on independent schedules (e.g. `docket`'s archive vs `transform`'s dbt build) can collide on it. every RW open of `analytics.duckdb` therefore holds the `analytics-duckdb-writer` global concurrency limit (limit=1, server-side) via `mps.lock.analytics_write_slot`, so writers queue instead of dying on the file lock. read paths avoid the lock entirely by snapshotting the file to `/tmp` first.

**github** — fetches notifications (issues + PRs) and open items authored by `zzstoatzz` via the search API. each issue is cached by repo+number for 24h. persists to `raw_github_issues`.

**tangled.org** — fetches issues, PRs, and comments from the account's PDS (resolved from its DID document) via AT Protocol's `com.atproto.repo.listRecords`. no auth needed — records are public. targets repos: zat, zlay, plyr.fm, at-me, pollz, typeahead. persists to `raw_tangled_items`.

**bluesky likes** — fetches recent `app.bsky.feed.like` records, resolves recent
posts not already stored, and persists content and like timestamps in
`raw_liked_posts`.

**email** — reads Proton Mail Bridge into `raw_emails`. Classification writes
`raw_email_classifications`; dbt combines the two for email scoring.

The dbt execution layer is now [Dagster on HeavyPad](../deploy/dagster/README.md).
The Prefect `transform` flow submits the local Dagster job and waits for its
result, preserving the downstream event chain. Dagster records each dbt asset
and its observed schema/column lineage.

## pipeline

```
                        data sources
  ─────────────────────────────────────────────
  github API        ──┐
  tangled PDS       ──┤
  bluesky likes     ──┼──► ingest (hourly) ──► DuckDB
  email             ──┘
                                                  │
                                                  ▼
                                          classify-emails [on ingest ✓]
                                                  │
                                                  ▼
                                          transform (dbt)
                                          [on classify-emails ✓]
                                                  │
                                                  ▼
                                         hub export and UI
                                  manual brief reads scored items

                        phi identity flows
  ─────────────────────────────────────────────
  phi-tag-maintenance (daily 13:00 UTC)   ──► TurboPuffer
  phi-atlas (daily 13:00 UTC) ──► PDS atlas blob
          │
          ▼
  docket                   ──► PDS docket blob

                        publication flows
  ─────────────────────────────────────────────
  pub-search-atlas (every 6h)    ──► Cloudflare Pages
  pub-search-snapshot (daily) ──► R2
  bisk-snapshot (every 10m)      ──► R2
```

## deployment ownership

[The home manifest](../prefect.heavypad.yaml) owns schedules, trigger chains,
pools and source pins. The trusted home registration service applies green main
revisions; CI itself does not register deployments. Git, wheel and image routes
have different delivery contracts; see [deployment validation](deployments-validation.md).

Ingest triggers classification, which triggers the Prefect transform handoff to
Dagster. The handoff ends with checked context publication.
Phi-atlas completion starts docket. The FastMCP attention pipeline is described
[separately](fastmcp-attention.md). Read current cron expressions from the
manifest rather than maintaining another deployment inventory here.

## dbt layer

The project lives in [analytics/](../analytics/). Dagster runs dbt against
`/home/stoat/prefect-analytics/analytics.duckdb`, then its `hub_export` asset writes
the slim `hub.duckdb` that the SvelteKit hub reads. Its `llm_spend` asset
materializes the append-only spend log into `raw_llm_spend`.

Staging models deduplicate raw records; enrichment models score GitHub, Tangled
and email independently. `hub_action_items` combines all three, reduces source
scales above one without inflating low scores, then selects the top 200. The
[SQL models](../analytics/models/) define the scoring formulas; the
[analytics guide](analytics.md) records table ownership and consumers.

## curation

Run `just prefect deployment run brief/brief` only for an explicit private
briefing request. This sends ranked metadata including email subjects and
senders to Anthropic on a cache miss. The last result remains available with
its generation time. Reading Hub never starts inference. The flow

1. snapshots DuckDB to `/tmp` (bypass exclusive flock)
2. loads top 200 items from `hub_action_items`
3. checks cache — the `generate_briefing` task uses a `ByItemsContent` cache policy that hashes the items text + system prompt. if the data hasn't changed since the last run, the cached briefing is returned without calling the LLM (4h expiration)
4. on cache miss, sends items to the configured briefing model with a system prompt that groups by actionability
5. writes a structured `Briefing` (headline, 4 themed sections with accent colors, icons, priority) to `briefing.json`

The model and cache policy are in `flows/brief.py`; the output schema is in
`packages/mps/src/mps/briefing.py`.

Relationship synthesis was retired. See [analytics](analytics.md#memory-synthesis-retirement).

## phi-tag-maintenance and phi identity

the `phi-tag-maintenance` flow runs daily at 13:00 UTC. it owns
the mechanical TurboPuffer tag-graph cleanup:

1. collect all tags across all `phi-users-*` namespaces
2. embed tags and identify near-duplicates via LLM (e.g., "atproto" / "at protocol" / "AT Protocol")
3. apply merges: rewrite tags in TurboPuffer, discover inter-tag relationships, store in `phi-tag-relationships` namespace

there is no background curator. a `curate` flow ran after `phi-tag-maintenance` until 2026-09-17: one Haiku agent tidied phi's Semble library and another hard-deleted rows from her per-person memory, both as phi and both outside her telemetry. the library half kept her shelves duplicative no matter how often she cleaned them; the memory half erased roughly 100 observations in its last two weeks. do not give a background flow write access to phi's library or delete access to her memory again. her own process reconciles observations on write and keeps retired versions readable.

`phi-atlas` is a separate daily flow that maps phi's private memory and public PDS records into `io.zzstoatzz.phi.atlas/self`. `docket` runs after `phi-atlas` and writes `io.zzstoatzz.phi.docket/self`, a small daily set of promotion-pressure candidates. those `io.zzstoatzz.phi.*` records stay as raw PDS writes because they are phi-owned records, not Semble graph mutations.

## atlas

`pub-search-atlas/pub-search-atlas` runs every six hours on HeavyPad. It builds the
map from turbopuffer embeddings, generates summaries, archives the assets, and
publishes them to Cloudflare Pages. The daily
`pub-search-snapshot/pub-search-snapshot` run builds one SQLite snapshot and
publishes it to R2 for Fly. It then atomically retains the same file on HeavyPad
at `~/prefect-analytics/pub-search-snapshot/replica.db`, where Atlas reads
publication metadata and extracts evidence locally. Each deployment owns one
schedule. Use the scheduled Atlas run for routine releases to avoid another
full embedding export.

For an urgent summary-only release, run the same production deployment with
`reuse_published_map=true`. It restores the currently published map from the
HeavyPad archive, preserves the public metadata assets, and republishes only
after the new summaries report a local evidence watermark. The release stops
if the public map or summaries change while it is preparing the replacement.

## phi atlas and docket

`phi-atlas` runs daily alongside `phi-tag-maintenance`. It combines phi-owned PDS records
and TurboPuffer memory rows into a single 2D map, using cached embeddings where
possible and only embedding records that are missing vectors. It archives the
generated atlas JSON and uploads the current atlas to phi's PDS.
The original design contract lives in [the archived Phi atlas design](archive/phi-atlas.md).

`docket` is event-triggered from `phi-atlas`. It reads the atlas, selects
high-pressure clusters, asks an LLM for candidate work items, and archives the
result in DuckDB while publishing the current docket back to PDS.

## spend tracking

LLM calls are recorded by shared helpers in `packages/mps/src/mps/spend.py`.
The helper writes an append-only JSONL file next to the analytics DB
(`llm-spend.jsonl` by default). Dagster's `llm_spend` asset materializes that log
into `raw_llm_spend`, while the hub reads the live JSONL file directly
for near-live totals.

The landing page shows 24h/7d spend, recent calls, top flows, the
models in use, and the prompt-cache hit rate for the window. Tiny nonzero costs
are displayed with enough decimal places to avoid misleading `$0.00` rows for
cheap embedding calls.

Call volume alone does not explain spend. Inspect the selected model, token
usage, pricing basis and cache activity for the measured window; see
[prompt caching and spend](prompt-caching.md).

## frontend

SvelteKit app in `web/`. bun runtime, node adapter, port 3000.

### routes

| route | description |
|---|---|
| `/` | SSR page — loads stats, cards, and briefing in parallel |
| `/api/cards.json` | JSON array of scored action items from `hub_action_items` |
| `/api/briefing.json` | curated briefing object from `briefing.json` on disk |
| `/api/stats.json` | aggregate counts from `raw_github_issues` (tracked, open, with_reactions, repos) |
| `/api/spend.json` | live LLM spend summary from `llm-spend.jsonl` |

the frontend reads DuckDB through a snapshot copy (`/tmp/hub_analytics_snapshot.duckdb`) that refreshes when the source file's mtime changes. all queries are read-only.

### deployment

The hub runs on HeavyPad as `prefect-hub.service`, using the immutable image
and source revision in [services.toml](../deploy/prefect-edge/services.toml).
The container mounts `/home/stoat/prefect-analytics` read-only at `/analytics`
and reads the exported `hub.duckdb` and spend log locally. No Hetzner replica or
rsync hop remains. [Operations](operations.md) describes committed edge releases
and the production target wrappers.

## Scoped asset reads

The existing alerts service mounts one read-only FastMCP app at
`/hub/mcp` on its tailnet listener. It reads the checked Dagster snapshot. No
warehouse connection, model key, caller-supplied URL or arbitrary SQL.
Call `list_hub_assets` and then `read_hub_asset` with an asset name.
Both check the caller for each request. A grant adds no posting or write tools.

* The configured Tailscale owner is required, even for aggregate reads.
  The default floor view contains only `fastmcp_outcomes`, also available
  as `GET /hub/outcomes.json`. This is an export for a trusted publisher.
  The public floor continues to use its AT Protocol feed. Never put a
  personal credential in that page.
* A Phi bearer on this same service allows `discovery_samples` too.
  Only sample text and source URIs pass through. Treat the text as
  untrusted. Phi's existing discovery and weekly tools keep their HTTP
  contracts. Their reads are outside these counters.
* The owner laptop additionally gets `hub_reads`. Set `HUB_DESKTOP_IP` to
  its verified tailnet IPv4 in `~/.config/alerts-mcp/hub.env` on HeavyPad.
  Remove that assignment and restart alerts-mcp to revoke the extra grant.
  This identifies a device, not an individual application on it.
* There is no grant for email, scored cards or the personal briefing.
  Keep those out of this interface until a distinct user and client grant
  exists. These rules apply to the new interface only. Existing public
  HTTP routes are not a private authorization boundary.

Weekly outcomes combine the reviewer groups for the last eight mature PR
opening weeks. A merge counts as a response. All PRs in a week must have
had their full fourteen days and the entire week must be past that window.
The source date is the latest daily row. Keep numerator and denominator
together. This describes contributor experience, not the causal effect of
triage. Cloud owns the maintainer queue.

Deploy with `just deploy-alerts-mcp` from pushed main. Check
`journalctl --user -u alerts-mcp -g 'hub read'` on HeavyPad for successful
projection reads. The log contains grant, asset and source date when present.
Counters reset on restart and include verification. A floor read means an
aggregate projection was requested, not that a floor viewer saw it.

The desktop and Phi may also read `discovery_pool`. Hub checks the post
author DID and keeps up to three readable samples per author from the latest
three likes, longest first. The extra candidates let a reader fill thirty
slots after local exclusions. No conversation, memory or exclusion list is
sent to Hub. The smaller `discovery_samples` preview is unchanged.

## Phi context publication

In the existing hourly job, `hub_export` precedes `discovery_candidates`
and `contributor_history`. These read the two fixed loopback projections,
with no arbitrary SQL, redirects or caller credentials. Dagster stages
them in memory. Blocking checks require at least 30 eligible authors and
valid mature cohorts. A failed check keeps the previous context file.
The reader refuses payloads more than three hours old. The catalog stays
available to diagnose an overdue refresh. Both inputs share a publication
boundary, so inspect both checks when either input stops changing.

`context_snapshot` replaces a mode-0600 file next to the slim export.
Only the tailnet reader needs it. No browser receives this file.
`context_catalog` identifies source bindings, the last successful check
and per-asset change times. A content hash is stable across repeated
publication. It says nothing about successful collection of every upstream
record. The restricted `fastmcp_triage` projection contains public PR
evidence. The floor gets only mature aggregates. Neither notebook pages
nor raw context blocks are Dagster inputs.

Deploy the Dagster release first, run the transform, verify both checks
and the restricted snapshot, then deploy the alerts reader. A reader
rollback must preserve its grants. Restore a known-good release through
the normal deploy procedure, never by making the context file public.
