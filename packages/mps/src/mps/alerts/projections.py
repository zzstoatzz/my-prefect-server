"""Pure projections shared by Dagster and the tailnet reader."""


def discovery_pool(rows: list[dict]) -> dict:
    authors = []
    seen = set()
    for row in rows[:60]:
        did = row["did"]
        if not did or not row["handle"] or did in seen:
            continue
        posts = [
            {"uri": post["uri"], "text": post["text"], "liked_at": post["liked_at"]}
            for post in row["sample_posts"][:3]
            if post["text"].strip() and post["uri"].startswith(f"at://{did}/app.bsky.feed.post/")
        ]
        if posts:
            seen.add(did)
            authors.append(
                {
                    "did": did,
                    "handle": row["handle"],
                    "last_liked_at": row["last_liked_at"],
                    "likes_in_window": row["likes_in_window"],
                    "sample_posts": sorted(posts, key=lambda p: -len(p["text"])),
                }
            )
    return {"authors": authors}
