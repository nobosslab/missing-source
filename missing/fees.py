"""What people burned to call a contract. From the board of December 26, 2026 on a contract is worth half of that at most.

Whoever puts a contract of his own on the board has to call it, and the base fee of every call is burned: nobody gets
it back, not even the one who builds the block. So whoever makes the calls himself pays more than he earns. What makes
that hold:

- A transaction counts for one address only, the one it was sent to, with all the gas it used. What a contract calls
  inside counts for nobody, so ten contracts called in one transaction are not paid ten times.
- A proxy lends its fees to one program only: the one it pointed to at the start of every day of the two weeks.
- The blocks of each day are drawn once, one from every hour, for all boards that look back at that day, and they are
  not the blocks that decide which contracts are listed. The simple way, to reckon from the board's own sample, pays
  the planter: each board draws anew, he waits for the one that lists him, and that is one that saw more calls than
  there were. With 400 calls in one day, half of that estimate is 1.16 times of what he burned (test/test_fees.py).
  Drawn once and apart, it is half on average, whatever he does and whichever board he waits for.
- The number that draws comes REST blocks after the last block it can draw, so nobody can pay fees in a block he knows
  to be drawn. Whoever makes the last blocks before midnight can leave some out to get another number. Only somebody
  who makes more than a third of all blocks could cover his loss that way.

Prices. TAO in ETH comes from the pool of wrapped TAO on Ethereum, read at drawn blocks, and the middle one of two weeks
counts: to move it, somebody must hold the pool at a wrong price for more than a week. The subnet's own coin is read
from Bittensor at a drawn block of each day. The middle price or the last one counts, whichever is higher, because only
a low price raises the pay. On a test network the coin has no price that means anything, so there the middle price of
the 143 subnet coins of the main network on December 24, 2026 stands in for it and does not change."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from .ledger import points

SINCE = date(2026, 12, 26)  # boards of earlier days keep the worth they had
PER_DAY = 24  # blocks drawn from each day
REST = 100  # blocks, 20 minutes: longer than anybody knows ahead who makes which block
PRICED = 8  # the pool is read at every eighth of the drawn blocks
POOL = "0x433a00819c771b33fa7223a5b3499b24fbcd1bbc"  # Uniswap, wTAO/WETH; its first slot holds the root of the price
TEST_COIN = 0.0039  # TAO


@dataclass
class Day:
    """What was burned in the 24 hours before the first block of this day."""
    day: str
    first: int  # that block; its random number drew the others
    burned: dict[str, int]  # called address -> wei, reckoned up from the drawn blocks
    tao_per_eth: list[float]
    coin: float | None  # TAO for one coin of the subnet; None on a test network, 0 before the coin had a price


def midnight(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def choose(seed: str, start: int, end: int, count: int) -> list[int]:
    """One block from each of `count` equal parts of start..end. Written out, because Python does not
    promise the same `random` in every version."""
    count = min(count, end - start)
    edges = [start + (end - start) * i // count for i in range(count + 1)]
    dice = [int.from_bytes(hashlib.sha256(f"{seed}:{i}".encode()).digest(), "big") for i in range(count)]
    return [a + d % (b - a) for a, b, d in zip(edges, edges[1:], dice)]


def read_day(reader, day: date, keep: Path | None = None, coin_price=None) -> Day:
    """The same for every validator and every board, so it is read once and kept."""
    file = keep / f"{day}.json" if keep else None
    if file and file.exists():
        return Day(**json.loads(file.read_text()))
    before, (first, dice) = reader.first_block(midnight(day - timedelta(days=1))), reader.first(midnight(day))
    seed = dice + ":fees"
    numbers = choose(seed, before.number - REST, first.number - REST, PER_DAY)

    def all_burned(one) -> Counter:
        burned: Counter = Counter()
        for block in one.pool.map(lambda number: _burned_in(*one.with_receipts(number)), numbers):
            burned.update(block)
        return burned

    # This is the limit of what a contract can bring, so two nodes must say the same. Whoever invents calls gains nothing then.
    burned = reader.agreed(f"what was burned until {day}", all_burned, state=False, large=True)
    held = reader.agreed(f"the price of TAO until {day}", lambda one: [
        _tao_per_eth(slot) for slot in one.state([("eth_getStorageAt", [POOL, "0x0", hex(number)]) for number in numbers[::PRICED]])])
    made = Day(str(day), first.number, {a: wei * (first.number - before.number) // len(numbers) for a, wei in sorted(burned.items())},
               held, coin_price(seed, before.timestamp, first.timestamp) if coin_price else None)
    if file:
        keep.mkdir(parents=True, exist_ok=True)
        part = file.with_suffix(".part")
        part.write_text(json.dumps(asdict(made)))
        part.replace(file)
    return made


def _burned_in(block: dict, receipts: list[dict]) -> Counter:
    """Base fee times gas used, for each address a transaction was sent to. Tips are left out: they can come back."""
    burned = Counter()
    for receipt in receipts:
        if receipt["to"]:
            burned[receipt["to"].lower()] += int(block["baseFeePerGas"], 16) * int(receipt["gasUsed"], 16)
    return burned


def _tao_per_eth(slot: str) -> float:
    root = int(slot, 16) % 2**160  # of the wei for one billionth of a TAO, times 2**96
    return round(10**9 * 2**192 / root**2, 6)


def prices(days: list[Day]) -> dict[str, float]:
    tao, coin = median(price for day in days for price in day.tao_per_eth), TEST_COIN
    if days[-1].coin is not None:
        coin = max(median([day.coin for day in days if day.coin] or [0]), days[-1].coin)
        if not coin:
            raise RuntimeError("the subnet's coin has no price yet")
    return {"tao_per_eth": round(tao, 6), "tao_per_coin": round(coin, 9)}


def most(wei: int, price: dict[str, float]) -> float:
    """The points that bring back half of what was burned."""
    return points(wei / 1e18 * price["tao_per_eth"] / price["tao_per_coin"])
