"""The validator: read the notes, fetch the answers, judge them in order, set the weights.

Everything it needs to know after a restart is in one file, written after each step."""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

import bittensor as bt
from eth_utils import to_checksum_address

from . import orders, wire
from .behaviour import Call
from .board import Board, build_board
from .chain import code_at, old
from .ledger import Entry, Ledger, Payment, points
from .score import BEHAVIOUR, Verdict, judge

SEED_DELAY = 25  # the questions come from a block this much younger than the commitment
NEW_PER_MINER = 10  # answers judged per miner and round; the rest wait
WAITS = [25, 75, 150, 300, 600]  # blocks until the next try when the check itself failed; after the last one the answer gets 0
STRIKES = 5  # useless answers in a row, after which a miner waits a day
DAY = 7200
OPEN_DAYS = 14
FIRST_DAY = datetime.date(2026, 12, 23)  # the subnet opened (763 on the test network); no board is older
MAX_STEPS = 500  # lists read back per miner


class Books:
    """What this validator remembers."""

    def __init__(self, folder: Path):
        self.file = folder / "books.json"
        self.ledger = Ledger()
        self.entries: dict[str, Entry] = {}
        self.notes: dict[str, list[str]] = {}  # hotkey -> [digest of its list, where its files are]
        self.strikes: dict[str, list[int]] = {}  # hotkey -> [useless answers in a row, block it waits for]
        self.trouble: dict[str, list[int]] = {}  # digest -> [failed checks, block to wait for]
        self.verdicts: list[dict] = []
        self.orders: list[dict] = []
        self.read_to = 0  # last block searched for orders
        if self.file.exists():
            kept = json.loads(self.file.read_text())
            self.ledger = Ledger(kept["worth"], kept["best"], [Payment(**p) for p in kept["payments"]], set(kept["settled"]))
            self.entries = {e["digest"] + e["hotkey"]: Entry(**e) for e in kept["entries"]}
            for name in ("notes", "strikes", "trouble", "verdicts", "orders", "read_to"):
                setattr(self, name, kept.get(name, getattr(self, name)))

    def save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        part.write_text(json.dumps({
            "worth": self.ledger.worth, "best": self.ledger.best, "payments": [asdict(p) for p in self.ledger.payments],
            "settled": sorted(self.ledger.settled), "entries": [asdict(e) for e in self.entries.values()],
            "notes": self.notes, "strikes": self.strikes, "trouble": self.trouble, "verdicts": self.verdicts[-5000:],
            "orders": self.orders, "read_to": self.read_to,
        }))
        os.replace(part, self.file)


