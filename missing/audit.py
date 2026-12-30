"""Judge again what the subnet has judged, without a key, and hold it against the verdicts we published.

It is the validator's own round, started from nothing: promises and orders from the chain, files from the miners, the same
judge, the same ledger. Two things take long and are left to --slow: running both programs for an answer that is not exact and
was promised before December 26, 2026 (up to 25 minutes each; later ones are compared like all others, see score.py), and
making the boards again from Ethereum (about five minutes a day). Without it the boards are our published files, and the
score of such an old answer is taken over from our verdicts. The last lines always say what was not repeated."""
from __future__ import annotations

import asyncio
import datetime
import json
import sys
import time
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

import bittensor as bt
import httpx
from bittensor.intents.weights import normalize

from . import orders, validator, wire
from .board import PUBLIC, Board, build_board
from .ledger import Ledger
from .score import INEXACT, Verdict
from .validator import DAY, FIRST_DAY, OPEN_DAYS, PUBLISHED, SEED_DELAY, Validator
from .witness import Differ

LOCKED = 1200  # blocks: new weights wait for the rate limit, then stay locked until an epoch ends
TRIES = 3


def get(where: str, name: str) -> bytes | None:
    """One published file, from our page or from a copy of it in a folder. None when it is not there."""
    if not where.startswith("https://"):
        file = Path(where) / name
        return file.read_bytes() if file.exists() else None
    reply = httpx.get(f"{where}/{name}", timeout=40, follow_redirects=True)
    if reply.status_code == 404:
        return None
    reply.raise_for_status()
    return reply.content


SILENT = "its miner's list cannot be read now"


