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
from missing.board import Block, Board, Task, code_hash
from missing.build import Trouble
from missing.ledger import FLOOR, MINERS_WEEK, RETURN, Entry, Payment, points
from missing.score import OTHER, PARTS_SINCE, Verdict
from missing.validator import DAY, LOOKS, NEWCOMERS, OPEN_DAYS, OPENINGS, SEED_DELAY, STRIKES, Validator

HERE = Path(__file__).parent
WORTH = {"truebit": 30.0, "klik-router": 15.0, "fake-usdc": 5.0}


def answer(name):
    return json.loads((HERE.parent / "examples" / f"{name}.json").read_text())


class Chain:
    """Just what the validator asks for."""

    def __init__(self):
        self.now, self.notes, self.last, self.promised = 1000, {}, {}, set()
        self.identity, self.subnets, self.noon = self, self, PARTS_SINCE - 129_600

    async def finalized_block(self):
        return self.now

    async def metagraph(self, netuid):
        people = ["owner", "anna", "boris", "clara"]
        return Thing(neurons=[Thing(hotkey=h, uid=i) for i, h in enumerate(people)], owner_hotkey="owner", network_registered_at=1)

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

    async def read(chain, netuid, first, last, *, discarded=None):
        for wish in wishes:
            if first <= wish["block"] <= last:
                yield dict(wish)

    async def raw_block(chain, number):
        return f"hash of {number}", [p for p in chain.promised if p[0] == number]

    monkeypatch.setattr(orders, "read", read)
    async def time_of(chain, number):  # noon of December 24, 2026 and 12 seconds a block, so the old rule holds, unless a test moves it
        return chain.noon + 12 * number

    monkeypatch.setattr(wire, "raw_block", raw_block)
    monkeypatch.setattr(wire, "time_of", time_of)
    monkeypatch.setattr(wire, "promised_in", lambda found, hotkey, name: any(p[1:] == (hotkey, name) for p in found))
    monkeypatch.setattr("missing.validator.old", lambda *_, **__: None)  # no state: only exact answers count here

    def confirmed(about, addresses, number, **_):  # what honest nodes say; the others are in test_witness.py
        there = lambda file: bytes.fromhex(file.read_text()) if file.exists() else b"\x01"
        return number, "0x", {a: code_hash(there(books / "code" / f"{a}.hex")) for a in addresses}, ["one", "other"]

    monkeypatch.setattr("missing.validator.confirmed", confirmed)
    chain, board = Chain(), Board("test", Block(1, 1, "0x"), tasks)

    def publish(parts):
        for raw in parts:
            (files / f"{wire.digest(raw)}.json").write_bytes(raw)

    def look(blocks=SEED_DELAY + 1, books=books):
        chain.now += blocks
        validator = Validator(2, "", None, books, local=True, board=board, say=lambda _: None)  # as after a restart
        return asyncio.run(validator.round(chain)), validator.books

    yield Thing(chain=chain, board=board, publish=publish, look=look, url=f"http://127.0.0.1:{server.server_port}", files=files, wishes=wishes, books=books)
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


def test_a_flood_of_junk_costs_the_next_miner_nothing(world):
    """What a flood may cost the validator: test_settle.py."""
    junk = [{"address": answer("truebit")["address"], "sources": {}, "n": i} for i in range(30)]
    world.publish(world.chain.promise("anna", world.files, world.url, junk))
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("klik-router")]))
    weights, books = world.look()
    assert weights == {0: 1 - 15 / FLOOR, 2: 15 / FLOOR} and books.strikes["anna"][0] == 30
    assert world.look()[0] == weights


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


def test_an_order_that_comes_after_an_answer_does_not_raise_its_pay(world, tmp_path):
    """Nor does it for a validator that starts late and reads the order before it judges the answer."""
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    in_time = world.chain.now + SEED_DELAY
    world.wishes += [{"contract": answer("truebit")["address"].lower(), "alpha": 1000.0, "block": block} for block in (in_time, in_time + 1)]
    world.chain.now += 2
    assert world.look()[0][1] == pytest.approx((30 + points(1000.0)) / FLOOR)
    assert late_validator(world, tmp_path)[1] == pytest.approx((30 + points(1000.0)) / FLOOR)


