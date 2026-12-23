"""Buyers. Whoever needs the source of a contract buys the subnet's coin, burns it, and names the
contract in the same transaction. The money goes to nobody: it lifts the coin that pays the miners."""
from __future__ import annotations

import argparse
import asyncio
import os
import re

import bittensor as bt

from .ledger import FLOOR

MINERS_WEEK = 0.41 * 7200 * 7  # alpha paid to miners in a week at the default split
RETURN = 0.5  # an order comes back to miners at half its cost at most, so ordering from yourself loses money
_WISH = re.compile(rb"ms1:want:(0x[0-9a-f]{40})")


def points(alpha: float) -> float:
    return RETURN * alpha * FLOOR / MINERS_WEEK


def wish(contract: str) -> str:
    return f"ms1:want:{contract.lower()}"


async def _extrinsics(chain, number: int) -> list[bytes]:
    node = chain._substrate.raw  # the SDK has no public way to get a block's plain bytes; its version is pinned
    block = await node.rpc_request("chain_getBlock", [await node.rpc_request("chain_getBlockHash", [number])])
    return [bytes.fromhex(text[2:]) for text in block["block"]["extrinsics"]]


async def read(chain, netuid: int, first: int, last: int):
    """Every burn on this subnet in these blocks that names a contract. The wish is looked for in the plain
    bytes of the block, which every node keeps; the amount is then read from that block's events."""
    for start in range(first, last + 1, 20):
        numbers = range(start, min(start + 20, last + 1))
        for number, texts in zip(numbers, await asyncio.gather(*(_extrinsics(chain, n) for n in numbers))):
            wishes = {i: found[1].decode() for i, text in enumerate(texts) if (found := _WISH.search(text))}
            if not wishes:
                continue
            try:
                events = await chain.query(bt.storage.System.Events, block=number)
            except bt.ChainError as problem:  # the SDK has asked its archive nodes too
                print(f"block {number}: an order is too old to be read ({str(problem)[:60]})")
                continue
            for event in events:
                if event["event_id"] == "AddStakeBurn" and event["attributes"]["netuid"] == netuid \
                        and event["extrinsic_idx"] in wishes:
                    yield {"contract": wishes[event["extrinsic_idx"]], "alpha": event["attributes"]["alpha"] / 1e9,
                           "block": number}


async def place(network: str, netuid: int, wallet, contract: str, tao: float):
    async with bt.Subtensor(network) as chain:
        owner = (await chain.subnets.metagraph(netuid)).owner_hotkey
        return await chain.execute(bt.Batch([
            bt.StakeBurn(netuid=netuid, amount_tao=tao, hotkey_ss58=owner), bt.Remark(wish(contract))]), wallet)


def main() -> None:
    parser = argparse.ArgumentParser(prog="missing.orders", description=__doc__)
    parser.add_argument("contract")
    parser.add_argument("tao", type=float)
    parser.add_argument("--netuid", type=int, required=True)
    parser.add_argument("--network", default="test")
    parser.add_argument("--wallet", default="default")
    parser.add_argument("--wallet-path", default="~/.bittensor/wallets")
    args = parser.parse_args()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.contract):
        raise SystemExit("the contract must be an address")
    wallet = bt.Wallet(name=args.wallet, path=os.path.expanduser(args.wallet_path))
    result = asyncio.run(place(args.network, args.netuid, wallet, args.contract, args.tao))
    print("ordered" if result.success else f"refused: {result.message}")


if __name__ == "__main__":
    main()