class Auditor(Validator):
    """A validator without a key that starts with empty books and can lean on published ones."""

    def __init__(self, netuid: int, network: str, folder: Path, book: dict, days: list[Board], *, slow: bool = False, **more):
        super().__init__(netuid, network, None, folder, keep_books=False, **more)
        self.patience = 0  # nobody is paid here, so nothing waits for a second node; the line that it is missing is enough
        self.days, self.slow, self.leaned = days, slow, set()  # leaned: answers whose score was taken over from the book
        self.said = {(v["digest"], v["hotkey"]): v for v in book["verdicts"]}
        self.judged = book.get("judged", {})  # digest -> the block in which our validator decided
        self.unavailable: set[str] = set()  # contracts with orders whose events the archive no longer serves
        self.since: set[str] = set()  # ordered contracts whose source is public by now, opened again to repeat the rest
        self.tried: set[tuple] = set()  # orders for which that was tried
        self.then: dict[tuple, dict[str, tuple]] = {}
        self.clock = lambda block: datetime.datetime.now(datetime.timezone.utc)  # block -> when it was made

    def boards(self) -> list[Board]:
        return self.days

    def open_on(self, day: datetime.date, block: int | None = None) -> dict[str, tuple]:
        """Boards close at midnight. Orders close at a block, which may be partway through the day."""
        if block is None:
            left = self.clock(self.now) - datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(), datetime.timezone.utc)
            block = self.now - max(0, int(left.total_seconds() / 12))
        active = [o for o in self.books.orders if block - OPEN_DAYS * DAY < o["block"] <= block]
        key = day, tuple(o["block"] for o in active)
        if key not in self.then:
            other = Validator(self.netuid, self.network, None, self.folder, say=self.say, keep_books=False)
            other.hashes, other.vouched, other.patience = self.hashes, self.vouched, self.patience
            other.programs = self.programs
            other.now, other.books.orders = block, active
            other.boards = lambda: [b for b in self.days if 0 <= (day - datetime.date.fromisoformat(b.day)).days < OPEN_DAYS]
            other.open_tasks()
            self.then[key] = other.tasks
        return self.then[key]

    def unlisted_orders(self) -> list[dict]:
        """A buyer can have opened a contract that has closed or appeared on a board since.
        Read the original order, including its proxy, even after it has ceased to count for new work."""
        wanted = []
        for order in self.books.orders:
            if "opens" in order or "time" not in order:
                continue
            block = order["block"]
            place = self.open_on(self.clock(block).date(), block).get(order["contract"])
            if not place or place[2]:
                wanted.append(order)
        return wanted

    async def look_up(self) -> None:
        """Finish all the batches before settling. The last look-up could change the first price."""
        await self.all_batches()
        await self.open_public()

    async def open_public(self) -> None:
        """A source that came out after the order closes the contract to whoever looks now, because the mirror tells no date.
        Where we published a score it was open to us. So it is opened again, the answer is compiled and counts in the weights.
        Only one question stays: whether the source was public when it was ordered. The row says so."""
        scored, opened = {v["contract"] for v in self.said.values() if v["score"] is not None}, False
        for order in self.books.orders:
            key = order["contract"], order["block"]
            if order.get("why") != PUBLIC or key in self.tried:
                continue
            self.tried.add(key)
            try:
                task, block = await asyncio.to_thread(validator.look_up, order["contract"], order["time"], public_too=True)
            except Exception as problem:
                self.say(f"{order['contract'][:10]} is public by now and cannot be opened again: {str(problem)[:200]}")
                continue
            if task.address in scored:
                order.update(opens={"task": asdict(task), "block": asdict(block)}, why="")
                self.since.add(task.address)
                self.say(f"opened again although its source is public by now: {order['contract'][:10]}")
                opened = True
        if opened:
            await asyncio.to_thread(self.open_tasks)

    async def all_batches(self) -> None:
        if not self.pending_orders():
            return
        for attempt in range(TRIES):
            if attempt:
                for order in self.unread():
                    del order["again"]
            while self.asking or self.pending_orders():
                await super().look_up()
                if self.asking:
                    await self.asking
            if not self.unread():
                return

    def asked(self, entry) -> tuple | None:
        """The task as it was when the answer was judged, or on the first day it could be. None: it was not open."""
        judged, day = self.judged.get(entry.digest), datetime.timedelta(days=1)
        earliest = max(judged or 0, entry.block + SEED_DELAY)  # nobody can have judged it earlier
        if earliest > self.now:
            return None
        first = self.clock(earliest).date()
        last = first + day if judged else self.clock(self.now).date()  # a round that begins before midnight can end after it
        while first <= last:
            if place := self.open_on(first, earliest if judged else None).get(entry.contract):
                return place
            first += day
        return None

    def open_tasks(self) -> None:
        self.then.clear()  # an order may have been looked up meanwhile
        try:
            super().open_tasks()
        except Differ as problem:  # without the node that the others contradict it goes on at once, because nobody is paid here
            self.say(str(problem))
            super().open_tasks()
        for entry in list(self.books.entries.values()):  # what stands behind another address of the same program today
            if entry.contract not in self.tasks and (place := self.asked(entry)):
                self.tasks[entry.contract] = place
                self.books.ledger.worth[entry.contract] = self.worth(entry)

    def lines(self, now: int, **more) -> dict[str, list]:
        found = {contract: [e for e in line if self.asked(e)] for contract, line in super().lines(now, **more).items()}
        return {contract: line for contract, line in found.items() if line}

    def worth(self, entry) -> float:
        return self.as_asked(entry, super().worth, entry)

    def look(self, entry, seed, now) -> bool:
        return self.as_asked(entry, super().look, entry, seed, now)

    def as_asked(self, entry, work, *about):
        """Price and state are those of the board that was open when the answer was judged, not of the first ever."""
        kept, self.tasks[entry.contract] = self.tasks[entry.contract], self.asked(entry)
        try:
            return work(*about)
        finally:
            self.tasks[entry.contract] = kept

    def check(self, entry, seed: str) -> Verdict:  # for old answers only, like all that is "long"
        self.say(f"running both programs for the answer of block {entry.block:,}, up to 25 minutes")
        return self.as_asked(entry, super().check, entry, seed)

    def decide(self, entry, seed: str, started: float, verdict: Verdict, long: bool = False) -> None:
        """An old answer that is not exact needs the long check. Without --slow the score we published stands in for it, and
        where we published none, or one that no inexact answer can get, the answer waits."""
        said, key = self.said.get((entry.digest, entry.hotkey)), (entry.digest, entry.hotkey)
        self.say(f"judged the answer of block {entry.block:,} for {entry.contract[:10]} again")
        if long and not self.slow and said and said["score"] is not None and (said["exact"] or 0 <= said["score"] <= INEXACT):
            long = False
            if not said["exact"]:  # one that we called exact and is not is wrong, whatever a long check would say
                self.leaned.add(key)
                verdict = Verdict(said["score"], why=said["why"])
        super().decide(entry, seed, started, verdict, long)

    async def everything(self, chain, now: int, graph) -> None:
        """Rounds until nothing new comes. Nobody has to wait here for his turn or for the next try. `early` is what the
        weights rest on while the long checks still run."""
        left = TRIES
        while True:
            state = lambda: (len(self.books.verdicts), len(self.books.looked), len(self.books.entries), len(self.books.absent))
            before = state()
            await self.round(chain, snapshot=(now, graph))
            if self.walks:
                await asyncio.wait(self.walks.values())
                continue
            if self.asks:  # files that were not there. What came is looked at in another round
                await asyncio.wait(self.asks.values())
            self.early = replace(self.books.ledger, payments=self.books.ledger.payments + self.ahead(self.now))
            if self.slow:
                await self.long_checks(chain, None)
            if before == state():
                left -= 1
                if not (self.books.trouble or self.hurry) or not left:
                    return
            self.books.trouble.clear()
            self.books.strikes.clear()
            self.books.spent.clear()

    def unread(self) -> list[dict]:
        """Orders whose contract could not be looked up, because a public service did not answer."""
        return [order for order in self.books.orders if "again" in order]

    def public(self) -> set[str]:
        """Ordered contracts whose source is public now. The mirror tells no date, so nobody can say whether it was then."""
        return {o["contract"] for o in self.books.orders if o.get("why") == PUBLIC}

    def unjudged(self, entry) -> str:
        if entry.contract not in self.tasks:
            return "not on a board"
        if self.books.ledger.best.get(entry.contract, 0) >= 1:
            return "not judged, solved before"
        if not self.asked(entry):
            return "not on a board"
        if seen := self.books.looked.get(self.books.about(entry)):
            return "compiled: not exact" if seen["long"] else f"{'exact' if seen['exact'] else 'not exact'}, waits for an earlier one"
        return "waits"


