"""Sample per-service cgroup v2 accounting, including child processes."""

import datetime
import json
import pathlib
import subprocess
import sys
import time

root = pathlib.Path("/sys/fs/cgroup")
units = subprocess.check_output(
    [
        "systemctl",
        "--user",
        "show",
        "prefect-heavypad-worker*.service",
        "prefect-blood.service",
        "-p",
        "ControlGroup",
        "--value",
    ],
    text=True,
).splitlines()
paths = [root / unit.lstrip("/") for unit in units if unit]


def sample(path):
    def counters(name):
        return dict(line.split() for line in (path / name).read_text().splitlines())

    return {
        "inode": path.stat().st_ino,
        "cpu_us": int(counters("cpu.stat")["usage_usec"]),
        "anon": int(counters("memory.stat")["anon"]),
        "current": int((path / "memory.current").read_text()),
        "peak": int((path / "memory.peak").read_text()),
    }


for i in range(int(sys.argv[1])):
    if i:
        time.sleep(float(sys.argv[2]))
    now = datetime.datetime.now(datetime.UTC)
    print(
        json.dumps(
            {"utc": now.isoformat(), "units": {p.name: sample(p) for p in paths if p.is_dir()}}
        ),
        flush=True,
    )
