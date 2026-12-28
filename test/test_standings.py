"""One solution, many submissions. A zero, a skipped answer and an exact build with a score under one differ."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest

from missing import standings, start

ADDRESS = "0x" + "ab"*20
OTHER = "0x" + "09"*20
SOLVED = "not judged, solved before"


def row(n=1, **changes):
    base = dict(block=200+n, digest=f"{n:064x}", hotkey=f"key-{n}", contract=ADDRESS, score=1,
                exact=True, points=2, share=1, why="same")
    return base | changes


def skip(n, why=SOLVED):
    return row(n, score=None, exact=None, share=None, points=0, why=why)


def publish(path, rows, alter=lambda other: None):
    (path/"verdicts").mkdir(exist_ok=True)
    for name in ("one", "two"):
        data = dict(validator=name, last_round=datetime.now(timezone.utc).isoformat(), verdicts=list(rows))
        if name == "two":
            alter(data)
        (path/"verdicts"/(name+".json")).write_text(json.dumps(data))
    return str(path)


def test_address_case_order_and_a_simultaneous_change_elsewhere(tmp_path):
    path = publish(tmp_path, [row(),skip(2),skip(3)], lambda b: (b["verdicts"].reverse(), b["verdicts"].append(row(4, contract=OTHER))))
    books = standings.Reports(path)
    got = books.status("0x"+"Ab"*20)
    assert got["state"] == "solved" and got["submissions"] == 3 and got["skipped_solved"] == 2
    assert got["best"] == {"block":201, "digest":row()["digest"], "score":1, "exact":True, "points":2}
    assert "cannot earn" in standings.description(got)
    with pytest.raises(standings.Unavailable, match="different submissions"):
        books.status(OTHER)


@pytest.mark.parametrize("rows,state", [
    ([row(score=.8)], "partial"), ([row(score=.3,exact=False)], "partial"),
    ([row(score=0,exact=False,points=0)], "no_score"), ([skip(4,"not on a board")], "no_score"),
    ([skip(2,"waits"),row(score=.25,exact=False)], "waiting"),
    ([row(contract=OTHER)], "no_score")
])
def test_never_say_an_order_is_open(tmp_path, rows, state):
    got = standings.Reports(publish(tmp_path, rows)).status(ADDRESS)
    assert got["state"] == state and "open" not in standings.description(got)
    assert got["state"] == "partial" or "points." not in standings.description(got)


@pytest.mark.parametrize("alter", [
    lambda b: b.update(last_round=(datetime.now(timezone.utc)-timedelta(hours=4)).isoformat()),
    lambda b: b.update(last_round=(datetime.now(timezone.utc)+timedelta(minutes=6)).isoformat()),
    lambda b: b.update(last_round=None),
    lambda b: b.update(last_round="2026-12-25T18:12"),
    lambda b: b.update(validator="one"), lambda b: b.update(netuid=11), lambda b: b.update(network="finney"),
    lambda b: b.update(verdicts=[row(),row()]), lambda b: b.update(verdicts=[]),
    lambda b: b.update(verdicts=[row(points=-1)]), lambda b: b.update(verdicts=[row(score=.9)]),
    lambda b: b.update(verdicts=[row(score=True)]), lambda b: b.update(verdicts=[row(block=0)]),
    lambda b: b.update(verdicts=[row(points=float("nan"))]), lambda b: b.update(verdicts=[row(score=1,exact=False)]),
    lambda b: b.update(verdicts=[row(points=3)]), lambda b: b.update(verdicts=[row(hotkey="b")]),
    lambda b: b.update(verdicts=[row(share=.25)]), lambda b: b.update(verdicts=[row(share=True)]),
    lambda b: b.update(verdicts=[row(digest="abc")])
])
def test_disagreement_missing_or_old(tmp_path, alter):
    path = publish(tmp_path, [row()], alter)
    with pytest.raises(standings.Unavailable):
        standings.Reports(path).status(ADDRESS)


def test_both_empty_is_unknown(tmp_path):
    with pytest.raises(standings.Unavailable, match="empty"):
        standings.Reports(publish(tmp_path, []))


def test_lone_skip_is_not_a_solution(tmp_path):
    books = standings.Reports(publish(tmp_path, [skip(2)]))
    with pytest.raises(standings.Unavailable, match="missing solution"):
        books.status(ADDRESS)


def test_json_and_failure(tmp_path, capsys):
    args = SimpleNamespace(address=[ADDRESS,OTHER],published=publish(tmp_path,[row(),skip(2)]),json=True)
    standings.run(args)
    assert [r["state"] for r in json.loads(capsys.readouterr().out)] == ["solved","no_score"]
    args.address = ["0xabc"]
    with pytest.raises(SystemExit) as invalid:
        standings.run(args)
    assert invalid.value.code == 2 and json.loads(capsys.readouterr().out)["state"] == "unknown"
    args.address = [OTHER]
    (tmp_path/"verdicts"/"one.json").unlink()
    with pytest.raises(SystemExit) as stopped:
        standings.run(args)
    assert stopped.value.code == 2 and json.loads(capsys.readouterr().out)["state"] == "unknown"


def test_doctor_uses_address_before_advising_a_miner_to_get_coins(tmp_path, capsys):
    answer = tmp_path/"answer.json"
    answer.write_text(json.dumps(dict(address=ADDRESS,compiler="0.8.24",contract="A.sol:A",sources={"A.sol":"contract A {}"})))
    args = SimpleNamespace(wallet="miner1", wallet_path=tmp_path/"wallets", hotkey="default", miner=tmp_path,
                           answer=str(answer), netuid=763, network="test", checkout=None, url=None,
                           published=publish(tmp_path,[row(),skip(2)]))
    with pytest.raises(SystemExit):
        start.doctor(args)
    assert capsys.readouterr().out.split("next: ")[-1].startswith("this address already")
    (tmp_path/"verdicts"/"two.json").unlink()
    with pytest.raises(SystemExit):
        start.doctor(args)
    assert "check the score again" in capsys.readouterr().out.split("next: ")[-1]