def differences(entry, mine: dict, ours: dict, leaned: bool) -> list[str]:
    """The digest and miner identify a row. Check what it says about their promise even if the score was borrowed."""
    expected = {"contract": entry.contract, "block": entry.block}
    if mine["score"] is not None and ours["score"] is not None:
        expected.update({k: mine[k] for k in ("exact", "score", "points")})
        if not leaned and "share" in ours:  # older files had no share
            expected["share"] = mine["share"]
    elif ours["score"] is None:
        expected["points"] = 0
    return [f"{k} {ours.get(k)!r} instead of {v!r}" for k, v in expected.items() if ours.get(k) != v]


def words(v: dict | None) -> str:
    if v is None:
        return "nothing"
    if v["score"] is None:
        return v["why"]
    if not v["score"]:
        return f"0 points, {v['why'].splitlines()[0][:60]}"
    return ("exact" if v["exact"] else f"score {v['score']:.3f}") + f", {v['points']:.2f} points"


def compare_answers(auditor: Auditor, heard: int) -> list[tuple[str, str, str, str, str, str]]:
    """One row per answer. `heard` is the block of our last published round: what came later cannot be in it."""
    judged = {(v["digest"], v["hotkey"]): v for v in auditor.books.verdicts}
    said, rows = dict(auditor.said), []
    for entry in sorted(auditor.books.entries.values()):
        key = entry.digest, entry.hotkey
        mine = judged.get(key) or {"score": None, "why": auditor.unjudged(entry)}
        ours = said.pop(key, None)
        wrong, public = differences(entry, mine, ours, key in auditor.leaned) if ours else [], ""
        if wrong:
            word = "differs"
        elif entry.contract in auditor.since and mine["score"] is not None and ours and ours["score"] is not None:
            word, public = "not repeated", ", public by now"
        elif mine["score"] is None and ours and ours["score"] is not None and entry.contract in auditor.unavailable:
            word, mine = "not repeated", {"score": None, "why": "order unavailable in archive"}
        elif mine["score"] is None and ours and ours["score"] is not None and (mine["why"] == "waits" or auditor.unread()):
            word = "not repeated"  # its file or a node did not answer
        elif ours and ours["score"] is not None and mine["why"] == "not on a board" and entry.contract in auditor.public():
            word, mine = "not repeated", {"score": None, "why": "public by now"}
        elif key in auditor.leaned:
            word = "not repeated"
        elif ours is None or (ours["score"] is None and ours["why"] == "waits"):
            late = entry.block + SEED_DELAY > heard - (2 * DAY if ours else 0)  # ours may wait for a check or for a miner's pause
            word = "new" if late else "differs" if ours is None or mine["score"] is not None else "not repeated"
        else:
            word = "same" if mine["score"] == ours["score"] and (mine["score"] is not None or mine["why"] == ours["why"]) else "differs"
        detail = f" ({', '.join(wrong)})" if wrong else ""
        rows.append((word, f"{entry.block:,}", entry.hotkey, entry.contract,
                     ("compiled: not exact" if key in auditor.leaned else words(mine)) + public, words(ours) + detail))
    for ours in said.values():
        word, why = ("not repeated", SILENT) if ours["hotkey"] in auditor.silent else ("differs", "no such promise on the chain")
        rows.append((word, f"{ours['block']:,}", ours["hotkey"], ours["contract"], why, words(ours)))
    return rows


