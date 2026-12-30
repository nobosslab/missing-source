"""Audit a December order in January. No compiler, server, wallet or network needed.

The two programs, clock, files and compiler verdict are fixtures. The promise, price, ledger,
expiry, comparisons and final report run through the same code as "missing audit".
"""
import asyncio
import datetime as dt
import json
from types import SimpleNamespace as Record

import pytest

from missing import audit, orders, validator, wire
from missing.board import Block, Board, NothingToSolve, PUBLIC, Task
from missing.ledger import FLOOR, WINDOW, Entry, Ledger, points
from missing.score import Verdict
from missing.validator import DAY, OPEN_DAYS, OPENINGS, SEED_DELAY

UTC = dt.timezone.utc
ORDER = 1_000
PROMISE = ORDER + 3
JUDGED = PROMISE + SEED_DELAY
PRICE = 6.25
BOUGHT = "0x" + "12" * 20
PROXY = "0x" + "34" * 20
OTHER = "0x" + "56" * 20
START = dt.datetime(2026, 12, 24, 12, tzinfo=UTC)


def at(block):
    return START + dt.timedelta(seconds=12 * (block - ORDER))


def order(address, block=ORDER, alpha=PRICE):
    return dict(block=block, contract=address, time=at(block).timestamp(), alpha=alpha)


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    folder, cache = tmp_path / "page", tmp_path / "cache"
    (folder / "verdicts").mkdir(parents=True)
    answer = {"address": BOUGHT}
    digest = wire.digest(wire.pack(answer))
    listing = wire.make_list("worker", [answer])
    note = wire.Note(wire.digest(listing), "https://example.invalid")
    files = {note.digest: listing, digest: wire.pack(answer)}
    row = dict(hotkey="worker", block=PROMISE, contract=BOUGHT, digest=digest, points=round(points(PRICE), 4),
               score=1.0, exact=True, share=1.0, why="the same program")
    state = Record(now=JUDGED + 1, chain=[order(BOUGHT)], row=row, calls=[], heads=0, graphs=[], cache=cache,
                   verdicts=[row], boards={}, judged={digest: JUDGED}, unavailable=None, code_blocks=[], missing=set())

    async def finalized_block():
        state.heads += 1
        return state.now

    async def metagraph(netuid, *, block=None):
        state.graphs.append(block)
        return Record(neurons=[Record(hotkey=k, uid=i, last_update=state.now) for i, k in enumerate(["owner", "worker"])],
                      owner_hotkey="owner", network_registered_at=1)

    async def timestamp(block):
        return at(block)

    async def commitment(hotkey_ss58, **kwargs):
        if hotkey_ss58 == "worker":
            return Record(data=note.text(), block=PROMISE)

    async def weights(netuid, block):
        share = 0 if state.now - PROMISE >= WINDOW else points(PRICE) / FLOOR
        return {0: {0: 1 - share, 1: share}}

    async def found(chain, netuid, first, last, *, discarded=None):
        for purchase in state.chain:
            if first <= purchase["block"] <= last:
                if purchase["block"] in state.missing:
                    if discarded is not None:
                        discarded.add(purchase["block"])
                else:
                    yield dict(purchase)

    def lookup(address, moment, *, public_too=False):
        state.calls.append((address, moment))
        if state.unavailable and not public_too:
            raise state.unavailable
        program = BOUGHT if address == PROXY else address
        return Task(program, address, 0, 20, 20, "0.8.25", 0.0), Block(2, int(moment), "0x")

    async def time_of(chain, number):
        return at(number).timestamp()

    async def raw_block(chain, number):
        return "seed", []

    def judged(given, code, **_):
        assert given == answer and code == b"runtime"
        return Verdict(1.0, True, 1.0, why="the same program")

    chain = Record(finalized_block=finalized_block, timestamp=timestamp, subnets=Record(metagraph=metagraph),
                   identity=Record(channel_commitment=commitment), weights=Record(weights=weights))
    monkeypatch.setattr(orders, "read", found)
    monkeypatch.setattr(validator, "look_up", lookup)
    monkeypatch.setattr(validator, "judge", judged)
    def code(self, address, block):
        state.code_blocks.append(block)
        return b"runtime"

    monkeypatch.setattr(validator.Validator, "code", code)
    monkeypatch.setattr(validator.Validator, "vouch", lambda *_: None)
    monkeypatch.setattr(wire, "time_of", time_of)
    monkeypatch.setattr(wire, "raw_block", raw_block)
    monkeypatch.setattr(wire, "fetch", lambda base, name, **_: files[name])

    def run(*, published=None, slow=False):
        boards = {}
        for offset in range(OPEN_DAYS):
            day = str(at(state.now).date() - dt.timedelta(days=offset))
            if day < str(validator.FIRST_DAY):
                continue
            board = Board(day, Block(100 + offset, 1, "0x"), state.boards.get(day, []))
            board.save(folder / "boards" / f"{day}.json")
            boards[day] = {"digest": board.digest, "contracts": len(board.tasks)}
        purchases = state.chain if published is None else published
        book = dict(boards=boards, orders=[{k: o[k] for k in ("block", "alpha", "contract")} for o in purchases],
                    last_round=at(state.now).isoformat(), verdicts=state.verdicts, judged=state.judged)
        (folder / "verdicts" / "one.json").write_text(json.dumps(book))
        output = []
        ok = asyncio.run(audit.audit(chain, 2, "test", cache, str(folder), slow, lambda _: None, output.append))
        return ok, "\n".join(output)

    state.run = run
    return state


