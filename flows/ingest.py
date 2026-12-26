"""
Fetch GitHub notifications, tangled.org items, likes and email into DuckDB.

Combines the sources into one flow so DuckDB's single-writer lock is never
contested — the persists happen sequentially in the same process.

Fresh GitHub items are fetched every run. Everything stored as open is re-checked
by one task whose cache policy lets it run at most every 4h.

Requires:
  - Secret block "github-token" (notifications scope)
  - PREFECT_LOCAL_STORAGE_PATH env var pointing at the mounted PVC
"""

import datetime
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import httpx
from mps.atproto import resolve_pds
from mps.blocks import secret_mapping_sync, secret_sync
from mps.db import (
    mark_github_issues_gone,
    write_emails,
    write_github_issues,
    write_liked_posts,
    write_tangled_items,
)
from mps.email import (
    EmailItem,
    fetch_inbox,
)
from mps.github import IssueOrPR, IssueRef, gh_headers
from mps.likes import DID as LIKES_DID, LikedPost, LikeRecord, fetch_likes, summarize_embed
from mps.lock import analytics_write_slot
from mps.tangled import DID as TANGLED_DID, TangledItem, fetch_items, fetch_repo_at_uris
from prefect import flow, get_run_logger, task
from prefect.artifacts import create_table_artifact
from prefect.cache_policies import TASK_SOURCE
from prefect.futures import PrefectFuture
from prefect.states import Completed

GITHUB_API = "https://api.github.com"

# every external fetch here is one blip away from failing the whole hourly run.
# 3 jittered attempts absorbs the transient timeouts we actually see; anything
# still down after that degrades the run rather than failing it (see _tolerate).
NETWORK_RETRIES: dict[str, Any] = {
    "retries": 3,
    "retry_delay_seconds": [2, 5, 10],
    "retry_jitter_factor": 1,
}

# likes are upserted by at_uri and listRecords returns newest-first, so an
# hourly run only needs the newest pages. walking the whole history (back to
# 2024) every hour re-fetched records that cannot have changed, each page
# another chance at the timeout that killed ingest-81cdf915. 300 newest likes
# is far more than an hour ever produces. pass max_pages=None to backfill.
LIKES_PAGES = 3


