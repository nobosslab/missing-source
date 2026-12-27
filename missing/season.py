"""Two weeks of the subnet in under a minute: who earns what, on the validator's own code.

Honest miners, a copier, junk senders, idle seats and a validator that lies play 1,000 rounds. Real are the validator
(validator.py), the ledger, the lists and digests, the auditor's comparison of weights, and the check: every different
source is compiled and held against the code of a real contract. Pretended are the chain, the file servers, the Ethereum
nodes and the clock, so it needs no key and no network. How several validators' weights become pay is Bittensor's own
business; `consensus` repeats its published formula.

Contracts, prices and the moments at which somebody hands in are made up from one seed. So this shows what the rules do
with these players. It does not show what a miner will earn."""
from __future__ import annotations

import asyncio
import json
import random
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as Thing

from . import orders, validator, wire
from .audit import compare_weights
from .board import Block, Board, Task
from .ledger import FLOOR
from .score import PARTS_SINCE, judge

ROOT = Path(__file__).parent.parent
ROUND = 100  # blocks between two rounds, 20 minutes. So 1,000 rounds are two weeks
OPENS = 10  # rounds until the next contract opens
GANG = 4  # seats that send junk for each new contract, three files each, before anybody else can hand in
BLUNDER = 101  # in this round an honest miner sends five empty files
PROGRAMS = {  # real contracts whose source is in this repository, and a small mistake that makes an answer inexact
    "truebit": ("tru.burn(amount);", "tru.burn(retirePrice);"), "klik-router": ("msg.sender == owner", "msg.sender != owner"),
    "fake-usdc": None, "sweep-helper": None}
