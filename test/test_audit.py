"""`missing audit` against the pretended chain of test_round.py: it must repeat what is right and find what is not."""
import asyncio
import datetime
import json
from types import SimpleNamespace as Thing

import pytest
from test_round import WORTH, answer, anywhere, world  # noqa: F401 (two are fixtures)

from missing import audit as audit_
from missing.board import Block, Board, Task
from missing.ledger import FLOOR, points
from missing.score import Verdict

NOON = datetime.datetime(2026, 12, 24, 12, tzinfo=datetime.timezone.utc)


@pytest.fixture
def site(world, tmp_path, monkeypatch):  # noqa: F811
    """What we publish, written from the validator's own books, and an audit of it."""
    chain, folder, state = world.chain, tmp_path / "site", Thing(sent={}, last=0, books=None)
    monkeypatch.setattr(audit_, "FIRST_DAY", datetime.date(2026, 12, 24))
    (folder / "boards").mkdir(parents=True), (folder / "verdicts").mkdir()
    board = Board("2026-12-24", Block(1, 1, "0x"), [
        Task(answer(name)["address"].lower(), answer(name)["address"].lower(), 3, 100, 100, "0.8.24", worth) for name, worth in WORTH.items()])
    board.save(folder / "boards" / "2026-12-24.json")
    monkeypatch.setattr("missing.validator.code_with", lambda true, address, block, sure, say: bytes.fromhex((world.books / "code" / f"{address}.hex").read_text()))
    plain = chain.metagraph

    async def metagraph(netuid, *, block=None):
        assert block is None or block == chain.now
        graph = await plain(netuid)
        for seat in graph.neurons:
            seat.last_update = state.last
        return graph

    async def timestamp(block):
        return NOON + datetime.timedelta(seconds=12 * block)

    async def weights(netuid, block):
        return {0: state.sent}

    chain.metagraph, chain.timestamp, chain.weights = metagraph, timestamp, Thing(weights=weights)

    def publish(change=lambda book: None, blocks=26):
        state.sent, state.books = world.look(blocks)
        state.last, books = chain.now, state.books
        judged = {(v["digest"], v["hotkey"]) for v in books.verdicts}
        rows = [{k: v[k] for k in ("contract", "hotkey", "block", "digest", "score", "exact", "points", "why")} for v in books.verdicts]
        rows += [{"contract": e.contract, "hotkey": e.hotkey, "block": e.block, "digest": e.digest, "score": None, "exact": None, "points": 0,
                  "why": "not judged, solved before"} for e in books.entries.values() if (e.digest, e.hotkey) not in judged]
        book = {"last_round": f"{NOON + datetime.timedelta(seconds=12 * chain.now):%Y-%m-%dT%H:%M:%SZ}", "verdicts": rows, "orders": books.orders,
                "boards": {board.day: {"digest": board.digest, "contracts": 3}}}
        change(book)
        (folder / "verdicts" / "one.json").write_text(json.dumps(book))

    def audit(slow=False):
        said = []
        good = asyncio.run(audit_.audit(chain, 2, "test", tmp_path / "audit", str(folder), slow, lambda _: None, said.append, local=True))
        return good, "\n".join(said)

    yield Thing(publish=publish, audit=audit, state=state, folder=folder)


def two_miners(world):  # noqa: F811
    parts = world.chain.promise("anna", world.files, world.url, [answer("truebit")])
    world.chain.now += 5
    world.publish(parts + world.chain.promise("boris", world.files, world.url, [answer("truebit"), answer("klik-router")]))


def test_what_is_right_is_repeated(world, site):  # noqa: F811
    two_miners(world)
    site.publish()
    good, text = site.audit()
    assert good and "5 same" not in text and "4 same, 0 differ, 0 not repeated" in text  # three answers and the weights
    assert "exact, 30.00 points" in text and "not judged, solved before" in text and "seat 1 6.00%, seat 2 3.00%, owner seat 91.00%" in text


@pytest.mark.parametrize("name, value", [("points", 31.0), ("score", 0.4)])
def test_a_wrong_verdict_is_found(world, site, name, value):  # noqa: F811
    two_miners(world)
    site.publish(lambda book: book["verdicts"][0].update({name: value}))
    good, text = site.audit()
    assert not good and "3 same, 1 differ" in text


def test_a_verdict_nobody_promised_and_one_we_hide_are_found(world, site):  # noqa: F811
    two_miners(world)
    site.publish(lambda book: book["verdicts"].append({**book["verdicts"][0], "digest": "f" * 64}))
    assert "no such promise on the chain" in site.audit()[1]
    site.publish(lambda book: book["verdicts"].pop(0), 0)
    good, text = site.audit()
    assert not good and text.count("differs") == 1


