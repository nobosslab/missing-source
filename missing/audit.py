"""Judge again what the subnet has judged, without a key, and hold it against the verdicts we published.

It is the validator's own round, started from nothing: promises and orders from the chain, files from the miners, the same
judge, the same ledger. Two things take long and are left to --slow: running both programs when an answer is not exact
(up to 25 minutes each), and making the boards again from Ethereum (about five minutes a day). Without it the boards are
our published files, and a score below 1 is taken over from our verdicts. The last lines always say what was not repeated."""
from __future__ import annotations

import asyncio
import datetime
import json
import sys
import time
from pathlib import Path

import bittensor as bt
import httpx

from . import orders, wire
from .board import Board, build_board
from .chain import code_at
from .ledger import Ledger
from .score import Verdict, judge
from .validator import SEED_DELAY, Validator

PUBLISHED = "https://nobosslab.github.io/missing-source-answers"
NOT_THE_SAME = "not the same program"  # what the judge says when only an exact answer could count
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


class Auditor(Validator):
    """A validator without a key that starts with empty books and can lean on published ones."""

    def __init__(self, netuid: int, network: str, folder: Path, book: dict, days: list[Board], *, slow: bool = False, **more):
        (Path(folder) / "books.json").unlink(missing_ok=True)  # code, boards and state from before may stay, verdicts not
        super().__init__(netuid, network, None, folder, **more)
        self.days, self.slow, self.leaned = days, slow, set()  # leaned: answers whose score was taken over from the book
        self.wishes: list[dict] = []  # orders that no judged answer has met yet
        self.said = {(v["digest"], v["hotkey"]): v for v in book["verdicts"]}

    def boards(self) -> list[Board]:
        return self.days

    def code(self, address: str, block: int) -> bytes:
        """Code that is deployed stays as it is, so today's copy will do. Every node has it, archives are slow and few."""
        file = self.folder / "code" / f"{address.lower()}.hex"
        if not file.exists() and (code := code_at(address)):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(code.hex())
        return super().code(address, block)

    def judge_entry(self, entry, seed: str, now: int) -> bool:
        """First only the question whether it is exact: a second, and no old state is needed for it."""
        said, key = self.said.get((entry.digest, entry.hotkey)), (entry.digest, entry.hotkey)
        self.say(f"judging the answer of block {entry.block:,} for {entry.contract[:10]} again")
        # An order raises the worth for answers that are judged after it, not for those before.
        until = (said or {}).get("judged") or entry.block + SEED_DELAY
        self.books.orders += [o for o in self.wishes if o["contract"] == entry.contract and o["block"] <= until]
        self.wishes = [o for o in self.wishes if o not in self.books.orders]
        self.open_tasks()
        task, block = self.tasks[entry.contract]
        try:
            answer = json.loads(wire.fetch(self.books.notes[entry.hotkey][1], entry.digest, local=self.local))
            assert answer["address"].lower() == entry.contract
            verdict = judge(answer, self.code(task.address, block.number))
        except Exception:  # the validator's own way knows what to do with a file or a node that is not there
            return super().judge_entry(entry, seed, now)
        if verdict.why == NOT_THE_SAME:
            if self.slow or not said or said["score"] is None or said["exact"]:
                return super().judge_entry(entry, seed, now)
            self.leaned.add(key)
            verdict = Verdict(said["score"], why=said["why"])
        points = self.books.ledger.settle(entry, verdict.score)
        self.books.verdicts.append({"digest": entry.digest, "hotkey": entry.hotkey, "contract": entry.contract,
                                    "block": entry.block, "points": round(points, 4), **verdict.as_dict()})
        return True

    async def everything(self, chain) -> None:
        """Rounds until nothing new comes. Nobody has to wait here for a pause or for the next try."""
        left = TRIES
        while True:
            judged = len(self.books.verdicts)
            await self.round(chain)
            if len(self.books.verdicts) == judged:
                left -= 1
                if not self.books.trouble or not left:
                    return
            self.books.trouble.clear()
            self.books.strikes.clear()

    def unjudged(self, contract: str) -> str:
        if contract not in self.tasks:
            return "not on a board"
        return "not judged, solved before" if self.books.ledger.best.get(contract, 0) >= 1 else "waits"


