"""Pure projections shared by Dagster and the tailnet reader."""

from collections import Counter
from datetime import date


def outcomes(data: dict) -> dict:
    weeks: dict[str, Counter] = {}
    if data["repo"] != "PrefectHQ/fastmcp":
        raise ValueError("wrong repository")
    as_of = date.fromisoformat(data["as_of"])
    for row in data["weeks"]:
        week = date.fromisoformat(row["week"])
        if (as_of - week).days < 21:
            continue
        counts = weeks.setdefault(week.isoformat(), Counter())
        for field in ("prs", "old_enough_14d", "responded_7d", "merged_14d"):
            value = row[field]
            if type(value) is not int or not 0 <= value <= row["prs"]:
                raise ValueError("invalid count")
            counts[field] += value
    return {
        "repo": "PrefectHQ/fastmcp",
        "as_of": as_of.isoformat(),
        "weeks": [
            {
                "week": week,
                "prs": counts["prs"],
                "responded_7d": counts["responded_7d"],
                "merged_14d": counts["merged_14d"],
            }
            for week, counts in sorted(weeks.items())
            if counts["prs"] and counts["old_enough_14d"] == counts["prs"]
        ][-8:],
    }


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
