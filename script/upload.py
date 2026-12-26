"""Publish only the miner's finalized lists and the answers those lists name."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def require(ok, why):
    if not ok:
        raise ValueError(why)


def published(public):
    """Snapshot exactly the bytes approved by last.json, including the chain of earlier lists."""
    require(public.is_dir() and not public.is_symlink(), "expected the miner's public directory")
    last = public.parent / "last.json"
    require(last.is_file() and not last.is_symlink(), "no finalized miner record in ../last.json")
    record = json.loads(last.read_bytes())
    block, current = record["block"], record["digest"]
    files = {}

    def fetch(name):
        require(isinstance(name, str) and re.fullmatch("[0-9a-f]{64}", name), "bad digest")
        key = name + ".json"
        if key not in files:
            path = public / key
            require(path.is_file() and not path.is_symlink(), f"missing or linked file {key}")
            raw = path.read_bytes()
            require(hashlib.sha256(raw).hexdigest() == name, f"{key} has other content")
            files[key] = raw
        return json.loads(files[key])

    require(type(block) is int and block > 0, "missing final block")
    listing = fetch(current)
    owner, rows = listing["hotkey"], listing["answers"]
    require(isinstance(owner, str) and owner and isinstance(rows, list) and len(rows) == record["answers"], "wrong list")
    for row in rows:
        address = row["address"]
        require(isinstance(address, str) and re.fullmatch("0x[0-9a-f]{40}", address), "bad address")
        answer = fetch(row["sha256"])
        require(str(answer["address"]).lower() == address, "answer is for another contract")

    while listing["before"] is not None:
        previous, name = listing["before"]
        require(type(previous) is int and 0 < previous < block, "invalid previous block")
        earlier = fetch(name)
        count = len(earlier["answers"])
        require(earlier["hotkey"] == owner and count < len(listing["answers"])
                and earlier["answers"] == rows[:count], "unexpected earlier list")
        block, listing = previous, earlier
    return files


def publish(public, checkout):
    files = published(public)
    os.chdir(checkout)

    def git(*args, data=None, env=None):
        return subprocess.check_output(["git", *args], input=data, env=env).strip()

    def clean():
        require(not git("status", "--porcelain", "--untracked-files=no"), "checkout has tracked edits or staged files")

    require(not git("rev-parse", "--show-prefix"), "use the root of the answers checkout")
    clean()
    branch = git("symbolic-ref", "HEAD").decode()
    require(branch.startswith("refs/heads/"), "use a local branch")
    tips = git("ls-remote", "--heads", "origin", branch).splitlines()
    local = git("for-each-ref", "--format=%(objectname)", branch)
    if tips:
        require(len(tips) == 1 and tips[0].split()[1].decode() == branch, "ambiguous branch")
        head = tips[0].split()[0]
        if head != local:
            git("fetch", "-q", "origin", branch)
            head = git("rev-parse", "FETCH_HEAD")
            if local:
                git("merge-base", "--is-ancestor", local, head)
            git("merge", "--ff-only", "-q", head)
    else:
        require(not local, "empty remote branch and local commits, publish those separately after review")
        head = b""
    clean()
    missing = {}
    for key, raw in files.items():
        path = Path(key)
        require(not path.is_symlink(), f"refusing linked destination {key}")
        if path.exists():
            require(path.is_file() and path.read_bytes() == raw, f"{key} is there with other content")
            require(git("ls-files", "--", key), f"move untracked copy of {key} aside")
        else:
            missing[key] = raw
    if not missing:
        return

    # Private index, based on the remote branch. A failed push leaves no local commit to push by accident.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git("read-tree", head or "--empty", env=env)
        rows = [b"100644 " + git("hash-object", "-w", "--stdin", data=raw) + b"\t" + key.encode() + b"\n"
                for key, raw in missing.items()]
        git("update-index", "--index-info", data=b"".join(rows), env=env)
        tree = git("write-tree", env=env)
        commit = git("commit-tree", tree, *(["-p", head] if head else []), "-m", "Answers")
    clean()
    git("push", "-q", "origin", commit.decode() + ":" + branch)
    git("merge", "--ff-only", "-q", commit)


if __name__ == "__main__":
    try:
        publish(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError, TypeError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Upload stopped. {error}")