def shares(ledger: Ledger, members: dict[str, int], owner: str, now: int, count: int) -> dict[int, float]:
    """The weights after the first `count` paid answers, as the validator would send them."""
    then = replace(ledger, payments=ledger.payments[:count])
    paid = {members[h]: share for h, share in then.weights(now, set(members))[0].items() if h != owner}
    return {**paid, members[owner]: max(0.0, 1.0 - sum(paid.values()))}


def compare_weights(ledger: Ledger, members: dict[str, int], owner: str, now: int, sent: int, chain: dict[int, float]) -> tuple[str, str]:
    """Weights open on the chain an epoch after they are sent, so the last answers may still be missing there."""
    ledger = replace(ledger, payments=sorted(ledger.payments, key=lambda payment: payment.block))
    # Compare in the units the SDK can actually send. A fixed tolerance can hide a whole small payment.
    def units(row):
        uids = sorted(row)
        return normalize(uids, [row[uid] for uid in uids])

    there = units(chain)
    times = [now]
    if now - LOCKED <= sent <= now:
        times.append(sent)
    times.append(max(0, now - LOCKED))
    for count in range(len(ledger.payments), -1, -1):
        late = ledger.payments[count:]
        if late and now - late[0].block > LOCKED:
            break
        for at in times:
            if units(shares(ledger, members, owner, at, count)) == there:
                behind = len(late) + sum(p.block > at for p in ledger.payments[:count])
                if behind:
                    return "same", f"{behind} of the last answers not in them yet, allowing {LOCKED} blocks for new weights"
                return "same", f"matches at block {at:,}" if at != now else ""
    return "differs", "judged again they would be " + show(shares(ledger, members, owner, now, len(ledger.payments)), members[owner])


def show(weights: dict[int, float], owner: int) -> str:
    seats = [f"seat {uid} {share:.2%}" for uid, share in sorted(weights.items()) if uid != owner and share]
    return ", ".join([*seats, f"owner seat {weights.get(owner, 0):.2%}"])


def make_board(day: str, folder: Path, coin_price) -> Board:
    return build_board(datetime.date.fromisoformat(day), keep=folder / "fees", coin_price=coin_price)


def load_boards(where: str, book: dict, folder: Path, say, coin_price=None) -> tuple[list[Board], list[str], list[str]]:
    """The published boards, each held against the digest in our verdicts. One that is not published is made here."""
    found, made, wrong = [], [], []
    for day, facts in sorted(book["boards"].items()):
        if datetime.date.fromisoformat(day).isoformat() != day:
            raise ValueError("the published board needs a date in YYYY-MM-DD format")
        file = folder / "boards" / f"{day}.json"
        try:
            board = Board.load(file)
        except (OSError, ValueError, KeyError, TypeError):
            board = None
        if not board or board.digest != facts["digest"]:
            file.parent.mkdir(parents=True, exist_ok=True)
            if raw := get(where, f"boards/{day}.json"):
                file.write_bytes(raw)
            else:
                say(f"our board of {day} is not published, so it is made from Ethereum: about five minutes")
                make_board(day, folder, coin_price).save(file)
                made.append(day)
            board = Board.load(file)
        if board.digest != facts["digest"] or board.day != day:
            wrong.append(day)
        found.append(board)
    return found, made, wrong


