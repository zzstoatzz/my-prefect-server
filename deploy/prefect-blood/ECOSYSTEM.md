# Private ecosystem watch

[ecosystem-watch](pilot/ecosystem.blood) runs on blood-home every 15 minutes. Look for the ecosystem-plyr-fm Markdown artifact. To preview in a configured build, run `./worker preview-ecosystem`. This reads live public sources and the checkpoint without delivering or writing.

Configure the site, namespace prefix, topical words, Tangled repository and counted collections in WatchProject. Use a separate deployment and variable per project. The private receiver accepts plyr.fm and subdomains of waow.tech. The example deployment monitors plyr.fm.

* Discourse posts.rss covers topics and replies. Search complements it with direct names, NSIDs and topic plus lexicon queries. Canonical topic and post numbers collapse duplicates across feeds. The live baseline includes [shared audio](https://discourse.atmosphere.community/t/1596/1) and [standalone images](https://discourse.atmosphere.community/t/1091/1).
* Bluesky searches recent posts. Routine shares stay in the artifact. Owner and Phi posts are excluded. GitHub covers issue and PR search outside the primary repo. Tangled follows issues and pulls in the configured repository feed.
* Count repositories on the relay for selected collections, then up to eight additional matching NSIDs discovered in Discourse snippets. A plus sign marks a truncated first page. These counts describe indexed repos, not active users. The artifact preserves each observation.

Each source initializes silently on its first success. A failed source makes the run fail after saving available findings. No cursor is advanced for that source. The project variable stores seen URL hashes, pending signals and last counts. It grows with distinct matches. Search and feeds are bounded snapshots, so bursts, delayed indexing, edits to known links and older replies outside the search window may be missed. The first successful search for a new term also seeds silently.

The flow saves pending signals before delivery. At most one per pass goes to Phi on loopback. Only the project, reason code and canonical URL cross the boundary. Phi checks policy and deduplicates private delivery by project and URL. A blocked decision is recorded as withheld. Uncertain receipts require inspection and are never automatically resent by Phi. Check the private receipt journal before clearing a pending signal. Never delete the checkpoint to force delivery. There is no public trigger.

## Experimental local replay

Only this flow in the blood-home unit opts in through `BLOOD_ECO_REPLAY=1`.
The unit creates a private directory under
`~/.local/state/prefect-home/eco-proof`. Each flow run owns one checksummed
file. The watcher expires its files after seven days. The directory and files
are private, but plaintext. The inputs are the project checkpoint, observations
of public links, counts and unavailable sources. No HTTP headers, Phi token or
raw HTTP responses are recorded. The existing project variable still tracks
progress between scheduled runs.

To verify a recorded report on the original host, use the matching binary
and the flow run UUID. This reads local history without API credentials,
source requests, artifact updates or notifications.

```sh
~/.local/share/prefect-home/blood/current/worker replay-ecosystem RUN_UUID
```

The report is printed after verifying its plan against the recorded digest.
An unconfirmed publication means the intent was written but the final
receipt was not saved. Inspect the variable, artifact and Phi receipt before
taking action. Never clear a journal to make a retry proceed.

* Retrying the same run before publication reuses the committed input prefix.
  It checks that the project checkpoint has not advanced before writing.
  A recorded unavailable source stays unavailable on replay. The next
  scheduled run gets fresh inputs. The worker still reports process crashes
  to Prefect. This experiment does not automatically reschedule a crashed run.
* The publication boundary covers the outbox, artifact, Phi request and final
  variable update together. If interrupted inside it, a retry stops for
  reconciliation. A confirmed receipt returns the saved outcome. Phi retains
  its existing independent deduplication and delivery rules.
* Keep one writer. A checkpoint comparison cannot fence a second worker.
  Bump the contract in ecosystem.blood for incompatible decisions or
  observation changes. Keep the matching release for older journals.
* To disable for new runs, override BLOOD_ECO_REPLAY to 0 and use the normal
  drained worker restart. Existing journals remain available to the replay
  CLI. Preserve the variable and avoid retrying old runs with an older binary.
