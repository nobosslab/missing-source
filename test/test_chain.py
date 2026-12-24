"""Settings that only the chain can prove. Reads the public test network, needs no key: uv run pytest -m chain"""
import asyncio

import bittensor as bt
import pytest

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
