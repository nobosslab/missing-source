"""The validator: read the notes, fetch the answers, judge them, pay in the order of the promises, set the weights.

Judging has two parts, so that nobody can hold up the others:

- The look: fetch and compile, about a second. It tells what is exact and what is useless. Miners take turns, the one who
  used the least time today is next, and all who were never paid share NEWCOMERS seconds of a round.
- The long check, for what is neither: both programs are run, which takes minutes. It has the time between two rounds,
  one answer after the other, in a process that is stopped after LONGEST seconds.

The answers for one contract stand in a line, the oldest promise first, and are settled in that order, whichever was
checked first. An answer that waits for its long check keeps its place. An exact one behind it does not wait for its money:
the weights pay it at once as if the one in front were worth nothing, and correct that when they know better.

Everything it needs to know after a restart is in one file, written after each step."""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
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
from .score import BEHAVIOUR, OTHER, Verdict, judge, judge_apart

SEED_DELAY = 25  # the questions come from a block this much younger than the commitment
PROVEN, NEWCOMERS = 300, 120  # seconds of a round for looks: at answers of miners who were paid before, of all others
LOOKS = 600  # seconds of looks a day in which a miner's new answers hold their place; what comes later may be overtaken
CHECKS = 10  # answers of one miner that hold their place while they wait for the long check
LONGEST = 1800  # seconds for a long check. The longest honest one took 25 minutes, nearly all of it waiting for Ethereum nodes
WALK = 60  # seconds a round waits for the miners' lists; a slower one is read on meanwhile
WAITS = [25, 75, 150, 300, 600]  # blocks until the next try when the check itself failed; after the last one the answer gets 0
STRIKES = 5  # useless answers in a row, after which a miner waits a day
DAY = 7200
OPEN_DAYS = 14
FIRST_DAY = datetime.date(2026, 12, 23)  # the subnet opened (763 on the test network); no board is older
MAX_STEPS, MAX_ANSWERS = 500, 10_000  # lists and answers read back per miner


class Books:
    """What this validator remembers."""

    def __init__(self, folder: Path):
        self.file = folder / "books.json"
        self.ledger = Ledger()
        self.entries: dict[str, Entry] = {}
        self.notes: dict[str, list[str]] = {}  # hotkey -> [digest of its list, where its files are]
        self.strikes: dict[str, list[int]] = {}  # hotkey -> [useless answers in a row, block it waits for]
        self.trouble: dict[str, list[int]] = {}  # digest -> [failed checks, block to wait for]
        self.looked: dict[str, dict] = {}  # digest -> what the look said, until it is settled
        self.spent: dict[str, list[float]] = {}  # hotkey -> seconds of looks and of long checks today
        self.spent_on = 0  # which day that was, in blocks
        self.verdicts: list[dict] = []
        self.orders: list[dict] = []
        self.read_to = 0  # last block searched for orders
        if self.file.exists():
            kept = json.loads(self.file.read_text())
            self.ledger = Ledger(kept["worth"], kept["best"], [Payment(**p) for p in kept["payments"]], set(kept["settled"]))
            self.entries = {e["digest"] + e["hotkey"]: Entry(**e) for e in kept["entries"]}
            for name in ("notes", "strikes", "trouble", "looked", "spent", "spent_on", "verdicts", "orders", "read_to"):
                setattr(self, name, kept.get(name, getattr(self, name)))

    def save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        part.write_text(json.dumps({
            "worth": self.ledger.worth, "best": self.ledger.best, "payments": [asdict(p) for p in self.ledger.payments],
            "settled": sorted(self.ledger.settled), "entries": [asdict(e) for e in self.entries.values()],
            "notes": self.notes, "strikes": self.strikes, "trouble": self.trouble, "looked": self.looked,
            "spent": self.spent, "spent_on": self.spent_on, "verdicts": self.verdicts[-5000:], "orders": self.orders, "read_to": self.read_to,
        }))
        os.replace(part, self.file)