def boards_again(auditor: Auditor, say) -> list[tuple[str, str]]:
    """Make those boards again that set the price of a judged contract. Slow, and hard on public nodes."""
    rows = []
    wanted: dict[str, list] = {}
    for verdict in auditor.books.verdicts:
        task, block, order = auditor.asked(auditor.books.entries[verdict["digest"] + verdict["hotkey"]])
        if not order:
            board = next(b for b in auditor.days if b.block == block)
            wanted.setdefault(board.day, [board]).append(task)
    for day, (board, *tasks) in sorted(wanted.items()):
        say(f"making the board of {day} from Ethereum")
        try:
            again = make_board(day, auditor.folder, auditor.coin_price)
        except RuntimeError as problem:
            rows.append(("not repeated", f"board of {day}: {str(problem)[:120]}"))
            continue
        prices = {t.address.lower(): t.worth for t in again.tasks}
        wrong = [t.address for t in tasks if prices.get(t.address.lower()) != t.worth]
        if again.digest == board.digest:
            rows.append(("same", f"board of {day}: {len(again.tasks)} contracts, digest {again.digest[:10]}…"))
        elif wrong:
            rows.append(("differs", f"board of {day}: another price, or no place on it, for {', '.join(wrong)}"))
        else:
            rows.append(("same", f"board of {day}: the prices of our judged contracts. Elsewhere it differs, which happens when a source was published since"))
    return rows


