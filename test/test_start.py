"""The first hour of a miner: the shape of an answer, a line that drops, and the look before a hand-in."""
import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace as Thing

import pytest

from missing import cli, miner, start, wire
from missing.miner import Miner, Refused, Unknown

HERE = Path(__file__).parent
GOOD = json.loads((HERE.parent / "examples/truebit.json").read_text())


@pytest.mark.parametrize("change, said", [
    ({"contract": None}, '"contract" is needed'),
    ({"contract": "Other.sol:Purchase"}, "names the file 'Other.sol'"),
    ({"sources": {"A.sol": {"content": "x"}}}, 'take the text out of it'),
    ({"sources": []}, "maps each file name"),
    ({"compiler": "v0.8.24+commit.e11b9ed9"}, "without v and without commit"),
    ({"address": "0x12"}, "40 characters"),
    ({"settings": {"remappings": []}}, "may only hold"),
])
def test_a_wrong_shape_is_named(change, said):
    assert not start.wrong_shape(GOOD)
    found = start.wrong_shape({**GOOD, **change})
    assert found and any(said in each for each in found), found


def test_all_faults_come_at_once_and_without_a_traceback(tmp_path):
    file = tmp_path / "a.json"
    file.write_text(json.dumps({"address": GOOD["address"], "compiler": "0.8.24", "sources": {"A.sol": {"content": "x"}}}))
    with pytest.raises(SystemExit) as stop:
        cli.check(Thing(answer=str(file), data=tmp_path, offline=True))
    assert '"contract" is needed' in str(stop.value) and "take the text out" in str(stop.value) and "Main.sol:Name" in str(stop.value)
    file.write_text("{")
    with pytest.raises(SystemExit, match="is not JSON"):
        start.load(file)
    with pytest.raises(SystemExit, match="cannot read"):
        start.load(tmp_path / "none.json")
    file.write_text("[]")
    with pytest.raises(SystemExit, match="one JSON object"):
        start.load(file)


def test_init_writes_a_file_that_has_the_right_shape_and_never_overwrites(tmp_path, capsys):
    address = "0x" + "ab" * 20
    (tmp_path / f"{address}.hex").write_text((HERE / "data/truebit.hex").read_text())
    args = Thing(address=address, out=tmp_path / "answer.json", data=tmp_path, offline=True)
    cli.init(args)
    made = start.load(args.out)
    assert made["compiler"] == "0.6.10" and made["settings"]["optimizer"]["enabled"] is False
    assert made["sources"]["Main.sol"].count("    // 0x") > 5 and "still empty" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="is there already"):
        cli.init(args)


def test_check_says_what_it_leaves_out():
    chain = bytes.fromhex((HERE / "data/truebit.hex").read_text())
    said = cli._excluded(Thing(holes={}), chain)
    assert said == "compared 8,668 of the 8,721 bytes on the chain; left out: 53 at the end, the compiler's note with a hash of the source text"
    assert "compared 8,604 of" in (said := cli._excluded(Thing(holes={"a": [(1, 32), (90, 32)]}), chain)) and said.endswith("64 that the constructor fills in (immutables)")

    # A nested contract has its own source hash. The enclosing note is still removed in full.
    nested = chain + chain[-53:]
    assert "compared 8,689 of the 8,774" in (said := cli._excluded(Thing(holes={}), nested))
    assert "32 in embedded source hashes" in said
    assert "compared 8,689" in cli._excluded(Thing(holes={"a": [(len(chain) - 43, 32)]}), nested)


class Chain:
    """Takes a promise, or loses the line before or after it."""

    def __init__(self):
        self.identity, self.now, self.sent, self.commit, self.drop, self.refuse = self, 100, 0, None, None, False

    async def execute(self, intent, wallet):
        if self.refuse:
            return Thing(success=False, message="too poor", data={}, extrinsic_id=None)
        if self.drop == "before":
            raise ConnectionError("gone")
        self.sent, self.now = self.sent + 1, self.now + 5
        self.commit = Thing(data=intent.data, block=self.now)
        if self.drop == "after":
            raise ConnectionError("gone")
        return Thing(success=True, message="", data={}, extrinsic_id=f"{self.now}-2")

    async def finalized_block(self):
        return self.now

    async def channel_commitment(self, netuid, hotkey_ss58, block, mechid, channel):
        return self.commit if self.commit and self.commit.block <= block else None


