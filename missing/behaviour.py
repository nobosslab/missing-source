"""The old check for answers that are not exact: run two programs side by side at the same address, on the same state,
with the same calls.

ONLY FOR ANSWERS PROMISED BEFORE DECEMBER 26, 2026, 00:00 UTC (score.PARTS_SINCE). Later ones are paid by equal code
(parts.py), which runs nothing. This check paid a source that carries the bytecode as data and runs it, so behaving the
same is not proof that anybody has read anything. It stays so that `missing audit --slow` can repeat the two verdicts it
gave. FROM JANUARY 8, 2027, 00:00 UTC ON THIS FILE CAN BE DELETED: then the last board before that day has closed (that of
December 25, open for validator.OPEN_DAYS days), and so have the orders. With it go `judge_apart`, `main` and `_by_behaviour`
in score.py, the long checks in validator.py, `--slow` for answers in audit.py, Node in state.py, the slow tests and the
dependency pyrevm."""
from __future__ import annotations

import io
import json
import random
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field

import pyrevm
from eth_utils import to_checksum_address

from . import chain
from .bytecode import live_code, ops, selectors, split_metadata

GAS = 3_000_000
RICH = 10**24
STRANGER = to_checksum_address("0x" + "00" * 17 + "0a11ce")
FRIEND = to_checksum_address("0x" + "00" * 17 + "0b0b00")
STAGEHAND = to_checksum_address("0x" + "00" * 17 + "57a6e0")


@dataclass(frozen=True)
class Effort:
    """How hard to look. Part of the rules: all validators use the default."""
    tries: int = 600  # mutated calls while searching
    traces: int = 300  # of those that look new, how many are followed step by step
    each: int = 150  # further questions per function, asked to both programs


@dataclass(frozen=True)
class Call:
    caller: str
    data: bytes
    value: int = 0

    @property
    def function(self) -> str:
        return "0x" + self.data[:4].hex() if len(self.data) >= 4 else "short"


@dataclass
class Outcome:
    """Everything the outside world can see of one call."""
    success: bool
    output: bytes
    logs: str
    changes: dict  # (account, slot) -> new value
    balances: dict
    touched: frozenset
    gas: int = field(compare=False)

    def differs_from(self, other: "Outcome") -> str | None:
        for name, what in (("success", "one succeeds, the other reverts"), ("output", "the returned data differ"),
                           ("logs", "the events differ"), ("changes", "the storage differs"),
                           ("balances", "the money moves differ"), ("touched", "other contracts are involved")):
            if getattr(self, name) != getattr(other, name):
                return what
        return None