def test_a_miner_who_has_gone_offline_since_is_not_called_our_mistake(world, site, monkeypatch):  # noqa: F811
    """Dec 27, 2026: a miner's server answered no more, and the audit said "no such promise on the chain"."""
    from missing import wire
    two_miners(world)
    site.publish()
    real, gone = wire.fetch, wire.Note.parse(world.chain.notes["boris"].data).digest

    def fetch(base, name, **more):
        if name == gone:
            raise wire.Unreachable("status 402")
        return real(base, name, **more)
    monkeypatch.setattr(wire, "fetch", fetch)
    text = site.audit()[1]
    assert text.count("its miner's list cannot be read now") == 2 and "no such promise" not in text
    assert "whose server no longer gives their list: 2" in text


def test_wrong_weights_are_found_and_late_ones_are_not_called_wrong(world, site):  # noqa: F811
    two_miners(world)
    site.publish()
    right, site.state.sent = site.state.sent, {0: 0.9, 1: 0.1}
    good, text = site.audit()
    assert not good and "judged again they would be seat 1 6.00%" in text.lower()
    site.state.sent = {0: 0.94, 1: 0.06}  # before the second verdict
    good, text = site.audit()
    assert good and "1 of the last answers not in them yet" in text
    site.state.sent = right
    assert site.audit()[0]


def test_an_answer_that_is_not_exact_is_named_as_not_repeated(world, site):  # noqa: F811
    other = answer("fake-usdc")
    other["settings"]["optimizer"] = {"enabled": True, "runs": 7}
    parts = world.chain.promise("anna", world.files, world.url, [other])
    world.chain.now += 5
    world.publish(parts + world.chain.promise("boris", world.files, world.url, [answer("fake-usdc")]))

    def as_if_run(book):  # the pretended world has no old state, so the score is written in here
        first, second = sorted(book["verdicts"], key=lambda row: row["block"])
        first.update(score=0.2, exact=False, points=1.0, why="2 functions agreed, 0 did not, in 9 calls")
        second.update(score=1.0, exact=True, points=4.0, why="the program is the same")
        site.state.sent = {0: 0.99, 1: 0.002, 2: 0.008}

    site.publish(as_if_run)
    good, text = site.audit()
    assert good and "2 same, 0 differ, 1 not repeated" in text and "compiled: not exact" in text and "exact, 4.00 points" in text
    assert "One answer from before December 26 is not the program on Ethereum" in text


@pytest.mark.parametrize("score", [0.51, 3.0, -0.1, float("nan")])
def test_a_published_score_no_inexact_answer_can_have_is_not_borrowed(world, site, score):  # noqa: F811
    other = answer("fake-usdc")
    other["settings"]["optimizer"] = {"enabled": True, "runs": 7}
    world.publish(world.chain.promise("anna", world.files, world.url, [other]))

    def claim(book):
        book["verdicts"][0].update(score=score, exact=False, points=5 * score, why="2 functions agreed, 0 did not, in 9 calls")
        paid = 5 * score / FLOOR if score > 0 else 0
        site.state.sent = {0: 1 - paid, 1: paid}

    site.publish(claim)
    good, text = site.audit()
    assert not good and "0 not repeated" in text and "score" in next(line for line in text.splitlines() if line.startswith("differs"))


def test_an_inexact_answer_from_december_26_on_is_repeated_like_every_other(world, site):  # noqa: F811
    world.chain.noon += 2 * 86_400
    near = answer("truebit")
    near["sources"] = {file: text.replace("mul(100)", "mul(101)") for file, text in near["sources"].items()}
    world.publish(world.chain.promise("anna", world.files, world.url, [near]))
    site.publish()
    good, text = site.audit()
    assert good and "score 0.425, 12.75 points" in text and "2 same, 0 differ, 0 not repeated" in text and "not the program on Ethereum" not in text
    site.publish(lambda book: book["verdicts"][0].update(score=0.43), 0)
    assert not site.audit()[0]


def test_while_a_long_check_runs_the_weights_are_still_right(world, site):  # noqa: F811
    """Boris's exact answer is paid ahead of Anna's, whose check takes minutes."""
    other = answer("fake-usdc")
    other["settings"]["optimizer"] = {"enabled": True, "runs": 7}
    parts = world.chain.promise("anna", world.files, world.url, [other])
    world.chain.now += 5
    world.publish(parts + world.chain.promise("boris", world.files, world.url, [answer("fake-usdc")]))
    site.publish(lambda book: [row.update(why="waits") for row in book["verdicts"]])
    good, text = site.audit()
    assert good and "compiled: not exact" in text and "exact, waits for an earlier one" in text and "seat 2 1.00%" in text and "1 same, 0 differ, 0 not repeated, 2 newer than our last publication" in text