@pytest.fixture
def anywhere(world, monkeypatch):
    """Klik-router is on no board here. A buyer names a proxy in front of it."""
    from missing import validator
    from missing.board import NothingToSolve

    router, asked = answer("klik-router")["address"].lower(), []
    world.board.tasks = [t for t in world.board.tasks if t.address != router]

    def look_up(address, moment):
        asked.append((address, moment))
        if address == "0xdown" and len(asked) < 3:
            raise RuntimeError("the service is down")
        if address == "0xjunk":
            raise NothingToSolve("its source is public already")
        return Task(router, address, 0, 100, 100, "0.8.25", 0.0), Block(int(moment), int(moment), "0x")

    monkeypatch.setattr(validator, "look_up", look_up)

    def order(name, alpha, block):
        world.wishes.append({"contract": name, "alpha": alpha, "block": block, "time": 10 * block})

    return Thing(router=router, asked=asked, order=order)


def test_an_order_opens_a_contract_that_is_on_no_board(world, anywhere, tmp_path):
    """Its worth is the order alone, also for whoever knew the source before it was ordered."""
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("klik-router")]))
    assert world.look()[0] == {0: 1.0}
    anywhere.order("0xproxy", 1000.0, world.chain.now + 1)
    anywhere.order("0xproxy", 500.0, world.chain.now + 20)
    weights, books = world.look()
    assert weights[1] == pytest.approx(points(1500.0) / FLOOR) and books.ledger.worth[anywhere.router] == points(1500.0)
    assert anywhere.asked == [("0xproxy", 10_270), ("0xproxy", 10_460)]
    assert late_validator(world, tmp_path) == weights
    assert world.look()[0] == weights and len(anywhere.asked) == 4  # looked up once for each validator


def test_an_ordered_contract_keeps_the_state_of_its_first_order_and_closes_after_two_weeks(world, anywhere):
    it = Validator(2, "", None, world.books, local=True, board=world.board, say=lambda _: None)
    opens = lambda block: {"opens": {"task": dict(address=anywhere.router, at="0xproxy", users=0, live=1, size=1, solc="0.8.25", worth=0.0),
                                     "block": dict(number=block, timestamp=block, hash="0x")}}
    it.books.orders = [{"contract": "0xproxy", "alpha": 100.0, "block": block, **opens(block)} for block in (1000, 5000)]
    entry = lambda block: Entry(block, "anna", 0, anywhere.router, "d")
    it.now = 6000
    it.open_tasks()
    assert it.tasks[anywhere.router][1].number == 1000 and it.worth(entry(2000)) == points(100.0) and it.worth(entry(4980)) == points(200.0)
    listed = Task(anywhere.router, anywhere.router, 3, 100, 100, "0.8.25", 9.0)
    later = Board("later", Block(3000, 3000, "0x"), [listed])
    it.boards = lambda: [world.board, later]
    it.open_tasks()  # a board that shows it afterwards adds its price
    assert it.tasks[anywhere.router][1].number == 1000 and it.worth(entry(4980)) == 9 + points(200.0)
    it.now = 1000 + OPEN_DAYS * DAY
    it.boards = lambda: [world.board]
    it.open_tasks()
    assert it.tasks[anywhere.router][1].number == 5000
    it.now = 5000 + OPEN_DAYS * DAY
    it.open_tasks()
    assert anywhere.router not in it.tasks


def test_junk_orders_cost_little_and_open_nothing(world, anywhere, monkeypatch):
    from missing import validator

    now = world.chain.now
    for n in range(8):
        anywhere.order("0xjunk", 5.0 + n, now)
    anywhere.order("0xtiny", 4.9, now)
    anywhere.order("0xdown", 50.0, now)
    world.look()
    assert len(anywhere.asked) == OPENINGS and ("0xtiny", 10 * now) not in anywhere.asked
    assert anywhere.asked[0][0] == "0xdown"  # the largest first; it could not be read, so it is asked again later
    assert anywhere.router not in world.look()[1].ledger.worth
    world.look(validator.AGAIN)
    assert anywhere.router in world.look()[1].ledger.worth and len(anywhere.asked) == 10