class Validator:
    def __init__(self, netuid: int, network: str, wallet, folder: Path, *, local: bool = False, board: Board | None = None,
                 offline_state: bool = False, say=print):
        self.netuid, self.network, self.wallet, self.folder, self.local = netuid, network, wallet, Path(folder), local
        self.books, self.fixed_board, self.offline_state, self.say = Books(self.folder), board, offline_state, say
        self.tasks: dict[str, tuple] = {}
        self.walks: dict[str, asyncio.Task] = {}  # hotkey -> its lists, being read
        self.readers = ThreadPoolExecutor(8)  # for the lists only, so that slow servers do not take the threads of the looks
        self.absent: set[str] = set()  # answers whose file was not there when we last looked
        self.running: tuple | None = None  # the long check: answer, seed, when it began, task
        self.now, self.hurry = 0, False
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
                try:
                    build_board(day, keep=self.folder / "fees", coin_price=self.coin_price).save(folder / f"{day}.json")
                except Exception as problem:
                    if day != today:  # an older one fixes prices, so nothing can be judged without it
                        raise
                    self.say(f"today's board has to wait, the others stay open: {str(problem)[:160]}")
        return [Board.load(file) for day in reversed(days) if (file := folder / f"{day}.json").exists()]

    def worth(self, entry: Entry) -> float:
        """An order counts for answers that nobody can have judged before it. When this validator came to judge them does
        not matter, or two of them would pay different amounts."""
        late = sum(points(o["alpha"]) for o in self.books.orders if o["contract"] == entry.contract and o["block"] > entry.block + SEED_DELAY)
        return self.books.ledger.worth[entry.contract] - late

    def open_tasks(self) -> None:
        """The oldest open board that shows a contract fixes its price and its state; what buyers burned is added. So the
        price follows from the open boards and the orders alone, for a validator that starts today too."""
        tasks, worth, programs = {}, {}, {}
        for board in self.boards():
            for task in board.tasks:
                contract = task.address.lower()
                if contract in tasks or task.program and programs.setdefault(task.program, contract) != contract:
                    continue  # the same program is open already
                tasks[contract], worth[contract] = (task, board.block), task.worth
        for order in self.books.orders:
            if order["contract"] in tasks:
                worth[order["contract"]] += points(order["alpha"])
                order["counted"] = True
        self.books.ledger.worth.update(worth)
        # A contract closes with the last board that shows it, but what was looked at before is still settled.
        waits = {e.contract for e in list(self.books.entries.values())
                 if e.digest in self.books.looked and self.books.ledger.best.get(e.contract, 0) < 1}
        self.tasks = {contract: task for contract, task in self.tasks.items() if contract in waits} | tasks

    async def read_notes(self, chain, found: dict[str, tuple[str, int]]) -> None:
        """`found` is hotkey -> (text, block of the commitment). All miners are read at the same time, one file each."""
        for hotkey, (text, block) in sorted(found.items()):
            note = wire.Note.parse(text)
            if note and self.books.notes.get(hotkey) != [note.digest, note.base] and hotkey not in self.walks:
                self.walks[hotkey] = asyncio.create_task(self.walk(chain, hotkey, note, block))
        if self.walks:
            await asyncio.wait(self.walks.values(), timeout=WALK)
        for hotkey in [h for h, task in self.walks.items() if task.done()]:
            if problem := self.walks.pop(hotkey).exception():
                self.say(f"{hotkey[:8]} list: {str(problem)[:120]}")

    async def walk(self, chain, hotkey: str, note: wire.Note, block: int) -> None:
        """Each list names the one before it, so a validator that starts today walks back and dates every answer by the
        first block that held its promise."""
        known = self.books.notes.get(hotkey, [None])[0]
        step, dated = (block, note.digest), {}
        read = partial(wire.fetch, note.base, local=self.local)
        try:
            for _ in range(MAX_STEPS):
                raw = await asyncio.get_running_loop().run_in_executor(self.readers, partial(read, name=step[1]))
                rows, before = wire.read_list(raw, hotkey)
                for place, (address, name) in enumerate(rows):
                    dated[name] = Entry(step[0], hotkey, place, address, name)
                if not before or before[1] == known or before[0] >= step[0] or len(dated) > MAX_ANSWERS:
                    break
                if not wire.promised_in((await wire.raw_block(chain, before[0]))[1], hotkey, before[1]):
                    break  # a date without a promise on chain counts for nothing
                step = before
        except (wire.Unreachable, ValueError, RecursionError) as problem:
            self.say(f"{hotkey[:8]} list {step[1][:8]}: {problem}")
            if not dated:
                return  # not published yet; it is asked for again next time
        for entry in dated.values():
            self.books.entries.setdefault(self.key(entry), entry)
        self.books.notes[hotkey] = [note.digest, note.base]

    @staticmethod
    def key(entry: Entry) -> str:
        return entry.digest + entry.hotkey

    def code(self, address: str, block: int) -> bytes:
        """The chain's own copy is asked for once per contract. Deployed code stays as it is, so today's will do, which
        every node has. An archive is asked only when the contract is gone."""
        file = self.folder / "code" / f"{address.lower()}.hex"
        if not file.exists():
            code = code_at(address) or code_at(address, block, archive=True)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(code.hex())
        return bytes.fromhex(file.read_text())

    def lines(self, now: int, *, all_of_them: bool = False) -> dict[str, list[Entry]]:
        """The answers that wait for each contract, the oldest promise first, up to the first exact one. No place in line
        has: a file that is not published, a miner who has to wait a day, and what goes beyond LOOKS or CHECKS, or one
        miner could stand in front of everybody. `all_of_them` names these too, except for the miner who has to wait."""
        books, lines, checks, full = self.books, defaultdict(list), Counter(), set()
        for entry in sorted(books.entries.values()):
            contract, seen, (strikes, until) = entry.contract, books.looked.get(entry.digest), books.strikes.get(entry.hotkey, (0, 0))
            if contract not in self.tasks or contract in full or entry.digest in books.ledger.settled \
                    or entry.block + SEED_DELAY > now or books.ledger.best.get(contract, 0) >= 1 or (strikes >= STRIKES and now < until):
                continue
            if seen and seen["long"]:
                checks[entry.hotkey] += 1
            holds = checks[entry.hotkey] <= CHECKS if seen else \
                self.key(entry) not in self.absent and self.used(entry.hotkey)[0] < LOOKS
            if holds or all_of_them:
                lines[contract].append(entry)
                if seen and seen["score"] >= 1:
                    full.add(contract)
        return lines

    def used(self, hotkey: str) -> list[float]:
        return self.books.spent.setdefault(hotkey, [0.0, 0.0])

    def proven(self) -> set[str]:
        """Miners who were paid before. A new name costs little, so all the others share one limit."""
        return {payment.hotkey for payment in self.books.ledger.payments}

    async def look_through(self, chain, now: int) -> None:
        """Look once at everything new. What does not fit into this round's time comes in the next, which starts at once."""
        proven, taken, seen = self.proven(), Counter(), set()
        while True:
            todo = [e for line in self.lines(now, all_of_them=True).values() for e in line if e.digest not in self.books.looked
                    and self.key(e) not in seen and self.books.trouble.get(e.digest, (0, 0))[1] <= now]
            in_time = [e for e in todo if (taken[True] < PROVEN if e.hotkey in proven else taken[False] < NEWCOMERS)]
            if not in_time:
                self.hurry = any(self.key(e) not in self.absent for e in todo)
                return
            entry = min(in_time, key=lambda e: (self.used(e.hotkey)[0], e))
            seen.add(self.key(entry))
            began, (seed, _) = time.monotonic(), await wire.raw_block(chain, entry.block + SEED_DELAY)
            await asyncio.to_thread(self.look, entry, seed, now)
            took = time.monotonic() - began
            self.used(entry.hotkey)[0] += took
            taken[entry.hotkey in proven] += took
            self.settle(now)

    def fetch(self, entry: Entry) -> dict:
        return json.loads(wire.fetch(self.books.notes[entry.hotkey][1], entry.digest, local=self.local))

    def look(self, entry: Entry, seed: str, now: int) -> None:
        started = time.time()
        self.absent.discard(self.key(entry))
        try:
            answer = self.fetch(entry)
            if str(answer["address"]).lower() != entry.contract:
                raise ValueError("an answer for another contract")
        except (ValueError, KeyError, TypeError, RecursionError) as problem:  # only this miner's entry goes, others may
            self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: no answer ({str(problem)[:80]})")  # have named the same file
            self.books.entries.pop(self.key(entry))
            self.strike(entry.hotkey, now)
            return
        except Exception as problem:
            self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: {str(problem)[:120]}")
            self.absent.add(self.key(entry))
            return
        task, block = self.tasks[entry.contract]
        try:
            verdict = judge(answer, self.code(task.address, block.number))
        except Exception as problem:
            return self.failed(entry, seed, problem, now)
        self.decide(entry, seed, started, verdict, long=verdict.why == OTHER)

    def decide(self, entry: Entry, seed: str, started: float, verdict: Verdict, long: bool = False) -> None:
        self.books.trouble.pop(entry.digest, None)
        self.books.looked[entry.digest] = {"long": long, "seed": seed, "seconds": round(time.time() - started, 1), **verdict.as_dict()}

    def failed(self, entry: Entry, seed: str, problem: Exception, now: int) -> None:
        """A node that is down, or an answer made to break the check. It is tried again and keeps its place until then."""
        tried = self.books.trouble.get(entry.digest, [0, 0])[0]
        self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: could not be checked ({str(problem)[:120]})")
        if tried < len(WAITS):
            self.books.trouble[entry.digest] = [tried + 1, now + WAITS[tried]]
        else:
            self.decide(entry, seed, time.time(), Verdict(0.0, why=f"could not be checked {tried + 1} times"))

    def strike(self, hotkey: str, now: int) -> None:
        self.books.strikes[hotkey] = [self.books.strikes.get(hotkey, (0, 0))[0] + 1, now + DAY]

    def settle(self, now: int) -> None:
        """Pay what is decided, from the front of each line. Afterwards others may have moved up, so it starts again."""
        books, settled = self.books, True
        while settled:
            settled = False
            for contract, line in self.lines(now).items():
                for entry in line:
                    seen = books.looked.get(entry.digest)
                    # Where the best answer has as much as a program can get that is not the same, no long check is needed.
                    if not seen or (seen["long"] and books.ledger.best.get(contract, 0) < BEHAVIOUR):
                        break
                    self.close(entry, now)
                    settled = True
        books.save()

    def close(self, entry: Entry, now: int) -> None:
        verdict = self.books.looked.pop(entry.digest)
        del verdict["long"]
        gained = self.books.ledger.settle(entry, verdict["score"], self.worth(entry))
        if gained:
            self.books.strikes[entry.hotkey] = [0, 0]
        else:
            self.strike(entry.hotkey, now)
        self.books.verdicts.append({"contract": entry.contract, "hotkey": entry.hotkey, "block": entry.block, "digest": entry.digest,
                                    "judged": now, "points": round(gained, 4), **verdict})
        self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: {verdict['score']:.3f} ({verdict['why'].splitlines()[0][:90]}) "
                 f"-> {gained:.2f} points")

    def ahead(self, now: int) -> list[Payment]:
        """What is decided but stands behind a long check. Where nobody has looked yet it ends: that could be the original
        of the answer behind it."""
        trial = Ledger(self.books.ledger.worth, dict(self.books.ledger.best))
        for line in self.lines(now).values():
            for entry in line:
                seen = self.books.looked.get(entry.digest)
                if not seen:
                    break
                if not seen["long"]:
                    trial.settle(entry, seen["score"], self.worth(entry))
        return trial.payments

    def next_check(self, now: int) -> Entry | None:
        """The answer whose long check is next: always the first undecided one of a line. Miners who were paid before and all
        others get half of the time each when both wait, and within the two whoever used less today comes first. Whoever
        waits behind somebody else's answer moves that one forward with his own turn."""
        proven, taken = self.proven(), Counter()
        for hotkey, (_, seconds) in self.books.spent.items():
            taken[hotkey in proven] += seconds
        found = []
        for line in self.lines(now).values():
            seen = [self.books.looked.get(e.digest) for e in line]
            first = next((i for i, s in enumerate(seen) if not s or s["long"]), None)
            if first is not None and seen[first] and self.books.trouble.get(line[first].digest, (0, 0))[1] <= now:
                found.append((min((taken[e.hotkey in proven], self.used(e.hotkey)[1]) for e in line[first:]), line[first]))
        return min(found)[1] if found else None

    def check(self, entry: Entry, seed: str) -> Verdict:
        """The long check. It writes nothing into the books, because rounds go on meanwhile."""
        task, block = self.tasks[entry.contract]
        header = old("eth_getBlockByNumber", hex(block.number), False)
        calls = [Call(to_checksum_address(c["caller"]), bytes.fromhex(c["input"][2:]), int(c["value"])) for c in task.calls]
        return judge_apart(self.fetch(entry), self.code(task.address, block.number), LONGEST, at=task.at, block=header, seed=seed,
                           calls=calls, state=self.folder / "state" / f"{entry.contract}.json", offline=self.offline_state)

    async def long_checks(self, chain, seconds: float | None) -> None:
        """Use the time until the next round. A check that is not finished then goes on. Without a limit: until none waits."""
        end = time.monotonic() + (float("inf") if seconds is None else seconds)
        while (left := end - time.monotonic()) > 0:
            if not self.running:
                if not (entry := self.next_check(self.now)):
                    return await asyncio.sleep(0 if seconds is None else left)
                seed, _ = await wire.raw_block(chain, entry.block + SEED_DELAY)
                self.running = entry, seed, time.time(), asyncio.create_task(asyncio.to_thread(self.check, entry, seed))
            entry, seed, began, task = self.running
            done, _ = await asyncio.wait({task}, timeout=None if seconds is None else left)
            if done:
                self.running = None
                self.used(entry.hotkey)[1] += time.time() - began
                if problem := task.exception():
                    self.failed(entry, seed, problem, self.now)
                else:
                    self.decide(entry, seed, began, task.result())
                self.settle(self.now)

    async def round(self, chain) -> dict[int, float]:
        """One pass: everything but the long checks. Reads only finalised blocks, so two validators see the same history."""
        self.now = now = await chain.finalized_block()
        if self.books.spent_on != now // DAY:
            self.books.spent, self.books.spent_on = {}, now // DAY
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
        await self.look_through(chain, now)
        self.settle(now)
        shares, unearned = self.books.ledger.weights(now, set(members), ahead=self.ahead(now))
        owner = (await chain.subnets.metagraph(self.netuid)).owner_hotkey
        weights = {members[h].uid: share for h, share in shares.items() if h != owner}
        # What nobody earned goes to the owner's uid, where the chain burns it.
        weights[members[owner].uid] = max(0.0, 1.0 - sum(weights.values()))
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
                if rounds is not None:  # a trial: nothing is left undone and nothing waits
                    await self.long_checks(chain, None)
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
                    await self.long_checks(chain, 5 if self.hurry else every)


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