def test_an_answer_after_our_last_publication_is_new(world, site):  # noqa: F811
    two_miners(world)
    site.publish()
    world.chain.now += 100
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit"), answer("fake-usdc")]))
    world.chain.now += 30
    good, text = site.audit()
    assert good and "1 newer than our last publication" in text


def test_a_changed_board_and_a_hidden_order_are_found(world, site):  # noqa: F811
    contract = answer("klik-router")["address"].lower()
    two_miners(world)
    world.wishes.append({"contract": contract, "alpha": 100.0, "block": world.chain.now})
    site.publish()
    good, text = site.audit()
    assert good and "orders on the chain: 1, we published 1" in text and f"{15 + points(100.0):.2f} points" in text
    site.publish(lambda book: book["orders"][0].update(alpha=200.0), 0)
    assert "differs  orders on the chain" in site.audit()[1]
    site.publish(lambda book: book["boards"]["2026-12-24"].update(digest="0" * 64), 0)
    assert "its file is not the one our verdicts name" in site.audit()[1]


def test_an_order_does_not_raise_what_was_judged_before_it(world, site):  # noqa: F811
    two_miners(world)
    site.publish()
    world.chain.now += 50
    world.wishes.append({"contract": answer("klik-router")["address"].lower(), "alpha": 100.0, "block": world.chain.now})
    site.publish()
    good, text = site.audit()
    assert good and "exact, 15.00 points" in text and "orders on the chain: 1, we published 1" in text


def test_an_answer_we_call_exact_that_is_not_is_found_without_the_long_check(world, site):  # noqa: F811
    other = answer("fake-usdc")
    other["settings"]["optimizer"] = {"enabled": True, "runs": 7}
    world.publish(world.chain.promise("anna", world.files, world.url, [other]))
    site.publish(lambda book: book["verdicts"][0].update(score=1.0, exact=True, points=5.0, why="the same program"))
    good, text = site.audit()
    assert not good and "0 points, not the same program" in text and "exact, 5.00 points" in text


def test_the_oldest_board_that_was_open_then_sets_the_price(world, site):  # noqa: F811
    """The one of December 9 was closed on the 24th, so its price of 99 counts no longer. That of the 11th was open."""
    two_miners(world)
    contract = answer("truebit")["address"].lower()

    def with_board(day):
        board = Board(day, Block(1, 1, "0x"), [Task(contract, contract, 3, 100, 100, "0.8.24", 99.0)])
        board.save(site.folder / "boards" / f"{day}.json")
        return lambda book: book["boards"].update({day: {"digest": board.digest, "contracts": 1}})

    site.publish(with_board("2026-12-09"))
    good, text = site.audit()
    assert good and "exact, 30.00 points" in text
    site.publish(with_board("2026-12-11"), 0)
    good, text = site.audit()
    assert not good and "exact, 99.00 points" in text


@pytest.mark.parametrize("day, note", [("2026-12-11", "not on a board"), ("2026-12-09", "exact, 30.00 points")])
def test_the_same_program_at_another_address_opens_when_the_first_has_closed(world, site, day, note):  # noqa: F811
    """On December 24 the board of the 11th is still open, that of the 9th is not."""
    two_miners(world)
    today = Board.load(site.folder / "boards" / "2026-12-24.json")
    next(t for t in today.tasks if t.address == answer("truebit")["address"].lower()).program = "same"
    twin = Board(day, Block(1, 1, "0x"), [Task("0x" + "1" * 40, "0x" + "1" * 40, 3, 100, 100, "0.8.24", 9.0, program="same")])
    for board in (twin, today):
        board.save(site.folder / "boards" / f"{board.day}.json")
    site.publish(lambda book: book.update(boards={b.day: {"digest": b.digest, "contracts": 1} for b in (twin, today)}))
    assert note in site.audit()[1].splitlines()[4]


def test_a_contract_that_an_order_opened_is_judged_again(world, site, anywhere, monkeypatch):  # noqa: F811
    board = Board.load(site.folder / "boards" / "2026-12-24.json")
    board.tasks = [task for task in board.tasks if task.address != anywhere.router]
    board.save(site.folder / "boards" / "2026-12-24.json")
    listed = lambda book: book["boards"].update({board.day: {"digest": board.digest, "contracts": 2}})
    two_miners(world)
    anywhere.order("0xproxy", 1000.0, world.chain.now + 1)
    site.publish(listed)
    good, text = site.audit()
    assert good and f"exact, {points(1000.0):.2f} points" in text and "orders on the chain: 1, we published 1" in text

    def down(address, moment):
        raise RuntimeError("the service is down")

    monkeypatch.setattr("missing.validator.look_up", down)
    good, text = site.audit()
    assert "1 not repeated" in text and "did not answer: 1" in text