def test_a_miner_is_known_only_after_he_has_earned_a_point(world):
    it = Validator(2, "", None, world.books, local=True, board=world.board, say=lambda _: None)
    paid = lambda hotkey, points: Payment(1, hotkey, "0x", hotkey, 1.0, points)
    it.books.ledger.payments = [paid("anna", 0.6), paid("anna", 0.6), paid("boris", 0.06)]
    assert it.proven() == {"anna"}


def test_a_validator_that_starts_late_reads_the_orders_of_two_weeks_once(world, monkeypatch):
    asked = []

    async def read(chain, netuid, first, last):
        asked.append((first, last))
        yield {"contract": "0x", "alpha": 1.0, "block": last, "time": 0.0}

    monkeypatch.setattr(orders, "read", read)
    world.chain.now = 200_000
    world.look(0)
    assert asked[0][0] == 200_000 - OPEN_DAYS * DAY + 1 and asked[-1][1] == 200_000
    assert all(before[1] + 1 == after[0] for before, after in zip(asked, asked[1:]))
    count = len(asked)
    world.look(5)
    assert asked[count:] == [(200_001, 200_005)]


def test_orders_are_searched_from_the_subnets_birth_and_what_was_read_stays_read(world, monkeypatch):
    asked = []

    async def read(chain, netuid, first, last):
        asked.append(first)
        if len(asked) == 3:
            raise RuntimeError("the node is gone")
        for wish in ():
            yield wish

    monkeypatch.setattr(orders, "read", read)
    it = Validator(2, "", None, world.books, local=True, board=world.board, say=lambda _: None)
    for _ in range(2):
        try:
            asyncio.run(it.read_orders(world.chain, 200_000, born=199_000))
        except RuntimeError:
            pass
    assert asked == [199_000, 199_300, 199_600, 199_600, 199_900]


def test_a_late_validator_begins_with_the_orders_another_one_names_and_finds_what_that_one_left_out(world, monkeypatch, tmp_path):
    """The list is believed nothing but numbers of blocks: what was burned there is read from the chain."""
    from missing import validator

    named, hidden = {"contract": answer("truebit")["address"].lower(), "alpha": 50.0, "block": 150_000}, {
        "contract": answer("klik-router")["address"].lower(), "alpha": 70.0, "block": 120_000}
    world.wishes += [named, hidden]
    (tmp_path / "verdicts").mkdir()
    (tmp_path / "verdicts/one.json").write_text(json.dumps({"orders": [
        {**named, "alpha": 9999.0}, {"contract": "0x" + "11" * 20, "alpha": 5000.0, "block": 160_000}]}))
    said, asked, reading, go = [], [], orders.read, asyncio.Event()

    async def read(chain, netuid, first, last):
        asked.append((first, last))
        async for order in reading(chain, netuid, first, last):
            yield order

    class Subtensor:
        def __init__(self, network):
            pass

        async def __aenter__(self):
            await go.wait()
            return world.chain

        async def __aexit__(self, *_):
            pass

    monkeypatch.setattr(orders, "read", read)
    monkeypatch.setattr(validator.bt, "Subtensor", Subtensor)
    world.chain.now = 200_000
    it = Validator(2, "", None, world.books, local=True, board=world.board, orders_from=str(tmp_path), say=said.append)

    async def rounds():
        await it.round(world.chain)
        assert [(o["block"], o["alpha"]) for o in it.books.orders] == [(150_000, 50.0)]  # at once, with the chain's amount
        assert it.books.read_to == 200_000 and it.books.behind == [200_000 - OPEN_DAYS * DAY + 1, 200_000 - wire.FREE]
        go.set()
        await it.searching

    asyncio.run(rounds())
    assert [o["block"] for o in it.books.orders] == [150_000, 120_000] and it.books.behind is None
    assert sum("did not name" in text for text in said) == 1
    searched = sorted(pair for pair in asked if pair not in [(150_000, 150_000), (160_000, 160_000)])
    assert searched[0][0] == 200_000 - OPEN_DAYS * DAY + 1 and searched[-1][1] == 200_000
    assert all(before[1] + 1 == after[0] for before, after in zip(searched, searched[1:]))