def same(a: dict, b: dict) -> bool:
    if a["score"] is None or b["score"] is None:
        return a["score"] is b["score"] and a["why"] == b["why"]
    return bool(a["exact"]) == bool(b["exact"]) and abs(a["score"] - b["score"]) < 1e-6 and abs(a["points"] - b["points"]) < 1e-3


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
        mine = judged.get(key) or {"score": None, "why": auditor.unjudged(entry.contract)}
        ours = said.pop(key, None)
        if mine["why"] == "waits" and ours and ours["score"] is not None:
            word = "not repeated"  # its file or a node did not answer
        elif key in auditor.leaned:
            word = "not repeated"
        elif ours is None or ours["why"] == "waits":
            late = entry.block + SEED_DELAY > heard or ours is not None
            word = "new" if late else "differs"
        else:
            word = "same" if same(mine, ours) else "differs"
        rows.append((word, f"{entry.block:,}", entry.hotkey, entry.contract,
                     "compiled: not exact" if key in auditor.leaned else words(mine), words(ours)))
    for ours in said.values():
        rows.append(("differs", f"{ours['block']:,}", ours["hotkey"], ours["contract"], "no such promise on the chain", words(ours)))
    return rows


def shares(ledger: Ledger, members: dict[str, int], owner: str, now: int, count: int) -> dict[int, float]:
    """The weights after the first `count` paid answers, as the validator would send them."""
    then = Ledger(ledger.worth, ledger.best, ledger.payments[:count], ledger.settled)
    paid = {members[h]: share for h, share in then.weights(now, set(members))[0].items() if h != owner}
    return {**paid, members[owner]: max(0.0, 1.0 - sum(paid.values()))}


def compare_weights(ledger: Ledger, members: dict[str, int], owner: str, now: int, sent: int, chain: dict[int, float]) -> tuple[str, str]:
    """Weights open on the chain an epoch after they are sent, so the last answers may still be missing there."""
    alike = lambda a, b: all(abs(a.get(uid, 0) - b.get(uid, 0)) < 1e-4 for uid in a.keys() | b.keys())
    for count in range(len(ledger.payments), -1, -1):
        late = ledger.payments[count:]
        if any(now - payment.block > 7200 for payment in late):
            break
        if any(alike(shares(ledger, members, owner, at, count), chain) for at in (now, sent, now - LOCKED)):
            return "same", f"{len(late)} of the last answers not in them yet, new weights stay locked for about an hour" if late else ""
    return "differs", "judged again they would be " + show(shares(ledger, members, owner, now, len(ledger.payments)), members[owner])


def show(weights: dict[int, float], owner: int) -> str:
    seats = [f"seat {uid} {share:.2%}" for uid, share in sorted(weights.items()) if uid != owner and share]
    return ", ".join([*seats, f"burned {weights.get(owner, 0):.2%}"])


def make_board(day: str, folder: Path, coin_price) -> Board:
    return build_board(datetime.date.fromisoformat(day), keep=folder / "fees", coin_price=coin_price)


def load_boards(where: str, book: dict, folder: Path, say, coin_price=None) -> tuple[list[Board], list[str], list[str]]:
    """The published boards, each held against the digest in our verdicts. One that is not published is made here."""
    found, made, wrong = [], [], []
    for day, facts in sorted(book["boards"].items()):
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
        if board.digest != facts["digest"]:
            wrong.append(day)
        found.append(board)
    return found, made, wrong