@pytest.mark.parametrize("address", [BOUGHT, PROXY])
@pytest.mark.parametrize("age", [0, OPEN_DAYS * DAY, 26 * DAY])
def test_an_order_is_repeated_after_the_contract_closes(receipt, address, age):
    receipt.chain = [order(address)]
    receipt.now += age
    good, text = receipt.run()
    assert good and "exact, 0.08 points" in text and "3 same, 0 differ" in text, text
    assert receipt.calls == [(address, at(ORDER).timestamp())]


def test_an_order_still_counts_on_the_last_morning_before_it_closes(receipt):
    receipt.judged[receipt.row["digest"]] = ORDER + OPEN_DAYS * DAY - 1
    receipt.now = ORDER + OPEN_DAYS * DAY + 10
    good, text = receipt.run()
    assert good and "3 same" in text, text


def test_a_board_opened_later_cannot_replace_the_price_of_the_order(receipt):
    receipt.now += 26 * DAY
    receipt.boards[str(at(receipt.now).date())] = [Task(BOUGHT, BOUGHT, 4, 20, 20, "0.8.25", 50, program="later")]
    good, text = receipt.run()
    assert good and "exact, 0.08 points" in text, text
    assert receipt.code_blocks == [2]


def test_all_order_batches_are_read_before_an_answer_is_priced(receipt):
    other = [order(f"0x{i:040x}", alpha=100.0) for i in range(1, 2 * OPENINGS + 2)]
    receipt.chain = [*other, order(PROXY)]
    good, text = receipt.run()
    assert good and len(receipt.calls) == len(receipt.chain), text
    assert "3 same" in text


@pytest.mark.parametrize("error, reason", [(NothingToSolve(PUBLIC), "public by now"), (RuntimeError("busy"), "did not answer")])
def test_old_order_with_inconclusive_evidence_is_named(receipt, error, reason):
    receipt.now += 26 * DAY
    receipt.unavailable = error
    good, text = receipt.run()
    assert good and "1 not repeated" in text and reason in text, text
    assert 1 <= len(receipt.calls) <= audit.TRIES


def test_a_source_that_came_out_since_leaves_the_weights_alone(receipt):
    """December 30, 2026: we put an ordered contract on Sourcify, and the audit said that our weights differ."""
    receipt.unavailable = NothingToSolve(PUBLIC)
    good, text = receipt.run()
    assert good and "exact, 0.08 points, public by now" in text and "2 same, 0 differ, 1 not repeated" in text, text
    assert "source is public by now: 1" in text and "compiled their answers again" in text, text


def test_a_public_source_does_not_hide_a_wrong_award(receipt):
    receipt.unavailable, receipt.row["points"] = NothingToSolve(PUBLIC), 0.5
    good, text = receipt.run()
    assert not good and "1 differ" in text and "points 0.5 instead of" in text, text


@pytest.mark.parametrize("field, value", [("block", PROMISE + 1), ("contract", OTHER), ("share", 0.0), ("points", 0.0757)])
def test_a_published_receipt_must_match_its_promise_and_award(receipt, field, value):
    assert receipt.row[field] != value
    receipt.row[field] = value
    good, text = receipt.run()
    assert not good and "1 differ" in text and field in text, text


def test_an_extra_copy_of_an_order_is_not_on_chain(receipt):
    good, text = receipt.run(published=receipt.chain * 2)
    assert not good and "orders on the chain: 1, we published 2" in text, text


def test_replay_does_not_replace_a_validators_books(receipt):
    receipt.cache.mkdir()
    original = receipt.cache / "books.json"
    original.write_text("a validator's ledger")
    assert receipt.run()[0]
    assert original.read_text() == "a validator's ledger"


def test_replay_uses_one_finalized_head_and_its_members(receipt):
    assert receipt.run()[0]
    assert receipt.heads == 1 and receipt.graphs == [receipt.now]


@pytest.mark.parametrize("age, sent", [(2 * DAY, 0), (audit.LOCKED + 1, None)])
def test_an_ancient_weight_row_cannot_hide_a_payment(age, sent):
    ledger = Ledger({BOUGHT: 2})
    ledger.settle(Entry(PROMISE, "worker", 0, BOUGHT, "file"), 1.0)
    now = PROMISE + age
    status, _ = audit.compare_weights(ledger, {"owner": 0, "worker": 1}, "owner", now, now if sent is None else sent, {0: 1.0})
    assert status == "differs"