def test_without_that_list_a_late_validator_searches_all_blocks_first(world, tmp_path):
    world.wishes.append({"contract": answer("truebit")["address"].lower(), "alpha": 50.0, "block": 150_000})
    world.chain.now, said = 200_000, []
    it = Validator(2, "", None, world.books, local=True, board=world.board, orders_from=str(tmp_path / "nothing"), say=said.append)
    asyncio.run(it.round(world.chain))
    assert len(it.books.orders) == 1 and it.books.behind is None and it.searching is None
    assert any("all blocks are searched first" in text for text in said)


def test_ordering_from_yourself_loses_money():
    burned = 1000.0
    pay = points(burned) / FLOOR * MINERS_WEEK  # the most it can bring, when nobody else earns
    assert pay == pytest.approx(burned * RETURN)


def test_a_check_that_fails_holds_its_place_and_ends(world, monkeypatch):
    """Trouble of this machine must not cost the first miner its pay, and an answer that cannot be checked must not stop the rest."""
    from missing import validator

    real, down = validator.judge, [True]

    def judge(given, *args, **more):
        if down[0] and given["contract"] == answer("klik-router")["contract"] and "// second" not in given["sources"]["Main.sol"]:
            raise Trouble("the compiler could not be fetched")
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


def variant(name, note):
    """An answer with a note for the pretended judge. "slow": it compiles, but to other bytes, after 85 seconds."""
    return answer(name) | {"note": note}


@pytest.fixture
def clock(world, monkeypatch):
    """Time that only passes when an answer is judged, and a judge who takes the score of a slow answer from its note."""
    from missing import validator

    now, real = Thing(seconds=0.0, looks=[], checks=[]), validator.judge

    def judge(given, code, parts):
        now.looks.append(note := given.get("note", ""))
        now.seconds += 85 if "slow" in note else 1
        return Verdict(0.0, why=OTHER) if "slow" in note else real(given, code)

    def judge_apart(given, code, seconds, **_):
        now.checks.append(given["note"])
        now.seconds += 1500
        return Verdict(float(given["note"].split()[-1]), why="some of it agreed")

    monkeypatch.setattr(validator, "time", Thing(monotonic=lambda: now.seconds, time=lambda: now.seconds))
    monkeypatch.setattr(validator, "judge", judge)
    monkeypatch.setattr(validator, "judge_apart", judge_apart)

    def session(blocks=SEED_DELAY + 1, checks=0):
        """One round, then so many long checks."""
        world.chain.now += blocks
        it = Validator(2, "", None, world.books, local=True, board=world.board, say=lambda _: None)

        async def run():
            weights = await it.round(world.chain)
            for _ in range(checks):
                await it.long_checks(world.chain, 1)
            return weights
        return asyncio.run(run()), it.books

    now.session = session
    return now


def test_an_exact_answer_does_not_wait_for_slow_junk_in_front_of_it(world, clock):
    """Anna promises first: slow junk for every contract. Its long checks take hours, but Boris is paid after the first look."""
    junk = [variant(name, f"slow {n} 0") for n in range(10) for name in WORTH]
    world.publish(world.chain.promise("anna", world.files, world.url, junk))
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [answer(name) for name in WORTH]))
    rounds = 1
    while (weights := clock.session(1 if rounds > 1 else SEED_DELAY + 1)[0]).get(2, 0) < sum(WORTH.values()) / FLOOR:
        rounds += 1
    assert 1 not in weights and not clock.checks
    assert clock.seconds < LOOKS + NEWCOMERS  # what one newcomer can take from the others in a day, and not a check more
    clock.session(1, checks=STRIKES + 1)  # her checks come one by one; after five useless ones she waits and Boris is settled
    assert len(clock.checks) == STRIKES
    assert [v["points"] for v in clock.session(1)[1].verdicts if v["hotkey"] == "boris"] == list(WORTH.values())


