"""What a newcomer types first."""
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as Thing

import httpx
import pytest

from missing import audit, board, cli, witness
from missing.miner import Miner


def test_a_solver_is_found_from_the_folder_we_are_in(tmp_path, monkeypatch):
    (tmp_path / "solve.sh").write_text('#!/bin/sh\necho "{\\"address\\": \\"$1\\"}" > answer.json\n')
    (tmp_path / "solve.sh").chmod(0o755)
    monkeypatch.chdir(tmp_path)
    miner, kept = Miner(1, "test", None, tmp_path / "data", "https://a.example"), []
    monkeypatch.setattr(miner, "keep", lambda answer: kept.append(answer) or True)
    assert miner.solve("0xAb", "./solve.sh", 1) and kept == [{"address": "0xAb"}]


def test_the_board_is_taken_from_our_page_and_a_failure_is_one_plain_line(tmp_path, monkeypatch, capsys):
    today = datetime.now(timezone.utc).date()
    empty = board.Board(str(today - timedelta(days=1)), board.Block(1, 2, "0x3"), [], [], {})
    empty.save(tmp_path / "published.json")
    args = Thing(day=None, own=False, out=tmp_path / "board.json")
    asked = []
    monkeypatch.setattr(audit, "get", lambda where, name: asked.append(name) or (None if str(today) in name else (tmp_path / "published.json").read_bytes()))
    cli.board(args)  # shortly after midnight only yesterday's is there
    assert len(asked) == 2 and f"{today - timedelta(days=1)}: 0 open" in capsys.readouterr().out

    def silent(day):
        raise witness.Alone("only a.example answers about block 5")
    monkeypatch.setattr(board, "build_board", silent)
    with pytest.raises(SystemExit, match="(?s)No board of .*only a.example answers.*Try again"):
        cli.board(Thing(day=None, own=True, out=tmp_path / "other.json"))

    def broken(where, name):
        raise httpx.ConnectError("no network")
    monkeypatch.setattr(audit, "get", broken)
    with pytest.raises(SystemExit, match="No board"):
        cli.board(Thing(day=today, own=False, out=tmp_path / "other.json"))


def test_the_upload_starts_in_an_empty_repository_and_can_be_repeated(tmp_path, monkeypatch):
    for name, value in dict(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="a", GIT_AUTHOR_EMAIL="a@a.example", GIT_COMMITTER_NAME="a", GIT_COMMITTER_EMAIL="a@a.example").items():
        monkeypatch.setenv(name, value)
    git = lambda *words: subprocess.run(["git", *map(str, words)], check=True, capture_output=True, text=True).stdout
    there, public, mine, other = tmp_path / "there.git", tmp_path / "public", tmp_path / "mine", tmp_path / "other"
    git("init", "-q", "--bare", "-b", "main", there)
    git("clone", "-q", there, mine)
    public.mkdir()
    upload = lambda: subprocess.run([Path(__file__).parent.parent / "script/upload.sh", public, mine], check=True, capture_output=True)
    held = lambda: git("-C", there, "ls-tree", "--name-only", "main").split()
    (public / "aa.json").write_text("1")
    upload()
    upload()  # nothing new
    assert held() == ["aa.json"]
    git("clone", "-q", there, other)
    (other / "README.md").write_text("somebody else")
    git("-C", other, "add", "."), git("-C", other, "commit", "-qm", "x"), git("-C", other, "push", "-q")
    (public / "bb.json").write_text("2")
    upload()
    assert held() == ["README.md", "aa.json", "bb.json"]


def test_the_upload_takes_only_answers_and_refuses_what_it_does_not_know(tmp_path, monkeypatch):
    for name, value in dict(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="a", GIT_AUTHOR_EMAIL="a@a.example", GIT_COMMITTER_NAME="a", GIT_COMMITTER_EMAIL="a@a.example").items():
        monkeypatch.setenv(name, value)
    git = lambda *words: subprocess.run(["git", *map(str, words)], check=True, capture_output=True, text=True).stdout
    there, public, mine = tmp_path / "there.git", tmp_path / "public", tmp_path / "mine"
    git("init", "-q", "--bare", "-b", "main", there), git("clone", "-q", there, mine), public.mkdir()
    upload = lambda: subprocess.run([Path(__file__).parent.parent / "script/upload.sh", public, mine], capture_output=True, text=True)
    held = lambda: git("-C", there, "ls-tree", "--name-only", "main").split()
    (public / "aa.json").write_text("1"), (mine / "private.json").write_text("mine"), (mine / "notes.txt").write_text("mine")
    assert upload().returncode == 0 and held() == ["aa.json"]
    git("-C", mine, "add", "notes.txt")
    (public / "bb.json").write_text("2")
    assert upload().returncode == 1 and held() == ["aa.json"]
    git("-C", mine, "reset", "-q")
    (public / "aa.json").write_text("changed")
    done = upload()
    assert done.returncode == 1 and "other content" in done.stderr and held() == ["aa.json"]