@pytest.fixture
def hand(tmp_path, monkeypatch):
    monkeypatch.setattr(miner, "PATIENCE", 0)
    monkeypatch.setattr(miner.bt, "SetChannelCommitment", lambda **words: Thing(**words))
    one = Miner(763, "test", Thing(hotkey=Thing(ss58_address="5me")), tmp_path, "https://a.example/x", say=lambda text: None)
    (one.answers / "00000.json").write_bytes(wire.pack(GOOD))
    return one, Chain()


def test_a_line_that_drops_after_the_promise_costs_no_second_one(hand):
    one, chain = hand
    chain.drop = "after"
    with pytest.raises(Unknown, match="Run the same command again"):
        asyncio.run(one.hand_in(chain))
    assert not list(one.public.iterdir()) and not (one.folder / "last.json").exists()
    chain.drop = None
    (one.answers / "00001.json").write_bytes(wire.pack({**GOOD, "compiler": "0.6.11"}))  # another answer came meanwhile
    asyncio.run(one.hand_in(chain))
    assert chain.sent == 2  # one for the lost answer, one for the new one
    last = json.loads((one.folder / "last.json").read_text())
    assert last["answers"] == 2 and last["block"] == 110 and not one.pending.exists()
    newest = json.loads((one.public / f"{last['digest']}.json").read_text())
    assert newest["before"][0] == 105 and (one.public / f"{newest['before'][1]}.json").exists()  # so the first answer keeps its earlier date
    asyncio.run(one.hand_in(chain))
    assert chain.sent == 2


def test_a_line_that_drops_before_the_promise_is_simply_tried_again(hand):
    one, chain = hand
    chain.drop = "before"
    with pytest.raises(Unknown):
        asyncio.run(one.hand_in(chain))
    chain.drop = None
    assert asyncio.run(one.hand_in(chain)) and chain.sent == 1 and len(list(one.public.iterdir())) == 2


def test_a_promise_on_its_way_is_waited_for(hand, monkeypatch):
    one, chain = hand
    chain.drop = "after"
    with pytest.raises(Unknown):
        asyncio.run(one.hand_in(chain))
    late, chain.commit, chain.drop = chain.commit, None, None
    monkeypatch.setattr(miner, "PATIENCE", 90)

    async def sleep(seconds):
        chain.commit = late
    monkeypatch.setattr(miner.asyncio, "sleep", sleep)
    assert asyncio.run(one.hand_in(chain)) and chain.sent == 1


def test_a_promise_in_a_block_that_is_not_final_publishes_nothing_yet(hand, monkeypatch):
    one, chain = hand
    chain.drop = "after"
    with pytest.raises(Unknown):
        asyncio.run(one.hand_in(chain))
    chain.drop, chain.now = None, chain.now - 3
    monkeypatch.setattr(miner, "PATIENCE", 90)
    seen = []

    async def sleep(seconds):
        seen.append(len(list(one.public.iterdir())))
        chain.now += 1
    monkeypatch.setattr(miner.asyncio, "sleep", sleep)
    assert asyncio.run(one.hand_in(chain)) and chain.sent == 1 and seen == [0, 0, 0] and len(list(one.public.iterdir())) == 2


def test_a_refusal_says_that_nothing_happened(hand):
    one, chain = hand
    chain.refuse = True
    with pytest.raises(Refused, match="too poor.*safe to try again"):
        asyncio.run(one.hand_in(chain))
    assert not one.pending.exists() and not list(one.public.iterdir())


def test_a_solver_that_fails_does_not_hand_in_what_an_earlier_try_left(hand, monkeypatch):
    one, _ = hand
    kept = []
    monkeypatch.setattr(one, "keep", lambda answer: kept.append(answer) or True)
    work = one.folder / "work" / "0xab"
    work.mkdir(parents=True)
    (work / "answer.json").write_text('{"address": "0xAb"}')
    assert not one.solve("0xAb", "false", 1) and not kept and (work / "answer.before.json").exists()
    assert not one.solve("0xAb", "sh -c 'echo \"{\\\"address\\\": \\\"0xcd\\\"}\" > answer.json'", 1) and not kept