def test_a_flood_of_tiny_answers_does_not_stretch_the_round(world, clock, monkeypatch):
    """Each takes a moment, but with many thousand promises in the books every step of the bookkeeping takes seconds."""
    from missing import validator

    def quick(given, code, parts):
        clock.seconds += 1
        return Verdict(0.0, why=OTHER)

    save = validator.Books.save

    def slow_save(books):
        clock.seconds += 9
        save(books)

    monkeypatch.setattr(validator, "judge", quick)
    monkeypatch.setattr(validator.Books, "save", slow_save)
    world.publish(world.chain.promise("anna", world.files, world.url, [variant("truebit", f"tiny {n}") for n in range(40)]))
    _, books = clock.session()
    assert len(books.looked) == NEWCOMERS / 10


def test_an_earlier_answer_keeps_its_place_while_a_later_exact_one_is_paid(world, clock):
    world.publish(world.chain.promise("anna", world.files, world.url, [variant("truebit", "slow 0.3")]))
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("truebit")]))
    weights, books = clock.session(checks=1)
    assert weights == {0: 1 - 30 / FLOOR, 2: 30 / FLOOR}  # paid at once, though Anna's is not checked yet
    weights, books = clock.session(1)
    assert weights == {0: pytest.approx(1 - 30 / FLOOR), 1: pytest.approx(9 / FLOOR), 2: pytest.approx(21 / FLOOR)}
    assert [(v["hotkey"], v["score"], v["points"]) for v in books.verdicts] == [("anna", 0.3, 9.0), ("boris", 1.0, 21.0)]
    assert clock.session(1)[0] == weights and not books.looked  # and nothing is paid twice


def test_a_copy_that_is_looked_at_first_is_not_paid_first(world, clock, monkeypatch):
    """Clara used up time with junk, so Boris is looked at before her. What he copied from her still earns him nothing."""
    from missing import validator

    world.publish(world.chain.promise("clara", world.files, world.url, [variant("fake-usdc", "slow 0"), answer("truebit")]))
    world.chain.now += 5
    world.publish(world.chain.promise("boris", world.files, world.url, [variant("truebit", "copied")]))
    monkeypatch.setattr(validator, "NEWCOMERS", 86)
    weights, books = clock.session()
    assert clock.looks == ["slow 0", "copied"] and weights == {0: 1.0}
    assert clock.session(1)[0] == {0: 1 - 30 / FLOOR, 3: 30 / FLOOR}


def test_long_checks_take_turns(world, clock):
    """Boris was paid before. He gets every second check, and among the others one with many answers does not come twice."""
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("truebit")]))
    clock.session()
    world.publish(world.chain.promise("anna", world.files, world.url, [variant("klik-router", "anna slow 0"), variant("fake-usdc", "anna slow 0.01")]))
    world.publish(world.chain.promise("clara", world.files, world.url, [variant("fake-usdc", "clara slow 0.02")]))
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("truebit"), variant("klik-router", "boris slow 0.1")]))
    clock.session()  # the time of a round for looks at new miners is over after two of them
    clock.session(1, checks=4)
    # Boris stands behind Anna's klik-router, Clara behind her fake-usdc. Their turns move those forward.
    assert clock.checks == ["anna slow 0", "boris slow 0.1", "anna slow 0.01", "clara slow 0.02"]


def nearly(name, old, new):
    given = answer(name)
    given["sources"] = {file: text.replace(old, new) for file, text in given["sources"].items()}
    assert given != answer(name)
    return given


