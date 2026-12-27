"""The validator: read the notes, fetch the answers, judge them, pay in the order of the promises, set the weights.

Judging is one look: fetch, compile and compare, some seconds. Miners take turns, the one who used the least time today is
next, and all who were never paid share NEWCOMERS seconds of a round.

ONLY FOR ANSWERS PROMISED BEFORE DECEMBER 26, 2026 (score.PARTS_SINCE) there is a second part, the long check, where such an
answer is neither exact nor useless: both programs are run, which takes minutes. It has the time between two rounds, one
answer after the other, in a process that is stopped after LONGEST seconds. Historical audits still need that rule
after the boards and orders on which it was used have closed.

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
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path

import bittensor as bt
import httpx
from eth_utils import to_checksum_address

from . import orders, wire
from .behaviour import Call
from .board import Block, Board, NothingToSolve, Task, build_board, code_hash, confirmed, look_up, shape
from .chain import code_with, old
from .ledger import Entry, Ledger, Payment, points
from .build import Killed, Trouble
from .score import INEXACT, OTHER, PARTS_SINCE, Verdict, judge, judge_apart
from .witness import HOUR, Unsettled

SEED_DELAY = 25  # blocks until an answer is judged. Orders up to then count for it, and for an old one the questions come from there
PROVEN, NEWCOMERS = 300, 120  # seconds of a round for looks: at answers of miners who were paid before, of all others
LOOKS = 600  # seconds of looks a day in which a miner's new answers hold their place; what comes later may be overtaken
CHECKS = 10  # old answers of one miner that hold their place while they wait for the long check
LONGEST = 1800  # seconds for a long check. The longest honest one took 25 minutes, nearly all of it waiting for Ethereum nodes
WALK = 60  # seconds a round waits for the miners' lists and missing files, for contracts that buyers named and for a new board; the slower ones go on meanwhile
STEP = 300  # blocks searched for orders at a time
OPENINGS = 5  # contracts looked up for buyers at a time, the largest orders first; each takes about 25 questions to public nodes
AGAIN = 150  # blocks until a contract is looked up again that could not be read
WAITS = [25, 75, 150, 300, 600]  # blocks until the next try when the check itself failed; after the last one the answer gets 0
SINGLE = 600  # seconds until the other Ethereum nodes are asked again when only one had answered
STRIKES = 5  # useless answers in a row, after which a miner's files are looked at last for a day
DAY = 7200
OPEN_DAYS = 14
FIRST_DAY = datetime.date(2026, 12, 23)  # the subnet opened (763 on the test network); no board is older
MAX_STEPS, MAX_ANSWERS = 500, 10_000  # lists and answers read back per miner


PUBLISHED = "https://nobosslab.github.io/missing-source-answers"  # what the subnet owner's validator says


class NoBoard(Exception):
    """A board of an earlier day is missing. It fixes prices, so nothing can be judged without it."""


class Books:
    """What this validator remembers."""

    def __init__(self, folder: Path | None):
        self.file = folder / "books.json" if folder is not None else None
        self.ledger = Ledger()
        self.entries: dict[str, Entry] = {}
        self.notes: dict[str, list[str]] = {}  # hotkey -> [digest of its list, where its files are]
        self.strikes: dict[str, list[int]] = {}  # hotkey -> [useless answers in a row, block it waits for]
        # Both by file AND contract (`about`): what is known of a file under one contract says nothing about it under another.
        self.trouble: dict[str, list] = {}  # about -> [failed checks, block to wait for, where the file broke the last one]
        self.looked: dict[str, dict] = {}  # about -> what the look said, until it is settled
        self.spent: dict[str, list[float]] = {}  # hotkey -> seconds of looks and of long checks today
        self.spent_on = 0  # which day that was, in blocks
        self.absent: set[str] = set()  # answers whose file was not there when we last asked, as Validator.key names them
        self.verdicts: list[dict] = []
        self.orders: list[dict] = []
        self.read_to = 0  # last block searched for orders
        self.behind: list[int] | None = None  # first and last of the older blocks not searched yet, see read_orders
        if self.file is not None and self.file.exists():
            kept = json.loads(self.file.read_text())
            self.ledger = Ledger(kept["worth"], kept["best"], [Payment(**p) for p in kept["payments"]], set(kept["settled"]))
            self.entries = {e["digest"] + e["hotkey"]: Entry(**e) for e in kept["entries"]}
            for name in ("notes", "strikes", "trouble", "looked", "spent", "spent_on", "verdicts", "orders", "read_to", "behind"):
                setattr(self, name, kept.get(name, getattr(self, name)))
            self.looked, self.trouble = self.by_contract(self.looked), self.by_contract(self.trouble)
            self.absent = set(kept.get("absent", ()))

    @staticmethod
    def about(entry: Entry) -> str:
        return entry.digest + entry.contract

    def by_contract(self, kept: dict) -> dict:
        """Until December 27, 2026 the file alone was the key. When all who named the file named one contract, it was that one.
        Otherwise nobody can tell any more, and the file is looked at again."""
        named = defaultdict(set)
        for entry in self.entries.values():
            named[entry.digest].add(self.about(entry))
        new = {}
        for key, value in kept.items():
            if len(key) > 64:
                new[key] = value
            elif len(named[key]) == 1:
                new[min(named[key])] = value
        return new

    def save(self) -> None:
        if self.file is None:  # an audit starts empty and never changes a validator's ledger
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        part.write_text(json.dumps({
            "worth": self.ledger.worth, "best": self.ledger.best, "payments": [asdict(p) for p in self.ledger.payments],
            "settled": sorted(self.ledger.settled), "entries": [asdict(e) for e in self.entries.values()],
            "notes": self.notes, "strikes": self.strikes, "trouble": self.trouble, "looked": self.looked, "absent": sorted(self.absent),
            "spent": self.spent, "spent_on": self.spent_on, "verdicts": self.verdicts[-5000:], "orders": self.orders, "read_to": self.read_to, "behind": self.behind,
        }))
        os.replace(part, self.file)


class Validator:
    def __init__(self, netuid: int, network: str, wallet, folder: Path, *, local: bool = False, board: Board | None = None,
                 offline_state: bool = False, orders_from: str = "", say=print, keep_books: bool = True):
        self.netuid, self.network, self.wallet, self.folder, self.local = netuid, network, wallet, Path(folder), local
        self.books = Books(self.folder if keep_books else None)
        self.fixed_board, self.offline_state, self.say = board, offline_state, say
        self.tasks: dict[str, tuple[Task, Block, int]] = {}  # what is open, at which state, and the order that opened it (its block)
        self.walks: dict[str, asyncio.Task] = {}  # hotkey -> its lists, being read
        self.silent: set[str] = set()  # miners whose lists we could not read to the end the last time
        self.readers = ThreadPoolExecutor(8)  # for the lists only, so that slow servers do not take the threads of the looks
        self.askers = ThreadPoolExecutor(64)  # and these for files that were not there: one for each miner whose server may be silent
        self.asks: dict[str, asyncio.Task] = {}  # hotkey -> its missing files, being asked for again
        self.dated: dict[int, float] = {}  # block of a promise -> when it was made
        self.running: tuple | None = None  # the long check: answer, seed, when it began, task
        self.asking: asyncio.Task | None = None  # contracts that buyers named, being looked up
        self.orders_from, self.searching = orders_from, None  # who tells a late validator where to look first, and the search of the rest
        self.maker, self.making = ThreadPoolExecutor(1), None  # boards that are missing, being made
        self.programs: dict[str, str] = {}  # address -> its program, for boards that do not name it
        self.hashes: dict[str, tuple[str, float, str]] = {}  # address -> hash of its code as several nodes say it, until when that holds,
        self.vouched: dict[str, float] = {}  # and the node's name if it was only one; digest of a board -> until when it holds
        self.patience: float = HOUR  # how long nobody is paid when only one node answers (witness.py)
        self.now, self.hurry = 0, False
        # Only on the main network the coin has a price that means anything (fees.py).
        self.coin_price = partial(orders.coin_price, network, netuid) if network == "finney" else None

    def boards(self) -> list[Board]:
        """Each day's board is made once; those of the last two weeks stay open. A validator that starts late makes the
        ones it missed, back to the subnet's first day, so that every validator has the same open contracts. When a
        source of data is silent, making one can take hours, so whoever has paid somebody already goes on meanwhile."""
        if self.fixed_board:
            return [self.fixed_board]
        today = datetime.datetime.now(datetime.timezone.utc).date()
        folder = self.folder / "boards"
        folder.mkdir(parents=True, exist_ok=True)
        days = [today - datetime.timedelta(days=n) for n in range(OPEN_DAYS)]
        days = [day for day in days if day >= FIRST_DAY]
        there = lambda day: (folder / f"{day}.json").exists()
        if self.making or not all(map(there, days)):
            self.making = self.making or self.maker.submit(self.make, [day for day in days if not there(day)])
            if wait([self.making], WALK if self.books.ledger.payments else None).done:
                self.making = None
        if late := [str(day) for day in days if day != today and not there(day)]:
            raise NoBoard(f"no board of {', '.join(late)} yet")
        return [Board.load(folder / f"{day}.json") for day in reversed(days) if there(day)]

    def make(self, days: list[datetime.date]) -> None:
        for day in days:  # today first: its board is the one that matters most
            self.say(f"making the board of {day}")
            try:
                build_board(day, keep=self.folder / "fees", coin_price=self.coin_price).save(self.folder / "boards" / f"{day}.json")
            except Exception as problem:
                self.say(f"the board of {day} has to wait: {str(problem)[:400]}")

    def open_tasks(self) -> None:
        """Everything on the open boards, at the price and the state of the oldest one that shows it, and everything that a
        buyer named, for as many days. So it follows from the boards and the orders alone, for a validator that starts
        today too. What opened a contract first fixes its state."""
        tasks, programs = {}, {}
        for board in self.boards():
            self.vouch(board)
            for task in board.tasks:
                contract = task.address.lower()
                if contract in tasks or programs.setdefault(self.program(task, board.block), contract) != contract:
                    continue  # the same program is open already
                tasks[contract] = task, board.block, 0
        for order in self.fresh_orders():
            if order["contract"] not in tasks and (opens := order.get("opens")):
                task, block = Task(**opens["task"]), Block(**opens["block"])
                there = tasks.get(task.address)
                if not there or block.timestamp < there[1].timestamp:
                    tasks[task.address] = replace(task, worth=there[0].worth if there else 0.0), block, order["block"]
        # A contract closes with the last board or order that names it, but what was looked at before is still settled.
        waits = {e.contract for e in list(self.books.entries.values())
                 if self.books.about(e) in self.books.looked and self.books.ledger.best.get(e.contract, 0) < 1}
        self.tasks = {contract: task for contract, task in self.tasks.items() if contract in waits} | tasks
        for contract, (task, *_) in tasks.items():
            self.books.ledger.worth[contract] = task.worth + sum(points(o["alpha"]) for o in self.fresh_orders() if self.meant(o) == contract)

    def vouch(self, board: Board) -> None:
        """Before a board is used, several nodes must agree on its block and on the code of all its contracts. After a start once
        for each board, with one question to each node, also for boards made by a version that did not ask."""
        if self.vouched.get(board.digest, 0) > time.monotonic() or not board.tasks:
            return
        found = self.learn(f"the {len(board.tasks)} contracts on the board of {board.day}", sorted({t.address.lower() for t in board.tasks}), board.block.number)
        until, single = self.hashes[board.tasks[0].address.lower()][1:]
        if found != (board.block.timestamp, board.block.hash.lower()):
            if single:
                raise Unsettled(f"only {single} answers about the board of {board.day}, and it names another block than the board")
            file = self.folder / "boards" / f"{board.day}.json"
            if not self.fixed_board and file.exists():
                file.replace(file.with_suffix(".false"))  # and it is made again
            raise NoBoard(f"the board of {board.day} rests on a block that is not the one of the other Ethereum nodes")
        self.vouched[board.digest] = until

    def learn(self, about: str, addresses: list[str], block: int) -> tuple[int, str]:
        """What the code of these contracts must be, by its hash. Raises when the nodes differ or only one answers."""
        moment, name, hashes, names = confirmed(about, addresses, block, patience=self.patience, say=self.say)
        single = len(names) < 2
        for address, true in hashes.items():
            self.hashes[address] = true, time.monotonic() + SINGLE if single else float("inf"), names[0] if single else ""
        return moment, name

    def program(self, task: Task, block: Block) -> str:
        """Equal code has an equal one. The boards before December 26 do not say it, so there it comes from the code."""
        if not task.program and task.address not in self.programs:
            self.programs[task.address] = shape(self.code(task.address, block.number)).hex()[:16]
        return task.program or self.programs[task.address]

    def fresh_orders(self) -> list[dict]:
        return [order for order in self.books.orders if order["block"] > self.now - OPEN_DAYS * DAY]

    def meant(self, order: dict) -> str | None:
        """The contract an order counts for: the one it names, or the program behind it when that is a proxy."""
        if order["contract"] in self.tasks:
            return order["contract"]
        return order["opens"]["task"]["address"] if order.get("opens") else None

    def worth(self, entry: Entry) -> float:
        """What a perfect answer brings. An order counts for all answers that nobody can have judged before it stood there.
        When this validator came to judge them does not matter, or two of them would pay different amounts."""
        task, _, opened = self.tasks[entry.contract]
        since = max(entry.block, opened)
        return task.worth + sum(points(o["alpha"]) for o in self.books.orders
                                if since - OPEN_DAYS * DAY < o["block"] <= since + SEED_DELAY and self.meant(o) == entry.contract)

    async def read_orders(self, chain, now: int, born: int) -> None:
        """A validator that starts late reads back as far as an order counts, or to the block in which the subnet was `born`,
        once. In small steps, because old blocks come slowly (wire.FREE), and what was read stays read.

        Two weeks of them take a public node two days. So a validator that has another one's list begins with the blocks
        named there, and searches the others while it already works (search_behind). It believes the list nothing but the
        numbers of the blocks. An order that was left out there lifts a price as soon as it is found."""
        start = max(self.books.read_to + 1, now - OPEN_DAYS * DAY + 1, born)
        if self.orders_from and not self.books.behind and now - start > wire.FREE and (named := await asyncio.to_thread(self.named)) is not None:
            end, found = now - wire.FREE, []
            for block in sorted({block for block in named if start <= block <= end}):
                found += [order async for order in orders.read(chain, self.netuid, block, block)]
            self.say(f"{len(found)} orders from the blocks that {self.orders_from} names. Blocks {start:,} to {end:,} are searched meanwhile")
            self.books.orders += found
            self.books.behind, self.books.read_to = [start, end], end
        while (start := max(self.books.read_to + 1, now - OPEN_DAYS * DAY + 1, born)) <= now:
            end = min(start + STEP - 1, now)
            if (now - end) // DAY < (now - start) // DAY:
                self.say(f"reading orders from block {start:,} up to {now:,}")
            found = [order async for order in orders.read(chain, self.netuid, start, end)]
            for order in found:
                self.say(f"order for {order['contract'][:10]}: {order['alpha']:.2f} alpha burned")
            self.books.orders += found
            self.books.read_to = end

    def named(self) -> list[int] | None:
        """The blocks in which another validator found orders. None when its list cannot be had."""
        from .audit import get  # audit is built on this file, so it cannot stand at the top

        try:
            return [int(order["block"]) for order in json.loads(get(self.orders_from, "verdicts/one.json") or "")["orders"]][:1000]
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as problem:
            self.say(f"no list of orders from {self.orders_from}, so all blocks are searched first: {type(problem).__name__}")
            return None

    async def search_behind(self) -> None:
        """The blocks that read_orders left out, the youngest first, over a connection of its own. The oldest fall out of
        the two weeks meanwhile."""
        async with bt.Subtensor(self.network) as chain:
            while (first := max(self.books.behind[0], self.now - OPEN_DAYS * DAY + 1)) <= (last := self.books.behind[1]):
                known, start = {order["block"] for order in self.books.orders}, max(first, last - 19)
                for order in [o async for o in orders.read(chain, self.netuid, start, last)]:
                    if order["block"] not in known:
                        self.books.orders.append(order)
                        self.say(f"an order that {self.orders_from} did not name: {order['contract'][:10]}, block {order['block']:,}")
                self.books.behind[1] = start - 1
        self.books.behind = None
        self.say("all blocks are searched for orders")

    def unlisted_orders(self) -> list[dict]:
        return [o for o in self.fresh_orders() if o["contract"] not in self.tasks]

    def pending_orders(self) -> list[dict]:
        return [o for o in self.unlisted_orders() if "opens" not in o and o["alpha"] >= orders.LEAST
                and "time" in o and o.get("again", 0) <= self.now]

    async def look_up(self) -> None:
        """Contracts that buyers named and that are on no board. A slow service holds up nobody else."""
        def ask(wanted: list[dict]) -> list[tuple[dict, dict]]:
            found = []
            for order in wanted:
                try:
                    task, block = look_up(order["contract"], order["time"])
                    found.append((order, {"opens": {"task": asdict(task), "block": asdict(block)}}))
                    self.say(f"open for a buyer: {order['contract'][:10]}")
                except NothingToSolve as problem:
                    found.append((order, {"opens": None, "why": str(problem)}))
                    self.say(f"the order for {order['contract'][:10]} opens nothing: {problem}")
                except Exception as problem:
                    found.append((order, {"again": now + AGAIN}))
                    self.say(f"{order['contract'][:10]} cannot be looked up now: {str(problem)[:400]}")
            return found

        now = self.now
        if not self.asking:
            wanted = self.pending_orders()
            if not wanted:
                return
            self.asking = asyncio.create_task(asyncio.to_thread(ask, sorted(wanted, key=lambda o: -o["alpha"])[:OPENINGS]))
        await asyncio.wait({self.asking}, timeout=WALK)
        if self.asking.done():
            for order, news in self.asking.result():
                order.update(news)
            self.asking = None
            await asyncio.to_thread(self.open_tasks)

    async def read_notes(self, chain, found: dict[str, tuple[str, int]]) -> None:
        """`found` is hotkey -> (text, block of the commitment). All miners are read at the same time, one file each, and asked
        again for the files that were not there."""
        for hotkey, (text, block) in sorted(found.items()):
            note = wire.Note.parse(text)
            if note and self.books.notes.get(hotkey) != [note.digest, note.base] and hotkey not in self.walks:
                self.walks[hotkey] = asyncio.create_task(self.walk(chain, hotkey, note, block))
        self.ask_again()
        if self.walks or self.asks:
            await asyncio.wait([*self.walks.values(), *self.asks.values()], timeout=WALK)
        for hotkey in [h for h, task in self.walks.items() if task.done()]:
            if problem := self.walks.pop(hotkey).exception():
                self.say(f"{hotkey[:8]} list: {str(problem)[:120]}")

    def ask_again(self) -> None:
        """A file that was not there has no place in line. But once it is there everybody can read it, and whoever copies it stands
        behind it. So every round asks again, before anything is looked at. This is nobody's turn: a miner's files one after the
        other, all miners at the same time, and waiting for a silent server costs neither him nor the others a second of LOOKS."""
        waits = {self.key(e): e for line in self.lines(self.now, all_of_them=True).values() for e in line if self.books.about(e) not in self.books.looked}
        self.books.absent &= waits.keys()
        self.asks = {hotkey: task for hotkey, task in self.asks.items() if not task.done()}
        missing = defaultdict(list)
        for key in self.books.absent:
            missing[waits[key].hotkey].append(waits[key])
        for hotkey, entries in missing.items():
            if hotkey not in self.asks:
                self.asks[hotkey] = asyncio.create_task(self.ask(sorted(entries)))

    async def ask(self, entries: list[Entry]) -> None:
        for entry in entries:
            try:
                await asyncio.get_running_loop().run_in_executor(self.askers, self.fetch, entry)
            except (ValueError, KeyError, TypeError, RecursionError):
                pass  # it is there, and `look` says what is wrong with it
            except Exception:
                continue
            self.books.absent.discard(self.key(entry))  # `look` fetches it again: thousands of files at once would fill the memory

    async def walk(self, chain, hotkey: str, note: wire.Note, block: int) -> None:
        """Each list names the one before it, so a validator that starts today walks back and dates every answer by the
        first block that held its promise."""
        known = self.books.notes.get(hotkey, [None])[0]
        step, dated = (block, note.digest), {}
        self.silent.discard(hotkey)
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
            self.silent.add(hotkey)
            if not dated:
                return  # not published yet; it is asked for again next time
        for entry in dated.values():
            self.books.entries.setdefault(self.key(entry), entry)
        self.books.notes[hotkey] = [note.digest, note.base]

    @staticmethod
    def key(entry: Entry) -> str:
        return entry.digest + entry.hotkey

    def code(self, address: str, block: int) -> bytes:
        """What answers are held against. It may come from any node, if it has the hash that several of them agree on. The copy
        in the folder is held to that too."""
        address = address.lower()
        if self.hashes.get(address, ("", 0.0))[1] <= time.monotonic():
            self.learn(f"the code of {address}", [address], block)
        (true, _, single), file = self.hashes[address], self.folder / "code" / f"{address}.hex"
        code = bytes.fromhex(file.read_text()) if file.exists() else None
        if code is None or code_hash(code) != true:
            if code is not None:
                if single:
                    raise Unsettled(f"only {single} answers about {address}, and it says another code than the one we hold")
                paid = sum(p.points for p in self.books.ledger.payments if p.contract == address)
                self.say(f"THE CODE WE HELD FOR {address} IS NOT THE ONE ON THE CHAIN. It is read again. {paid:.2f} points were paid on it")
            code = code_with(true, address, block, not single, self.say)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(code.hex())
        return code

    def lines(self, now: int, *, all_of_them: bool = False) -> dict[str, list[Entry]]:
        """The answers that wait for each contract, the oldest promise first, up to the first exact one. No place in line
        has: a file that is not published, and what goes beyond LOOKS or CHECKS, or one miner could stand in front of everybody.
        `all_of_them` names these too. Five useless answers in a row cost no place, because the files are public by then and
        whoever copies one would be paid for it. Only a long check, which takes minutes, has to wait a day then, and a file on
        which the check failed holds no place, because it is tried again for hours."""
        books, lines, checks, full = self.books, defaultdict(list), Counter(), set()
        for entry in sorted(books.entries.values()):
            contract, seen = entry.contract, books.looked.get(books.about(entry))
            if contract not in self.tasks or contract in full or entry.digest in books.ledger.settled \
                    or entry.block + SEED_DELAY > now or books.ledger.best.get(contract, 0) >= 1:
                continue
            if seen and seen["long"]:
                if self.last_in_turn(entry.hotkey, now):
                    continue
                checks[entry.hotkey] += 1
            holds = checks[entry.hotkey] <= CHECKS if seen else \
                self.key(entry) not in books.absent and self.used(entry.hotkey)[0] < LOOKS \
                and not (books.trouble.get(books.about(entry), (0, 0))[0] and self.last_in_turn(entry.hotkey, now))
            if holds or all_of_them:
                lines[contract].append(entry)
                if seen and seen["score"] >= 1:
                    full.add(contract)
        return lines

    def used(self, hotkey: str) -> list[float]:
        return self.books.spent.setdefault(hotkey, [0.0, 0.0])

    def proven(self) -> set[str]:
        """Miners who have earned a point. A new name costs little, so all the others share one limit. Whoever wants to
        earn that point with an order of his own has to burn 83 coins."""
        earned = Counter()
        for payment in self.books.ledger.payments:
            earned[payment.hotkey] += payment.points
        return {hotkey for hotkey, points in earned.items() if points >= 1}

    async def look_through(self, chain, now: int) -> None:
        """Look once at everything new. What does not fit into this round's time comes in the next, which starts at once."""
        proven, taken, seen = self.proven(), Counter(), set()
        while True:
            start = time.monotonic()
            todo = [e for line in self.lines(now, all_of_them=True).values() for e in line if self.books.about(e) not in self.books.looked
                    and self.key(e) not in seen and self.key(e) not in self.books.absent
                    and self.books.trouble.get(self.books.about(e), (0, 0))[1] <= now
                    and not (self.used(e.hotkey)[0] >= LOOKS and self.last_in_turn(e.hotkey, now))]
            in_time = [e for e in todo if (taken[True] < PROVEN if e.hotkey in proven else taken[False] < NEWCOMERS)]
            if not in_time:
                self.hurry = bool(todo)
                return
            # Who has used up LOOKS holds no place, so nobody waits for him: he comes after those who do.
            entry = min(in_time, key=lambda e: (self.used(e.hotkey)[0] >= LOOKS, self.last_in_turn(e.hotkey, now), self.used(e.hotkey)[0], e))
            seen.add(self.key(entry))
            seed = None
            if await self.is_old(chain, entry.block):
                seed, _ = await wire.raw_block(chain, entry.block + SEED_DELAY)
            began = time.monotonic()  # after the questions to the chain, whose node is not the miner's
            if await asyncio.to_thread(self.look, entry, seed, now):
                self.used(entry.hotkey)[0] += time.monotonic() - began
            self.settle(now)
            taken[entry.hotkey in proven] += time.monotonic() - start  # with the bookkeeping: among many promises it is the larger part

    def fetch(self, entry: Entry) -> dict:
        answer = json.loads(wire.fetch(self.books.notes[entry.hotkey][1], entry.digest, local=self.local))
        wire.pack(answer)  # half a character ("\ud800") passes as JSON and is no text: whoever prints or publishes it fails
        return answer

    async def is_old(self, chain, block: int) -> bool:
        """Promised before December 26, 2026? The time is the one that stands in the block of the promise."""
        if block not in self.dated:
            self.dated[block] = await wire.time_of(chain, block)
        return self.dated[block] < PARTS_SINCE

    def look(self, entry: Entry, seed: str | None, now: int) -> bool:
        """`seed` chooses the questions of the long check for an old answer. None: all is decided here. False when only the
        Ethereum nodes are to blame. Then the time does not count for the miner."""
        started = time.time()
        try:
            answer = self.fetch(entry)
            if str(answer["address"]).lower() != entry.contract:
                raise ValueError("an answer for another contract")
        except (ValueError, KeyError, TypeError, RecursionError) as problem:  # only this miner's entry goes, others may
            self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: no answer ({str(problem)[:80]})")  # have named the same file
            self.books.entries.pop(self.key(entry))
            self.strike(entry.hotkey, now)
            return True
        except Exception as problem:
            self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: {str(problem)[:120]}")
            self.books.absent.add(self.key(entry))
            return True
        task, block, _ = self.tasks[entry.contract]
        try:
            code = self.code(task.address, block.number)
        except Exception as problem:
            self.failed(entry, seed, problem, now)
            return not isinstance(problem, Unsettled)
        try:
            verdict = judge(answer, code, parts=seed is None)
        except Exception as problem:
            self.failed(entry, seed, problem, now, broke=self.where(problem))
            return not isinstance(problem, Unsettled)
        self.decide(entry, seed, started, verdict, long=verdict.why == OTHER)
        return True

    def decide(self, entry: Entry, seed: str | None, started: float, verdict: Verdict, long: bool = False) -> None:
        self.books.trouble.pop(self.books.about(entry), None)
        self.books.looked[self.books.about(entry)] = {"long": long, "seed": seed, "seconds": round(time.time() - started, 1), **verdict.as_dict()}
        if single := self.hashes.get(entry.contract, ("", 0.0, ""))[2]:
            self.books.looked[self.books.about(entry)]["unchecked"] = f"only {single} confirmed the contract's code"

    @staticmethod
    def where(problem: Exception) -> str:
        """In which line of our code a check broke. Empty when this machine is to blame: no compiler, no memory, no disk. When the
        system stops the compiler that is hard to tell, because a file can ask for more memory than there is."""
        if isinstance(problem, Killed):
            return "the system stopped the compiler"
        if isinstance(problem, (Trouble, Unsettled, OSError, MemoryError)) or not (at := problem.__traceback__):
            return ""
        while at.tb_next:
            at = at.tb_next
        return f"{type(problem).__name__}, {Path(at.tb_frame.f_code.co_filename).name} line {at.tb_lineno}"

    def failed(self, entry: Entry, seed: str | None, problem: Exception, now: int, broke: str = "") -> None:
        """A node that is down, or an answer made to break the check. It is tried again and keeps its place until then. Where the
        nodes are silent about the contract's code or differ, the answer is not to blame, and it is tried as often as it takes.
        A file on which the check `broke` twice in the same place does it every time, so it is not tried a third time."""
        tried, _, last = [*self.books.trouble.get(self.books.about(entry), [0, 0]), ""][:3]
        self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: could not be checked ({str(problem)[:400 if isinstance(problem, Unsettled) else 120]})")
        if isinstance(problem, Unsettled):
            self.books.trouble[self.books.about(entry)] = [tried, now + WAITS[0], last]
        elif broke and broke == last:
            self.decide(entry, seed, time.time(), Verdict(0.0, why=f"the check broke on this file twice in the same place ({broke})"))
        elif tried < len(WAITS):
            self.books.trouble[self.books.about(entry)] = [tried + 1, now + WAITS[tried], broke]
        else:
            self.decide(entry, seed, time.time(), Verdict(0.0, why=f"could not be checked {tried + 1} times"))

    def strike(self, hotkey: str, now: int) -> None:
        self.books.strikes[hotkey] = [self.books.strikes.get(hotkey, (0, 0))[0] + 1, now + DAY]

    def last_in_turn(self, hotkey: str, now: int) -> bool:
        """After STRIKES useless answers in a row, for a day: this miner's files are looked at when nobody else's are left, and
        no longer than LOOKS."""
        strikes, until = self.books.strikes.get(hotkey, (0, 0))
        return strikes >= STRIKES and now < until

    def settle(self, now: int) -> None:
        """Pay what is decided, from the front of each line. Afterwards others may have moved up, so it starts again."""
        books, settled = self.books, True
        while settled:
            settled = False
            for contract, line in self.lines(now).items():
                for entry in line:
                    seen = books.looked.get(books.about(entry))
                    # Where the best answer has as much as a program can get that is not the same, no long check is needed.
                    if not seen or (seen["long"] and books.ledger.best.get(contract, 0) < INEXACT):
                        break
                    self.close(entry, now)
                    settled = True
        books.save()

    def close(self, entry: Entry, now: int) -> None:
        verdict = self.books.looked.pop(self.books.about(entry))
        del verdict["long"]
        gained = self.books.ledger.settle(entry, verdict["score"], self.worth(entry))
        if gained:
            self.books.strikes[entry.hotkey] = [0, 0]
        else:
            self.strike(entry.hotkey, now)
        self.books.verdicts.append({"contract": entry.contract, "hotkey": entry.hotkey, "block": entry.block, "digest": entry.digest,
                                    "judged": now, "points": round(gained, 4), **verdict})
        self.say(f"{entry.hotkey[:8]} {entry.contract[:10]}: {verdict['score']:.3f} ({verdict['why'].splitlines()[0][:90]}) "
                 f"-> {gained:.2f} points" + (f". CHECK MISSING: {verdict['unchecked']}" if "unchecked" in verdict else ""))

    def ahead(self, now: int) -> list[Payment]:
        """What is decided but stands behind a long check. Where nobody has looked yet it ends: that could be the original
        of the answer behind it."""
        trial = Ledger(self.books.ledger.worth, dict(self.books.ledger.best))
        for line in self.lines(now).values():
            for entry in line:
                seen = self.books.looked.get(self.books.about(entry))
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
            seen = [self.books.looked.get(self.books.about(e)) for e in line]
            first = next((i for i, s in enumerate(seen) if not s or s["long"]), None)
            if first is not None and seen[first] and self.books.trouble.get(self.books.about(line[first]), (0, 0))[1] <= now:
                found.append((min((taken[e.hotkey in proven], self.used(e.hotkey)[1]) for e in line[first:]), line[first]))
        return min(found)[1] if found else None

    def check(self, entry: Entry, seed: str) -> Verdict:
        """The long check. It writes nothing into the books, because rounds go on meanwhile."""
        task, block, _ = self.tasks[entry.contract]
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

    async def round(self, chain, *, snapshot=None) -> dict[int, float]:
        """One pass: everything but the long checks. Reads only finalised blocks, so two validators see the same history."""
        self.now = now = snapshot[0] if snapshot else await chain.finalized_block()
        if self.books.spent_on != now // DAY:
            self.books.spent, self.books.spent_on = {}, now // DAY
        graph = snapshot[1] if snapshot else await chain.subnets.metagraph(self.netuid)
        members = [n.hotkey for n in graph.neurons]
        notes = await asyncio.gather(*(
            chain.identity.channel_commitment(netuid=self.netuid, hotkey_ss58=hotkey, block=now, **wire.CHANNEL)
            for hotkey in members))
        await self.read_orders(chain, now, graph.network_registered_at)
        if self.books.behind and (not self.searching or self.searching.done()):
            if self.searching and (problem := self.searching.exception()):
                self.say(f"searching older blocks for orders again after {type(problem).__name__}: {str(problem)[:120]}")
            self.searching = asyncio.create_task(self.search_behind())
        try:
            await asyncio.to_thread(self.open_tasks)
        except (NoBoard, RuntimeError) as problem:  # or no node gives a contract's code; what was paid before still counts
            if not self.books.ledger.payments:
                raise
            self.hurry = False
            self.say(f"nothing new is judged: {problem}")
        else:
            await self.look_up()
            await self.read_notes(chain, {h: (n.data, n.block) for h, n in zip(members, notes) if n})
            await self.look_through(chain, now)
            self.settle(now)
        if not snapshot:  # looking took minutes, and a weight goes to a seat. Whoever sits there now gets only his own pay
            graph = await chain.subnets.metagraph(self.netuid)
        seats, owner = {n.hotkey: n.uid for n in graph.neurons}, graph.owner_hotkey
        shares, _ = self.books.ledger.weights(now, set(seats), ahead=self.ahead(now))
        weights = {seats[h]: share for h, share in shares.items() if h != owner}
        # What nobody earned goes to the owner's uid, where the chain burns it.
        weights[seats[owner]] = max(0.0, 1.0 - sum(weights.values()))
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
    parser.add_argument("--orders-from", default=PUBLISHED, metavar="URL",
                        help="a validator that starts late begins with the orders this one published; '' = search all blocks first")
    parser.add_argument("--rounds", type=int, help="stop after so many rounds")
    parser.add_argument("--dry", action="store_true", help="judge and count, but set no weights")
    parser.add_argument("--local", action="store_true", help="allow answers from this machine (private chain only)")
    args = parser.parse_args()
    wallet = bt.Wallet(name=args.wallet, hotkey=args.hotkey, path=os.path.expanduser(args.wallet_path))
    validator = Validator(args.netuid, args.network, wallet, args.data, local=args.local, orders_from=args.orders_from,
                          board=Board.load(args.board) if args.board else None,
                          say=lambda text: print(time.strftime("%H:%M:%S", time.gmtime()),
                                                   text.encode("utf-8", "backslashreplace").decode(), flush=True))
    asyncio.run(validator.run(args.every, args.rounds, args.dry))


if __name__ == "__main__":
    main()
