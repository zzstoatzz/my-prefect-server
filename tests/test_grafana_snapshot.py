import os

import pytest

from scripts.snapshot_grafana_analytics import MAX_WAIT_SECONDS, publish, ready

HOUR = 1_800_000_000


@pytest.fixture
def files(tmp_path):
    source, target, export = (tmp_path / n for n in ("analytics.duckdb", "copy.duckdb", "hub"))

    def touch(path, at, text="x"):
        path.write_text(text)
        os.utime(path, (at, at))

    return source, target, export, touch


def test_one_copy_per_pipeline_run(files):
    source, target, export, touch = files
    touch(source, HOUR)
    touch(export, HOUR + 1)
    assert ready(source, target, export, HOUR + 60)
    publish(source, target)
    assert not ready(source, target, export, HOUR + 120)

    # ingest wrote, the rebuild hasn't finished
    touch(source, HOUR + 3600, "ingest")
    assert not ready(source, target, export, HOUR + 3660)
    touch(source, HOUR + 3640, "rebuilt")
    touch(export, HOUR + 3641)
    assert ready(source, target, export, HOUR + 3700)
    publish(source, target)
    assert target.read_text() == "rebuilt"


def test_a_change_without_a_rebuild_is_still_copied_eventually(files):
    source, target, export, touch = files
    touch(export, HOUR)
    touch(source, HOUR + 10)
    assert not ready(source, target, export, HOUR + 70)
    assert ready(source, target, export, HOUR + 11 + MAX_WAIT_SECONDS)
