"""What a buyer is told before he pays. The chain is pretended; test_chain.py reads the real pool."""
import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace as Thing

import pytest

from missing import orders
from missing.board import Block, NothingToSolve, Task

ROUTER, PROXY = "0x" + "11" * 20, "0x" + "22" * 20


@pytest.fixture
def buy(monkeypatch, capsys):
    """Runs the command against a pool with 1.3 TAO in which a coin costs 0.001 TAO, and gives back what it says."""
    sent = []

    class Chain:
        prices = subnets = property(lambda self: self)

        def __init__(self, network): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def query(self, what, params): return 1_300_000_000
        async def quote_stake(self, netuid, tao): return Thing(alpha=Thing(rao=int(tao * 1e12)))

    async def place(chain, netuid, wallet, contract, tao):
        sent.append((contract, tao))
        return Thing(success=True)

    def look_up(address, moment):
        if address == ROUTER:
            raise NothingToSolve("its source is public already")
        return Task(ROUTER, address, 0, 10, 2000, "0.8.25", 0.0), Block(1, 1, "0x")

    book = dict(last_round=datetime.now(timezone.utc).isoformat(), verdicts=[])
    monkeypatch.setattr("missing.audit.get", lambda *_: json.dumps(book).encode())
    for name, thing in dict(look_up=look_up, place=place).items():
        monkeypatch.setattr(orders, name, thing)
    monkeypatch.setattr(orders.bt, "Subtensor", Chain)
    monkeypatch.setattr(orders.bt, "Wallet", lambda **_: None)

    def buy(*words):
        monkeypatch.setattr("sys.argv", ["missing.orders", *words, "--netuid", "763"])
        orders.main()
        return capsys.readouterr().out, sent
    return buy


def test_the_pool_takes_what_moves_the_price_by_five_percent():
    async def pool(what, params):
        return 1_293_582_376
    room = asyncio.run(orders.fits(Thing(query=pool), 763))
    assert room == 0.031625 and (1 + room / 1.293582376) ** 2 < 1.05  # on December 24 an order of 0.03 passed and one of 0.05 did not


def test_too_large_an_order_is_refused_or_made_to_fit(buy):
    with pytest.raises(SystemExit, match="Order 0.031782 or less, or add --fit"):
        buy(PROXY, "0.05", "--wallet", "w")
    said, sent = buy(PROXY, "0.05", "--wallet", "w", "--fit")
    assert sent == [(PROXY, 0.031782)] and "31.78 coins" in said and "ordered" in said


def test_nothing_is_bought_without_a_wallet_or_for_a_contract_that_cannot_be_opened(buy):
    assert "takes 0.031782 TAO" in buy(PROXY)[0]
    said, sent = buy(PROXY, "0.01")
    assert "Nothing was bought" in said and not sent
    with pytest.raises(SystemExit, match="public already"):
        buy(ROUTER, "0.01", "--wallet", "w")
    assert not sent


def test_an_order_too_small_to_be_looked_up_names_the_program_itself(buy):
    said, sent = buy(PROXY, "0.004", "--wallet", "w", "--top-up")
    assert sent == [(ROUTER, 0.004)] and "only if" in said


def test_an_order_is_left_out_only_when_no_node_has_its_block(monkeypatch):
    wish = orders.wish(ROUTER).encode()

    async def raw_block(chain, number):
        return "0x", [bytes.fromhex("280402000b00000000000000"[:24]), wish]

    async def read(problem):
        async def query(what, block):
            raise problem
        return [order async for order in orders.read(Thing(query=query), 763, 1, 1)]

    monkeypatch.setattr(orders, "raw_block", raw_block)
    assert asyncio.run(read(orders.bt.ChainError("State discarded for 0x1"))) == []
    with pytest.raises(orders.bt.ChainError):
        asyncio.run(read(orders.bt.ChainError("Internal error")))
