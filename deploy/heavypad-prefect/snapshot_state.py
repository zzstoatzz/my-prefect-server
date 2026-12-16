"""Stage frequently changing service files before compressing the host archive."""

import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def copy_state(source: str, destination: str) -> None:
    path = Path(source)
    if path.is_socket():
        return
    if path.suffix in {".sqlite3", ".db"}:
        with (
            closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as live,
            closing(sqlite3.connect(destination)) as snapshot,
        ):
            live.backup(snapshot, pages=256)
            if snapshot.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError(f"Invalid SQLite snapshot of {path}")
        shutil.copystat(source, destination)
    else:
        shutil.copy2(source, destination)


if __name__ == "__main__":
    home, work, *paths = sys.argv[1:]
    for relative in paths:
        shutil.copytree(
            Path(home) / relative,
            Path(work) / relative,
            symlinks=True,
            copy_function=copy_state,
            ignore=shutil.ignore_patterns(
                "*.tmp",
                "*.sqlite3-wal",
                "*.sqlite3-shm",
                "*.sqlite3-journal",
                "*.db-wal",
                "*.db-shm",
                "*.db-journal",
            ),
        )
