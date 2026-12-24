"""The validator's round against a pretended chain: real answers, real files, no network."""
import asyncio
import datetime
import json
import shutil
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace as Thing

import pytest

from missing import orders, wire
from missing.board import Block, Board, Task
from missing.ledger import FLOOR, MINERS_WEEK, RETURN, points
from missing.validator import DAY, NEW_PER_MINER, SEED_DELAY, STRIKES, Validator

HERE = Path(__file__).parent
WORTH = {"truebit": 30.0, "klik-router": 15.0, "fake-usdc": 5.0}


def answer(name):
    return json.loads((HERE.parent / "examples" / f"{name}.json").read_text())


class Chain:
    """Just what the validator asks for."""

    def __init__(self):
        self.now, self.notes, self.last, self.promised = 1000, {}, {}, set()
        self.identity, self.subnets = self, self

    async def finalized_block(self):
        return self.now

    async def metagraph(self, netuid):
        people = ["owner", "anna", "boris"]
        return Thing(neurons=[Thing(hotkey=h, uid=i) for i, h in enumerate(people)], owner_hotkey="owner")

    async def channel_commitment(self, netuid, hotkey_ss58, block, mechid, channel):
        return self.notes.get(hotkey_ss58)

    def promise(self, miner, folder, url, answers, before=None):
        listing = wire.make_list(miner, answers, before or self.last.get(miner))
        self.last[miner] = (self.now, wire.digest(listing))
        self.promised.add((self.now, miner, wire.digest(listing)))
        self.notes[miner] = Thing(data=wire.Note(wire.digest(listing), url).text(), block=self.now)
        return [listing, *map(wire.pack, answers)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    files, books = tmp_path / "files", tmp_path / "books"
    files.mkdir(), (books / "code").mkdir(parents=True)
    tasks = []
    for name, worth in WORTH.items():
        address = answer(name)["address"].lower()
        (books / "code" / f"{address}.hex").write_text((HERE / "data" / f"{name}.hex").read_text())
        tasks.append(Task(address, address, 3, 100, 100, "0.8.24", worth))
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(files)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    wishes = []

    async def read(chain, netuid, first, last):
        for wish in wishes:
            if first <= wish["block"] <= last:
                yield wish

    async def raw_block(chain, number):
        return f"hash of {number}", [p for p in chain.promised if p[0] == number]

    monkeypatch.setattr(orders, "read", read)
    monkeypatch.setattr(wire, "raw_block", raw_block)
    monkeypatch.setattr(wire, "promised_in", lambda found, hotkey, name: any(p[1:] == (hotkey, name) for p in found))
    monkeypatch.setattr("missing.validator.old", lambda *_, **__: None)  # no state: only exact answers count here
    chain, board = Chain(), Board("test", Block(1, 1, "0x"), tasks)

    def publish(parts):
        for raw in parts:
            (files / f"{wire.digest(raw)}.json").write_bytes(raw)

    def look(blocks=SEED_DELAY + 1, books=books):
        chain.now += blocks
        validator = Validator(2, "", None, books, local=True, board=board, say=lambda _: None)  # as after a restart
        return asyncio.run(validator.round(chain)), validator.books

    yield Thing(chain=chain, publish=publish, look=look, url=f"http://127.0.0.1:{server.server_port}", files=files, wishes=wishes, books=books)
    server.shutdown()


def test_first_to_promise_is_paid_and_the_copy_is_not(world):
    parts = world.chain.promise("anna", world.files, world.url, [answer("truebit")])
    world.chain.now += 5
    world.publish(parts + world.chain.promise("boris", world.files, world.url, [answer("truebit"), answer("klik-router")]))
    weights, books = world.look()
    assert weights == {0: 1 - 45 / FLOOR, 1: 30 / FLOOR, 2: 15 / FLOOR}
    assert [(v["hotkey"], v["points"]) for v in books.verdicts] == [("anna", 30.0), ("boris", 15.0)]


def test_a_promise_without_files_holds_no_place(world):
    late = world.chain.promise("anna", world.files, world.url, [answer("truebit")])  # promised, not published
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("truebit")]))
    assert world.look()[0][2] == 30 / FLOOR
    world.publish(late)
    weights, _ = world.look()
    assert 1 not in weights and weights[2] == 30 / FLOOR


def late_validator(world, tmp_path):
    fresh = tmp_path / "late"
    shutil.copytree(world.books / "code", fresh / "code")
    return world.look(books=fresh)[0]


def test_a_flood_of_junk_is_cut_short_and_the_next_miner_is_paid(world):
    """Ten answers a round at most; a miner whose last five were useless waits a day. Nobody else waits with it."""
    junk = [{"address": answer("truebit")["address"], "sources": {}, "n": i} for i in range(3 * NEW_PER_MINER)]
    world.publish(world.chain.promise("anna", world.files, world.url, junk))
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("klik-router")]))

    def judged(books):
        return [v["hotkey"] for v in books.verdicts].count("anna")

    weights, books = world.look()
    assert weights == {0: 1 - 15 / FLOOR, 2: 15 / FLOOR}
    assert judged(books) == NEW_PER_MINER and books.strikes["anna"][0] >= STRIKES
    assert judged(world.look()[1]) == NEW_PER_MINER  # minutes later nothing more is read from her
    assert judged(world.look(DAY)[1]) == 2 * NEW_PER_MINER  # the next day ten more, and again a day of waiting
    assert judged(world.look()[1]) == 2 * NEW_PER_MINER


