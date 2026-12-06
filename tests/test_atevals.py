import json
import os
import subprocess

from flows import atevals


def git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def checkout_with_remote(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "evals"
    git("init", "--quiet", "--bare", "--initial-branch=main", str(remote), cwd=tmp_path)
    git("clone", "--quiet", str(remote), str(work), cwd=tmp_path)
    git("config", "user.name", "test", cwd=work)
    git("config", "user.email", "test@example.com", cwd=work)
    (work / "history").mkdir()
    (work / "history" / "runs.jsonl").write_text('{"eval": "a"}\n')
    git("add", ".", cwd=work)
    git("commit", "--quiet", "-m", "start", cwd=work)
    git("push", "--quiet", "origin", "HEAD:main", cwd=work)
    return remote, work


def test_push_without_new_runs_commits_nothing(tmp_path):
    remote, work = checkout_with_remote(tmp_path)
    before = git("rev-parse", "--short", "HEAD", cwd=work)
    assert atevals.push.fn(work, 0) == before
    assert git("rev-list", "--count", "main", cwd=remote) == "1"


def test_push_commits_and_pushes_new_runs(tmp_path):
    remote, work = checkout_with_remote(tmp_path)
    with (work / "history" / "runs.jsonl").open("a") as f:
        f.write('{"eval": "b"}\n')
    pushed = atevals.push.fn(work, 1)
    assert git("rev-parse", "--short", "main", cwd=remote) == pushed
    assert "(1 runs)" in git("log", "-1", "--format=%s", "main", cwd=remote)


def test_sandbox_stop_touches_only_eval_projects(monkeypatch):
    listed = [
        {"Name": "atproto-sandbox"},
        {"Name": "atevals-account"},
        {"Name": "zds"},
        {"Name": "prefect-home"},
    ]
    monkeypatch.setattr(atevals, "_run", lambda *args, cwd, env=None: json.dumps(listed))
    assert atevals._sandbox_projects() == ["atproto-sandbox", "atevals-account"]


def test_push_retry_pushes_a_commit_an_earlier_attempt_made(tmp_path):
    remote, work = checkout_with_remote(tmp_path)
    with (work / "history" / "runs.jsonl").open("a") as f:
        f.write('{"eval": "b"}\n')
    git("add", ".", cwd=work)
    git("commit", "--quiet", "-m", "history: daily pass", cwd=work)
    pushed = atevals.push.fn(work, 1)
    assert git("rev-parse", "--short", "main", cwd=remote) == pushed


def test_push_offers_only_the_given_key(tmp_path, monkeypatch):
    _remote, work = checkout_with_remote(tmp_path)
    seen = []
    real = atevals._run

    def spy(*args, cwd, env=None):
        if args[1] == "push":
            seen.append((env or {}).get("GIT_SSH_COMMAND", ""))
        return real(*args, cwd=cwd, env=env)

    monkeypatch.setattr(atevals, "_run", spy)
    with (work / "history" / "runs.jsonl").open("a") as f:
        f.write('{"eval": "b"}\n')
    atevals.push.fn(work, 1, "-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n")
    assert len(seen) == 1 and "IdentitiesOnly=yes" in seen[0]
    key = seen[0].split("-i ")[1].split()[0]
    assert not os.path.exists(key)
