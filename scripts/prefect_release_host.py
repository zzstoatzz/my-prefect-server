"""Trusted HeavyPad half of the Zig Prefect release. Never runs in a workflow."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DID = "did:plc:vvkqr6f5uxggiqdtdtxp47mp"
IMAGE = "atcr.io/zzstoatzz.io/prefect-server"
KUBE = ["docker", "exec", "spindle-kube", "kubectl", "-n", "ci-pilot"]
LIMIT = 80 * 1024 * 1024
# HeavyPad mounts its UI bundle from the separate prefect-ui init container.
DOCKERFILE = """FROM alpine@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
RUN apk add --no-cache libstdc++ curl tzdata && adduser -D -u 65532 -h /app prefect
WORKDIR /app
ENV PREFECT_SERVER_API_HOST=0.0.0.0 PREFECT_SERVER_PORT=4200
USER 65532
EXPOSE 4200
CMD ["/app/prefect-server"]
COPY --chown=65532:65532 prefect-server /app/prefect-server
"""


def output(*args, timeout=30):
    return subprocess.check_output(args, timeout=timeout, stdin=subprocess.DEVNULL).decode().strip()


def backend_pod(pods, pipeline):
    matches = []
    for pod in pods:
        meta = pod["metadata"]
        annotations = meta.get("annotations", {})
        if (
            annotations.get("spindle.tangled.org/repo-did") == DID
            and annotations.get("spindle.tangled.org/workflow-id") == f"{pipeline}-backend.yml"
            and pod["status"]["phase"] == "Running"
            and not meta.get("deletionTimestamp")
        ):
            matches.append(meta["name"])
    if len(matches) > 1:
        raise ValueError("Ambiguous backend pods")
    return matches[0] if matches else None


def collect(folder, pipeline):
    """Copy inert bytes only. Do not run, build or authorize anything here."""
    for _ in range(1200):
        pods = json.loads(output(*KUBE, "get", "pods", "-o", "json"))["items"]
        pod = backend_pod(pods, pipeline)
        if pod:
            cmd = [*KUBE, "exec", pod, "-c", "step", "--"]
            marker = subprocess.run(
                [*cmd, "head", "-c", "256", "/tmp/prefect-server-release.sha256"],
                timeout=10,
                capture_output=True,
                check=False,
            )
            if marker.returncode == 0 and marker.stdout:
                digest = marker.stdout.split()[0].decode("ascii")
                if not re.fullmatch("[0-9a-f]{64}", digest):
                    raise ValueError("Malformed artifact checksum")
                binary = subprocess.check_output(
                    [*cmd, "head", "-c", str(LIMIT + 1), "/tmp/prefect-server-release"], timeout=30
                )
                if (
                    len(binary) > LIMIT
                    or not binary.startswith(b"\x7fELF")
                    or hashlib.sha256(binary).hexdigest() != digest
                ):
                    raise ValueError("Artifact size, format or checksum mismatch")
                (folder / "prefect-server").write_bytes(binary)
                print(digest, flush=True)
                return
        time.sleep(2)
    raise TimeoutError("No release artifact from backend pod")


def verify_binary(folder, digest):
    binary = folder / "prefect-server"
    if binary.is_symlink() or not binary.is_file() or binary.stat().st_size > LIMIT:
        raise ValueError("Missing or invalid binary")
    if hashlib.sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("Staged artifact changed")
    binary.chmod(0o755)


def package(folder, sha, digest, tag):
    verify_binary(folder, digest)
    (folder / "Dockerfile").write_text(DOCKERFILE)
    image = f"{IMAGE}:{sha}"
    subprocess.run(
        [
            "docker",
            "build",
            "--pull=false",
            "--platform",
            "linux/amd64",
            "--label",
            f"org.opencontainers.image.revision={sha}",
            "--label",
            f"org.opencontainers.image.version={tag}",
            "--label",
            f"io.zzstoatzz.prefect-server.sha256={digest}",
            "-t",
            image,
            str(folder),
        ],
        check=True,
        stdout=sys.stderr,
        timeout=180,
    )
    image_id = output("docker", "image", "inspect", image, "--format", "{{.Id}}")
    cid = output(
        "docker",
        "run",
        "--rm",
        "-d",
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp",
        "-e",
        "PREFECT_DATABASE_PATH=/tmp/check.db",
        image_id,
        "/app/prefect-server",
        "--webserver-only",
    )
    try:
        if output("docker", "exec", cid, "sha256sum", "/app/prefect-server").split()[0] != digest:
            raise ValueError("Container binary mismatch")
        metrics = output(
            "docker",
            "exec",
            cid,
            "curl",
            "-fsS",
            "--retry",
            "6",
            "--retry-connrefused",
            "--retry-delay",
            "1",
            "http://127.0.0.1:4200/metrics",
        )
        if f'prefect_build_info{{git_sha="{sha}",optimize="fast"' not in metrics:
            raise ValueError("Image failed build provenance check")
    finally:
        output("docker", "stop", "-t", "5", cid)
    print(image_id)


def publish(sha, image_id):
    image = f"{IMAGE}:{sha}"
    if output("docker", "image", "inspect", image, "--format", "{{.Id}}") != image_id:
        raise ValueError("Local image changed")
    with tempfile.TemporaryDirectory() as cfg:
        os.environ["DOCKER_CONFIG"] = cfg
        subprocess.run(
            ["docker", "login", "atcr.io", "--username", "zzstoatzz.io", "--password-stdin"],
            check=True,
            timeout=45,
            stdout=subprocess.DEVNULL,
        )
        existing = subprocess.run(
            ["docker", "manifest", "inspect", image], capture_output=True, timeout=45, check=False
        )
        if existing.returncode:
            if not any(
                s in existing.stderr.lower() for s in (b"manifest unknown", b"no such manifest")
            ):
                raise RuntimeError("Cannot establish that the SHA tag is unused")
            subprocess.run(["docker", "push", image], check=True, timeout=450, stdout=sys.stderr)
        # Always compare the remote manifest's config digest with our tested image.
        raw = subprocess.check_output(
            ["docker", "buildx", "imagetools", "inspect", "--raw", image], timeout=60
        )
        if json.loads(raw)["config"]["digest"] != image_id:
            raise ValueError("Registry SHA tag references a different image")
        print(f"{IMAGE}@sha256:{hashlib.sha256(raw).hexdigest()}")


if __name__ == "__main__":
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    os.umask(0o077)
    action, *args = sys.argv[1:]
    if action == "collect":
        collect(Path(args[0]), args[1])
    elif action == "package":
        package(Path(args[0]), *args[1:])
    elif action == "publish":
        publish(*args)
    else:
        raise SystemExit("Invalid release step")