def test_a_validator_who_starts_late_comes_to_the_same_result(world, tmp_path):
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("truebit"), answer("klik-router")]))
    world.chain.now += 5
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit"), answer("fake-usdc")]))
    assert world.look()[0] == late_validator(world, tmp_path) == {0: 1 - 50 / FLOOR, 1: 35 / FLOOR, 2: 15 / FLOOR}


def test_an_invented_earlier_date_counts_for_nothing(world):
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    world.chain.now += 5
    old = wire.make_list("boris", [answer("truebit")])  # never promised on chain
    world.publish([old, *world.chain.promise("boris", world.files, world.url, [answer("truebit")], (900, wire.digest(old)))])
    assert world.look()[0] == {0: 1 - 30 / FLOOR, 1: 30 / FLOOR}


def test_nothing_is_judged_before_its_questions_exist(world):
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    assert world.look(SEED_DELAY - 1)[0] == {0: 1.0}
    assert world.look(1)[0][1] == 30 / FLOOR


def test_books_survive_a_restart_and_pay_once(world):
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    first = world.look()[0]
    assert world.look()[0] == first
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit"), answer("fake-usdc")]))
    assert abs(world.look()[0][1] - 35 / FLOOR) < 1e-9


def test_an_order_raises_the_worth_once(world):
    world.wishes.append({"contract": answer("truebit")["address"].lower(), "alpha": 1000.0, "block": 1010})
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    paid = 30 + points(1000.0)
    assert abs(world.look()[0][1] - paid / FLOOR) < 1e-9
    assert abs(world.look()[0][1] - paid / FLOOR) < 1e-9


def test_ordering_from_yourself_loses_money():
    burned = 1000.0
    pay = points(burned) / FLOOR * MINERS_WEEK  # the most it can bring, when nobody else earns
    assert pay == pytest.approx(burned * RETURN)


def test_a_check_that_fails_holds_its_place_and_ends(world, monkeypatch):
    """A node that is down must not cost the first miner its pay, and an answer that breaks the check must not stop the rest."""
    from missing import validator

    real, down = validator.judge, [True]

    def judge(given, *args, **more):
        if down[0] and given["contract"] == answer("klik-router")["contract"] and "// second" not in given["sources"]["Main.sol"]:
            raise RuntimeError("node is down")
        return real(given, *args, **more)

    monkeypatch.setattr(validator, "judge", judge)
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("klik-router"), answer("truebit")]))
    world.chain.now += 1
    second = answer("klik-router")
    second["sources"]["Main.sol"] += "// second"
    world.publish(world.chain.promise("boris", world.files, world.url, [second]))
    assert world.look()[0] == {0: 1 - 30 / FLOOR, 1: 30 / FLOOR}  # the other contract is paid, boris waits
    for _ in validator.WAITS[:-1]:
        weights, _ = world.look(max(validator.WAITS))
        assert 2 not in weights
    if_it_recovers = world.books.with_name("copy")
    shutil.copytree(world.books, if_it_recovers)
    down[0] = False
    assert world.look(max(validator.WAITS), if_it_recovers)[0][1] == 45 / FLOOR
    down[0] = True
    assert world.look(max(validator.WAITS))[0][2] == 15 / FLOOR  # it never could be checked: the next one is paid


def test_a_late_validator_makes_the_boards_it_missed(tmp_path, monkeypatch):
    from missing import validator as module

    today = datetime.datetime.now(datetime.timezone.utc).date()
    made = []

    def build(day, **_):
        made.append(day)
        return Board(str(day), Block(1, 1, "0x"), [])

    monkeypatch.setattr(module, "FIRST_DAY", today - datetime.timedelta(days=2))
    monkeypatch.setattr(module, "build_board", build)
    old = tmp_path / "boards" / f"{today - datetime.timedelta(days=3)}.json"  # before the first day: never open
    old.parent.mkdir(parents=True)
    Board("old", Block(1, 1, "0x"), []).save(old)
    validator = Validator(2, "", None, tmp_path, local=True, say=lambda _: None)
    assert [b.day for b in validator.boards()] == [str(today - datetime.timedelta(days=n)) for n in (2, 1, 0)]
    assert made == [today - datetime.timedelta(days=n) for n in (0, 1, 2)]
    validator.boards()
    assert len(made) == 3  # each board is made once


def test_weights_held_back_by_the_rate_limit_wait_for_the_next_round(tmp_path, monkeypatch):
    from missing import validator as module

    tries, said = [], []

    class Chain:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def block(self):
            return 100 + len(tries)

        async def execute(self, intent, wallet):
            tries.append(intent)
            if len(tries) == 1:
                raise RuntimeError("Weights on netuid 2 were last set 46 blocks ago; the rate limit is 100 blocks.")
            return Thing(success=True, message="")

    async def round(self, chain):
        return {0: 1.0}

    monkeypatch.setattr(module.bt, "Subtensor", lambda network: Chain())
    monkeypatch.setattr(Validator, "round", round)
    validator = Validator(2, "test", None, tmp_path, local=True, say=said.append)
    asyncio.run(validator.session(0, 2, False))
    assert len(tries) == 2 and "wait" in said[0] and said[1].endswith("sent")