class Bench:
    """One EVM on a fork, with one program placed at the contract's own address."""

    def __init__(self, url: str, block: dict, address: str, code: bytes, cast: dict[str, bytes] | None = None):
        self.address = to_checksum_address(address)
        self.actors = {person for person, theirs in (cast or {}).items() if theirs}
        self._set = (url, block, code, cast or {})
        self.evm = self._stage(tracing=False)
        self._slow = None

    def _stage(self, tracing: bool) -> pyrevm.EVM:
        url, block, code, cast = self._set
        number = int(block["number"], 16)
        evm = pyrevm.EVM(fork_url=url, fork_block=hex(number), gas_limit=GAS, tracing=tracing)
        evm.set_block_env(pyrevm.BlockEnv(
            number=number, timestamp=int(block["timestamp"], 16), coinbase=to_checksum_address(block["miner"]),
            prevrandao=bytes.fromhex(block["mixHash"][2:]), gas_limit=2 * GAS))
        info = evm.basic(self.address)
        evm.insert_account_info(self.address, pyrevm.AccountInfo(balance=info.balance, nonce=info.nonce, code=code))
        for person in self.actors:
            info, double = evm.basic(person), to_checksum_address(f"0x{int(person, 16) ^ 2**159:040x}")
            evm.insert_account_info(double, pyrevm.AccountInfo(code=cast[person]))
            evm.insert_account_info(person, pyrevm.AccountInfo(
                balance=info.balance, nonce=info.nonce, code=_costume(double, self.address)))
        return evm

    def _send(self, evm: pyrevm.EVM, call: Call) -> tuple[bool, bytes, int]:
        acted = call.caller in self.actors
        sender = STAGEHAND if acted else call.caller
        evm.reset_transient_storage()
        evm.set_balance(sender, RICH)
        try:
            data = evm.message_call(caller=sender, to=call.caller if acted else self.address, calldata=call.data,
                                    value=call.value, gas=GAS)
            return True, bytes(data), evm.result.gas_used
        except RuntimeError as problem:
            message = str(problem)
            used = re.search(r"gas_used: (\d+)", message)
            if not used:
                raise
            output = re.search(r"output: 0x([0-9a-f]*)", message)
            return False, bytes.fromhex(output[1]) if output else b"", int(used[1])

    def run(self, calls: list[Call]) -> list[Outcome]:
        """Run calls one after another on the same state, then put the state back."""
        start, seen = self.evm.snapshot(), []
        try:
            for call in calls:
                success, output, gas = self._send(self.evm, call)
                balances, changes, logs = _read_journal(self.evm.journal_str)
                seen.append(Outcome(success, output, logs, changes, balances, frozenset(balances), gas))
        finally:
            self.evm.revert(start)
        return seen

    def trace(self, calls: list[Call]) -> list[tuple[set[int], set[int]]]:
        """For each call: which of the contract's instructions ran, and which numbers it compared.
        The library writes its trace through Python's own standard output, slowly, so this is used sparingly."""
        self._slow = self._slow or self._stage(tracing=True)
        start, found = self._slow.snapshot(), []
        try:
            for call in calls:
                out, kept = io.StringIO(), sys.stdout
                sys.stdout = out
                try:
                    self._send(self._slow, call)
                finally:
                    sys.stdout = kept
                steps = [json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{"pc"')]
                found.append(self._follow(steps, call.caller if call.caller in self.actors else self.address))
        finally:
            self._slow.revert(start)
        return found

    def _follow(self, steps: list[dict], entry: str) -> tuple[set[int], set[int]]:
        path, words, where, inner = set(), set(), [entry], None
        base = depth = steps[0]["depth"] if steps else 1
        for step in steps:
            if step["depth"] > depth:
                where.append(inner)
            else:
                del where[step["depth"] - base + 1 :]
            depth, stack, op, here = step["depth"], step["stack"], step["op"], where[-1]
            if here == self.address:
                path.add(step["pc"])
                if op in (0x10, 0x11, 0x14) and len(stack) > 1:
                    words.update(int(w, 16) for w in stack[-2:])
            if op in (0xF1, 0xFA) and len(stack) > 1:
                inner = to_checksum_address("0x" + stack[-2][2:].zfill(40)[-40:])
            elif op in (0xF2, 0xF4):
                inner = here
            elif op in (0xF0, 0xF5):
                inner = None
        return path, words


_ACCOUNT = re.compile(r"(0x[0-9a-f]{40}): Account \{ info: AccountInfo \{ balance: (\d+), nonce: (\d+).*?storage: \{(.*?)\}, status:")
_SLOT = re.compile(r"(\d+): StorageSlot \{ previous_or_original_value: (\d+), present_value: (\d+)")


def _read_journal(text: str) -> tuple[dict, dict, str]:
    state, _, rest = text.partition("transient_storage: {")
    balances, changes = {}, {}
    for address, balance, nonce, storage in _ACCOUNT.findall(state):
        balances[address] = (int(balance), int(nonce))
        for slot, before, now in _SLOT.findall(storage):
            if before != now:
                changes[address, int(slot)] = int(now)
    return balances, changes, rest.partition("logs: [")[2].partition("], depth:")[0]


def _costume(double: str, target: str) -> bytes:
    """Owners are often contracts, and a contract cannot send a transaction. So it wears this:
    for the stagehand it passes the call on to the target, for everybody else it is what it was."""
    def step(call: str, at: int) -> str:
        # copy the call data, call, hand the result back; the jump lands on "revert" when it failed
        head = "365f5f37" + call
        return head + "3d5f5f3e" + f"60{at + len(head) // 2 + 10:02x}57" + "3d5ff3" + "5b3d5ffd"

    ask = "33" + "73" + STAGEHAND[2:].lower() + "14"
    other = "5f5f365f73" + double[2:].lower() + "5af4" + "15"
    first = len(ask) // 2 + 3
    body = step(other, first)
    jump = f"60{first + len(body) // 2:02x}57"
    onward = "5b" + step("5f5f365f3473" + target[2:].lower() + "5af1" + "15", first + len(body) // 2 + 1)
    return bytes.fromhex(ask + jump + body + onward)


SLOTS = 256  # owners and settings usually live in the first slots, also behind upgrade gaps


def constants(code: bytes) -> set[int]:
    return {int.from_bytes(op.push, "big") for op in ops(split_metadata(code)[0]) if op.push}


def find_cast(url: str, block: dict, address: str, code: bytes) -> tuple[dict[str, bytes], set[int]]:
    """The addresses this contract knows, with their code, and the numbers in its first storage slots."""
    words = [int(w, 16) for w in chain.many([("eth_getStorageAt", [address, hex(slot), block["number"]]) for slot in range(SLOTS)], url)]
    found = {int.from_bytes(op.push, "big") for op in ops(split_metadata(code)[0]) if op.code == 0x73}
    found |= {person for word in words for shift in (0, 8, 96) if 2**100 < (person := word >> shift) < 2**160}
    found -= {int(address, 16), 2**160 - 1}
    people = [to_checksum_address(f"0x{n:040x}") for n in sorted(found)[:40]]
    facts = chain.many([(m, [person, block["number"]]) for person in people
                        for m in ("eth_getCode", "eth_getBalance", "eth_getTransactionCount")], url)
    real = {}
    for i, person in enumerate(people):
        theirs, balance, nonce = facts[3 * i : 3 * i + 3]
        if theirs != "0x" or int(balance, 16) or int(nonce, 16):
            real[person] = bytes.fromhex(theirs[2:])
    return dict(list(real.items())[:16]), {w for w in words if w}


class Prober:
    """Look for calls that reach new code of the original. The seed comes from a block made
    after the answer was handed in, so nobody can write an answer for known questions."""

    def __init__(self, bench: Bench, code: bytes, cast: dict[str, bytes], stored: set[int], seed: str,
                 real_calls: list[Call] = (), effort: Effort = Effort()):
        self.bench, self.dice, self.effort = bench, random.Random(seed), effort
        self.functions = selectors(code)
        self.numbers = sorted({0, 1, 2, 3, 10, 100, 10**6, 10**18, 2**128 - 1, 2**255, 2**256 - 1} |
                              {n for n in constants(code) if n < 2**160 or n % 2**96 == 0} |
                              stored)
        self.people, self.callers = [STRANGER, FRIEND, bench.address, *sorted(cast)], [STRANGER, STRANGER, FRIEND, *sorted(cast)]
        self.real, self.kept, self.covered = list(real_calls), [], set()
        self.paths, self.looks, self.traces = [], set(), 0

    def _word(self) -> bytes:
        kind = self.dice.random()
        if kind < 0.35:
            return bytes(12) + bytes.fromhex(self.dice.choice(self.people)[2:])
        if kind < 0.85:
            number = self.dice.choice(self.numbers)
            return ((number + self.dice.choice((0, 0, 0, 1, -1))) % 2**256).to_bytes(32, "big")
        if kind < 0.95:
            return (32 * self.dice.randrange(1, 8)).to_bytes(32, "big")
        return self.dice.randbytes(32)

    def _fresh(self, function: str | None = None) -> Call:
        function = function or self.dice.choice(self.functions or ["0x"])
        body = b"".join(self._word() for _ in range(self.dice.choice((1, 1, 2, 2, 3, 4, 6, 9))))
        return Call(self.dice.choice(self.callers), bytes.fromhex(function[2:]) + body, self._value())

    def _value(self) -> int:
        return self.dice.choice((0, 0, 0, 0, 1, 10**15, 10**18))

    def _mutated(self, case: list[Call]) -> list[Call]:
        case, kind = list(case), self.dice.random()
        at = self.dice.randrange(len(case))
        call = case[at]
        if kind < 0.6 and len(call.data) > 4:
            data = bytearray(call.data)
            place = 4
            while place + 32 < len(data) and self.dice.random() < 0.4:  # the first arguments matter most
                place += 32
            data[place : place + 32] = self._word()
            case[at] = Call(call.caller, bytes(data), call.value)
        elif kind < 0.75:
            case[at] = Call(self.dice.choice(self.callers), call.data, call.value)
        elif kind < 0.83:
            case[at] = Call(call.caller, call.data, self._value())
        elif kind < 0.9:
            case[at] = Call(call.caller, call.data + self._word(), call.value)
        elif len(case) < 4:
            other = self.dice.choice(self.kept)[-1] if self.kept else self._fresh()
            case.insert(self.dice.choice((at, len(case))), other)
        return case

    def _try(self, case: list[Call]) -> None:
        outcomes = self.bench.run(case)
        if any(o.gas >= GAS * 0.9 for o in outcomes):
            return  # out of gas: two honest programs may differ here
        look = tuple((c.function, o.success, o.gas, len(o.touched)) for c, o in zip(case, outcomes))[-1]
        if look in self.looks or self.traces >= self.effort.traces:
            return
        self.looks.add(look)
        self.traces += 1
        traced = self.bench.trace(case)
        new = set().union(*(path for path, _ in traced)) - self.covered
        if new:
            self.covered |= new
            self.kept.append(case)
            self.paths.append([path for path, _ in traced])
            for word in set().union(*(words for _, words in traced)):
                if word not in self.numbers and len(self.numbers) < 400:
                    self.numbers.append(word)

    def search(self) -> list[list[Call]]:
        self._try([Call(STRANGER, b"")])
        self._try([Call(STRANGER, b"", 10**15)])
        self._try([Call(STRANGER, bytes.fromhex("deadbeef"))])
        for call in self.real:
            self._try([call])
        for function in self.functions:
            self._try([Call(STRANGER, bytes.fromhex(function[2:]) + bytes(8 * 32))])
            for _ in range(6):
                self._try([self._fresh(function)])
        for _ in range(self.effort.tries):
            fresh = not self.kept or self.dice.random() < 0.2
            self._try([self._fresh()] if fresh else self._mutated(self.dice.choice(self.kept)))
        return self.kept


@dataclass
class Trial:
    share: float  # of the original's live code, run and agreed
    passed: list[str]
    failed: dict[str, str]  # function -> what differed
    covered: float
    calls: int
    foul: str | None = None


def trial(original: Bench, answer: Bench, code: bytes, answer_functions: dict[str, str], prober: Prober) -> Trial:
    cases = list(prober.search())
    paths = [list(p) for p in prober.paths]
    known = set(prober.functions)
    # The same questions again in new forms, so luck in the search does not decide.
    by_function = defaultdict(list)
    for case in cases:
        by_function[case[-1].function].append(case)
    more = [prober._mutated(prober.dice.choice(group)) for group in by_function.values() for _ in range(prober.effort.each)]
    more += [[prober._fresh(function)] for function in prober.functions for _ in range(prober.effort.each)]
    doors = sorted(set(answer_functions) - known)
    more += [[prober._fresh(door)] for door in doors for _ in range(20)]
    reached, failed, alive, calls = defaultdict(set), {}, set(), 0
    for i, case in enumerate(cases + more):
        a_side, b_side = original.run(case), answer.run(case)
        for j, (call, a, b) in enumerate(zip(case, a_side, b_side)):
            if a.gas >= GAS * 0.9:
                break
            calls += 1
            name = call.function if call.function in known else "other"
            if a.success:
                alive.add(name)
            if i < len(cases):
                reached[name] |= paths[i][j]
            why = a.differs_from(b)
            if why:
                failed.setdefault(name, why)
                if call.function in doors:
                    return Trial(0.0, [], failed, 0.0, calls, f"{answer_functions[call.function]} is not in the original")
                break  # from here on the two states are different, so later calls prove nothing
    live = live_code(code)
    # A function that was only ever seen to revert proves nothing: an empty one reverts too.
    passed = sorted(f for f in reached if f in alive and f not in failed)
    good = set().union(*(reached[f] for f in passed)) & live
    everything = set().union(*reached.values()) & live
    return Trial(len(good) / len(live), passed, failed,
                 len(everything) / len(live), calls)