def boards_again(auditor: Auditor, say) -> list[tuple[str, str]]:
    """Make those boards again that set the price of a judged contract. Slow, and hard on public nodes."""
    rows, first = [], {}
    for board in auditor.days:
        for task in board.tasks:
            first.setdefault(task.address.lower(), (board, task))
    wanted: dict[str, list] = {}
    for contract in {v["contract"] for v in auditor.books.verdicts}:
        board, task = first[contract]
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
    graph = await chain.subnets.metagraph(netuid)
    members, owner = {n.hotkey: n.uid for n in graph.neurons}, graph.owner_hotkey
    sent = next(n.last_update for n in graph.neurons if n.hotkey == owner)
    at, said = await chain.timestamp(now), datetime.datetime.fromisoformat(book["last_round"])
    heard = now - int((at - said).total_seconds() / 12)
    say(f"reading the promises of {len(members)} seats and the orders")
    found = []
    if slow:
        say(f"reading every block since the subnet began, {now - graph.network_registered_at:,} of them")
        found = [o async for o in orders.read(chain, netuid, graph.network_registered_at, now)]
    else:
        for block in sorted({o["block"] for o in book["orders"]}):
            found += [o async for o in orders.read(chain, netuid, block, block)]
    auditor.wishes = [{name: o[name] for name in ("contract", "alpha", "block")} for o in found]
    auditor.books.read_to = now
    await auditor.everything(chain)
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

    verdicts = [row[0] for row in rows]
    line = lambda word, text: (verdicts.append(word), tell(f"{word.ljust(wide[0])}  {text}"))
    word, note = compare_weights(auditor.books.ledger, members, owner, now, sent, on_chain)
    line(word, f"weights on the chain: {show(on_chain, members[owner])}" + (f". {note[0].upper()}{note[1:]}." if note else ""))
    key = lambda o: (o["contract"], o["block"], round(o["alpha"], 2))
    listed, seen = {key(o) for o in book["orders"]}, {key(o) for o in found if o["contract"] in auditor.tasks and o["block"] <= heard}
    if listed or seen:
        line("same" if listed == seen else "differs", f"orders on the chain: {len(seen)}, we published {len(listed)}")
    for day in wrong:
        line("differs", f"board of {day}: its file is not the one our verdicts name")
    if made and not wrong:
        line("same", f"boards made from Ethereum: {', '.join(made)}")
    if slow:
        for word, text in await asyncio.to_thread(boards_again, auditor, say):
            line(word, text)

    tell(f"\n{verdicts.count('same')} same, {verdicts.count('differs')} differ, {verdicts.count('not repeated')} not repeated"
         + (f", {verdicts.count('new')} newer than our last publication" if "new" in verdicts else "") + f". {time.monotonic() - began:.0f} seconds.")
    left = []
    if auditor.leaned:
        some = "One answer is" if len(auditor.leaned) == 1 else f"{len(auditor.leaned)} answers are"
        left.append(f"{some} not the program on Ethereum: that was compiled again. How much it gets right was not, that takes up to 25 minutes each. "
                    "The points of later answers for the same contract rest on our published score.")
    if missed := [r for r in rows if r[0] == "not repeated" and r[4] == "waits"]:
        left.append(f"Files or Ethereum nodes that did not answer: {len(missed)}. Run it again.")
    if not slow:
        if len(made) < len(days):
            left.append(f"The boards, which set what a contract is worth: we took {len(days) - len(made)} from our published files and checked only their digests.")
        left.append("Whether we left out an order: only the blocks that we name were read.")
    if left:
        tell("\nNot repeated:\n" + "\n".join(f"- {text}" for text in left) + ("" if slow else "\n`uv run missing audit --slow` repeats these too."))
    return "differs" not in verdicts


def run(args) -> None:
    say = lambda text: print(f"  … {text}", file=sys.stderr, flush=True)

    async def go() -> bool:
        async with bt.Subtensor(args.network) as chain:
            return await audit(chain, args.netuid, args.network, args.folder, args.published.rstrip("/"), args.slow, say)

    if not asyncio.run(go()):
        sys.exit(1)