def gh_client(token: str, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    # follow_redirects matters: renamed/transferred repos 301 to their
    # numeric /repositories/<id>/ url and httpx won't follow by default
    return httpx.Client(headers=gh_headers(token), follow_redirects=True, transport=transport)


TANGLED_COLLECTIONS = [
    "sh.tangled.repo.issue",
    "sh.tangled.repo.pull",
    "sh.tangled.repo.issue.comment",
    "sh.tangled.repo.pull.comment",
]

# short enough that a merge/close disappears from the hub within hours.
# half an hour under 4h: a run starts on the hour but the cached result is
# written seconds later, so an even 4h would still be a hit on the fourth run
ISSUE_RECHECK = datetime.timedelta(hours=3, minutes=30)
ISSUE_FETCH_WORKERS = 16
ISSUE_RETRY_DELAYS = (2, 5, 10)


# --- github tasks ---


@task
def load_token() -> str:
    return secret_sync("github-token")


@task(**NETWORK_RETRIES)
def fetch_notifications(token: str, only_unread: bool = True) -> list[IssueRef]:
    """Fetch notifications and parse into IssueRef objects (Issues/PRs only)."""
    logger = get_run_logger()
    with gh_client(token) as client:
        resp = client.get(
            f"{GITHUB_API}/notifications",
            params={"all": str(not only_unread).lower(), "per_page": 50},
        )
        resp.raise_for_status()

    refs: list[IssueRef] = []
    for n in resp.json():
        subject = n.get("subject", {})
        subject_type = subject.get("type")
        if subject_type not in ("Issue", "PullRequest"):
            continue
        url = subject.get("url", "")
        try:
            number = int(url.rstrip("/").split("/")[-1])
        except (ValueError, IndexError):
            continue
        refs.append(
            IssueRef(
                repo=n["repository"]["full_name"],
                number=number,
                subject_type=subject_type,
            )
        )

    logger.info(f"fetched {len(refs)} issue/PR notifications")
    return refs


def fetch_issue_or_pr(ref: IssueRef, client: httpx.Client) -> IssueOrPR | None:
    """Fetch a single issue or PR. None when GitHub no longer has it."""
    resp = client.get(f"{GITHUB_API}/repos/{ref.repo}/issues/{ref.number}")
    if resp.status_code in (404, 410):
        return None
    resp.raise_for_status()
    data = resp.json()

    # a followed 301 means the repo was renamed/transferred — html_url
    # carries the canonical name, so stored rows converge on it
    html_url = data.get("html_url") or ""
    parts = html_url.removeprefix("https://github.com/").split("/")
    canonical_repo = "/".join(parts[:2]) if len(parts) >= 4 else ref.repo

    return IssueOrPR(
        repo=canonical_repo,
        number=ref.number,
        type=ref.subject_type,
        title=data.get("title"),
        state=data.get("state"),
        body=data.get("body") or "",
        url=data.get("html_url"),
        labels=[la["name"] for la in data.get("labels", [])],
        created_at=data.get("created_at"),
        updated_at=data.get("updated_at"),
        user=(data.get("user") or {}).get("login"),
        comments=data.get("comments", 0),
        reactions_total=(data.get("reactions") or {}).get("total_count", 0),
    )


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


@dataclass
class IssueBatch:
    unreachable: list[IssueRef]
    items: list[IssueOrPR] = field(default_factory=list)
    missing: list[IssueRef] = field(default_factory=list)
    moved: list[IssueRef] = field(default_factory=list)


class GitHubUnreachable(Exception):
    """Some issues stayed unreachable through every retry."""


def fetch_batch(refs: list[IssueRef], token: str) -> IssueBatch:
    """Fetch every ref over one client, retrying only the refs that failed.

    Deliberately not a task per ref: Prefect records a task run even for a cache
    hit, and ~680 of them an hour kept the server's disk over 80% busy.
    """
    logger = get_run_logger()
    batch = IssueBatch(unreachable=refs)

    with gh_client(token) as client, ThreadPoolExecutor(ISSUE_FETCH_WORKERS) as pool:

        def attempt(ref: IssueRef) -> IssueOrPR | Exception | None:
            try:
                return fetch_issue_or_pr(ref, client)
            except Exception as exc:
                if not _is_transient(exc):
                    raise
                return exc

        for delay in (*ISSUE_RETRY_DELAYS, None):
            pending = batch.unreachable
            results = list(zip(pending, pool.map(attempt, pending), strict=True))
            failed: list[tuple[IssueRef, Exception]] = []
            for ref, result in results:
                if result is None:
                    batch.missing.append(ref)
                elif isinstance(result, Exception):
                    failed.append((ref, result))
                else:
                    batch.items.append(result)
                    if result.repo != ref.repo:
                        batch.moved.append(ref)
            batch.unreachable = [ref for ref, _ in failed]
            if not failed:
                break
            logger.warning(f"{len(failed)} github fetches failed, first: {failed[0][1]!r}")
            if delay is not None:
                time.sleep(delay)

    return batch


@task
def fetch_issues(refs: list[IssueRef], token: str) -> IssueBatch:
    """Fetch this run's notifications and authored items."""
    return fetch_batch(refs, token)


@task(
    cache_policy=TASK_SOURCE,
    cache_expiration=ISSUE_RECHECK,
    persist_result=True,
    result_serializer="json",
)
def recheck_open_issues(token: str) -> dict[str, int]:
    """Refresh every issue/PR stored as open, at most once per ISSUE_RECHECK.

    Fetches and saves in one task so a cache hit skips both and can't write old
    rows over newer ones. Raising leaves nothing cached, so the next run retries.
    """
    refs = stored_open_refs(_db_path())
    batch = fetch_batch(refs, token)
    if batch.items:
        write_github_issues(batch.items, _db_path())

    # a token that loses access to a repo gets 404 for all of its issues, so
    # only believe "missing" where the same repo answered for another issue
    readable = {item.repo for item in batch.items}
    gone = batch.moved + [ref for ref in batch.missing if ref.repo in readable]
    if gone:
        mark_github_issues_gone([(ref.repo, ref.number) for ref in gone], _db_path())

    if batch.unreachable:
        raise GitHubUnreachable(f"{len(batch.unreachable)} of {len(refs)} open issues")
    return {"checked": len(refs), "fetched": len(batch.items), "gone": len(gone)}


@task(**NETWORK_RETRIES)
def fetch_authored_items(token: str, username: str = "zzstoatzz") -> list[IssueRef]:
    """Fetch open issues/PRs authored by the user via the search API."""
    logger = get_run_logger()
    with gh_client(token) as client:
        resp = client.get(
            f"{GITHUB_API}/search/issues",
            params={
                "q": f"author:{username} is:open",
                "per_page": 50,
                "sort": "updated",
            },
        )
        resp.raise_for_status()

    refs: list[IssueRef] = []
    for item in resp.json().get("items", []):
        html_url = item.get("html_url", "")
        is_pr = "/pull/" in html_url
        parts = html_url.split("/")
        try:
            repo = f"{parts[3]}/{parts[4]}"
            number = int(parts[-1])
        except (IndexError, ValueError):
            continue
        refs.append(
            IssueRef(
                repo=repo,
                number=number,
                subject_type="PullRequest" if is_pr else "Issue",
            )
        )

    logger.info(f"fetched {len(refs)} authored items for {username}")
    return refs


def stored_open_refs(db_path: str) -> list[IssueRef]:
    """Issues/PRs sitting in DuckDB as 'open'.

    Notifications only surface items with fresh activity, so a PR merged
    quietly stays 'open' in raw_github_issues forever unless re-verified.
    """
    import duckdb

    if not os.path.exists(db_path):
        return []
    # the writer slot keeps dbt's exclusive lock away, so the live file can be
    # read in place instead of copying all of it to the boot drive
    with analytics_write_slot(), duckdb.connect(db_path, read_only=True) as con:
        try:
            rows = con.execute(
                "SELECT repo, number, type FROM raw_github_issues WHERE state = 'open'"
            ).fetchall()
        except duckdb.CatalogException:
            return []
    return [IssueRef(repo=repo, number=number, subject_type=type_) for repo, number, type_ in rows]


# --- tangled tasks ---


@task(**NETWORK_RETRIES)
def fetch_all_tangled_items() -> list[TangledItem]:
    """Fetch issues, PRs, and comments from the tangled.org PDS."""
    logger = get_run_logger()
    with httpx.Client(base_url=resolve_pds(TANGLED_DID), timeout=30) as client:
        repo_uris = fetch_repo_at_uris(client)
        logger.info(f"found {len(repo_uris)} target repos on PDS")

        items: list[TangledItem] = []
        for collection in TANGLED_COLLECTIONS:
            batch = fetch_items(client, collection, repo_uris)
            logger.info(f"{collection}: {len(batch)} records")
            items.extend(batch)

    return items


# --- email tasks ---


@task(**NETWORK_RETRIES)
def fetch_emails() -> list[EmailItem]:
    """Fetch recent inbox mail from the local Proton Mail Bridge.

    Skips (returns []) if the bridge isn't running or creds aren't set up yet,
    so the rest of ingest keeps flowing while proton is unconfigured.
    """
    logger = get_run_logger()

    try:
        creds = secret_mapping_sync("proton-bridge-creds")
    except ValueError:
        logger.warning("proton-bridge-creds Secret block not found — skipping email")
        return []

    host = os.environ.get("PROTON_BRIDGE_HOST", "127.0.0.1")
    port = int(os.environ.get("PROTON_BRIDGE_PORT", "1143"))

    try:
        items = fetch_inbox(host, port, creds["username"], creds["password"])
    except (ConnectionRefusedError, OSError) as e:
        logger.warning(f"proton bridge unreachable at {host}:{port} — skipping email ({e})")
        return []

    logger.info(f"fetched {len(items)} emails from bridge")
    return items


@task
def persist_emails(items: list[EmailItem]) -> int:
    return write_emails(items, _db_path())


@task(**NETWORK_RETRIES)
def fetch_nate_likes(max_pages: int | None = LIKES_PAGES) -> list[LikeRecord]:
    """Fetch recent likes from nate's PDS."""
    logger = get_run_logger()
    with httpx.Client(base_url=resolve_pds(LIKES_DID), timeout=30) as client:
        likes = fetch_likes(client, max_pages=max_pages)
    logger.info(f"fetched {len(likes)} likes from PDS")
    return likes


@task(**NETWORK_RETRIES)
def resolve_liked_posts(likes: list[LikeRecord], db_path: str) -> list[LikedPost]:
    """Resolve post content for this run's likes from the last 7 days not yet stored."""
    import duckdb

    logger = get_run_logger()

    cutoff = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=7)).isoformat()
    recent = sorted(
        (like for like in likes if like.created_at >= cutoff),
        key=lambda like: like.created_at,
        reverse=True,
    )
    with analytics_write_slot():
        con = duckdb.connect(db_path)
        try:
            con.execute("""
                CREATE TABLE IF NOT EXISTS raw_liked_posts (
                    subject_uri VARCHAR PRIMARY KEY,
                    author_handle VARCHAR,
                    author_did VARCHAR,
                    text VARCHAR,
                    created_at VARCHAR,
                    liked_at VARCHAR,
                    embed_type VARCHAR,
                    embed_text VARCHAR,
                    fetched_at TIMESTAMP DEFAULT now()
                )
            """)
            stored = {
                uri
                for (uri,) in con.execute(
                    "SELECT subject_uri FROM raw_liked_posts WHERE subject_uri IN "
                    "(SELECT unnest(?::VARCHAR[]))",
                    [[like.subject_uri for like in recent]],
                ).fetchall()
            }
        finally:
            con.close()
    rows = [
        (like.subject_uri, like.created_at) for like in recent if like.subject_uri not in stored
    ][:200]

    if not rows:
        logger.info("no unresolved likes to fetch")
        return []

    uri_to_liked_at = {row[0]: row[1] for row in rows}
    uris = list(uri_to_liked_at.keys())
    logger.info(f"resolving {len(uris)} liked posts via public API")

    posts: list[LikedPost] = []
    with httpx.Client(timeout=15) as client:
        # getPosts accepts up to 25 URIs per call
        for i in range(0, len(uris), 25):
            batch = uris[i : i + 25]
            resp = client.get(
                "https://public.api.bsky.app/xrpc/app.bsky.feed.getPosts",
                params=[("uris", u) for u in batch],
            )
            if resp.status_code != 200:
                logger.warning(f"getPosts returned {resp.status_code} for batch {i}")
                continue
            for post in resp.json().get("posts", []):
                uri = post.get("uri", "")
                record = post.get("record", {})
                author = post.get("author", {})
                embed_type, embed_text = summarize_embed(
                    post.get("embed") or record.get("embed") or {}
                )
                posts.append(
                    LikedPost(
                        subject_uri=uri,
                        author_handle=author.get("handle", ""),
                        author_did=author.get("did", ""),
                        text=record.get("text", ""),
                        created_at=record.get("createdAt", ""),
                        liked_at=uri_to_liked_at.get(uri, ""),
                        embed_type=embed_type,
                        embed_text=embed_text,
                    )
                )

    logger.info(f"resolved {len(posts)} liked posts")
    return posts


