"""Bridge the trusted host's YAML policies to the pinned Blood CLI."""

import argparse
import json
import os
import subprocess
from pathlib import Path

import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if os.environ.get("MPS_PIN") != "@" + revision:
        raise RuntimeError("Registration checkout does not match the release")
    release = (Path.home() / ".local/share/prefect-home/blood/current").resolve(strict=True)
    subprocess.run(
        [
            "git",
            "diff",
            "--exit-code",
            "--quiet",
            release.name,
            revision,
            "--",
            "deploy/prefect-blood/pilot",
            "deploy/prefect-blood/adapters",
            "packages/mps/src/mps/analytics.py",
            "packages/mps/src/mps/lock.py",
            "packages/mps/src/mps/atproto.py",
            "packages/mps/src/mps/atproto_oauth.py",
            "packages/mps/src/mps/presence.py",
            "packages/mps/src/mps/db.py",
            "packages/mps/src/mps/email.py",
            "packages/mps/src/mps/email_triage.py",
            "packages/mps/src/mps/likes.py",
            "packages/mps/src/mps/spend.py",
            "packages/mps/src/mps/github.py",
            "packages/mps/src/mps/tangled.py",
            "packages/mps/src/mps/ingest.py",
            "packages/mps/src/mps/email_sweep.py",
            "packages/mps/src/mps/strata.py",
            "packages/mps/src/mps/phi.py",
            "packages/mps/src/mps/morning.py",
            "packages/mps/src/mps/phi_atlas.py",
            "packages/mps/src/mps/docket.py",
            "packages/mps/src/mps/observability.py",
            "packages/mps/src/mps/strata_snapshot.py",
            "packages/mps/src/mps/home_lighting.py",
            "packages/mps/src/mps/lighting.py",
            "packages/mps/src/mps/wind_down.py",
            "deploy/prefect-blood/package.lock",
            "deploy/prefect-blood/workspace.blood",
            "deploy/prefect-blood/ops/prefect-blood.service",
            "deploy/prefect-blood/ops/routes.json",
            "deploy/prefect-blood/ops/presence.sha256",
            "deploy/prefect-blood/ops/process-worker.conf",
            "deploy/prefect-blood/ops/*-native.conf",
        ],
        check=True,
    )
    process = release.parent / "process"
    drop_in = (
        Path.home() / ".config/systemd/user/prefect-heavypad-worker.service.d/process-worker.conf"
    )
    if (
        process.resolve(strict=True) != release
        or drop_in.read_bytes() != Path("deploy/prefect-blood/ops/process-worker.conf").read_bytes()
    ):
        raise RuntimeError("Install the matching process worker and native routes first")
    for policy in Path("deploy/prefect-blood/ops").glob("*-native.conf"):
        kind = policy.name.removesuffix("-native.conf")
        unit = drop_in.parent.parent / f"prefect-heavypad-worker@{kind}.service.d"
        if (unit / policy.name).read_bytes() != policy.read_bytes():
            raise RuntimeError(f"Install the matching {kind} native routes first")
    config = yaml.safe_load(Path("prefect.heavypad.yaml").read_text())
    policies = config["blood_deployments"]
    if not policies:
        raise RuntimeError("No native deployment policies")
    for action in ["plan", "register"] if args.apply else ["plan"]:
        for policy in policies:
            subprocess.run(
                [str(release / "worker"), action, release.name[:8], json.dumps(policy)],
                # Registration runs outside the worker unit on the same loopback API.
                env={**os.environ, "BLOOD_API_PORT": "14200"},
                check=True,
            )


if __name__ == "__main__":
    main()
