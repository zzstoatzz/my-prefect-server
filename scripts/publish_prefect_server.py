"""Publish an annotated Prefect server release from one qualified Spindle run."""

import argparse
import json
import re
import shlex
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from scripts.prefect_release_host import DID, IMAGE
from scripts.prefect_target import target_config

CI = "https://spindle.zzstoatzz.io/xrpc/org.tangled.ci.queryPipelines"
REPO = "zzstoatzz.io/prefect-server"
KNOT = f"https://knot1.tangled.sh/{DID}/"
CHECKS = {"check.yml", "backend.yml"}
TANGLED = ["tangled", "pipeline", "--repo", REPO]
HOST = Path(__file__).with_name("prefect_release_host.py")


def text(*args, timeout=60, data=b""):
    return subprocess.check_output(args, timeout=timeout, input=data).decode().strip()


def tag_commit(tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Expected an annotated vMAJOR.MINOR.PATCH tag")
    git = ["git", "-C", Path.home() / "tangled.org" / REPO]
    ref = f"refs/tags/{tag}"
    remote = {
        name: sha
        for sha, name in (
            row.split()
            for row in text(
                *git, "ls-remote", KNOT, ref, ref + "^{}", "refs/heads/main"
            ).splitlines()
        )
    }
    if ref + "^{}" not in remote:
        raise ValueError("Missing annotated release tag")
    sha = remote[ref + "^{}"]
    text(*git, "fetch", "--quiet", "--no-tags", KNOT, "refs/heads/main", ref)
    if (
        text(*git, "cat-file", "-t", remote[ref]) != "tag"
        or text(*git, "rev-parse", remote[ref] + "^{commit}") != sha
    ):
        raise ValueError("Tag changed during fetch")
    text(*git, "merge-base", "--is-ancestor", sha, remote["refs/heads/main"])
    return sha


def pipelines(sha):
    query = urllib.parse.urlencode({"repo": DID, "commits": sha, "limit": 25})
    request = urllib.request.Request(f"{CI}?{query}", headers={"User-Agent": "mps-release/1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)["pipelines"]
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise
            time.sleep(2)


def validate_pipeline(run, tag, sha):
    trigger = run["trigger"]
    if (
        run["repo"] != DID
        or run["commit"] != sha
        or run.get("sourceRepo", DID) != DID
        or trigger["$type"] != "org.tangled.ci.trigger.manual"
        or trigger["repo"] != DID
        or trigger["ref"] != f"refs/tags/{tag}"
        or trigger["commit"] != sha
        or trigger.get("inputs")
        or trigger.get("workflows")
    ):
        raise ValueError("Not a manual release of the requested tag and revision")
    jobs = run["workflows"]
    if len(jobs) != len(CHECKS) or {j["name"] for j in jobs} != CHECKS:
        raise ValueError("Expected both release checks exactly once")
    for job in jobs:
        source = job["definition"]["source"]
        if (
            source["repo"] != DID
            or source["commit"] != sha
            or source["path"] != ".tangled/workflows/" + job["name"]
        ):
            raise ValueError("Workflow source mismatch")
        if job["status"] not in {"success", "pending", "running"}:
            raise ValueError(f"{job['name']} ended with {job['status']}")
    return all(j["status"] == "success" for j in jobs)


def trigger_release(tag, sha):
    known = {r["id"] for r in pipelines(sha)}
    subprocess.run(
        [*TANGLED, "trigger", "-r", sha, "--ref", f"refs/tags/{tag}"], check=True, timeout=60
    )
    for _ in range(24):
        fresh = [r for r in pipelines(sha) if r["id"] not in known]
        if fresh:
            if len(fresh) != 1 or not re.fullmatch("[a-z2-7]{13}", fresh[0]["id"]):
                raise ValueError("Ambiguous new pipeline")
            validate_pipeline(fresh[0], tag, sha)
            return fresh[0]["id"]
        time.sleep(3)
    raise TimeoutError("No manual pipeline appeared")


def verify_log(log, sha, digest):
    chunks = []
    for line in log.splitlines():
        frame = json.loads(line)
        if (
            frame["workflow"] == "backend.yml"
            and frame["$type"] == "#data"
            and frame.get("stream") == "stdout"
        ):
            chunks.append(frame["content"])
    markers = [s for s in "".join(chunks).splitlines() if s.startswith("PREFECT_RELEASE ")]
    if markers != [f"PREFECT_RELEASE {sha} {digest}"]:
        raise ValueError("Backend release checksum is missing, ambiguous or different")


def collect_artifact(command, pipeline, tag, sha):
    # A failed check may never create the marker. Stop its observer promptly.
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            while True:
                try:
                    data, _ = proc.communicate(timeout=15)
                    if proc.returncode:
                        raise RuntimeError("Collection failed. Check the backend workflow logs.")
                    return data.strip()
                except subprocess.TimeoutExpired:
                    run = next(r for r in pipelines(sha) if r["id"] == pipeline)
                    if validate_pipeline(run, tag, sha):
                        raise RuntimeError("The release window closed before collection") from None
        finally:
            if proc.poll() is None:
                proc.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    args = parser.parse_args()
    tag = args.tag
    sha = tag_commit(tag)
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", target_config("production")["ssh_host"]]
    remote = shlex.join(
        [
            "uv",
            "run",
            "--offline",
            "--no-project",
            "--python",
            "3.14",
            "python",
            "-c",
            HOST.read_text(),
        ]
    )
    pipeline = trigger_release(tag, sha)
    print(f"https://tangled.org/{REPO}/pipelines/{pipeline}/workflow/backend.yml", flush=True)
    temp = text(*ssh, "mktemp -d /tmp/prefect-release.XXXXXXXXXX")
    if not re.fullmatch(r"/tmp/prefect-release\.[A-Za-z0-9]{10}", temp):
        raise ValueError("Unexpected staging path")
    try:
        digest = collect_artifact(
            [*ssh, remote + f" collect {temp} {pipeline}"], pipeline, tag, sha
        )
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid staged checksum")
        print(f"Collected {digest} on HeavyPad. Waiting for both release checks.", flush=True)
        for _ in range(180):
            run = next(r for r in pipelines(sha) if r["id"] == pipeline)
            if validate_pipeline(run, tag, sha):
                break
            time.sleep(10)
        else:
            raise TimeoutError("Release checks did not finish")
        log = text(
            *TANGLED, "logs", "--json", "--exit-status", "-p", pipeline, "backend.yml", timeout=90
        )
        verify_log(log, sha, digest)
        image_id = text(*ssh, remote + f" package {temp} {sha} {digest} {tag}", timeout=240)
        if not re.fullmatch("sha256:[0-9a-f]{64}", image_id) or tag_commit(tag) != sha:
            raise ValueError("Invalid image ID or tag moved")
        password = subprocess.check_output(
            [
                "sops",
                "decrypt",
                "--output-type",
                "json",
                "--extract",
                '["atproto"]["zzstoatzz-io"]["atcr-app-password"]',
                Path.home() / "tangled.org/zzstoatzz.io/secrets/prod.yaml",
            ]
        )
        pin = text(
            *ssh,
            remote + f" publish {sha} {image_id}",
            timeout=660,
            data=password.strip().strip(b'"') + b"\n",
        )
        if not re.fullmatch(re.escape(IMAGE) + "@sha256:[0-9a-f]{64}", pin):
            raise ValueError("Registry digest unconfirmed")
        print(
            json.dumps(
                {
                    "tag": tag,
                    "commit": sha,
                    "pipeline": pipeline,
                    "binary_sha256": digest,
                    "image": pin,
                }
            )
        )
    finally:
        text(*ssh, f"rm -rf -- {temp}")


if __name__ == "__main__":
    main()
