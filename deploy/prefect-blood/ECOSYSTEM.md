# Private ecosystem watch

[ecosystem-watch](pilot/ecosystem.blood) runs on blood-home every 15 minutes. Look for the ecosystem-plyr-fm Markdown artifact. To preview in a configured build, run `./worker preview-ecosystem`. This reads live public sources and the checkpoint without delivering or writing.

Configure the site, namespace prefix, topical words, Tangled repository and counted collections in WatchProject. Use a separate deployment and variable per project. The private receiver accepts plyr.fm and subdomains of waow.tech. The example deployment monitors plyr.fm.

* Discourse posts.rss covers topics and replies. Search complements it with direct names, NSIDs and topic plus lexicon queries. Canonical topic and post numbers collapse duplicates across feeds. The live baseline includes [shared audio](https://discourse.atmosphere.community/t/1596/1) and [standalone images](https://discourse.atmosphere.community/t/1091/1).
* Bluesky searches recent posts. Routine shares stay in the artifact. Owner and Phi posts are excluded. GitHub covers issue and PR search outside the primary repo. Tangled follows issues and pulls in the configured repository feed.
* Count repositories on the relay for selected collections, then up to eight additional matching NSIDs discovered in Discourse snippets. A plus sign marks a truncated first page. These counts describe indexed repos, not active users. The artifact preserves each observation.

Each source initializes silently on its first success. A failed source makes the run fail after saving available findings. No cursor is advanced for that source. The project variable stores seen URL hashes, pending signals and last counts. It grows with distinct matches. Search and feeds are bounded snapshots, so bursts, delayed indexing, edits to known links and older replies outside the search window may be missed. The first successful search for a new term also seeds silently.

The flow saves pending signals before delivery. At most one per pass goes to Phi on loopback. Only the project, reason code and canonical URL cross the boundary. Phi checks policy and deduplicates private delivery by project and URL. A blocked decision is recorded as withheld. Uncertain receipts require inspection and are never automatically resent by Phi. Check the private receipt journal before clearing a pending signal. Never delete the checkpoint to force delivery. There is no public trigger.