class Validator:
    def __init__(self, netuid: int, network: str, wallet, folder: Path, *, local: bool = False, board: Board | None = None,
                 offline_state: bool = False, say=print):
        self.netuid, self.network, self.wallet, self.folder, self.local = netuid, network, wallet, Path(folder), local
        self.books, self.fixed_board, self.offline_state, self.say = Books(self.folder), board, offline_state, say
        self.tasks: dict[str, tuple] = {}
        # Only on the main network the coin has a price that means anything (fees.py).
        self.coin_price = partial(orders.coin_price, network, netuid) if network == "finney" else None

    def boards(self) -> list[Board]:
        """Each day's board is made once; those of the last two weeks stay open. A validator that starts late makes the
        ones it missed, back to the subnet's first day, so that every validator has the same open contracts."""
        if self.fixed_board:
            return [self.fixed_board]
        today = datetime.datetime.now(datetime.timezone.utc).date()
        folder = self.folder / "boards"
        folder.mkdir(parents=True, exist_ok=True)
        days = [today - datetime.timedelta(days=n) for n in range(OPEN_DAYS)]
        days = [day for day in days if day >= FIRST_DAY]
        for day in days:  # today first: its board is the one that matters most
            if not (folder / f"{day}.json").exists():
                self.say(f"making the board of {day}")
                build_board(day, keep=self.folder / "fees", coin_price=self.coin_price).save(folder / f"{day}.json")
        return [Board.load(folder / f"{day}.json") for day in reversed(days)]

    def open_tasks(self) -> None:
        for board in self.boards():
            for task in board.tasks:
                contract = task.address.lower()
                # The first board that shows a contract fixes its price and its state for good.
                if contract not in self.tasks:
                    self.tasks[contract] = (task, board.block)
                    self.books.ledger.open_contract(contract, task.worth)
        for order in self.books.orders:
            if order["contract"] in self.tasks and not order.get("counted"):
                self.books.ledger.worth[order["contract"]] += points(order["alpha"])
                order["counted"] = True

    async def read_notes(self, chain, found: dict[str, tuple[str, int]]) -> None:
        """`found` is hotkey -> (text, block of the commitment). Each list names the one before it, so a validator
        that starts today walks back and dates every answer by the first block that held its promise."""
        for hotkey, (text, block) in sorted(found.items()):
            note = wire.Note.parse(text)
            if not note or self.books.notes.get(hotkey) == [note.digest, note.base]:
                continue
            known = self.books.notes.get(hotkey, [None])[0]
            step, dated = (block, note.digest), {}
            try:
                for _ in range(MAX_STEPS):
                    rows, before = wire.read_list(await asyncio.to_thread(wire.fetch, note.base, step[1], local=self.local), hotkey)
                    for place, (address, name) in enumerate(rows):
                        dated[name] = Entry(step[0], hotkey, place, address, name)
                    if not before or before[1] == known or before[0] >= step[0]:
                        break
                    if not wire.promised_in((await wire.raw_block(chain, before[0]))[1], hotkey, before[1]):
                        break  # a date without a promise on chain counts for nothing
                    step = before
            except (wire.Unreachable, ValueError) as problem:
                self.say(f"{hotkey[:8]} list {step[1][:8]}: {problem}")
                if not dated:
                    continue  # not published yet; it is asked for again next time
            for entry in dated.values():
                self.books.entries.setdefault(entry.digest + hotkey, entry)
            self.books.notes[hotkey] = [note.digest, note.base]

    def due(self, now: int) -> list[Entry]:
        waiting = [e for e in self.books.entries.values() if e.contract in self.tasks and e.block + SEED_DELAY <= now
                   and e.digest not in self.books.ledger.settled and self.books.ledger.best.get(e.contract, 0) < 1]
        taken: dict[str, int] = {}
        chosen = []
        for entry in sorted(waiting):
            taken[entry.hotkey] = taken.get(entry.hotkey, 0) + 1
            count, until = self.books.strikes.get(entry.hotkey, (0, 0))
            if taken[entry.hotkey] <= NEW_PER_MINER and (count < STRIKES or now >= until):
                chosen.append(entry)
        return chosen

    def code(self, address: str, block: int) -> bytes:
        """The chain's own copy is asked for once per contract."""
        file = self.folder / "code" / f"{address.lower()}.hex"
        if not file.exists():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(code_at(address, block, archive=True).hex())
        return bytes.fromhex(file.read_text())

    def judge_entry(self, entry: Entry, seed: str, now: int) -> bool:
        """False when this machine could not check: later answers for the same contract must wait then."""
        task, block = self.tasks[entry.contract]
        base, started = self.books.notes[entry.hotkey][1], time.time()
        try:
            answer = json.loads(wire.fetch(base, entry.digest, local=self.local))
        except (wire.Unreachable, ValueError) as problem:
            self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: {problem}")
            return True
        if not isinstance(answer, dict) or str(answer.get("address")).lower() != entry.contract:
            self.books.ledger.settled.add(entry.digest)
            return True
        best = self.books.ledger.best.get(entry.contract, 0.0)
        header = None  # without it only an exact answer counts, and nothing else could still beat the best one
        try:
            if best < BEHAVIOUR:
                header = old("eth_getBlockByNumber", hex(block.number), False)
            calls = [Call(to_checksum_address(c["caller"]), bytes.fromhex(c["input"][2:]), int(c["value"])) for c in task.calls]
            verdict = judge(answer, self.code(task.address, block.number), at=task.at, block=header, seed=seed, calls=calls,
                            state=self.folder / "state" / f"{entry.contract}.json", offline=self.offline_state)
        except Exception as problem:  # a node that is down, or an answer made to break the check: nobody else may suffer
            tried = self.books.trouble.get(entry.digest, [0, 0])[0]
            self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: could not be checked ({str(problem)[:120]})")
            if tried < len(WAITS):
                self.books.trouble[entry.digest] = [tried + 1, now + WAITS[tried]]
                self.books.save()
                return False
            verdict = Verdict(0.0, why=f"could not be checked {tried + 1} times")
        self.books.trouble.pop(entry.digest, None)
        points = self.books.ledger.settle(entry, verdict.score)
        count, _ = self.books.strikes.get(entry.hotkey, (0, 0))
        self.books.strikes[entry.hotkey] = [0, 0] if verdict.score else [count + 1, now + DAY]
        self.books.verdicts.append({
            "contract": entry.contract, "hotkey": entry.hotkey, "block": entry.block, "digest": entry.digest, "seed": seed,
            "points": round(points, 4), "seconds": round(time.time() - started, 1), **verdict.as_dict()})
        self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: {verdict.score:.3f} ({verdict.why.splitlines()[0][:90]}) "
                 f"-> {points:.2f} points")
        self.books.save()
        return True

    async def round(self, chain) -> dict[int, float]:
        """One pass. Reads only finalised blocks, so two validators see the same history."""
        now = await chain.finalized_block()
        members = {n.hotkey: n for n in (await chain.subnets.metagraph(self.netuid)).neurons}
        notes = await asyncio.gather(*(
            chain.identity.channel_commitment(netuid=self.netuid, hotkey_ss58=hotkey, block=now, **wire.CHANNEL)
            for hotkey in members))
        start = max(self.books.read_to + 1, now - DAY + 1)
        async for order in orders.read(chain, self.netuid, start, now):
            self.books.orders.append(order)
            self.say(f"order for {order['contract'][:10]}: {order['alpha']:.2f} alpha burned")
        self.books.read_to = now
        await asyncio.to_thread(self.open_tasks)
        await self.read_notes(chain, {h: (n.data, n.block) for h, n in zip(members, notes) if n})
        held = set()  # contracts whose earliest answer could not be checked yet; later answers may not overtake it
        for entry in self.due(now):
            if self.books.ledger.best.get(entry.contract, 0) >= 1 or entry.contract in held:
                continue  # solved a moment ago by an earlier answer, or waiting for one
            seed = ""
            if self.books.trouble.get(entry.digest, [0, 0])[1] <= now:
                seed, _ = await wire.raw_block(chain, entry.block + SEED_DELAY)
            if not seed or not await asyncio.to_thread(self.judge_entry, entry, seed, now):
                held.add(entry.contract)
        shares, unearned = self.books.ledger.weights(now, set(members))
        owner = (await chain.subnets.metagraph(self.netuid)).owner_hotkey
        weights = {members[h].uid: share for h, share in shares.items() if h != owner}
        # What nobody earned goes to the owner's uid, where the chain burns it.
        weights[members[owner].uid] = max(0.0, 1.0 - sum(weights.values()))
        self.books.save()
        return weights

    async def run(self, every: float = 120.0, rounds: int | None = None, dry: bool = False) -> None:
        """Forever: a lost connection ends one session, not the validator. With `rounds` an error is raised."""
        while True:
            try:
                return await self.session(every, rounds, dry)
            except Exception as problem:
                if rounds is not None:
                    raise
                self.say(f"starting again in {every:.0f} seconds after {type(problem).__name__}: {str(problem)[:200]}")
                await asyncio.sleep(every)

    async def session(self, every: float, rounds: int | None, dry: bool) -> None:
        async with bt.Subtensor(self.network) as chain:
            sent, block_sent = None, 0
            while rounds is None or rounds > 0:
                weights = await self.round(chain)
                now = await chain.block()
                if dry:
                    self.say(f"block {now}: weights would be {weights}")
                elif weights != sent or now - block_sent > 1000:
                    try:
                        result = await chain.execute(bt.SetWeights(netuid=self.netuid, weights=weights), self.wallet)
                    except Exception as problem:  # after a restart the chain may still hold the last weights back
                        if "rate limit" not in str(problem):
                            raise
                        self.say(f"block {now}: weights wait, {str(problem)[:160]}")
                    else:
                        self.say(f"block {now}: weights " + ", ".join(f"{u}: {w:.3f}" for u, w in sorted(weights.items()))
                                 + (" sent" if result.success else f" refused: {result.message}"))
                        if result.success:
                            sent, block_sent = weights, now
                rounds = None if rounds is None else rounds - 1
                if rounds != 0:
                    await asyncio.sleep(every)