@task
def persist_liked_posts(items: list[LikedPost]) -> int:
    return write_liked_posts(items, _db_path())


# --- persist tasks ---


def _db_path() -> str:
    return os.environ.get(
        "ANALYTICS_DB_PATH",
        os.environ.get("PREFECT_LOCAL_STORAGE_PATH", "/tmp") + "/analytics.duckdb",
    )


@task
def persist_github(items: list[IssueOrPR]) -> int:
    return write_github_issues(items, _db_path())


# --- flow ---


@task
def persist_tangled(items: list[TangledItem]) -> int:
    return write_tangled_items(items, _db_path())


def _tolerate[T](
    future: PrefectFuture[T],
    source: str,
    default: T,
    degraded: list[str],
    logger: logging.Logger | logging.LoggerAdapter[logging.Logger],
) -> T:
    """Resolve a fetch that stayed down through all its retries.

    Every persist below is already guarded on an empty source, so one dead
    upstream should cost us that source for an hour — not the GitHub and Tangled rows the same run already fetched successfully.
    """
    value = future.result(raise_on_failure=False)
    if isinstance(value, BaseException):
        logger.warning(f"{source} unavailable this run: {value!r}")
        degraded.append(source)
        return default
    return value


@flow(name="ingest", log_prints=True, timeout_seconds=1800)
def ingest(only_unread: bool = True):
    """
    Fetch GitHub, tangled.org, likes and email concurrently, then persist sequentially.
    """
    logger = get_run_logger()
    degraded: list[str] = []

    token = load_token()

    # kick off Tangled, email and likes fetches immediately (no deps on github token)
    tangled_future = fetch_all_tangled_items.submit()
    likes_future = fetch_nate_likes.submit()
    email_future = fetch_emails.submit()

    # github fetches need the token
    notif_refs = fetch_notifications(token, only_unread=only_unread)
    authored_refs = fetch_authored_items(token)

    refs = list({(ref.repo, ref.number): ref for ref in notif_refs + authored_refs}.values())
    logger.info(
        f"github refs: {len(notif_refs)} notifications, {len(authored_refs)} authored, "
        f"{len(refs)} unique"
    )
    gh_items: list[IssueOrPR] = []
    if refs:
        batch = fetch_issues(refs, token)
        gh_items = batch.items
        if batch.unreachable:
            degraded.append("github")
    logger.info(f"fetched {len(gh_items)} github issues/PRs")

    tangled_items = _tolerate(tangled_future, "tangled", [], degraded, logger)
    logger.info(f"fetched {len(tangled_items)} tangled items")

    likes = _tolerate(likes_future, "likes", [], degraded, logger)
    logger.info(f"fetched {len(likes)} likes")

    emails = _tolerate(email_future, "email", [], degraded, logger)

    # sequential writes — same process, no DuckDB lock contention
    if gh_items:
        total = persist_github(gh_items)
        logger.info(f"upserted {len(gh_items)} github rows; {total} total in raw_github_issues")

    try:
        recheck = recheck_open_issues(token)
        logger.info(f"open issue re-check (cached for {ISSUE_RECHECK}): {recheck}")
    except GitHubUnreachable as exc:
        logger.warning(f"open issue re-check incomplete: {exc}")
        degraded.append("github re-check")

    if tangled_items:
        total = persist_tangled(tangled_items)
        logger.info(
            f"persisted {len(tangled_items)} tangled rows; {total} total in raw_tangled_items"
        )

    if likes:
        liked_posts = resolve_liked_posts(likes, _db_path())
        if liked_posts:
            lp_total = persist_liked_posts(liked_posts)
            logger.info(
                f"resolved {len(liked_posts)} liked posts; {lp_total} total in raw_liked_posts"
            )

    if emails:
        total = persist_emails(emails)
        logger.info(f"persisted {len(emails)} emails; {total} total in raw_emails")

    create_table_artifact(
        key="ingest-counts",
        table=[
            {"source": "github", "fetched": len(gh_items)},
            {"source": "tangled", "fetched": len(tangled_items)},
            {"source": "email", "fetched": len(emails)},
            {"source": "likes", "fetched": len(likes)},
        ],
        description="rows fetched per source this run",
    )

    if degraded:
        # a COMPLETED-type state with its own name: the run did its job with
        # what it could reach, and the failure automation only expects
        # Failed/TimedOut/Crashed, so this stays visible without paging.
        return Completed(
            name="Degraded",
            message=f"persisted what we could; unavailable: {', '.join(degraded)}",
        )


if __name__ == "__main__":
    ingest()