def test_replaying_old_work_does_not_extend_the_order(receipt):
    receipt.now += 26 * DAY
    receipt.judged[receipt.row["digest"]] = ORDER + OPEN_DAYS * DAY
    good, text = receipt.run()
    assert not good and "not on a board" in text and not receipt.code_blocks


def test_a_missing_archive_block_is_reported_without_inventing_a_payment(receipt):
    receipt.now += 26 * DAY
    receipt.missing.add(ORDER)
    good, text = receipt.run()
    assert good and "archive" in text and "2 not repeated" in text and not receipt.code_blocks, text


def test_an_absent_order_with_readable_history_is_a_real_difference(receipt):
    receipt.now += 26 * DAY
    receipt.chain.clear()
    good, text = receipt.run(published=[order(BOUGHT)])
    assert not good and "2 differ" in text and "archive" not in text, text


def test_duplicate_burns_are_counted_separately_even_when_their_amounts_are_equal(receipt):
    receipt.now += 26 * DAY
    receipt.chain *= 2
    receipt.row["points"] = round(points(PRICE * 2), 4)
    good, text = receipt.run()
    assert good and "orders on the chain: 2, we published 2" in text, text
    assert not receipt.run(published=receipt.chain[:1])[0]


def test_an_unjudged_row_must_name_the_right_contract_too(receipt):
    receipt.row.update(contract=OTHER, score=None, exact=None, share=None, points=0, why="waits")
    good, text = receipt.run()
    assert not good and "1 differ" in text, text


def test_an_order_may_be_retried_without_repricing_partial_results(receipt):
    receipt.chain = [order(PROXY)]
    attempts = 0
    lookup = validator.look_up

    def once(address, moment):
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            raise RuntimeError("try another reader")
        return lookup(address, moment)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(validator, "look_up", once)
        good, text = receipt.run()
    assert good and "3 same" in text and attempts == 2, text


def test_small_weights_are_compared_in_the_units_sent_to_the_chain():
    from bittensor.intents.weights import normalize

    members = {"owner": 0, "worker": 1}
    ledger = Ledger({BOUGHT: 0.025})
    ledger.settle(Entry(PROMISE, "worker", 0, BOUGHT, "file"), 1.0)
    now = PROMISE + 2 * DAY
    uids, values = normalize([0, 1], [1 - 0.025 / FLOOR, 0.025 / FLOOR])
    row = {u: n / sum(values) for u, n in zip(uids, values)}
    assert audit.compare_weights(ledger, members, "owner", now, now, row)[0] == "same"
    assert audit.compare_weights(ledger, members, "owner", now, now, {0: 1.0})[0] == "differs"


def test_an_unobserved_recent_payment_is_named_as_such():
    ledger = Ledger({BOUGHT: 5.0})
    ledger.settle(Entry(PROMISE, "worker", 0, BOUGHT, "file"), 1.0)
    now = PROMISE + SEED_DELAY
    word, note = audit.compare_weights(ledger, {"owner": 0, "worker": 1}, "owner", now, now, {0: 1.0})
    assert word == "same" and "1 of the last answers not in them yet" in note


def test_slow_scans_recent_blocks_and_replays_older_named_blocks(receipt):
    receipt.now += 26 * DAY
    good, text = receipt.run(slow=True)
    since = receipt.now - wire.FREE + 1
    assert good and "3 same" in text and f"before block {since:,}" in text, text
    assert len(receipt.calls) == 1


def test_a_real_order_reader_reports_a_discarded_event_without_making_up_an_amount(monkeypatch):
    async def raw_block(chain, number):
        return "block", [orders.wish(BOUGHT).encode()]

    async def query(what, block):
        raise orders.bt.ChainError("State discarded for requested block")

    monkeypatch.setattr(orders, "raw_block", raw_block)
    discarded = set()

    async def read():
        return [o async for o in orders.read(Record(query=query), 2, ORDER, ORDER, discarded=discarded)]

    assert asyncio.run(read()) == [] and discarded == {ORDER}


def test_the_name_on_the_board_must_match_the_publication_date(tmp_path):
    old = Board("2026-12-24", Block(2, 1, "0x"), [])
    wrong_day = "2026-12-25"
    old.save(tmp_path / "boards" / f"{wrong_day}.json")
    book = {"boards": {wrong_day: {"digest": old.digest}}}
    assert audit.load_boards(str(tmp_path), book, tmp_path, print)[2] == [wrong_day]


def test_an_answer_cannot_be_priced_from_an_order_placed_after_its_decision(receipt):
    receipt.now += 26 * DAY
    receipt.chain = [order(BOUGHT, block=JUDGED + 1)]
    good, text = receipt.run()
    assert not good and "not on a board" in text, text