# ---- doctor

def ask(monkeypatch, *, held=1.0, seated=True, commit=None, last=None, down=False, burn=500_000):
    import bittensor as bt

    class Net:
        def __init__(self, network):
            self.balances, self.subnets, self.identity = self, self, self

        async def __aenter__(self):
            if down:
                raise ConnectionError("no route")
            return self

        async def __aexit__(self, *_):
            return False

        async def finalized_block(self):
            return 1000

        async def get(self, address, *, block):
            assert block == 1000
            return Thing(rao=round(held * 1_000_000_000))

        async def query(self, field, args, *, block):
            assert not seated and block == 1000 and args == [763] and field == bt.storage.SubtensorModule.Burn
            if burn is None:
                raise RuntimeError("no price")
            return burn

        async def metagraph(self, netuid, *, block):
            assert block == 1000
            return Thing(neurons=[Thing(hotkey="5me", uid=7)] if seated else [])

        async def channel_commitment(self, **kwargs):
            assert kwargs["block"] == 1000
            return commit
    monkeypatch.setattr(bt, "Subtensor", Net)
    rows = asyncio.run(start.look_at_chain("test", 763, "5me", "5cold", last))
    return {title: ok for title, ok, _ in rows}, rows


def test_doctor_reads_the_chain(monkeypatch):
    seen, rows = ask(monkeypatch, held=0.015, seated=False)
    assert seen == {"chain": True, "coins": False, "seat": False, "promise": None}
    assert "test coins" in start.next_step(rows, Path("wallets"), "miner1", 763, None)
    assert ask(monkeypatch, held=0.015)[0]["coins"] is True  # with a seat this is enough for a promise
    seen, rows = ask(monkeypatch, seated=False)
    assert start.next_step(rows, Path("wallets"), "miner1", 763, None).endswith("--netuid 763 --join miner1")
    note = Thing(data=wire.Note("ab" * 32, "https://a.example").text(), block=990)
    assert ask(monkeypatch, commit=note, last={"digest": "ab" * 32})[0]["promise"] is True
    assert ask(monkeypatch, commit=note, last={"digest": "cd" * 32})[0]["promise"] is False
    assert ask(monkeypatch, commit=note)[0]["promise"] is None
    seen, rows = ask(monkeypatch, down=True)
    assert seen == {"chain": None} and "again" in start.next_step(rows, Path("wallets"), "miner1", 763, None)


def test_read_the_burn_before_quoting_a_seat(monkeypatch):
    assert ask(monkeypatch, seated=False, held=0.0161)[0]["coins"] is True
    seen, rows = ask(monkeypatch, seated=False, held=0.0161, burn=2_250_399)
    assert seen["coins"] is False
    assert "0.017850399" in rows[1][2] and "0.002250399" in rows[1][2]
    assert "Costs can change" in rows[1][2]
    assert ask(monkeypatch, seated=False, held=0.017850398, burn=2_250_399)[0]["coins"] is False
    assert ask(monkeypatch, seated=False, held=0.017850399, burn=2_250_399)[0]["coins"] is True
    assert ask(monkeypatch, seated=True, held=0.0144, burn=None)[0]["coins"] is True
    seen, rows = ask(monkeypatch, seated=False, held=0, burn=15_000_000)
    assert seen["coins"] is False and "still leave you short" in rows[1][2]


def test_an_unknown_price_gives_no_registration_instruction(monkeypatch):
    for burn in [None, -1, "123", True]:
        seen, rows = ask(monkeypatch, seated=False, burn=burn)
        assert seen["coins"] is None and seen["seat"] is False
        assert "--join" not in start.next_step(rows, Path("wallets"), "miner1", 763, None)
    assert start.coins("other", "cold", 30_000_000, False, 500_000)[1] is None