def test_a_node_that_the_others_contradict_does_not_stop_the_audit(world, site, monkeypatch):  # noqa: F811
    from missing import validator, witness

    two_miners(world)
    site.publish()
    honest, tries = validator.confirmed, []

    def confirmed(about, *args, **more):
        tries.append(more["patience"])
        if len(tries) == 1:
            raise witness.Differ("Ethereum nodes differ")
        return honest(about, *args, **more)

    monkeypatch.setattr(validator, "confirmed", confirmed)
    assert site.audit()[0] and set(tries) == {0}  # nobody is paid here, so it does not wait for a second node either


def test_slow_repeats_the_long_check_and_the_boards(world, site, monkeypatch):  # noqa: F811
    """Only what takes minutes is pretended: running both programs, and reading a board from Ethereum."""
    monkeypatch.setattr("missing.validator.judge_apart", lambda *_, **__: Verdict(0.2, False, 0.4, 0.0, "2 functions agreed, 0 did not, in 9 calls"))
    monkeypatch.setattr(audit_, "make_board", lambda day, *_: Board.load(site.folder / "boards" / f"{day}.json"))
    other = answer("fake-usdc")
    other["settings"]["optimizer"] = {"enabled": True, "runs": 7}
    world.publish(world.chain.promise("anna", world.files, world.url, [other]))
    right = dict(score=0.2, exact=False, points=1.0, why="2 functions agreed, 0 did not, in 9 calls")
    site.publish(lambda book: (book["verdicts"][0].update(right), site.state.sent.update({0: 0.998, 1: 0.002})))
    good, text = site.audit(slow=True)
    assert good and "score 0.200, 1.00 points" in text and "board of 2026-12-24: 3 contracts" in text and "3 same, 0 differ, 0 not repeated" in text
    site.publish(lambda book: book["verdicts"][0].update(right, score=0.3, points=1.5), 0)
    good, text = site.audit(slow=True)
    assert not good and "score 0.300, 1.50 points" in text


def test_a_board_we_hide_and_an_answer_we_name_twice_are_found(world, site, monkeypatch):  # noqa: F811
    two_miners(world)
    site.publish()
    monkeypatch.setattr(audit_, "FIRST_DAY", datetime.date(2026, 12, 23))
    good, text = site.audit()
    assert not good and "differs  board of 2026-12-23: we published none" in text
    monkeypatch.setattr(audit_, "FIRST_DAY", datetime.date(2026, 12, 24))
    site.publish(lambda book: book["verdicts"].insert(0, {**book["verdicts"][0], "points": 99.0}), 0)
    good, text = site.audit()
    assert not good and "more than once: 1" in text


def test_an_exact_answer_that_we_leave_waiting_for_days_is_found(world, site):  # noqa: F811
    two_miners(world)
    waits = lambda book: book["verdicts"][0].update(score=None, exact=None, points=0, why="waits")
    site.publish(waits)
    assert "1 newer than our last publication" in site.audit()[1]
    site.publish(waits, 15_000)
    good, text = site.audit()
    assert not good and any(line.startswith("differs") and "exact, 30.00 points" in line for line in text.splitlines())


def test_a_block_that_we_invent_does_not_choose_another_price(world, site):  # noqa: F811
    """We say an answer was judged before it was promised, when an older board with another price was open."""
    two_miners(world)
    contract = answer("truebit")["address"].lower()
    old = Board("2026-12-10", Block(1, 1, "0x"), [Task(contract, contract, 3, 100, 100, "0.8.24", 99.0)])  # closed on the 24th
    old.save(site.folder / "boards" / "2026-12-10.json")

    def lie(book):
        book["boards"][old.day] = {"digest": old.digest, "contracts": 1}
        book["judged"] = {row["digest"]: 1 - 7200 for row in book["verdicts"]}

    site.publish(lie)
    good, text = site.audit()
    assert good and "exact, 30.00 points" in text and "99.00" not in text


def test_an_ordered_contract_whose_maker_has_published_since_is_not_called_wrong(world, site, anywhere, monkeypatch):  # noqa: F811
    from missing.board import PUBLIC, NothingToSolve

    board = Board.load(site.folder / "boards" / "2026-12-24.json")
    board.tasks = [task for task in board.tasks if task.address != anywhere.router]
    board.save(site.folder / "boards" / "2026-12-24.json")
    two_miners(world)
    anywhere.order(anywhere.router, 1000.0, world.chain.now + 1)
    site.publish(lambda book: book["boards"].update({board.day: {"digest": board.digest, "contracts": 2}}))

    def published(address, moment):
        raise NothingToSolve(PUBLIC)

    monkeypatch.setattr("missing.validator.look_up", published)
    text = site.audit()[1]
    assert "not repeated" in text and "public by now" in text and "source is public by now: 1" in text
