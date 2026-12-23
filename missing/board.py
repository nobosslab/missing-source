"""Which contracts are open today, and what each is worth. Everybody who builds the board of a day gets the same list.

Putting one's own contract on the board
---------------------------------------
Somebody can deploy a contract whose source he keeps, have his own wallets call it, wait until it is on the board
and hand in the source. What stands in the way:

- The code must be older than the whole sample (`days`), so a contract cannot be made for a board already known.
- A sender counts only if it had sent MIN_NONCE transactions before the sample began. Wallets must be prepared
  weeks ahead, each for the price of a few transfers.
- MIN_USERS different senders, seen in MIN_BLOCKS different sampled blocks. Only about one block in 336 is read
  (300 of 14 days) and which ones is not known before, so a burst in one block is not enough: to be seen in three
  blocks of one day's sample takes about 1000 calls spread over the window, roughly 25 million gas.
- Users are counted up to MAX_USERS and enter as a logarithm: twice the wallets add one step, not twice the pay.
- Equal code is one task, addresses and 32-byte constants ignored, so each further fake needs a really different
  program and its own deployment (up to 5 million gas), and is paid once.

Honest limits. This sets a price, it does not make the trick impossible. With the base fee of December 2026
(about 0.2 gwei) one fake costs in the order of 0.005 ether, and it pays whenever the day's reward for its share of
the board is higher. Many fakes can share the wallets, and one call can pass through many contracts only if each is
called directly, so calls do not get cheaper by the dozen. Real owners who hand in their own source are paid too;
that is wanted, because the source becomes public. Whoever builds the first block of the day can try many hashes and
so choose among samples. Source that is published only somewhere else (a repository, another chain) is not noticed.

Same list for everybody
-----------------------
Everything from Ethereum is read at fixed, final blocks. Sourcify tells when a source came in, so later ones are
ignored. The mirror tells no date: a source that appears there during the day is missing from boards built later.
A contract whose lookup failed is not called unpublished: it is left out and named in `unsure`, and with too many
of those there is no board at all.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import solcx

from . import chain
from .behaviour import live_code
from .bytecode import solc_version, split_metadata
from .state import ARCHIVES

MIN_USERS, MIN_BLOCKS, MAX_USERS, MIN_NONCE = 3, 3, 256, 5
MAX_CALLS, MAX_INPUT = 20, 2048
COPIES_ASKED = 5  # of equal contracts, how many are looked up before the code counts as unpublished
MAX_UNSURE = 0.02
OLDEST_SOLC = (0, 4, 22)
PATIENCE = 180  # seconds one question may take, all tries together
SOURCIFY = "https://sourcify.dev/server/v2/contract/1/"
MIRROR = ("https://api.routescan.io/v2/network/mainnet/evm/1/etherscan/api"
          "?module=contract&action=getsourcecode&address=")
IMPLEMENTATION = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
BEACON = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"
OLD_OPENZEPPELIN = "0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3"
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


@dataclass
class Board:
    day: str
    block: Block
    tasks: list[Task]
    unsure: list[str] = field(default_factory=list)  # left out, because a lookup failed
    counts: dict = field(default_factory=dict)

    @property
    def digest(self) -> str:
        same = {"day": self.day, "block": asdict(self.block), "tasks": [asdict(t) for t in self.tasks]}
        return hashlib.sha256(json.dumps(same, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def save(self, path: Path | str) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_text(json.dumps({**asdict(self), "digest": self.digest}, indent=1))
        part.replace(path)

    @classmethod
    def load(cls, path: Path | str) -> Board:
        raw = json.loads(Path(path).read_text())
        board = cls(raw["day"], Block(**raw["block"]), [Task(**t) for t in raw["tasks"]], raw["unsure"], raw["counts"])
        if board.digest != raw["digest"]:
            raise ValueError(f"{path} was changed or damaged: the digest is wrong")
        return board


class Reader:
    """Asks in parallel, and tries again elsewhere when a node fails."""

    def __init__(self, rpc_url: str | None, pool: ThreadPoolExecutor):
        self.block_nodes = [rpc_url] if rpc_url else [chain.RPC, *ARCHIVES]
        self.state_nodes = [rpc_url] if rpc_url else list(ARCHIVES)
        self.pool, self.lock = pool, threading.Lock()

    def _batch(self, nodes: list[str], calls: list[tuple[str, list]]) -> list:
        body = [dict(jsonrpc="2.0", id=i, method=m, params=p) for i, (m, p) in enumerate(calls)]
        end, pause, why = time.monotonic() + PATIENCE, 0.3, ""
        while time.monotonic() < end:
            url = nodes[0]
            try:
                rows = {row["id"]: row for row in _http.post(url, json=body).json()}
                return [_result(rows[i]) for i in range(len(calls))]
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as problem:
                why = f"{url}: {problem!r}"
            with self.lock:
                if nodes[0] == url:  # the next one takes over, for the other threads too
                    nodes.append(nodes.pop(0))
            time.sleep(pause)
            pause = min(pause * 1.5, 8)
        raise RuntimeError(f"no Ethereum node answered: {why}")

    def _all(self, nodes: list[str], calls: list[tuple[str, list]], size: int) -> list:
        parts = [calls[i : i + size] for i in range(0, len(calls), size)]
        return [row for rows in self.pool.map(lambda part: self._batch(nodes, part), parts) for row in rows]

    def state(self, calls: list[tuple[str, list]]) -> list:
        return self._all(self.state_nodes, calls, 100)

    def blocks(self, numbers: list[int | str], full: bool = False) -> list[dict]:
        tags = [hex(n) if isinstance(n, int) else n for n in numbers]
        found = self._all(self.block_nodes, [("eth_getBlockByNumber", [tag, full]) for tag in tags], 4)
        for tag, block in zip(tags, found):
            if tag.startswith("0x") and block["number"] != tag:
                raise RuntimeError(f"asked for block {tag}, got {block['number']}")
        return found

    def first_block(self, moment: int) -> Block:
        """The first final block at or after a moment."""
        head = self.blocks(["finalized"])[0]
        high, late = int(head["number"], 16), int(head["timestamp"], 16) - moment
        if late < 0:
            raise RuntimeError("the first block of this day is not final yet, try again in 20 minutes")
        low = max(0, high - late // 12 - 1)  # blocks are at least 12 seconds apart
        while low < high:
            middle = (low + high) // 2
            if int(self.blocks([middle])[0]["timestamp"], 16) < moment:
                low = middle + 1
            else:
                high = middle
        found = self.blocks([low])[0]
        return Block(low, int(found["timestamp"], 16), found["hash"])


def _result(row: dict):
    if "error" in row:
        if "revert" in str(row["error"]).lower():  # an answer, not a failure: the called contract refused
            return "0x"
        raise ValueError(row["error"])
    if row["result"] is None:
        raise ValueError("the node does not have it")
    return row["result"]


def choose(seed: str, start: int, end: int, count: int) -> list[int]:
    """One block from each of `count` equal parts of start..end. Written out, because Python does not
    promise the same `random` in every version."""
    count = min(count, end - start)
    edges = [start + (end - start) * i // count for i in range(count + 1)]
    dice = [int.from_bytes(hashlib.sha256(f"{seed}:{i}".encode()).digest(), "big") for i in range(count)]
    return [a + d % (b - a) for a, b, d in zip(edges, edges[1:], dice)]


def follow(reader: Reader, called: list[str], old: str, now: str) -> dict[str, tuple[str, bytes]]:
    """For each called address, the contract whose code really runs, and that code.

    Code is read as it was before the sample, so what is younger comes back empty. It cannot have changed since:
    code is fixed once deployed (since the Cancun fork also for contracts that destroy themselves)."""
    where, codes, slots, going = {a: a for a in called}, {}, {}, list(called)
    for _ in range(4):  # a clone of a proxy with a beacon needs three steps
        new = sorted({where[a] for a in going} - codes.keys())
        texts = reader.state([("eth_getCode", [a, old]) for a in new])
        codes |= {a: bytes.fromhex(text[2:]) for a, text in zip(new, texts)}
        # The slots belong to the called address, whichever code is running there.
        ask = [a for a in going if a not in slots and 0xF4 in codes[where[a]]]
        places = (IMPLEMENTATION, BEACON, OLD_OPENZEPPELIN)
        words = reader.state([("eth_getStorageAt", [a, slot, now]) for a in ask for slot in places])
        rows = [[_address(w) for w in words[i : i + 3]] for i in range(0, len(words), 3)]
        beacons = sorted({row[1] for row in rows if row[1]})
        behind = reader.state([("eth_call", [{"to": b, "data": "0x5c60da1b"}, now]) for b in beacons])
        behind = {b: _address(word) for b, word in zip(beacons, behind)}
        slots |= {a: row[0] or behind.get(row[1]) or row[2] for a, row in zip(ask, rows)}
        moved = []
        for a in going:
            code = codes[where[a]]
            target = slots.get(a)
            if code.startswith(CLONE[0]) and code[30:45] == CLONE[1]:
                target = "0x" + code[10:30].hex()
            if target and target != where[a]:
                where[a] = target
                moved.append(a)
        going = moved
    return {a: (where[a], codes.get(where[a], b"")) for a in called}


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
    code: bytes
    members: dict[str, str] = field(default_factory=dict)  # called address -> address of the code
    seen: Counter = field(default_factory=Counter)  # called address -> calls
    senders: dict[str, None] = field(default_factory=dict)
    blocks: set[int] = field(default_factory=set)
    users: int = 0
    live: int = 0
    worth: float = 0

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


def build_board(day: date, rpc_url: str | None = None, blocks: int = 300, days: int = 14, limit: int = 200) -> Board:
    began = time.monotonic()

    def say(text: str) -> None:
        print(f"{time.monotonic() - began:6.1f}s  {text}", file=sys.stderr, flush=True)

    with ThreadPoolExecutor(6) as pool:
        reader = Reader(rpc_url, pool)
        midnight = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
        first = reader.first_block(midnight)
        start = reader.first_block(midnight - days * 86400).number
        old, now = hex(start), hex(first.number)
        numbers = choose(first.hash, start + 1, first.number, blocks)
        say(f"block {first.number} {first.hash}, reading {len(numbers)} blocks from {start}")

        calls, senders, places, counts = defaultdict(list), defaultdict(dict), defaultdict(set), Counter()
        seen = Counter()
        for block in reader.blocks(numbers, full=True):
            for tx in block["transactions"]:
                counts["transactions"] += 1
                if not tx.get("to") or len(tx["input"]) < 10:
                    continue
                to, size = tx["to"].lower(), len(tx["input"]) // 2 - 1
                counts["calls"] += 1
                senders[to][tx["from"].lower()] = None
                places[to].add(int(block["number"], 16))
                seen[to] += 1
                if size <= MAX_INPUT:
                    calls[to].append({"caller": tx["from"].lower(), "value": int(tx["value"], 16), "input": tx["input"]})
        called = sorted(senders)
        counts["addresses called"] = len(called)
        say(f"{counts['calls']} calls to {len(called)} addresses, reading their code")

        solcs = {str(v) for v in _versions()}
        groups: dict[bytes, Group] = {}
        shapes: dict[bytes, bytes] = {}
        for a, (address, code) in follow(reader, called, old, now).items():
            counts["with code"] += bool(code)
            counts["proxies"] += address != a
            version = solc_version(code)
            if not version or version not in solcs or tuple(map(int, version.split("."))) < OLDEST_SOLC:
                continue
            counts["with a solc version"] += 1
            if code not in shapes:
                shapes[code] = shape(code)
            group = groups.setdefault(shapes[code], Group(code))
            group.members[a] = address
            group.seen[a] = seen[a]
            group.senders |= senders[a]
            group.blocks |= places[a]
        counts["programs"] = len(groups)
        wanted = [g for g in groups.values() if len(g.senders) >= MIN_USERS and len(g.blocks) >= MIN_BLOCKS]
        say(f"{counts['with a solc version']} contracts with a solc version, {len(groups)} different programs, "
            f"{len(wanted)} with enough senders and blocks, asking how old the senders are")

        people = sorted({s for g in wanted for s in list(g.senders)[:MAX_USERS]})
        nonces = reader.state([("eth_getTransactionCount", [p, old]) for p in people])
        grown = {p for p, nonce in zip(people, nonces) if int(nonce, 16) >= MIN_NONCE}
        counts["senders asked"], counts["senders old enough"] = len(people), len(grown)
        for g in wanted:
            g.users = sum(s in grown for s in list(g.senders)[:MAX_USERS])
        wanted = [g for g in wanted if g.users >= MIN_USERS]
        for g in wanted:
            g.live = len(live_code(g.code))
            g.worth = round((1 + math.log2(g.users)) * g.live / 1000, 3)
        wanted.sort(key=lambda g: (-g.worth, g.main()))
        counts["programs in use"], counts["their users"] = len(wanted), sum(g.users for g in wanted)
        say(f"{len(wanted)} programs left, looking for their source")

        tasks, unsure = [], []
        for i, (g, known) in enumerate(zip(wanted, pool.map(lambda g: has_source(g, midnight), wanted)), 1):
            if i % 100 == 0:
                say(f"{i} looked up")
            main = g.main()
            if known is None:
                unsure.append(g.members[main])
            elif not known:
                tasks.append(Task(g.members[main], main, g.users, g.live, len(g.code), solc_version(g.code), g.worth,
                                  pick_calls(calls, main, list(g.members))))
        if len(unsure) > MAX_UNSURE * len(wanted):
            raise RuntimeError(f"{len(unsure)} of {len(wanted)} lookups failed, no board can be made now")
        counts["unpublished"], counts["users of unpublished"] = len(tasks), sum(t.users for t in tasks)
        board = Board(day.isoformat(), first, tasks[:limit], unsure, dict(counts))
        say(f"{len(tasks)} unpublished, {len(unsure)} unsure, {len(board.tasks)} on the board, digest {board.digest[:16]}")
        return board


def has_source(group: Group, before: int) -> bool | None:
    answers = []
    for address in group.addresses()[:COPIES_ASKED]:
        answers.append(published(address, before))
        if answers[-1]:
            return True
    return None if None in answers else False


def _versions() -> list:
    for pause in (1, 3, 10, 30, 60, 0):
        try:
            return solcx.get_installable_solc_versions()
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
