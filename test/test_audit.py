"""`missing audit` against the pretended chain of test_round.py: it must repeat what is right and find what is not."""
import asyncio
import datetime
import json
from types import SimpleNamespace as Thing

import pytest
from test_round import WORTH, answer, world  # noqa: F401 (world is a fixture)

from missing import audit as audit_
from missing.board import Block, Board, Task
from missing.ledger import points

NOON = datetime.datetime(2026, 12, 24, 12, tzinfo=datetime.timezone.utc)


@pytest.fixture
def site(world, tmp_path, monkeypatch):  # noqa: F811
    """What we publish, written from the validator's own books, and an audit of it."""
    chain, folder, state = world.chain, tmp_path / "site", Thing(sent={}, last=0, books=None)
    (folder / "boards").mkdir(parents=True), (folder / "verdicts").mkdir()
    board = Board("2026-12-24", Block(1, 1, "0x"), [
        Task(answer(name)["address"].lower(), answer(name)["address"].lower(), 3, 100, 100, "0.8.24", worth) for name, worth in WORTH.items()])
    board.save(folder / "boards" / "2026-12-24.json")
    monkeypatch.setattr("missing.validator.code_at", lambda address: bytes.fromhex((world.books / "code" / f"{address}.hex").read_text()))
    plain = chain.metagraph

    async def metagraph(netuid):
        graph = await plain(netuid)
        for seat in graph.neurons:
            seat.last_update = state.last
        return Thing(**vars(graph), network_registered_at=1)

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

    def audit(**more):
        said = []
        good = asyncio.run(audit_.audit(chain, 2, "test", tmp_path / "audit", str(folder), False, lambda _: None, said.append, local=True, **more))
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
    assert "exact, 30.00 points" in text and "not judged, solved before" in text and "seat 1 6.00%, seat 2 3.00%, burned 91.00%" in text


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
    assert "One answer is not the program on Ethereum" in text


def test_while_a_long_check_runs_the_weights_are_still_right(world, site):  # noqa: F811
    """Boris's exact answer is paid ahead of Anna's, whose check takes minutes."""
    other = answer("fake-usdc")
    other["settings"]["optimizer"] = {"enabled": True, "runs": 7}
    parts = world.chain.promise("anna", world.files, world.url, [other])
    world.chain.now += 5
    world.publish(parts + world.chain.promise("boris", world.files, world.url, [answer("fake-usdc")]))
    site.publish(lambda book: [row.update(why="waits") for row in book["verdicts"]])
    good, text = site.audit()
    assert good and "seat 2 1.00%" in text and "1 same, 0 differ, 0 not repeated, 2 newer than our last publication" in text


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