def test_from_december_26_on_an_inexact_answer_is_paid_at_once_by_equal_code(world, tmp_path, monkeypatch):
    """No state, no questions, no second node: the file and the contract's code are all it takes. What was promised a block
    before midnight still waits for the long check."""
    from missing import validator

    def never(*_, **__):
        raise AssertionError("a new answer must not need this")

    asked, plain = [], wire.raw_block

    async def raw_block(chain, number):
        asked.append(number)
        return await plain(chain, number)

    midnight = world.chain.now + 10
    world.chain.noon = PARTS_SINCE - 12 * midnight
    close, closer = nearly("truebit", "mul(100)", "mul(101)"), nearly("truebit", "tru.burn(amount);", "tru.burn(retirePrice);")
    world.chain.now = midnight - 1
    world.publish(world.chain.promise("clara", world.files, world.url, [nearly("klik-router", "msg.sender == owner", "msg.sender != owner")]))
    world.chain.now = midnight
    world.publish(world.chain.promise("anna", world.files, world.url, [close]))
    world.chain.now += 1
    world.publish(world.chain.promise("boris", world.files, world.url, [closer, close]))
    with monkeypatch.context() as patch:
        patch.setattr(validator, "judge_apart", never), patch.setattr(validator, "old", never), patch.setattr(wire, "raw_block", raw_block)
        weights, books = world.look()
        assert asked == [midnight - 1 + SEED_DELAY]  # the hash that chooses Clara's questions, and none for the others
        assert late_validator(world, tmp_path) == weights
    first, second = [v for v in books.verdicts if v["score"]]
    assert first["hotkey"] == "anna" and 0.4 < first["score"] < second["score"] < 0.5 and first["failed"] and not first["exact"]
    assert weights[1] == pytest.approx(30 * first["score"] / FLOOR) and weights[2] == pytest.approx(30 * (second["score"] - first["score"]) / FLOOR)
    assert 3 not in weights and [seen["long"] for seen in books.looked.values()] == [True]  # Clara waits
    world.publish(world.chain.promise("clara", world.files, world.url, [nearly("klik-router", "msg.sender == owner", "msg.sender != owner"), answer("truebit")]))
    assert world.look()[0][3] == pytest.approx(30 * (1 - second["score"]) / FLOOR)  # the exact one gets what is left


def test_naming_somebody_elses_file_under_another_contract_does_not_remove_it(world):
    good = answer("truebit")
    world.publish(world.chain.promise("anna", world.files, world.url, [good]))
    listing = wire.pack({"hotkey": "boris", "before": None, "answers": [
        {"address": answer("fake-usdc")["address"].lower(), "sha256": wire.digest(wire.pack(good))}]})
    world.chain.promised.add((900, "boris", wire.digest(listing)))
    world.chain.notes["boris"] = Thing(data=wire.Note(wire.digest(listing), world.url).text(), block=900)  # looked at first
    world.publish([listing])
    weights, books = world.look()
    assert weights == {0: 1 - 30 / FLOOR, 1: 30 / FLOOR} and books.strikes["boris"][0] == 1


def test_a_file_that_waits_cannot_be_claimed_under_a_dearer_contract(world, monkeypatch):
    """Anna's exact answer for the cheap contract waits behind one that no node can check yet. Boris names her file for the dear one."""
    from missing import validator

    real, down, good = validator.judge, [True], answer("fake-usdc")

    def judge(given, *args, **more):
        if down[0] and given.get("note") == "first":
            raise Trouble("the compiler could not be fetched")
        return real(given, *args, **more)

    monkeypatch.setattr(validator, "judge", judge)
    world.publish(world.chain.promise("clara", world.files, world.url, [variant("fake-usdc", "first")]))
    world.chain.now += 1
    world.publish(world.chain.promise("anna", world.files, world.url, [good]))
    world.chain.now += 1
    listing = wire.pack({"hotkey": "boris", "before": None, "answers": [
        {"address": answer("truebit")["address"].lower(), "sha256": wire.digest(wire.pack(good))}]})
    world.chain.promised.add((world.chain.now, "boris", wire.digest(listing)))
    world.chain.notes["boris"] = Thing(data=wire.Note(wire.digest(listing), world.url).text(), block=world.chain.now)
    world.publish([listing])
    weights, books = world.look()
    assert weights == {0: 1.0} and not books.ledger.payments and books.strikes["boris"][0] == 1
    down[0] = False
    monkeypatch.setattr(validator, "judge", lambda given, *args, **more: Verdict(0.0, why="junk") if given.get("note") == "first" else real(given, *args, **more))
    weights, books = world.look()
    assert weights == {0: 1 - 5 / FLOOR, 1: 5 / FLOOR} and books.ledger.best == {good["address"].lower(): 1.0}


