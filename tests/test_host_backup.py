import os
import socket
import sqlite3
import subprocess
import sys
from contextlib import chdir, closing
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/heavypad-prefect/snapshot_state.py"


def stage(home: Path, work: Path, *paths: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, SCRIPT, home, work, *paths], check=False, capture_output=True, text=True
    )


def test_stage_live_state(tmp_path: Path):
    work = tmp_path / "staged"
    phi = tmp_path / "phi"
    db = phi / "soundings/takes.db"
    db.parent.mkdir(parents=True)
    watchdog = tmp_path / "watchdog"
    watchdog.mkdir()
    state = watchdog / "state.json"
    state.write_text('{"version": 1}')
    (watchdog / "state.tmp").write_text("{")
    with socket.socket(socket.AF_UNIX) as sock, closing(sqlite3.connect(db)) as live:
        with chdir(phi):
            sock.bind("platform.sock")
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("CREATE TABLE events (id INTEGER)")
        live.execute("INSERT INTO events VALUES (1)")
        live.commit()
        live.execute("INSERT INTO events VALUES (2)")
        result = stage(tmp_path, work, "phi", "watchdog")
        assert result.returncode == 0, result.stderr
        live.commit()
    state.write_text('{"version": 2}')
    assert (work / "watchdog/state.json").read_text() == '{"version": 1}'
    assert not (work / "watchdog/state.tmp").exists()
    assert not (work / "phi/platform.sock").exists()
    saved = work / "phi/soundings/takes.db"
    assert list(saved.parent.iterdir()) == [saved]
    with closing(sqlite3.connect(saved)) as restored:
        assert restored.execute("SELECT * FROM events").fetchall() == [(1,)]


def test_invalid_database_fails_snapshot(tmp_path: Path):
    (tmp_path / "phi").mkdir()
    (tmp_path / "phi/memory.sqlite3").write_bytes(b"broken")
    assert stage(tmp_path, tmp_path / "work", "phi").returncode != 0


def test_old_snapshots_are_pruned_when_the_folder_is_a_symlink(tmp_path):
    script = SCRIPT.with_name("host-backup.sh").read_text()
    prune = next(line for line in script.splitlines() if line.startswith('find "$out_dir'))
    real = tmp_path / "data-drive"
    real.mkdir()
    old, new = real / "old.host.tar.age", real / "new.host.tar.age"
    old.touch()
    new.touch()
    os.utime(old, (0, 0))
    link = tmp_path / "host-backups"
    link.symlink_to(real)
    subprocess.run(["bash", "-c", prune], env={**os.environ, "out_dir": str(link)}, check=True)
    assert [p.name for p in real.iterdir()] == [new.name]
