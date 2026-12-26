"""Buyers. Whoever needs the source of a contract buys the subnet's coin, burns it, and names the
contract in the same transaction. The money goes to nobody: it lifts the coin that pays the miners.

Any contract can be named that has no public source and whose code names its Solidity compiler. It is open for 14 days,
at the state it had when the order was made, and is worth what buyers burned for it. Who orders from himself gets half
back at most. An order that opens a new contract makes every validator look it up, so it needs LEAST coins."""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import time

import bittensor as bt
import httpx

from .board import NothingToSolve, look_up
from .fees import choose
from .ledger import FLOOR, points
from .wire import block_at, made_at, patient, raw_block

LEAST = 5.0  # coins; a smaller order counts only for a contract that is open already
TOLERANCE = 0.05  # the SDK lets the price move so far, then the chain refuses the whole order
FINAL = 1200  # seconds after which an Ethereum block is certainly final
_WISH = re.compile(rb"ms1:want:(0x[0-9a-f]{40})")


def wish(contract: str) -> str:
    return f"ms1:want:{contract.lower()}"


async def read(chain, netuid: int, first: int, last: int, *, discarded: set[int] | None = None):
    """Every burn on this subnet in these blocks that names a contract. The wish is looked for in the plain
    bytes of the block, which every node keeps; the amount is then read from that block's events."""
    for start in range(first, last + 1, 20):
        numbers = range(start, min(start + 20, last + 1))
        for number, (_, texts) in zip(numbers, await asyncio.gather(*(raw_block(chain, n) for n in numbers))):
            wishes = {i: found[1].decode() for i, text in enumerate(texts) if (found := _WISH.search(text))}
            if not wishes:
                continue
            try:
                events = await patient(lambda: chain.query(bt.storage.System.Events, block=number))
            except bt.ChainError as problem:  # the SDK has asked its archive nodes too
                if "discarded" not in str(problem).lower():
                    raise  # the node has a bad moment; whoever skipped an order now would pay less than the others
                if discarded is not None:
                    discarded.add(number)
                else:
                    print(f"block {number}: an order is too old to be read ({str(problem)[:60]})")
                continue
            for event in events:
                if event["event_id"] == "AddStakeBurn" and event["attributes"]["netuid"] == netuid \
                        and event["extrinsic_idx"] in wishes:
                    yield {"contract": wishes[event["extrinsic_idx"]], "alpha": event["attributes"]["alpha"] / 1e9,
                           "block": number, "time": made_at(texts)}


def coin_price(network: str, netuid: int, seed: str, start: int, end: int) -> float:
    """What the subnet's coin cost, in TAO, at one drawn block between two moments; 0 before it had a price."""
    async def read() -> float:
        async with bt.Subtensor(network) as chain:
            head = await chain.finalized_block()
            number = choose(seed, await block_at(chain, start, head), await block_at(chain, end, head), 1)[0]
            if number < await chain.query(bt.storage.SubtensorModule.NetworkRegisteredAt, [netuid]):
                return 0.0  # the chain would give the price of whoever had this number before
            return (await chain.prices.alpha_price(netuid, block=number))["tao_per_alpha"]
    return asyncio.run(read())


async def place(chain, netuid: int, wallet, contract: str, tao: float):
    owner = (await chain.subnets.metagraph(netuid)).owner_hotkey
    return await chain.execute(bt.Batch([
        bt.StakeBurn(netuid=netuid, amount_tao=tao, hotkey_ss58=owner), bt.Remark(wish(contract))]), wallet)


async def fits(chain, netuid: int) -> float:
    """The most TAO that buys at once without moving the price by more than TOLERANCE. In a pool of T it moves with
    (1 + bought / T) squared, and the chain refuses the whole order beyond that."""
    pool = await chain.query(bt.storage.SubtensorModule.SubnetTAO, [netuid]) / 1e9
    return math.floor(pool * (math.sqrt(1 + TOLERANCE) - 1) * 0.99 * 1e6) / 1e6  # a little less: the price moves meanwhile


def fit(wanted: float, room: float, lower: bool) -> float:
    if wanted <= room:
        return wanted
    if not lower:
        raise SystemExit(f"{wanted:g} TAO would move the price by more than {TOLERANCE:.0%} and be refused. Order {room:g} or less, "
                         "or add --fit. For more, order again: each order makes the coin up to 5% dearer.")
    return room


async def run(args, program: str) -> None:
    async with bt.Subtensor(args.network) as chain:
        room = await fits(chain, args.netuid)
        print(f"The pool of subnet {args.netuid} takes {room:g} TAO in one order.")
        if args.tao is None:
            return
        tao = fit(args.tao, room, args.fit)
        alpha = (await chain.prices.quote_stake(args.netuid, tao)).alpha.rao / 1e9
        print(f"{tao:g} TAO buy and burn {alpha:.2f} coins. Whoever solves it first gets up to {points(alpha):.2f} points for that, "
              f"{points(alpha) / FLOOR:.2%} of the miners' pay for a week, which is half of what you burn.")
        contract = args.contract
        if alpha < LEAST:  # nobody will look up what stands behind a proxy then
            contract = program
            print(f"That is less than {LEAST:g} coins. It counts only if {program} is open already.")
        if args.wallet:
            result = await place(chain, args.netuid, bt.Wallet(name=args.wallet, path=os.path.expanduser(args.wallet_path)), contract, tao)
            print("ordered" if result.success else f"refused: {result.message}")
        else:
            print("Nothing was bought. Add --wallet NAME to order.")


def solved(contract: str) -> bool:
    """Whether our published verdicts name an exact answer. An order would then buy nothing."""
    from .audit import PUBLISHED, get  # audit reads orders, so it cannot stand at the top

    try:
        return any(v["contract"] == contract and v["exact"] and v["score"] == 1 for v in json.loads(get(PUBLISHED, "verdicts/one.json") or "{}")["verdicts"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(prog="missing.orders", description=__doc__)
    parser.add_argument("contract")
    parser.add_argument("tao", type=float, nargs="?", help="without it: only say what can be ordered")
    parser.add_argument("--netuid", type=int, required=True)
    parser.add_argument("--network", default="test")
    parser.add_argument("--wallet", help="pays for the order; without it nothing is bought")
    parser.add_argument("--wallet-path", default="~/.bittensor/wallets")
    parser.add_argument("--fit", action="store_true", help="order less when the pool cannot take that much")
    args = parser.parse_args()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.contract):
        raise SystemExit("the contract must be an address")
    try:
        task, _ = look_up(args.contract.lower(), time.time() - FINAL)
    except NothingToSolve as problem:
        raise SystemExit(f"nothing to order: {problem}") from None
    if solved(task.address):
        raise SystemExit(f"nothing to order: {task.address} is solved, the source is linked on https://nobosslab.github.io/missing-source-answers/live.html")
    print(f"{args.contract} can be ordered: {task.size:,} bytes made by solc {task.solc}, no public source"
          + (f". It is a proxy, the program is {task.address}" if task.address != args.contract.lower() else "."))
    asyncio.run(run(args, task.address))


if __name__ == "__main__":
    main()
