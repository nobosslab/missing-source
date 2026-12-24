"""Settings that only the chain can prove. Reads the public test network, needs no key: uv run pytest -m chain"""
import asyncio
from datetime import date

import bittensor as bt
import pytest

from missing import fees, orders, wire

pytestmark = pytest.mark.chain
NETUID = 763


def ask(question):
    async def run():
        async with bt.Subtensor("test") as chain:
            return await question(chain)
    return asyncio.run(run())


def test_other_validators_weights_cannot_be_copied_in_time():
    """Weights go on chain locked and open by themselves a tempo later, so a copy is always old."""
    rules = ask(lambda chain: chain.subnets.subnet_hyperparameters(NETUID))
    assert rules["commit_reveal_weights_enabled"] is True and rules["commit_reveal_period"] >= 1


def test_the_subnet_stands_where_the_readme_says():
    seen = ask(lambda chain: chain.subnets.metagraph(NETUID))
    owner = next(n for n in seen.neurons if n.hotkey == seen.owner_hotkey)
    assert owner.uid == 0 and owner.block_at_registration == 8_721_850


def test_the_price_of_a_coin_on_the_main_network_is_read_the_same_way_twice():
    """Not our coin, we have none there. The rule for a mainnet board (missing/fees.py) reads it like this."""
    end = fees.midnight(date(2026, 12, 24))
    one, two = (orders.coin_price("finney", 114, "0xabc:fees", end - 86400, end) for _ in range(2))
    assert one == two == 0.016798952
    assert orders.coin_price("finney", 114, "0xabc:fees", end - 9 * 10**7, end - 9 * 10**7 + 86400) == 0  # before it began


def test_a_block_is_found_by_its_time():
    async def find(chain):
        head = await chain.finalized_block()
        return [await wire.block_at(chain, moment, head) for moment in (1_798_070_400, 1_798_070_401)]
    first, second = ask(find)
    assert first <= second <= first + 1


def test_the_first_order_is_read_with_its_time_and_the_pool_with_its_size():
    async def look(chain):
        found = [order async for order in orders.read(chain, NETUID, 8_732_080, 8_732_090)]
        return found, await orders.fits(chain, NETUID)
    found, room = ask(look)
    assert [(o["contract"], round(o["alpha"], 2), o["block"]) for o in found] == [("0xdfa8ead9129d2053f307e9370570a33118619ea0", 35.08, 8_732_086)]
    assert 1_798_070_400 < found[0]["time"] < 1_798_070_400 + 86_400 and room > 0.005