def test_an_older_ledger_keeps_its_checks_unless_the_file_was_named_for_two_contracts(world):
    """Until December 27, 2026 a check was kept by its file alone. Named for two contracts, nobody can tell which one was
    meant, so the file is looked at again. What was settled stays."""
    from missing.validator import Books

    one, two = (answer(n)["address"].lower() for n in ("truebit", "fake-usdc"))
    entries = [Entry(1000, "anna", 0, one, "a" * 64), Entry(1000, "clara", 0, one, "a" * 64),
               Entry(1001, "anna", 1, two, "b" * 64), Entry(1002, "boris", 0, one, "b" * 64)]
    seen = {"long": False, "seed": None, "seconds": 1.0, **Verdict(1.0, exact=True, why="the same program").as_dict()}
    books = Books(world.books)
    books.entries = {Validator.key(e): e for e in entries}
    books.looked, books.trouble = {"a" * 64: seen, "b" * 64: seen}, {"a" * 64: [2, 5], "b" * 64: [1, 5]}
    books.ledger.payments, books.ledger.settled = [Payment(900, "clara", "0x1", "c" * 64, 1.0, 2.0)], {"c" * 64}
    books.save()
    again = Books(world.books)
    assert again.looked == {"a" * 64 + one: seen} and again.trouble == {"a" * 64 + one: [2, 5]}
    assert again.ledger == books.ledger and again.entries == books.entries
    again.save()
    assert Books(world.books).looked == again.looked  # and once is enough


def test_a_file_made_to_break_the_reader_stops_nobody(world):
    deep = b"[" * 100_000
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    listing = wire.pack({"hotkey": "boris", "before": None, "answers": [
        {"address": answer("fake-usdc")["address"].lower(), "sha256": wire.digest(deep)}]})
    world.chain.notes["boris"] = Thing(data=wire.Note(wire.digest(listing), world.url).text(), block=900)
    world.chain.notes["clara"] = Thing(data=wire.Note(wire.digest(deep), world.url).text(), block=900)  # as a list
    world.publish([listing, deep])
    assert world.look()[0] == {0: 1 - 30 / FLOOR, 1: 30 / FLOOR}


def test_a_contract_closes_with_its_last_board(world, tmp_path):
    late = Board("later", Block(2, 2, "0x"), [world.board.tasks[0]])
    late.tasks[0].worth = 7.0
    it = Validator(2, "", None, world.books, local=True, say=lambda _: None)
    contract = late.tasks[0].address
    it.boards = lambda: [world.board, late]
    it.open_tasks()
    it.boards = lambda: [late]
    it.open_tasks()
    assert list(it.tasks) == [contract] and it.tasks[contract][1].number == 2 and it.books.ledger.worth[contract] == 7.0


def test_the_same_program_at_another_address_is_not_open_twice(world):
    """The boards before December 26 do not name the program. Two programs were on those of the 23rd and the 24th at two
    addresses each, so a copy of a published answer would have been paid in full at the other one."""
    from missing.board import shape

    code = {"0xa": "6001", "0xb": "6001", "0xc": "6002", "0xd": "6003", "0xe": "6001", "0xf": "6002"}
    for address, text in code.items():
        (world.books / "code" / f"{address}.hex").write_text(text)
    named = lambda address: shape(bytes.fromhex(code[address])).hex()[:16]
    board = lambda day, *found: Board(day, Block(1, 1, "0x"), [Task(a, a, 3, 100, 100, "0.8.24", 5.0, program=p) for a, p in found])
    it = Validator(2, "", None, world.books, local=True, say=lambda _: None)
    it.boards = lambda: [board("1", ("0xa", None), ("0xc", None)), board("2", ("0xb", None), ("0xd", None), ("0xa", None)),
                         board("3", ("0xe", named("0xe")), ("0xf", named("0xf")), ("0xd", named("0xd")))]
    it.open_tasks()
    assert sorted(it.tasks) == ["0xa", "0xc", "0xd"]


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


