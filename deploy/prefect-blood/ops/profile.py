"""Measure the parent process alone, then three fresh native client probes."""

import json
import os
import subprocess
import time
from pathlib import Path


def snapshot(pid: str):
    proc = Path("/proc") / pid
    stat = (proc / "stat").read_text().split()
    mem = {
        line.split(":")[0]: int(line.split()[1])
        for line in (proc / "smaps_rollup").read_text().splitlines()[1:]
    }
    threads = {}
    for task in (proc / "task").iterdir():
        try:
            threads[task.name] = int((task / "schedstat").read_text().split()[0])
        except FileNotFoundError:
            continue
    return {
        "time": time.time(),
        "start": stat[21],
        "cpu_ticks": int(stat[13]) + int(stat[14]),
        "threads_ns": threads,
        "pss_kib": mem["Pss"],
        "swap_pss_kib": mem["SwapPss"],
    }


def main():
    service = "prefect-blood.service"
    pid = subprocess.check_output(
        ["systemctl", "--user", "show", service, "-p", "MainPID", "--value"], text=True
    ).strip()
    exe = (Path("/proc") / pid / "exe").resolve(strict=True)
    print(
        json.dumps(
            {
                "release": str(exe),
                "bytes": exe.stat().st_size,
                "pid": pid,
                "ticks_per_s": os.sysconf("SC_CLK_TCK"),
            }
        ),
        flush=True,
    )
    for i in range(7):
        if i:
            time.sleep(10)
        print(json.dumps(snapshot(pid)), flush=True)
    cg = subprocess.check_output(
        [
            "systemctl",
            "--user",
            "show",
            "prefect-heavypad-worker.service",
            "-p",
            "ControlGroup",
            "--value",
        ],
        text=True,
    ).strip()
    if not cg:
        raise RuntimeError("Missing observed cgroup")
    for _ in range(3):
        result = subprocess.check_output(
            [
                "systemd-run",
                "--user",
                "--quiet",
                "--pipe",
                "--wait",
                "--collect",
                "-p",
                "Environment=PREFECT_API_AUTH_STRING=offline",
                "-p",
                f"Environment=PREFECT_OBSERVED_CGROUP=/sys/fs/cgroup{cg}",
                "-p",
                "RuntimeMaxSec=30",
                "/bin/bash",
                "-ec",
                """cg=/sys/fs/cgroup$(cut -c4- /proc/self/cgroup)
"$1" inspect >/dev/null 2>&1
awk '/^usage_usec/ {print $2}' "$cg/cpu.stat"
cat "$cg/memory.peak" """,
                "probe",
                str(exe),
            ],
            text=True,
        )
        cpu, peak = map(int, result.split())
        print(json.dumps({"probe_cpu_us": cpu, "probe_peak_bytes": peak}))


if __name__ == "__main__":
    main()
