"""Run script/upload.sh against local bare Git repositories only."""
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).parent.parent / "script/upload.sh"


def git(*args):
    return subprocess.check_output(["git", *args], text=True, stderr=subprocess.PIPE).strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name, value in dict(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="a", GIT_AUTHOR_EMAIL="a@a.example",
                            GIT_COMMITTER_NAME="a", GIT_COMMITTER_EMAIL="a@a.example").items():
        monkeypatch.setenv(name, value)
    remote, public, mine = tmp_path / "there.git", tmp_path / "miner/public", tmp_path / "mine"
    git("init", "-q", "--bare", "-b", "main", remote)
    git("clone", "-q", remote, mine)
    public.mkdir(parents=True)
    return remote, public, mine


def store(public, obj):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    name = hashlib.sha256(data).hexdigest()
    (public / (name + ".json")).write_bytes(data)
    return name


def promise(public, number=1, before=None):
    rows = []
    for i in range(number):
        address = f"0x{i:040x}"
        answer = store(public, dict(address=address, sources={"A.sol": "contract A {}"}))
        rows.append(dict(address=address, sha256=answer))
    listing = store(public, dict(hotkey="miner", answers=rows, before=before))
    (public.parent / "last.json").write_text(json.dumps(dict(digest=listing, block=number, answers=number)))
    return rows[-1]["sha256"], listing


def upload(repo, ok=True):
    remote, public, mine = repo
    result = subprocess.run([SCRIPT, public, mine], capture_output=True, text=True)
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
    return result.stderr


def held(repo):
    return set(git("-C", repo[0], "ls-tree", "--name-only", "main").splitlines())


def test_empty_branch_repeat_other_author_and_private_files(repo, tmp_path):
    remote, public, mine = repo
    a, first = promise(public)
    (public / "notes.json").write_text("private")
    store(public, {"address": "0x" + "0"*40, "sources": {"draft": "unpromised"}})
    (mine / "extra.json").write_text("local")
    upload(repo)
    upload(repo)
    assert held(repo) == {a+".json", first+".json"}
    assert git("-C", mine, "rev-list", "--count", "HEAD") == "1"
    other = tmp_path / "other"
    git("clone", "-q", remote, other)
    (other / "README.md").write_text("another publisher")
    git("-C", other, "add", ".")
    git("-C", other, "commit", "-qm", "x")
    git("-C", other, "push", "-q")
    b, second = promise(public, 2, [1, first])
    upload(repo)
    assert held(repo) == {n+".json" for n in (a, first, b, second)} | {"README.md"}
    assert (mine / "extra.json").read_text() == "local"


def test_recover_history_into_empty_repository(repo):
    remote, public, mine = repo
    a, first = promise(public)
    b, second = promise(public, 2, [1, first])
    upload(repo)
    assert held(repo) == {n+".json" for n in (a, first, b, second)}


@pytest.mark.parametrize("case", ["staged", "unstaged", "local commit", "broken list", "wrong answer",
                                  "source link", "destination link", "unfinalized", "conflict"])
def test_first_push_refuses_unrelated_or_changed_inputs(repo, case, tmp_path):
    remote, public, mine = repo
    answer, listing = promise(public)
    src, dst = public / (answer+".json"), mine / (answer+".json")
    private = tmp_path / "private"
    private.write_bytes(src.read_bytes())
    if case in {"staged", "unstaged", "local commit"}:
        (mine / "notes.txt").write_text("local")
        git("-C", mine, "add", "notes.txt")
        if case != "staged":
            git("-C", mine, "commit", "-qm", "private")
        if case == "unstaged":
            (mine / "notes.txt").write_text("private")
    if case == "broken list":
        (public / (listing+".json")).write_text("{}")
    if case == "wrong answer":
        src.write_text("changed")
    if case == "unfinalized":
        (public.parent / "last.json").unlink()
    if case == "source link":
        src.unlink()
        src.symlink_to(private)
    if case == "destination link":
        dst.symlink_to(tmp_path / "absent")
    if case == "conflict":
        dst.write_text("different")
    msg = upload(repo, ok=False)
    assert not git("-C", remote, "for-each-ref")
    assert not (tmp_path / "absent").exists()
    if case in {"staged", "unstaged"}:
        assert "tracked edits" in msg
    if case in {"wrong answer", "conflict"}:
        assert "other content" in msg


def test_rejected_push_leaves_checkout_ready_to_retry(repo):
    remote, public, mine = repo
    promise(public)
    hook = remote / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    upload(repo, ok=False)
    assert not git("-C", remote, "for-each-ref")
    assert not git("-C", mine, "status", "--porcelain")
    hook.unlink()
    upload(repo)
    assert len(held(repo)) == 2
