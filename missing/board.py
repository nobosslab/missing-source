"""Which contracts are open today, and what each is worth. Everybody who builds the board of a day gets the same list.

Putting one's own contract on the board
---------------------------------------
Somebody can deploy a contract whose source he keeps, have his own wallets call it, wait until it is on the board
and hand in the source. What takes the gain out of it, on boards from December 26, 2026 on: a contract is worth half
of the base fees its callers burned at most (fees.py). He is that caller. What stands in the way besides:

- The code must be older than the whole sample (`days`), so a contract cannot be made for a board already known.
  A proxy must point to the same target at the start and at the end of it, or one busy proxy could lend its calls
  to a new fake every day.
- A sender counts only if it had sent MIN_NONCE transactions before the sample began. Wallets must be prepared
  weeks ahead, each for the price of a few transfers.
- MIN_USERS different senders, seen in MIN_BLOCKS different sampled blocks. Only one block in 336 is read (300 of
  14 days), one from each stretch of an hour, and which ones is not known before. So a burst of an hour is worth
  nothing. For an even chance on a given day about 900 calls from many wallets must be spread over the two weeks. With
  400 calls on one day the chance to be on at least one of the next 14 boards is about 80%.
- Users are counted up to MAX_USERS and enter as a logarithm: twice the wallets add one step, not twice the pay.
  Every sender counts once, however many copies or proxies of the code he calls.
- Equal code is one task, addresses and 32-byte constants ignored, so each further fake needs a really different
  program, its own deployment and its own calls, and is paid once. While it is open, no later board opens it again
  at another address (validator.py).

Honest limits. Boards of December 23 to 25 have no such rule: a fake with 13,500 instructions is worth about 35 points
there and costs about 35 million gas. The last of them closes on January 8, 2027. Real owners who hand in their own
source are paid too; that is wanted, because the source becomes public, but it also pays for having kept it back.
Whoever builds the first block of the day can try many hashes and so choose among samples, so from RANDAO_SINCE on the
sample comes from the chain's own random number, which that builder can only take or leave. Source that is published
only somewhere else (a repository, another chain) is not noticed.

Same list for everybody
-----------------------
Everything from Ethereum is read at fixed, final blocks. Sourcify tells when a source came in, so later ones are
ignored. The mirror tells no date: a source that appears there during the day is missing from boards built later.
A contract whose lookup failed is not called unpublished: it is left out and named in `unsure`, and with too many
of those there is no board at all.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import math
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import solcx
from eth_hash.auto import keccak

from . import chain, fees, witness
from .bytecode import live_code, solc_version, split_metadata
from .fees import choose
from .state import ARCHIVES

MIN_USERS, MIN_BLOCKS, MAX_USERS, MIN_NONCE = 3, 3, 256, 5
MAX_CALLS, MAX_INPUT = 20, 2048
COPIES_ASKED = 5  # of equal contracts, how many are looked up before the code counts as unpublished
MAX_UNSURE = 0.02
RANDAO_SINCE = date(2026, 12, 23)
OLDEST_SOLC = (0, 4, 22)
PATIENCE = 180  # seconds one question may take, all tries together
SHORT = 40  # the same where several nodes are asked, because the others can answer too
LARGEST = {"https://eth.drpc.org": 3, "https://eth-mainnet.public.blastapi.io": 20}  # questions these take at once; the others take all
SOURCIFY = "https://sourcify.dev/server/v2/contract/1/"
MIRROR = ("https://api.routescan.io/v2/network/mainnet/evm/1/etherscan/api"
          "?module=contract&action=getsourcecode&address=")
IMPLEMENTATION = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
BEACON = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"
OLD_OPENZEPPELIN = "0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3"
SLOTS = (IMPLEMENTATION, BEACON, OLD_OPENZEPPELIN)
SMALL = 3000
CALL_FAILED = re.compile("revert|out ?of ?gas|opcode|jump|stack|static|halt|evm ?error|protection|out of bounds", re.I)
CLONE = bytes.fromhex("363d3d373d3d3d363d73"), bytes.fromhex("5af43d82803e903d91602b57fd5bf3")

_http = httpx.Client(timeout=40, limits=httpx.Limits(max_connections=6))


@dataclass(frozen=True)
class Block:
    number: int
    timestamp: int
    hash: str


@dataclass
class Task:
    address: str  # the contract that holds the code
    at: str  # whose state is used: the proxy, or the same address
    users: int
    live: int
    size: int
    solc: str
    worth: float
    calls: list[dict] = field(default_factory=list)  # {"caller", "value", "input"}
    burned: float | None = None  # ETH that its callers burned in two weeks; boards before fees.SINCE do not say
    program: str | None = None  # the same for equal code at another address (shape)


@dataclass
class Board:
    day: str
    block: Block
    tasks: list[Task]
    unsure: list[str] = field(default_factory=list)  # left out, because a lookup failed
    counts: dict = field(default_factory=dict)
    prices: dict | None = None  # what turned the burned ETH into points

    def _plain(self) -> dict:
        """What an old board does not have is left out, so that its digest stays the same."""
        plain = {name: value for name, value in asdict(self).items() if value is not None}
        plain["tasks"] = [{name: value for name, value in task.items() if value is not None} for task in plain["tasks"]]
        return plain

    @property
    def digest(self) -> str:
        same = {name: value for name, value in self._plain().items() if name not in ("unsure", "counts")}
        return hashlib.sha256(json.dumps(same, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def save(self, path: Path | str) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_text(json.dumps({**self._plain(), "digest": self.digest}, indent=1))
        part.replace(path)

    @classmethod
    def load(cls, path: Path | str) -> Board:
        raw = json.loads(Path(path).read_text())
        board = cls(raw["day"], Block(**raw["block"]), [Task(**t) for t in raw["tasks"]], raw["unsure"], raw["counts"],
                    raw.get("prices"))
        if board.digest != raw["digest"]:
            raise ValueError(f"{path} was changed or damaged: the digest is wrong")
        return board


class Reader:
    """Asks in parallel, and tries again elsewhere when a node fails. One node is believed there. What decides money goes
    through `agreed`."""

    turn = 0  # which node is asked first, see other_node_next

    def __init__(self, rpc_url: str | None, pool: ThreadPoolExecutor, patience: float = PATIENCE):
        self.block_nodes, self.state_nodes = (self._turned(witness.usable([rpc_url] if rpc_url else nodes))
                                              for nodes in ([chain.RPC, *ARCHIVES], ARCHIVES))
        self.block_witnesses, self.state_witnesses = [*self.block_nodes, *ARCHIVES], [*self.state_nodes, *ARCHIVES]
        self.pool, self.lock, self.patience = pool, threading.Lock(), patience
        self.told: dict[tuple[str, str], str] = {}  # what was asked, and about which address or block -> the first node that said it
        self.days: dict[int, tuple[Block, str]] = {}  # moment -> the first block after it

    def _turned(self, nodes: list[str]) -> list[str]:
        first = self.turn % len(nodes)
        return nodes[first:] + nodes[:first]

    def agreed(self, about: str, ask, *, state: bool = True, large: bool = False, **more):
        """What at least two nodes say. `ask` gets a reader that knows one node only."""
        nodes = self.state_witnesses if state else self.block_witnesses
        return witness.agree(about, nodes, lambda url: ask(Reader(url, self.pool, SHORT)), large=large, **more)[0]

    def lied(self, about: str, *methods: str) -> None:
        """What a node said is not what the others agree on. The first of these questions that was asked tells which node."""
        if url := next((self.told[method, about] for method in methods if (method, about) in self.told), None):
            witness.put_aside(witness.company(url))

    def _batch(self, nodes: list[str], calls: list[tuple[str, list]]) -> list:
        body = [dict(jsonrpc="2.0", id=i, method=m, params=p) for i, (m, p) in enumerate(calls)]
        done: list = []  # what one node has answered stays when the next one takes over
        end, pause, why = time.monotonic() + self.patience, 1.0 if self.patience == SHORT else 0.3, ""  # only one to ask: no hurry
        while time.monotonic() < end:
            url = nodes[0]
            try:
                while len(done) < len(body):
                    part = body[len(done) :][: LARGEST.get(url, len(body))]
                    rows = {row["id"]: row for row in chain.post(_http, url, part, 20)}  # some never answer
                    done += [_result(ask["method"], rows[ask["id"]]) for ask in part]
                    for ask in part:
                        if ask["method"] != "eth_call":
                            self.told.setdefault((ask["method"], ask["params"][0]), url)
                    end, pause = time.monotonic() + self.patience, 0.3
                return done
            except (httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError) as problem:
                why = f"{url}: {problem!r}"
            with self.lock:
                if nodes[0] == url:  # the next one takes over, for the other threads too
                    nodes[:] = nodes[1:] + nodes[:1]  # in one step: a list of one must never look empty to them
            time.sleep(pause)
            pause = min(pause * 1.5, 8)
        raise RuntimeError(f"no Ethereum node answered: {why}")

    def _all(self, nodes: list[str], calls: list[tuple[str, list]], size: int) -> list:
        parts = [calls[i : i + size] for i in range(0, len(calls), size)]
        return [row for rows in self.pool.map(lambda part: self._batch(nodes, part), parts) for row in rows]

    def state(self, calls: list[tuple[str, list]]) -> list:
        return self._all(self.state_nodes, calls, 100)

    def ask_beacons(self, beacons: list[str], block: str) -> list[str]:
        """Beacons are strangers' code and may be built to fail. They get little gas, and each is asked alone, so
        that one of them cannot spoil the answers of the others."""
        call = {"data": "0x5c60da1b", "gas": hex(200_000)}  # implementation()
        return self._all(self.state_nodes, [("eth_call", [{"to": b, **call}, block]) for b in beacons], 1)

    def blocks(self, numbers: list[int | str], full: bool = False) -> list[dict]:
        tags = [hex(n) if isinstance(n, int) else n for n in numbers]
        found = self._all(self.block_nodes, [("eth_getBlockByNumber", [tag, full]) for tag in tags], 4)
        for tag, block in zip(tags, found):
            if tag.startswith("0x") and block["number"] != tag:
                raise RuntimeError(f"asked for block {tag}, got {block['number']}")
        return found

    def with_receipts(self, number: int) -> tuple[dict, list[dict]]:
        block, receipts = self._batch(self.block_nodes, [("eth_getBlockByNumber", [hex(number), False]),
                                                         ("eth_getBlockReceipts", [hex(number)])])
        if block["number"] != hex(number) or len(receipts) != len(block["transactions"]):
            raise RuntimeError(f"the receipts of block {number} are not complete")
        return block, receipts

    def first_block(self, moment: int) -> Block:
        """The first final block at or after a moment."""
        return self.first(moment)[0]

    def first(self, moment: int) -> tuple[Block, str]:
        """The same with the block's random number. One node is asked in the search for it. Then several must agree what it
        is and that the one before it is too early: whoever could name another block would choose what is on the board."""
        if moment not in self.days:
            low, seen = self._search(moment)
            before, at = self.agreed(f"Ethereum block {low}", lambda one: [
                (int(b["timestamp"], 16), b["hash"].lower(), b["mixHash"].lower()) for b in one.blocks([max(low - 1, 0), low])], state=False)
            if not before[0] < moment <= at[0]:
                false = [n for n, (true, *_) in ((low - 1, before), (low, at)) if seen.get(n, true) != true]
                for about in map(hex, false) if false else ["finalized"]:
                    self.lied(about, "eth_getBlockByNumber")
                raise witness.Differ(f"block {low} is not the first one after {datetime.fromtimestamp(moment, timezone.utc):%Y-%m-%d %H:%M:%S}, as one node said")
            self.days[moment] = Block(low, *at[:2]), at[2]
        return self.days[moment]

    def _search(self, moment: int) -> tuple[int, dict[int, int]]:
        self.told.pop(("eth_getBlockByNumber", "finalized"), None)
        for _ in list(self.block_nodes):  # one that is behind, or says it is, must not hold up everybody
            head = self.blocks(["finalized"])[0]
            high, late = int(head["number"], 16), int(head["timestamp"], 16) - moment
            if late >= 0:
                break
            self.told.pop(("eth_getBlockByNumber", "finalized"), None)
            self.block_nodes[:] = self.block_nodes[1:] + self.block_nodes[:1]
        else:
            raise RuntimeError("the first block of this day is not final yet, try again in 20 minutes")
        low, seen = max(0, high - late // 12 - 1), {}  # blocks are at least 12 seconds apart
        while low < high:
            middle = (low + high) // 2
            seen[middle] = int(self.blocks([middle])[0]["timestamp"], 16)
            if seen[middle] < moment:
                low = middle + 1
            else:
                high = middle
        return low, seen


def _result(method: str, row: dict):
    if "error" in row:
        if method == "eth_call" and CALL_FAILED.search(str(row["error"])):  # the contract failed, not the node
            return "0x"
        raise ValueError(row["error"])
    if row["result"] is None:
        raise ValueError("the node does not have it")
    return row["result"]


def follow(reader: Reader, called: list[str], old: str, now: str,
           turns: dict[str, list] | None = None) -> dict[str, tuple[str, bytes]]:
    """For each called address, the contract whose code really runs, and that code.

    Code is read as it was before the sample, so what is younger comes back empty. It cannot have changed since:
    code is fixed once deployed (since the Cancun fork also for contracts that destroy themselves).
    `turns` collects what could be changed: for each address the slots that were read, and what they pointed to."""
    where, codes, going = {a: a for a in called}, {}, list(called)
    for _ in range(4):  # a clone of a proxy with a beacon needs three steps
        new = sorted({where[a] for a in going} - codes.keys())
        texts = reader.state([("eth_getCode", [a, old]) for a in new])
        codes |= {a: bytes.fromhex(text[2:]) for a, text in zip(new, texts)}
        # The slots belong to the called address, whichever code is running there.
        ask = {a: _slots(codes[where[a]]) for a in going}
        targets = _targets(reader, ask, now)
        before = _targets(reader, {a: ask[a] for a in targets}, old)
        moved = []
        for a in going:
            code = codes[where[a]]
            if code.startswith(CLONE[0]) and code[30:45] == CLONE[1]:
                target = "0x" + code[10:30].hex()
            else:
                target = targets.get(a)
                if target != before.get(a):
                    where[a] = ""  # changed during the sample
                    continue
                if target and turns is not None:
                    turns.setdefault(a, []).append((ask[a], target))
            if target and target != where[a]:
                where[a] = target
                moved.append(a)
        going = moved
    return {a: (where[a], codes.get(where[a], b"")) for a in called}


def steady(reader: Reader, turns: dict[str, list], blocks: list[str]) -> set[str]:
    """The proxies that pointed to the same code at all of these blocks. One that turns back and forth could
    otherwise lend its calls to a new program for every board."""
    good = set(turns)
    for block in blocks:
        for step in range(max((len(turns[a]) for a in good), default=0)):
            ask = {a: turns[a][step][0] for a in sorted(good) if len(turns[a]) > step}
            found = _targets(reader, ask, block)
            good -= {a for a in ask if found.get(a) != turns[a][step][1]}
    return good


def code_hash(code: bytes) -> str:
    return keccak(code).hex()


NO_CODE = code_hash(b"")


def code_hashes(one: Reader, number: int, addresses: list[str]) -> tuple[int, str, list[str]]:
    """When a block was made, its hash, and the hashes of all these contracts' code at that block, in one question. A program
    is sent along that asks for each hash (EXTCODEHASH) and returns them in a row. It is run and not kept. That is a line
    for each contract instead of its whole code, so every node can be asked. The usual node keeps no old state and is asked for
    today's, which is the same: deployed code stays as it is. A contract that is not there is no answer, for a node that is
    behind does not know the youngest."""
    ask = b"".join(b"\x73" + bytes.fromhex(a[2:]) + b"\x3f\x61" + (32 * i).to_bytes(2, "big") + b"\x52" for i, a in enumerate(addresses))
    ask += b"\x61" + (32 * len(addresses)).to_bytes(2, "big") + b"\x5f\xf3"
    old = one.state_nodes[0] in ARCHIVES
    block, words = one._batch(one.state_nodes, [("eth_getBlockByNumber", [hex(number), False]),
                                                ("eth_call", [{"data": "0x" + ask.hex()}, hex(number) if old else "latest"])])
    hashes = [words[i : i + 64].lower() for i in range(2, len(words), 64)]
    if block["number"] != hex(number) or len(hashes) != len(addresses) or {"0" * 64, NO_CODE} & set(hashes):
        raise ValueError("not the hashes that were asked for")
    return int(block["timestamp"], 16), block["hash"].lower(), hashes


def confirmed(about: str, addresses: list[str], number: int, **more) -> tuple[int, str, dict[str, str], list[str]]:
    """The same as at least two nodes say it, and which ones."""
    with ThreadPoolExecutor(1) as pool:
        (moment, name, hashes), names = witness.agree(about, [chain.RPC, *ARCHIVES], lambda url: code_hashes(Reader(url, pool, SHORT), number, addresses), **more)
    return moment, name, dict(zip(addresses, hashes)), names


def confirm(reader: Reader, day: date, block: Block, tasks: list[Task], codes: dict[str, bytes]) -> None:
    """The code of each contract on a board, and which program each proxy points to. Whoever could change the second would lend
    the calls and the fees of a busy proxy to a program of his own."""
    hashes = reader.agreed(f"the {len(codes)} contracts on the board of {day}", lambda one: code_hashes(one, block.number, sorted(codes)), state=False)[2]
    proxies, at = {t.at: t.address for t in tasks if t.at != t.address}, hex(block.number)
    behind = reader.agreed(f"the {len(proxies)} proxies on the board of {day}", lambda one: {
        a: program for a, (program, _) in follow(one, sorted(proxies), at, at).items()}) if proxies else {}
    false = [a for a, true in zip(sorted(codes), hashes) if code_hash(codes[a]) != true]
    turned = [a for a in proxies if behind[a] != proxies[a]]
    for a in false:
        reader.lied(a, "eth_getCode")
    for a in turned:
        reader.lied(a, "eth_getStorageAt", "eth_getCode")
    if false or turned:
        raise witness.Differ(f"one Ethereum node told something else than the others about {', '.join(false + turned)}. The board of {day} is made again without it")


def _slots(code: bytes) -> list[str]:
    """The slots worth reading. A proxy usually mentions its slot (without the last byte, because some compute
    "hash - 1" when they run), but some use an immutable and fill the slot only for show; those are small."""
    if 0xF4 in code and len(code) < SMALL:
        return list(SLOTS)
    return [slot for slot in SLOTS if bytes.fromhex(slot[2:-2]) in code]


def _targets(reader: Reader, ask: dict[str, list[str]], block: str) -> dict[str, str]:
    """What the proxies point to at a block. Addresses that point nowhere are missing in the answer."""
    pairs = [(a, slot) for a, slots in ask.items() for slot in slots]
    words = reader.state([("eth_getStorageAt", [a, slot, block]) for a, slot in pairs])
    held = {pair: found for pair, word in zip(pairs, words) if (found := _address(word))}
    beacons = sorted({found for (_, slot), found in held.items() if slot == BEACON})
    behind = {b: _address(word) for b, word in zip(beacons, reader.ask_beacons(beacons, block))}
    targets = {}
    for (a, slot), found in held.items():
        found = behind[found] if slot == BEACON else found
        if found:
            targets.setdefault(a, found)
    return targets


def _address(word: str) -> str | None:
    number = int(word, 16) if len(word) == 66 else 0
    return f"0x{number:040x}" if 0 < number < 2**160 else None


def shape(code: bytes) -> bytes:
    """The same for copies that differ only in metadata or in the values their constructors filled in."""
    program = bytearray(split_metadata(code)[0])
    i = 0
    while i < len(program):
        op = program[i]
        size = op - 0x5F if 0x60 <= op <= 0x7F else 0
        if size in (20, 32):
            end = min(i + 1 + size, len(program))
            program[i + 1 : end] = bytes(end - i - 1)
        i += 1 + size
    return hashlib.sha256(program).digest()


def published(address: str, before: int) -> bool | None:
    """True, False, or None when a service gave no clear answer."""
    answers = []
    for service in (_on_sourcify, _on_mirror):
        answers.append(_patient(service, address, before))
        if answers[-1]:
            return True
    return None if None in answers else False


def _patient(service, address: str, before: int) -> bool | None:
    end, pause = time.monotonic() + PATIENCE, 1.0
    while time.monotonic() < end:
        try:
            return service(address, before)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
            time.sleep(pause)
            pause = min(pause * 1.5, 10)
    return None


def _on_sourcify(address: str, before: int) -> bool:
    reply = _http.get(SOURCIFY + address)
    if reply.status_code not in (200, 404):
        raise ValueError(reply.status_code)
    found = reply.json()
    if not found["match"]:
        return False
    return datetime.fromisoformat(found["verifiedAt"]).timestamp() < before


def _on_mirror(address: str, before: int) -> bool:
    reply = _http.get(MIRROR + address)
    if reply.status_code != 200:
        raise ValueError(reply.status_code)
    found = reply.json()
    if found["status"] != "1":  # also how it says "too many requests"
        raise ValueError(found["message"])
    return bool(found["result"][0]["SourceCode"])


@dataclass
class Group:
    """Contracts with equal code."""
    members: dict[str, str] = field(default_factory=dict)  # called address -> address of the code
    seen: Counter = field(default_factory=Counter)  # called address -> calls
    senders: dict[str, None] = field(default_factory=dict)
    blocks: set[int] = field(default_factory=set)

    def main(self) -> str:
        return min(self.members, key=lambda a: (-self.seen[a], a))

    def addresses(self) -> list[str]:
        """Where the code lives, the most used first."""
        used = Counter()
        for called, address in self.members.items():
            used[address] += self.seen[called]
        return sorted(used, key=lambda a: (-used[a], a))


def pick_calls(calls: dict[str, list[dict]], main: str, others: list[str]) -> list[dict]:
    """Real calls, first one for each function, those to the main address before those to its copies."""
    found, seen, functions = [], set(), Counter()
    for address in [main, *sorted(set(others) - {main})]:
        for call in calls[address]:
            if (key := (call["value"], call["input"])) not in seen:
                seen.add(key)
                functions[name := call["input"][:10]] += 1
                found.append((functions[name], len(found), call))
    return [call for *_, call in sorted(found, key=lambda f: f[:2])[:MAX_CALLS]]


class NothingToSolve(Exception):
    """An order cannot open this contract. The message says why."""


def other_node_next(make):
    """When it fails, the next try begins with the next node. One that sends nonsense could hold it up for ever otherwise."""
    @functools.wraps(make)
    def tried(*args, **more):
        try:
            return make(*args, **more)
        except NothingToSolve:
            raise
        except Exception:
            Reader.turn += 1
            raise
    return tried


@other_node_next
def build_board(day: date, rpc_url: str | None = None, blocks: int = 300, days: int = 14, limit: int = 200,
                keep: Path | None = None, coin_price=None) -> Board:
    """`keep` is a folder for what later boards need too. `coin_price` reads the subnet's coin (orders.py); without it
    the price for a test network is used."""
    began = time.monotonic()

    def say(text: str) -> None:
        print(f"{time.monotonic() - began:6.1f}s  {text}", file=sys.stderr, flush=True)

    with ThreadPoolExecutor(6) as pool:
        reader = Reader(rpc_url, pool)
        midnight = fees.midnight(day)
        first = reader.first_block(midnight)
        start = reader.first_block(midnight - days * 86400).number
        spent, price, turns = [], None, {}
        if day >= fees.SINCE:
            for back in reversed(range(days)):
                spent.append(fees.read_day(reader, day - timedelta(days=back), keep, coin_price))
                say(f"what was burned until {spent[-1].day}")
            price = fees.prices(spent)
        old, now = hex(start), hex(first.number)
        seed = first.hash if day < RANDAO_SINCE else reader.first(midnight)[1]
        numbers = choose(seed, start + 1, first.number, blocks)
        say(f"block {first.number} {first.hash}, reading {len(numbers)} blocks from {start}")

        calls, senders, places, counts = defaultdict(list), defaultdict(dict), defaultdict(set), Counter()
        seen = Counter()
        for block in reader.blocks(numbers, full=True):
            for tx in block["transactions"]:
                counts["transactions"] += 1
                if not tx.get("to") or len(tx["input"]) < 10:
                    continue
                to, sender, size = tx["to"].lower(), tx["from"].lower(), len(tx["input"]) // 2 - 1
                counts["calls"] += 1
                senders[to][sender] = None
                places[to].add(int(block["number"], 16))
                seen[to] += 1
                if size <= MAX_INPUT:
                    calls[to].append({"caller": sender, "value": int(tx["value"], 16), "input": tx["input"]})
        called = sorted(senders)
        counts["addresses called"] = len(called)
        say(f"{counts['calls']} calls to {len(called)} addresses, reading their code")

        solcs = _versions()
        groups: dict[bytes, Group] = {}
        shapes: dict[bytes, bytes] = {}
        running = follow(reader, called, old, now, turns)
        for a, (address, code) in running.items():
            counts["with code"] += bool(code)
            counts["proxies"] += address not in ("", a)
            counts["proxies changed"] += not address
            if not known_compiler(code, solcs):
                continue
            counts["with a solc version"] += 1
            if code not in shapes:
                shapes[code] = shape(code)
            group = groups.setdefault(shapes[code], Group())
            group.members[a] = address
            group.seen[a] = seen[a]
            group.senders |= senders[a]
            group.blocks |= places[a]
        counts["programs"] = len(groups)
        wanted = [g for g in groups.values() if len(g.senders) >= MIN_USERS and len(g.blocks) >= MIN_BLOCKS]
        say(f"{counts['with a solc version']} contracts with a solc version, {len(groups)} different programs, "
            f"{len(wanted)} with enough senders and blocks, looking for their source")

        counts["programs in use"], counts["their senders"] = len(wanted), sum(len(g.senders) for g in wanted)
        wanted.sort(key=Group.main)
        known = []
        for answer in pool.map(lambda g: has_source(g, midnight), wanted):
            known.append(answer)
            if known.count(None) > MAX_UNSURE * len(wanted):  # a service that is down costs minutes for each contract
                raise RuntimeError(f"{known.count(None)} of {len(known)} lookups failed, no board can be made now")
            if len(known) % 100 == 0:
                say(f"{len(known)} looked up")
        unsure = sorted(g.members[g.main()] for g, k in zip(wanted, known) if k is None)
        wanted = [g for g, k in zip(wanted, known) if k is False]
        counts["unpublished"], counts["senders of unpublished"] = len(wanted), sum(len(g.senders) for g in wanted)
        say(f"{len(wanted)} unpublished, {len(unsure)} unsure, asking how old the senders are")

        people = sorted({s for g in wanted for s in list(g.senders)[:MAX_USERS]})
        nonces = reader.state([("eth_getTransactionCount", [p, old]) for p in people])
        grown = {p for p, nonce in zip(people, nonces) if int(nonce, 16) >= MIN_NONCE}
        counts["senders asked"], counts["senders old enough"] = len(people), len(grown)
        if spent:  # the proxies among them, at the start of each day in between; both ends were read above
            asked = {a: turns[a] for g in wanted for a in sorted(g.members) if a in turns}
            turning = asked.keys() - steady(reader, asked, [hex(d.first) for d in spent[:-1]])
            counts["proxies that turned"] = len(turning)
        tasks = []
        for g in wanted:
            users, main = sum(s in grown for s in list(g.senders)[:MAX_USERS]), g.main()
            if users >= MIN_USERS:
                address, code = running[main]
                live = len(live_code(code))
                task = Task(address, main, users, live, len(code), solc_version(code),
                            round((1 + math.log2(users)) * live / 1000, 3), pick_calls(calls, main, list(g.members)))
                if spent:
                    # Copies at other addresses are not counted here: each may stand on a later board with its own fees.
                    wei = sum(d.burned.get(a, 0) for a, at in g.members.items() if at == address and a not in turning for d in spent)
                    counts["worth less by their fees"] += (most := round(fees.most(wei, price), 3)) < task.worth
                    task.burned, task.worth, task.program = round(wei / 1e18, 6), min(task.worth, most), shapes[code].hex()[:16]
                if task.worth or not spent:  # without fees it waits for a board that has seen some
                    tasks.append(task)
        tasks.sort(key=lambda t: (-t.worth, t.at))
        counts["tasks"] = len(tasks)
        if tasks:
            say(f"{len(tasks)} tasks, asking several nodes for the code of those that count")
            confirm(reader, day, first, tasks[:limit], {t.address: running[t.at][1] for t in tasks[:limit]})
        board = Board(day.isoformat(), first, tasks[:limit], unsure, dict(counts), price)
        say(f"{len(tasks)} tasks, {len(board.tasks)} on the board, digest {board.digest[:16]}")
        return board


def has_source(group: Group, before: int) -> bool | None:
    answers = []
    for address in group.addresses()[:COPIES_ASKED]:
        answers.append(published(address, before))
        if answers[-1]:
            return True
    return None if None in answers else False


def known_compiler(code: bytes, solcs: set[str]) -> bool:
    version = solc_version(code)
    return version in solcs and tuple(map(int, version.split("."))) >= OLDEST_SOLC


PUBLIC = "its source is public already"


@other_node_next
def look_up(address: str, moment: float, *, public_too: bool = False) -> tuple[Task, Block]:
    """The contract that a buyer named, as it was in the first final Ethereum block after his order. Its worth is his
    order alone, so it has none here: with the points for users and size an order would be the cheap way to plant.
    `public_too` is for the audit: it opens a contract although its source is public by now."""
    with ThreadPoolExecutor(4) as pool:
        reader = Reader(None, pool)
        block = reader.first_block(math.ceil(moment))
        at = hex(block.number)
        program, code = reader.agreed(f"the contract {address} at block {block.number}", lambda one: follow(one, [address], at, at)[address])
    if not code:
        raise NothingToSolve("there is no contract at this address")
    if not known_compiler(code, _versions()):
        raise NothingToSolve("its code does not name a Solidity compiler that we have")
    if not public_too:
        public = published(program, block.timestamp)
        if public:
            raise NothingToSolve(PUBLIC)
        if public is None:
            raise RuntimeError("the services that keep sources gave no clear answer")
    return Task(program, address, 0, len(live_code(code)), len(code), solc_version(code), 0.0), block


def _versions() -> set[str]:
    for pause in (1, 3, 10, 30, 60, 0):
        try:
            return {str(v) for v in solcx.get_installable_solc_versions()}
        except Exception as problem:  # solcx passes on whatever the network raised
            why = problem
            time.sleep(pause)
    raise RuntimeError(f"the list of compilers cannot be read: {why}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the board of a day and save it.")
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("file", type=Path)
    parser.add_argument("--rpc", help="an Ethereum archive node; without it public ones are used")
    args = parser.parse_args()
    build_board(args.day, args.rpc).save(args.file)


if __name__ == "__main__":
    main()
