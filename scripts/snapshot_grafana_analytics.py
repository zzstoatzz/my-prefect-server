"""Publish an atomic analytics copy for Grafana's read-only DuckDB plugin.

The timer asks every minute, but each copy rewrites the whole file. Ingest,
classification and the hub rebuild all change the source, so wait for the
rebuild (its hub.duckdb export comes last) and copy once per pipeline run.
"""

import os
import shutil
import time
from pathlib import Path

# copy anyway when no rebuild follows a change, e.g. while the pipeline is paused
MAX_WAIT_SECONDS = 2 * 60 * 60


def ready(source: Path, target: Path, export: Path, now: float) -> bool:
    current = source.stat()
    if target.exists():
        published = target.stat()
        if (published.st_size, published.st_mtime_ns) == (current.st_size, current.st_mtime_ns):
            return False
    if export.exists() and export.stat().st_mtime_ns >= current.st_mtime_ns:
        return True
    return now - current.st_mtime > MAX_WAIT_SECONDS


def publish(source: Path, target: Path) -> None:
    before = source.stat()
    partial = target.with_name(target.name + ".partial")
    try:
        shutil.copy2(source, partial)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) == (
            after.st_size,
            after.st_mtime_ns,
            after.st_ino,
        ):
            partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


if __name__ == "__main__":
    os.umask(0o077)
    data = Path.home() / "prefect-analytics"
    source = data / "analytics.duckdb"
    target = Path.home() / ".local/share/prefect-edge/monitoring/analytics/analytics.duckdb"
    target.parent.mkdir(parents=True, exist_ok=True)
    if ready(source, target, data / "hub.duckdb", time.time()):
        publish(source, target)