def test_a_silent_source_of_data_does_not_stop_the_weights(world, tmp_path, monkeypatch):
    """Making a board can hang for hours when a service is down. Today's may come late, and without an older one nothing new
    is judged, but what was paid before stays paid."""
    from missing import validator as module

    today, release = datetime.datetime.now(datetime.timezone.utc).date(), threading.Event()

    def build(day, **_):
        release.wait(20)
        return Board(str(day), Block(1, 1, "0x"), [])

    monkeypatch.setattr(module, "build_board", build)
    monkeypatch.setattr(module, "WALK", 0.1)
    monkeypatch.setattr(module, "FIRST_DAY", today - datetime.timedelta(days=1))
    Board(str(today - datetime.timedelta(days=1)), Block(1, 1, "0x"), world.board.tasks).save(world.books / "boards" / f"{today - datetime.timedelta(days=1)}.json")
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    paid = world.look()[0]
    it = Validator(2, "", None, world.books, local=True, say=lambda _: None)
    world.publish(world.chain.promise("boris", world.files, world.url, [answer("klik-router")]))
    world.chain.now += SEED_DELAY + 1
    both = asyncio.run(it.round(world.chain))
    assert both[1] == paid[1] and both[2] == 15 / FLOOR and not release.is_set()  # yesterday's board is still open
    monkeypatch.setattr(module, "FIRST_DAY", today - datetime.timedelta(days=2))  # now an older one is missing too
    world.publish(world.chain.promise("clara", world.files, world.url, [answer("fake-usdc")]))
    world.chain.now += SEED_DELAY + 1
    assert asyncio.run(it.round(world.chain)) == both
    release.set()
    it.making.result()
    assert asyncio.run(it.round(world.chain)) == both  # today's is there, the older one is made next
    assert asyncio.run(it.round(world.chain))[3] == 5 / FLOOR


def test_a_silent_node_does_not_stop_the_weights_either(world, monkeypatch):
    from missing import chain

    asked, up = [], []

    def rpc(method, address, tag, url):
        asked.append(url)
        if url in up:
            return "0x01"
        raise RuntimeError("the Ethereum node did not answer")

    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    paid = world.look()[0]
    monkeypatch.setattr(chain, "rpc", rpc)
    world.board.tasks.append(Task("0xnew", "0xnew", 3, 100, 100, "0.8.24", 5.0))  # its code is not in the folder yet
    assert world.look()[0] == paid and asked == [chain.RPC, *chain.ARCHIVES]
    up.append(chain.ARCHIVES[0])
    assert world.look()[0] == paid and asked[5:] == [chain.RPC, chain.ARCHIVES[0]]  # the archive stands in
    assert world.look()[0] == paid and len(asked) == 7


def test_who_has_paid_nobody_yet_sends_nothing_without_the_boards(world, monkeypatch):
    from missing import validator as module

    def build(day, **_):
        raise RuntimeError("the service is down")

    monkeypatch.setattr(module, "build_board", build)
    monkeypatch.setattr(module, "FIRST_DAY", datetime.date(2020, 1, 1))
    with pytest.raises(module.NoBoard):
        asyncio.run(Validator(2, "", None, world.books, local=True, say=lambda _: None).round(world.chain))


@pytest.mark.parametrize("owner", ["owner", "boris"])
def test_a_seat_that_changes_hands_during_a_round_does_not_inherit_the_pay(world, owner):
    """Looking takes minutes, and a weight goes to a seat, not to a name. When Anna has lost hers meanwhile, the newcomer in it
    gets nothing. The same when the subnet has another owner by then."""
    plain, reads = world.chain.metagraph, []

    async def metagraph(netuid):
        graph = await plain(netuid)
        reads.append(1)
        if len(reads) > 1:
            graph.neurons[1].hotkey, graph.owner_hotkey = "newcomer", owner
        return graph

    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    world.chain.metagraph = metagraph
    weights, books = world.look()
    assert [p.hotkey for p in books.ledger.payments] == ["anna"]
    assert weights == {{"owner": 0, "boris": 2}[owner]: 1.0}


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