PRICES = [2.0, 3.0, 4.6, 8.0, 15.0]  # points. The middle contract of the board of December 24 was worth 4.6
LOOK, SLOW = 2, 90  # seconds an honest file and a junk file take to check; after 90 the compiler is stopped (build.MAX_SECONDS)
LONGEST = -(-GANG * 3 * SLOW // validator.NEWCOMERS)  # rounds in which all junk for one contract is checked, at the validator's own limit
HONEST, COPIER = ("ada", "ben"), ("cem 1", "cem 2", "cem 3", "cem 4")
JUNK, IDLE = tuple(f"jon {n}" for n in range(1, 201)), tuple(f"sia {n}" for n in range(1, 21))
SEATS = ("owner", *HONEST, *COPIER, *JUNK, *IDLE)
LATE = 0.6  # the second validator starts when so much of the time is over, and looks only every second round
WHO = {"honest": HONEST, "copier": COPIER, "junk": JUNK, "idle seats": IDLE}


class Judge(validator.Validator):
    """The validator as it is, except that it takes its contracts from the season instead of from Ethereum."""

    def __init__(self, season: "Season"):
        super().__init__(0, "", None, Path("."), keep_books=False, say=lambda _: None)
        self.season = season

    def boards(self):
        return [Board("season", Block(1, 1, "0x"), [task for opened, task in self.season.tasks if opened <= self.now])]

    def vouch(self, board) -> None:
        pass

    def code(self, address: str, block: int) -> bytes:
        return self.season.codes[self.season.program[address]]


class Season:
    """The pretended chain and file servers, and the players."""

    def __init__(self, rounds: int = 1000, seed: int = 2026):
        self.rounds, self.dice, self.now = rounds, random.Random(seed), 0
        self.identity = self.subnets = self  # what the validator calls on the chain ends here
        self.answers = {name: json.loads((ROOT / "examples" / f"{name}.json").read_text()) for name in PROGRAMS}
        self.codes = {name: bytes.fromhex((ROOT / "test/data" / f"{name}.hex").read_text().strip()) for name in PROGRAMS}
        self.tasks: list[tuple[int, Task]] = []  # the block from which it is open, and the task
        self.program: dict[str, str] = {}  # address -> which of the real contracts it is
        self.notes, self.last, self.promised, self.files = {}, {}, set(), {}
        self.plan: dict[int, list[tuple[str, str, str]]] = {}  # round -> what honest miners hand in: miner, address, how
        self.sent, self.solved = Counter(), set()  # answers by miner; contracts for which an exact answer is out
        self.seconds, self.verdicts = 0.0, {}  # the pretended clock; what the real check said about each source

    # What a validator asks the chain and the miners' servers.
    async def finalized_block(self) -> int:
        return self.now

    async def metagraph(self, netuid, block=None):
        return Thing(neurons=[Thing(hotkey=h, uid=uid) for uid, h in enumerate(SEATS)], owner_hotkey="owner", network_registered_at=1)

    async def channel_commitment(self, hotkey_ss58, **_):
        return self.notes.get(hotkey_ss58)

    def fetch(self, base: str, name: str, **_) -> bytes:
        return self.files[name]

    def check(self, answer: dict, code: bytes, *, parts: bool = True):
        """The real check, once for each source. Its time is charged every time."""
        self.seconds += SLOW if answer.get("note", "").startswith("slow") else LOOK
        source = wire.digest(wire.pack({k: v for k, v in answer.items() if k not in ("address", "note")}) + code)
        if source not in self.verdicts:
            self.verdicts[source] = judge(answer, code, parts=parts)
        return self.verdicts[source]

    # What the players do.
    def promise(self, miner: str, block: int, rows: list[tuple[str, dict]]) -> None:
        """One list on the chain and the files behind it. A row says under which contract the file is named."""
        packed = [(address, wire.pack(answer)) for address, answer in rows]
        listing = wire.pack({"hotkey": miner, "before": self.last.get(miner),
                             "answers": [{"address": address, "sha256": wire.digest(raw)} for address, raw in packed]})
        for raw in (listing, *(raw for _, raw in packed)):
            self.files[wire.digest(raw)] = raw
        self.last[miner] = [block, wire.digest(listing)]
        self.promised.add((block, miner, wire.digest(listing)))
        self.notes[miner] = Thing(data=wire.Note(wire.digest(listing), "http://files").text(), block=block)
        self.sent[miner] += len(rows)

    def answer(self, address: str, how: str) -> dict:
        """exact; near: one mistake in one function; extra: a public function too many; empty; broken: it does not compile."""
        name = self.program[address]
        given = self.answers[name] | {"address": address}
        file, contract = given["contract"].split(":")
        if how == "near":
            old, new = PROGRAMS[name]
            given["sources"] = {file: text.replace(old, new) for file, text in given["sources"].items()}
        elif how == "extra":
            given["sources"] = given["sources"] | {file: " function extra() public { } }".join(given["sources"][file].rsplit("}", 1))}
        elif how in ("empty", "broken"):
            given["sources"] = {file: f"contract {contract} {'{ }' if how == 'empty' else ''}"}
        return given

    def open_contract(self, number: int, block: int) -> str:
        name, worth = self.dice.choice(list(PROGRAMS)), self.dice.choice(PRICES)
        address = f"0x{number + 1:040x}"
        self.program[address] = name
        self.tasks.append((block, Task(address, address, 3, 100, 100, self.answers[name]["compiler"], worth, program=address)))
        first, second = self.dice.sample(HONEST, 2)
        solved = number * OPENS + 1 + int(30 * self.dice.random() ** 2)  # often at once, sometimes ten hours later
        luck = self.dice.random()
        if luck < 0.3 and PROGRAMS[name]:  # one is close, the other gets it right later
            self.plan.setdefault(solved, []).append((first, address, "near"))
            self.plan.setdefault(solved + 10, []).append((second, address, "exact"))
        elif luck < 0.85:  # and what is left stays unsolved
            self.plan.setdefault(solved, []).append((first, address, "exact"))
        return address

    def play(self, number: int) -> None:
        """One round. Junk is promised first, then honest work. Files are public at once, and the copier needs five blocks."""
        block = (number - 1) * ROUND
        if (number - 1) % OPENS == 0:
            fresh = self.open_contract((number - 1) // OPENS, block)
            for n in range(GANG):  # other seats for each contract, because after five useless answers a seat comes last
                miner = JUNK[((number - 1) // OPENS * GANG + n) % len(JUNK)]
                self.promise(miner, block + 1, [(fresh, self.answer(fresh, how) | {"note": f"slow {miner} {how}"}) for how in ("extra", "empty", "broken")])
        if number == BLUNDER:
            self.promise(HONEST[0], block + 5, [(fresh, self.answer(fresh, "empty") | {"note": f"{n}"}) for n in range(validator.STRIKES)])
        good, copies = {miner: [] for miner in HONEST}, ([], [], [])  # one list for each miner and round, as the miner program does it
        for miner, address, how in self.plan.pop(number, []):
            answer = self.answer(address, how) | {"note": f"{miner} {how}"}
            good[miner].append((address, answer))
            if how == "exact":
                self.solved.add(address)
            copies[0].append((address, answer))  # the file as it is
            copies[1].append((address, answer | {"note": "renamed"}))  # as if it were new
            if others := [task for opened, task in self.tasks if opened <= block and task.address not in self.solved]:
                copies[2].append((max(others, key=lambda task: task.worth).address, answer))  # and under the dearest contract still open
        for miner, rows in good.items():
            if rows:
                self.promise(miner, block + 10, rows)
        for n, rows in enumerate(copies):  # each kind from another seat: of two rows for one file in a list only the last counts
            if rows:
                self.promise(COPIER[(number + n) % len(COPIER)], block + 15, rows)


@contextmanager
def pretended(season: Season):
    """No network: these few functions are answered from the season."""
    async def raw_block(chain, number):
        return "0x", [p for p in season.promised if p[0] == number]

    async def time_of(chain, number):
        return PARTS_SINCE + 12 * number

    async def no_orders(*_, **__):
        for nothing in ():
            yield nothing

    changes = [(wire, "fetch", season.fetch), (wire, "raw_block", raw_block), (wire, "time_of", time_of), (orders, "read", no_orders),
               (wire, "promised_in", lambda found, hotkey, name: any(p[1:] == (hotkey, name) for p in found)),
               (validator, "judge", season.check),
               (validator, "time", Thing(monotonic=lambda: season.seconds, time=lambda: season.seconds))]
    kept = [(place, name, getattr(place, name)) for place, name, _ in changes]
    try:
        for place, name, new in changes:
            setattr(place, name, new)
        yield
    finally:
        for place, name, old in kept:
            setattr(place, name, old)


def consensus(stakes: list[float], rows: list[dict[int, float]], kappa: float = 0.5) -> dict[int, float]:
    """What miners get when validators disagree, by Bittensor's formula (bittensor.com/docs/internals/consensus): each
    weight is cut to the highest one that half of the stake supports, then stake decides. Bonds change only what validators get."""
    whole, uids = sum(stakes), {uid for row in rows for uid in row}
    ranks = {}
    for uid in uids:
        said = sorted(((row.get(uid, 0.0), stake / whole) for row, stake in zip(rows, stakes)), reverse=True)
        support, agreed = 0.0, 0.0
        for weight, stake in said:
            support += stake
            if support >= kappa:
                agreed = weight
                break
        ranks[uid] = sum(stake * min(weight, agreed) for weight, stake in said)
    total = sum(ranks.values())
    return {uid: rank / total for uid, rank in ranks.items()} if total else {}


async def simulate(rounds: int = 1000, seed: int = 2026, say=lambda _: None) -> Thing:
    season = Season(rounds, seed)
    with pretended(season):
        first, second, paid, waited, row, other = Judge(season), None, Counter(), 0, {}, {}
        for number in range(1, rounds + 1):
            season.play(number)
            season.now = number * ROUND
            row = await first.round(season)
            for uid, share in row.items():
                paid[SEATS[uid]] += share / rounds
            if number >= rounds * LATE and (rounds - number) % 2 == 0:
                second = second or Judge(season)
                other = await second.round(season)
            if number % 250 == 0:
                say(f"round {number:,} of {rounds:,}")
        while first.hurry or second.hurry:  # what did not fit into the last round, before the two are compared
            row, other = await first.round(season), await second.round(season)
        # Weights as the auditor compares them, in the units that the chain stores.
        members = {hotkey: uid for uid, hotkey in enumerate(SEATS)}
        lie = {members[COPIER[0]]: 1.0}  # the third validator gives everything to its friend
        audit = {who: compare_weights(second.books.ledger, members, "owner", season.now, season.now, said)[0]
                 for who, said in (("first", row), ("second", other), ("liar", lie))}
    honest = {e.digest: e.block for e in first.books.entries.values() if e.hotkey in HONEST}
    waited = max(((v["judged"] - honest[v["digest"]] + ROUND - 1) // ROUND for v in first.books.verdicts if v["digest"] in honest), default=0)
    points, judged = Counter(), Counter(v["hotkey"] for v in first.books.verdicts)
    for payment in first.books.ledger.payments:
        points[payment.hotkey] += payment.points
    most = max((sum(p.points for p in first.books.ledger.payments if p.contract == task.address) - task.worth for _, task in season.tasks))
    lies = {part: consensus([1 - part, part], [row, lie]).get(members[COPIER[0]], 0.0) for part in (0.1, 0.3, 0.49, 0.51)}
    return Thing(season=season, first=first, second=second, points=points, judged=judged, paid=paid, row=row, other=other, audit=audit, lies=lies,
                 waited=waited, over=most, same=audit["first"] == audit["second"] == "same")


def promises(it: Thing) -> list[tuple[bool, str]]:
    total = lambda who: sum(it.points[miner] for miner in WHO[who])
    return [
        (total("copier") == 0, "A copier earns nothing: not with the same file, not with a changed one, not under another contract."),
        (total("junk") == 0, "Junk earns nothing."),
        (total("idle seats") == 0, "A seat that hands in nothing earns nothing."),
        (total("honest") > 0 and it.over < 1e-9, "Honest work is paid, and no contract pays more than it is worth."),
        (it.waited <= LONGEST, f"{3 * GANG} slow junk files in front of a contract delay honest pay by {LONGEST} rounds at most. The longest wait was {it.waited}."),
        (it.same, "A validator that starts late and works at another pace comes to the same weights."),
        (it.audit["liar"] == "differs", "The audit finds the validator that lies."),
        (all(share == 0 for part, share in it.lies.items() if part < 0.5), "With less than half of the stake the liar moves no pay."),
    ]


def tell(it: Thing, say=print) -> bool:
    season = it.season
    say(f"{season.rounds:,} rounds, {season.now / 7200:.1f} days, {len(season.tasks)} contracts. "
        f"{len(season.verdicts)} different sources compiled, {sum(season.sent.values()):,} answers handed in.\n")
    say(f"{'':12}{'seats':>6}{'answers':>9}{'judged':>8}{'points':>9}{'average pay':>13}")
    for who, miners in WHO.items():
        say(f"{who:12}{len(miners):6}{sum(season.sent[m] for m in miners):9,}{sum(it.judged[m] for m in miners):8,}{sum(it.points[m] for m in miners):9.2f}"
            f"{sum(it.paid[m] for m in miners):13.2%}")
    say(f"{'burned':12}{'':6}{'':9}{'':8}{'':9}{it.paid['owner']:13.2%}   (fewer than {FLOOR:g} points a week are not all paid out)\n")
    say("A validator gives all its weight to the copier. The copier's share of the pay, by the liar's share of the stake:")
    say("  " + ", ".join(f"{part:.0%} of the stake: {share:.1%}" for part, share in it.lies.items()) + "\n")
    found = promises(it)
    for held, text in found:
        say(f"{'holds ' if held else 'FAILED'}  {text}")
    return all(held for held, _ in found)


def run(rounds: int = 1000, seed: int = 2026, say=print, progress=lambda _: None) -> bool:
    return tell(asyncio.run(simulate(rounds, seed, progress)), say)