def test_doctor_finds_keys_that_could_be_committed(tmp_path):
    keys = tmp_path / "repo" / "wallets" / "miner1"
    assert start.look_at_keys(keys.parent, "miner1", "default")[0] is False
    (keys / "hotkeys").mkdir(parents=True)
    (keys / "coldkeypub.txt").write_text("x"), (keys / "hotkeys/default").write_text("x")
    assert start.look_at_keys(keys.parent, "miner1", "default")[0] is True
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    ok, said = start.look_at_keys(keys.parent, "miner1", "default")
    assert ok is False and "does not ignore" in said
    (tmp_path / "repo" / ".gitignore").write_text("/wallets/\n")
    assert start.look_at_keys(keys.parent, "miner1", "default")[0] is True


def test_doctor_tries_the_upload_without_pushing(tmp_path, monkeypatch):
    for name, value in dict(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="a", GIT_AUTHOR_EMAIL="a@a.example", GIT_COMMITTER_NAME="a", GIT_COMMITTER_EMAIL="a@a.example").items():
        monkeypatch.setenv(name, value)
    git = lambda *words: subprocess.run(["git", *map(str, words)], check=True, capture_output=True, text=True).stdout
    there, mine = tmp_path / "there.git", tmp_path / "mine"
    git("init", "-q", "--bare", "-b", "main", there), git("clone", "-q", there, mine)
    assert start.look_at_upload(mine)[0] is True  # new and empty
    (mine / "a.json").write_text("1"), git("-C", mine, "add", "a.json")
    assert "staged" in start.look_at_upload(mine)[1]
    git("-C", mine, "commit", "-qm", "x")
    assert start.look_at_upload(mine)[0] is True and not git("-C", there, "branch").strip()
    git("-C", mine, "push", "-q", "origin", "main"), git("clone", "-q", there, tmp_path / "other")
    (tmp_path / "other" / "b.json").write_text("1"), git("-C", tmp_path / "other", "add", "."), git("-C", tmp_path / "other", "commit", "-qm", "y")
    git("-C", tmp_path / "other", "push", "-q")
    assert start.look_at_upload(mine)[0] is True  # behind: the upload pulls first
    git("-C", mine, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    assert start.look_at_upload(mine)[0] is False
    assert start.look_at_upload(tmp_path)[0] is False


def test_doctor_looks_whether_the_newest_list_is_public(monkeypatch):
    assert start.look_at_url("http://a.example", None)[0] is False
    assert start.look_at_url("https://a.example/x", None)[0] is None

    def gone(base, name):
        raise wire.Unreachable("status 404")
    monkeypatch.setattr(wire, "fetch", gone)
    ok, said = start.look_at_url("https://a.example/x", {"digest": "ab" * 32})
    assert ok is False and "404" in said and "--after" in said


def test_doctor_ends_with_the_next_command_and_a_failing_code(tmp_path, capsys):
    args = Thing(wallet_path=tmp_path / "wallets", wallet="miner1", hotkey="default", miner=tmp_path, answer=None, url=None, checkout=None, network="test", netuid=763)
    with pytest.raises(SystemExit) as stop:
        start.doctor(args)
    out = capsys.readouterr().out
    assert stop.value.code == 1 and out.startswith("NO  keys") and f"next: uv run python script/open_subnet.py {tmp_path / 'wallets'}" in out


def test_unavailable_reports_fail_doctor_before_committing(monkeypatch, tmp_path, capsys):
    from missing import standings
    args = Thing(wallet_path=tmp_path, wallet="nobody", miner=tmp_path, hotkey="none",
                 answer="answer.json", network="test", netuid=763, url=None, checkout=None)
    monkeypatch.setattr(start, "look_at_keys", lambda *_: (True, "ready"))
    monkeypatch.setattr(start, "load", lambda _: {"address": "0x" + "01" * 20})

    def missing_report(*_):
        raise standings.Unavailable("second report unavailable")
    monkeypatch.setattr(standings, "Reports", missing_report)
    with pytest.raises(SystemExit) as failure:
        start.doctor(args)
    assert failure.value.code == 1
    text = capsys.readouterr().out
    assert "second report unavailable" in text and "check the score again" in text
    assert "hand it in" not in text