def main() -> None:
    parser = argparse.ArgumentParser(prog="missing.validator", description=__doc__)
    parser.add_argument("--netuid", type=int, required=True)
    parser.add_argument("--network", default="test")
    parser.add_argument("--wallet", default="default")
    parser.add_argument("--hotkey", default="default")
    parser.add_argument("--wallet-path", default="~/.bittensor/wallets")
    parser.add_argument("--data", type=Path, default=Path("data/validator"))
    parser.add_argument("--board", type=Path, help="use this board instead of today's (for tests)")
    parser.add_argument("--every", type=float, default=120.0, help="seconds between rounds")
    parser.add_argument("--rounds", type=int, help="stop after so many rounds")
    parser.add_argument("--dry", action="store_true", help="judge and count, but set no weights")
    parser.add_argument("--local", action="store_true", help="allow answers from this machine (private chain only)")
    args = parser.parse_args()
    wallet = bt.Wallet(name=args.wallet, hotkey=args.hotkey, path=os.path.expanduser(args.wallet_path))
    validator = Validator(args.netuid, args.network, wallet, args.data, local=args.local,
                          board=Board.load(args.board) if args.board else None,
                          say=lambda text: print(time.strftime("%H:%M:%S", time.gmtime()), text, flush=True))
    asyncio.run(validator.run(args.every, args.rounds, args.dry))


if __name__ == "__main__":
    main()