async def audit(chain, netuid: int, network: str, folder: Path, where: str, slow: bool, say, tell=print, **more) -> bool:
    """True when nothing differs."""
    began = time.monotonic()
    raw = get(where, "verdicts/one.json")
    if raw is None:
        raise SystemExit(f"no published verdicts at {where}")
    book = json.loads(raw)
    if not book["last_round"]:
        raise SystemExit("our validator has just started and has published no verdict yet")
    auditor = Auditor(netuid, network, folder, book, [], slow=slow, say=say, **more)
    days, made, wrong = await asyncio.to_thread(load_boards, where, book, folder, say, auditor.coin_price)
    auditor.days = days
    now = await chain.finalized_block()
    graph = await chain.subnets.metagraph(netuid, block=now)
    members, owner = {n.hotkey: n.uid for n in graph.neurons}, graph.owner_hotkey
    sent = next(n.last_update for n in graph.neurons if n.hotkey == owner)
    at, said = await chain.timestamp(now), datetime.datetime.fromisoformat(book["last_round"])
    heard = now - int((at - said).total_seconds() / 12)
    auditor.clock = lambda block: at - datetime.timedelta(seconds=12 * (now - block))
    say(f"reading the promises of {len(members)} seats and the orders")
    found, since = [], max(graph.network_registered_at, now - wire.FREE + 1) if slow else now + 1
    discarded: set[int] = set()
    for block in sorted({o["block"] for o in book["orders"] if o["block"] < since}):
        found += [o async for o in orders.read(chain, netuid, block, block, discarded=discarded)]
    if slow:
        say(f"reading every block from {since:,} on, {now - since + 1:,} of them")
        found += [o async for o in orders.read(chain, netuid, since, now, discarded=discarded)]
    auditor.unavailable = {o["contract"] for o in book["orders"] if o["block"] in discarded}
    auditor.unavailable.update(c for c, fact in book.get("ordered", {}).items() if fact["block"] in discarded)
    auditor.books.orders = [dict(o) for o in found]
    auditor.books.read_to = now
    await auditor.everything(chain, now, graph)
    on_chain = (await chain.weights.weights(netuid, block=now)).get(members[owner], {})

    rows = compare_answers(auditor, heard)
    short = lambda contract: f"{contract[:10]}…{contract[-6:]}"
    place = lambda hotkey: f"seat {members[hotkey]}" if hotkey in members else hotkey[:8]
    table = [("", "promised in", "by", "contract", "judged again", "published")]
    table += [(word, block, place(hotkey), short(contract), again, ours) for word, block, hotkey, contract, again, ours in rows]
    wide = [max(len(row[i]) for row in table) for i in range(6)]
    tell(f"Subnet {netuid}, read from the chain at block {now:,}, without a key.\n"
         f"Our verdicts as of {said:%b} {said.day}, {said:%H:%M} UTC: {where}/verdicts/one.json\n")
    for row in table:
        tell("  ".join(cell.ljust(width) for cell, width in zip(row, wide)).rstrip())
    tell("")

    verdicts, missing = [row[0] for row in rows], []
    line = lambda word, text: (verdicts.append(word), tell(f"{word.ljust(wide[0])}  {text}"))
    word, note = min((compare_weights(ledger, members, owner, now, sent, on_chain) for ledger in (auditor.books.ledger, auditor.early)),
                     key=lambda found: found[0] != "same")
    line(word, f"weights on the chain: {show(on_chain, members[owner])}" + (f". {note[0].upper()}{note[1:]}." if note else ""))
    key = lambda o: (o["contract"], o["block"], round(o["alpha"], 2))
    on_boards = {task.address.lower() for board in days for task in board.tasks}  # orders that opened nothing we need not name
    listed = Counter(key(o) for o in book["orders"] if o["block"] not in discarded)
    seen = Counter(key(o) for o in found if o["block"] <= heard)
    needed = Counter(key(o) for o in auditor.books.orders if o["block"] <= heard and (o["contract"] in on_boards or auditor.meant(o)))
    if listed or needed:
        line("same" if needed <= listed <= seen else "differs", f"orders on the chain: {seen.total()}, we published {listed.total()}")
    if discarded:
        line("not repeated", "order events unavailable in the archive at " + ", ".join(str(b) for b in sorted(discarded)))
    for day in wrong:
        line("differs", f"board of {day}: its file is not the one our verdicts name")
    due = [(said - datetime.timedelta(days=n)).date() for n in range(OPEN_DAYS)]
    for day in sorted(day for day in due if day >= FIRST_DAY and str(day) not in book["boards"]):
        if day == said.date():
            missing.append(f"The board of {day}: it was not made yet when we published.")
        else:
            line("differs", f"board of {day}: we published none")
    if twice := len(book["verdicts"]) - len(auditor.said):
        line("differs", f"answers that we name more than once: {twice}")
    if made and not wrong:
        line("same", f"boards made from Ethereum: {', '.join(made)}")
    if slow:
        again = await asyncio.to_thread(boards_again, auditor, say)
        for word, text in again:
            line(word, text)
        if rest := [board.day for board in days if board.day not in made and not any(board.day in text for _, text in again)]:
            missing.append(f"Boards that set no price of a judged contract: {', '.join(rest)}.")

    tell(f"\n{verdicts.count('same')} same, {verdicts.count('differs')} differ, {verdicts.count('not repeated')} not repeated"
         + (f", {verdicts.count('new')} newer than our last publication" if "new" in verdicts else "") + f". {time.monotonic() - began:.0f} seconds.")
    left = missing
    if auditor.judged:
        left.append("The decision blocks come from the published verdicts. The board dates assume 12 seconds per block.")
    if single := sum("unchecked" in v for v in auditor.books.verdicts):
        left.append(f"For {single} verdicts only one Ethereum node confirmed the code during this check.")
    if hidden := sum(row[4].endswith("public by now") for row in rows):
        left.append(f"Ordered contracts whose source is public by now: {hidden}. Whether it was when they were ordered, the services do not tell."
                    + (" We compiled their answers again all the same." if auditor.since else ""))
    if auditor.leaned:
        some = "One answer from before December 26 is" if len(auditor.leaned) == 1 else f"{len(auditor.leaned)} answers from before December 26 are"
        left.append(f"{some} not the program on Ethereum: that was compiled again. How much it gets right was not, that took up to 25 minutes each. "
                    "The points of later answers for the same contract rest on our published score.")
    if missed := [r for r in rows if r[0] == "not repeated" and r[4] in ("waits", "not on a board")]:
        left.append(f"Files or Ethereum nodes that did not answer: {len(missed)}. Run it again.")
    if gone := sum(row[4] == SILENT for row in rows):
        left.append(f"Answers of miners whose server no longer gives their list: {gone}. The list names the files, and only its digest is on the chain.")
    if not slow:
        if len(made) < len(days):
            left.append(f"The boards, which set what a contract is worth: we took {len(days) - len(made)} from our published files and checked only their digests.")
    if since > graph.network_registered_at:
        left.append("Whether we left out an order: only the blocks that we name were read."
                    if not slow else f"Whether we left out an order before block {since:,}: the public node gives older blocks too slowly.")
    if left:
        tell("\nNot repeated:\n" + "\n".join(f"- {text}" for text in left) + ("" if slow else "\n`uv run missing audit --slow` repeats more of it."))
    return "differs" not in verdicts


def run(args) -> None:
    say = lambda text: print(f"  … {text}", file=sys.stderr, flush=True)

    async def go() -> bool:
        async with bt.Subtensor(args.network) as chain:
            return await audit(chain, args.netuid, args.network, args.folder, args.published.rstrip("/"), args.slow, say)

    try:
        matched = asyncio.run(go())
    except (httpx.HTTPError, bt.ChainError, OSError, ValueError, KeyError) as problem:
        raise SystemExit(f"Could not finish the audit. {type(problem).__name__}: {str(problem)[:180]}") from None
    if not matched:
        sys.exit(1)
