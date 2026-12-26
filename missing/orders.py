"""Buyers. Whoever needs the source of a contract buys the subnet's coin, burns it, and names the
contract in the same transaction. Without --wallet it only prints a quote.

Any contract can be named that has no public source and whose code names its Solidity compiler. It is open for 14 days,
at the state it had when the order was made, and is worth what buyers burned for it. An order is public. Payment is final
even if nobody answers. An order that opens a new contract makes every validator look it up, so it needs LEAST coins."""
from __future__ import annotations

import argparse
import asyncio
import math
import os
import re
import shlex
import time

import bittensor as bt
import httpx

from . import results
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
                         "or add --fit. Check the next price before ordering again.")
    return room


async def run(args, program: str, status: results.Status | None) -> None:
    async with bt.Subtensor(args.network) as chain:
        room = await fits(chain, args.netuid)
        print(f"The pool of subnet {args.netuid} takes {room:g} TAO in one order.")
        if args.tao is None:
            print("Nothing was bought.")
            return
        tao = fit(args.tao, room, args.fit)
        if tao < 1e-9:
            raise SystemExit("the pool cannot take an order of even one rao of TAO")
        rao = (await chain.prices.quote_stake(args.netuid, tao)).alpha.rao
        if type(rao) is not int or rao <= 0:
            raise SystemExit("no positive quote for that much TAO")
        alpha = rao / 1e9
        small = alpha < LEAST
        coins = f"{alpha:.9f}".rstrip("0").rstrip(".") if small else f"{alpha:.2f}"
        print(f"At this quote {tao:g} TAO would buy and burn {coins} coins.")
        if status:
            best = status.best["score"] if status.best else 0
            extra = points(alpha) * (1 - best)
            print(f"This adds up to {extra:.2f} points for new work, at most {extra / FLOOR:.3%} of a week's miner weights.")
        if small:
            print(f"Less than {LEAST:g} coins counts only if {program} is open already.")
            if args.wallet and not args.top_up:
                raise SystemExit("this quote cannot open a contract. Use --top-up only after checking that it is open.")
        print("Orders are public. Prices and answers can change. There is no refund, even if nobody solves it.")
        if not args.wallet:
            invite = bool(status and not status.waiting and (not small or args.top_up))
            print("Nothing was bought." + (" Add --wallet NAME to order." if invite else ""))
            return
        # The price lookup can take time. Recheck the report's age before opening a wallet.
        if not status or status.waiting:
            raise SystemExit("status unknown or pending. No order sent.")
        try:
            status.check_time()
        except results.Unavailable as problem:
            raise SystemExit(f"status unknown. {problem}") from None
        wallet = bt.Wallet(name=args.wallet, path=os.path.expanduser(args.wallet_path))
        result = await place(chain, args.netuid, wallet, program if small else args.contract, tao)
        if not result.success:
            raise SystemExit(f"refused: {result.message}")
        print("ordered")


def main() -> None:
    parser = argparse.ArgumentParser(prog="missing.orders", description=__doc__, allow_abbrev=False)
    parser.add_argument("contract")
    parser.add_argument("tao", type=float, nargs="?", help="without it: only say what can be ordered")
    parser.add_argument("--netuid", type=int, required=True)
    parser.add_argument("--network", default="test")
    parser.add_argument("--published", metavar="URL", help="validator's verdicts for this network and subnet")
    parser.add_argument("--top-up", action="store_true", help="accept a quote below five coins for a contract you checked is open")
    parser.add_argument("--wallet", help="pays for the order; without it nothing is bought")
    parser.add_argument("--wallet-path", default="~/.bittensor/wallets")
    parser.add_argument("--fit", action="store_true", help="order less when the pool cannot take that much")
    args = parser.parse_args()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.contract):
        raise SystemExit("the contract must be an address")
    if args.tao is not None and (not math.isfinite(args.tao) or args.tao < 1e-9):
        raise SystemExit("give a finite TAO amount of at least one rao (0.000000001)")
    try:
        task, _ = look_up(args.contract.lower(), time.time() - FINAL)
    except NothingToSolve as problem:
        raise SystemExit(f"nothing to order: {problem}") from None
    except (RuntimeError, ValueError, OSError, httpx.HTTPError):
        raise SystemExit("could not check the contract. No order sent. Try again later.") from None
    program = task.address.lower()
    print(f"{args.contract} leads to {task.size:,} bytes made by solc {task.solc}, no public source found"
          + (f". It is a proxy, the program is {program}" if program != args.contract.lower() else "."))
    try:
        status = results.find(program, args.published, args.network, args.netuid, fresh=True)
    except results.Unavailable as problem:
        if args.wallet and args.tao is not None:
            raise SystemExit(f"status unknown. {problem}. No order sent.") from None
        status = None
        print(f"Answer status unknown. {problem}. Price only.")
    if status:
        print(f"Validator's last round {status.when.isoformat()}")
        if status.best:
            read = f"uv run missing read {program} --from-miner"
            if args.published:
                read += f" --published {shlex.quote(args.published)} --network {shlex.quote(args.network)} --netuid {args.netuid}"
            if status.best["score"] == 1:
                raise SystemExit(f"nothing to order. Already solved. To contact the miner's server, run {read}")
            print(f"An answer earned {status.best['score']:.1%}. To contact the miner's server, run {read}")
        if status.waiting:
            if args.wallet and args.tao is not None:
                raise SystemExit("answer pending. Wait for the next verdict before ordering.")
            print("An answer is waiting for a verdict. Price only.")
    try:
        asyncio.run(run(args, program, status))
    except (bt.ChainError, httpx.HTTPError, OSError):
        # A failed connection may be after the transaction reached the chain.
        if args.wallet and args.tao is not None:
            raise SystemExit("chain connection failed. Check whether the order was included before trying again.") from None
        raise SystemExit("could not read a price. Nothing was bought.") from None


if __name__ == "__main__":
    main()
