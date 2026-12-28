"""What a newcomer types first."""
from datetime import datetime, timedelta, timezone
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
    report = capsys.readouterr().out
    assert len(asked) == 2 and f"{today - timedelta(days=1)}: 0 listed contracts" in report
    assert "already be solved" in report and "uv run missing status ADDRESS" in report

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
