import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import prefect_release_host as host, publish_prefect_server as operator

TAG = "v0.0.35"
SHA = "1" * 40
DIGEST = "a" * 64
RUN = "3n5yndsg4kx22"
MARKER = f"PREFECT_RELEASE {SHA} {DIGEST}"


def pipeline():
    return {
        "id": RUN,
        "repo": host.DID,
        "commit": SHA,
        "trigger": {
            "$type": "org.tangled.ci.trigger.manual",
            "repo": host.DID,
            "ref": "refs/tags/" + TAG,
            "commit": SHA,
        },
        "workflows": [
            {
                "name": name,
                "status": "success",
                "definition": {
                    "source": {
                        "repo": host.DID,
                        "commit": SHA,
                        "path": ".tangled/workflows/" + name,
                    }
                },
            }
            for name in ["check.yml", "backend.yml"]
        ],
    }


def frame(message, workflow="backend.yml"):
    return json.dumps(
        {"$type": "#data", "stream": "stdout", "workflow": workflow, "content": message + "\n"}
    )


def test_release_requires_the_same_two_green_checks():
    run = pipeline()
    assert operator.validate_pipeline(run, TAG, SHA)
    run["workflows"][0]["status"] = "running"
    assert not operator.validate_pipeline(run, TAG, SHA)
    run["workflows"][0]["status"] = "failed"
    with pytest.raises(ValueError):
        operator.validate_pipeline(run, TAG, SHA)


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(sourceRepo="fork"),
        lambda p: p.update(commit="0" * 40),
        lambda p: p["trigger"].update(ref="refs/heads/main"),
        lambda p: p["trigger"].update({"$type": "org.tangled.event.push"}),
        lambda p: p["workflows"].pop(),
        lambda p: p["workflows"].append(p["workflows"][0]),
        lambda p: p["workflows"][1]["definition"]["source"].update(commit="0" * 40),
    ],
)
def test_wrong_source_and_partial_checks_fail_closed(change):
    run = pipeline()
    change(run)
    with pytest.raises(ValueError):
        operator.validate_pipeline(run, TAG, SHA)


def test_unique_marker_on_backend_stdout_only():
    row = frame(MARKER)
    operator.verify_log(row, SHA, DIGEST)
    for bad in (frame(MARKER, "check.yml"), frame("other"), frame(MARKER + "0"), row + "\n" + row):
        with pytest.raises(ValueError):
            operator.verify_log(bad, SHA, DIGEST)


def test_only_collect_the_target_pod():
    annotations = {
        "spindle.tangled.org/repo-did": host.DID,
        "spindle.tangled.org/workflow-id": RUN + "-backend.yml",
    }
    pod = {
        "metadata": {"name": "candidate", "annotations": annotations},
        "status": {"phase": "Running"},
    }
    assert host.backend_pod([pod], RUN) == "candidate"
    assert host.backend_pod([pod], "other") is None
    with pytest.raises(ValueError):
        host.backend_pod([pod, pod], RUN)
    annotations["spindle.tangled.org/repo-did"] = "other"
    assert host.backend_pod([pod], RUN) is None


def test_recheck_bytes_before_packaging(tmp_path):
    binary = tmp_path / "prefect-server"
    binary.write_bytes(b"original")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    host.verify_binary(tmp_path, digest)
    binary.write_bytes(b"changed")
    with pytest.raises(ValueError):
        host.verify_binary(tmp_path, digest)


@pytest.mark.parametrize("existing", [b"unauthorized", b"timeout", b""])
def test_never_overwrite_registry_tag_or_guess_on_auth_failure(monkeypatch, existing, tmp_path):
    commands = []

    def run(args, **kwargs):
        commands.append(args[1])
        return subprocess.CompletedProcess(args, int(bool(existing)), stderr=existing)

    monkeypatch.setattr(host, "output", lambda *args: "image")
    monkeypatch.setattr(host.subprocess, "run", run)
    monkeypatch.setattr(
        host.subprocess, "check_output", lambda *a, **kw: b'{"config":{"digest":"other"}}'
    )
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path))
    with pytest.raises((ValueError, RuntimeError)):
        host.publish(SHA, "image")
    assert commands == ["login", "manifest"]
    assert not Path(host.os.environ["DOCKER_CONFIG"]).exists()


def test_no_credentials_if_log_and_bytes_disagree(monkeypatch):
    calls = []

    def text(*args, **kwargs):
        calls.append(args)
        if args[0] == "sops":
            pytest.fail("credentials requested before provenance was established")
        if args[0] == "tangled":
            return frame("incorrect")
        if "mktemp" in args[-1]:
            return "/tmp/prefect-release.0123456789"
        if " collect " in args[-1]:
            return DIGEST
        return ""

    monkeypatch.setattr(operator, "text", text)
    monkeypatch.setattr(operator, "collect_artifact", lambda *a: DIGEST)
    monkeypatch.setattr(operator, "tag_commit", lambda tag: SHA)
    monkeypatch.setattr(operator, "trigger_release", lambda tag, sha: RUN)
    monkeypatch.setattr(operator, "pipelines", lambda sha: [pipeline()])
    monkeypatch.setattr(sys, "argv", ["publish", TAG])
    with pytest.raises(ValueError, match="checksum"):
        operator.main()
    assert calls[-1][-1].startswith("rm -rf -- /tmp/prefect-release.")


def test_log_reassembles_chunks_and_ignores_control_and_stderr():
    rows = [
        {"$type": "#control", "workflow": "backend.yml", "content": MARKER},
        {"$type": "#data", "workflow": "backend.yml", "stream": "stderr", "content": MARKER},
        {
            "$type": "#data",
            "workflow": "backend.yml",
            "stream": "stdout",
            "content": "prior output\nPREFECT_",
        },
        {
            "$type": "#data",
            "workflow": "backend.yml",
            "stream": "stdout",
            "content": MARKER[8:] + "\n",
        },
    ]
    operator.verify_log("\n".join(map(json.dumps, rows)), SHA, DIGEST)


def test_host_collects_inert_bytes_and_does_not_trust_the_pod_hash(tmp_path, monkeypatch):
    payload = b"\x7fELFrest"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(host, "output", lambda *a: '{"items":[]}')
    monkeypatch.setattr(host, "backend_pod", lambda *a: "pod")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda args, **kw: subprocess.CompletedProcess(
            args, 0, stdout=(digest + "  file\n").encode()
        ),
    )
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: payload + b"changed")
    with pytest.raises(ValueError, match="checksum"):
        host.collect(tmp_path, RUN)
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: payload)
    host.collect(tmp_path, RUN)
    assert not (tmp_path / "prefect-server").stat().st_mode & 0o111


def test_unique_sha_push_and_remote_config(monkeypatch, tmp_path, capsys):
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        return subprocess.CompletedProcess(
            args, int(args[1] == "manifest"), stderr=b"no such manifest"
        )

    raw = b'{"config":{"digest":"expected"}}'
    monkeypatch.setattr(host, "output", lambda *args: "expected")
    monkeypatch.setattr(host.subprocess, "run", run)
    monkeypatch.setattr(host.subprocess, "check_output", lambda *a, **kw: raw)
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path))
    host.publish(SHA, "expected")
    assert commands[-1] == ["docker", "push", f"{host.IMAGE}:{SHA}"]
    assert (
        capsys.readouterr().out.strip() == f"{host.IMAGE}@sha256:{hashlib.sha256(raw).hexdigest()}"
    )
    assert not Path(host.os.environ["DOCKER_CONFIG"]).exists()
