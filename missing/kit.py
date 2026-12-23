"""Reading and comparing programs for the person, or the model, who writes the source."""
from __future__ import annotations

import json
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache, cached_property
from types import SimpleNamespace

from . import chain as ethereum
from .build import compiler
from .bytecode import Op, dispatch, ops, solc_version, split_metadata
from .compare import compare
from .names import ADDRESSES, WORDS, Names

WORD = 1 << 256
PUSH0, PUSH4, PUSH32, JUMP, JUMPI, JUMPDEST = 0x5F, 0x63, 0x7F, 0x56, 0x57, 0x5B
EQ, ISZERO, CODECOPY = 0x14, 0x15, 0x39
STOPS = {0x00, 0xF3, 0xFD, 0xFE, 0xFF, JUMP}
# An operand of these is a number, never a place to jump to.
NUMERIC = {0x01, 0x03, 0x10, 0x11, 0x14, 0x16, 0x1B, 0x1C, 0x1D, 0x35, 0x51, 0x52, 0x54, 0x55, 0xF3, 0xFD}
# On two constants: (top of the stack, the one below) -> result.
FOLD = {
    0x01: lambda a, b: a + b, 0x02: lambda a, b: a * b, 0x03: lambda a, b: a - b, 0x04: lambda a, b: a // b if b else 0,
    0x0A: lambda a, b: pow(a, b, WORD), 0x16: lambda a, b: a & b, 0x17: lambda a, b: a | b, 0x18: lambda a, b: a ^ b,
    0x1B: lambda a, b: b << a if a < 256 else 0, 0x1C: lambda a, b: b >> a if a < 256 else 0,
}
REFUSES = re.compile(r"CALLVALUE (DUP1 )?(ISZERO )?PUSH JUMPI")  # the check of a function that takes no ETH
TELLING = ("SLOAD", "SSTORE", "TLOAD", "TSTORE", "KECCAK256", "CALL", "STATICCALL", "DELEGATECALL", "CREATE", "CREATE2",
           "LOG0", "LOG1", "LOG2", "LOG3", "LOG4", "CALLER", "CALLVALUE", "TIMESTAMP", "EXTCODESIZE", "REVERT")


@dataclass(frozen=True)
class Item:
    """One word of a compact line. `value` is set for constants."""
    text: str
    value: int | None = None


@dataclass(frozen=True)
class Line:
    """A block as it is compared. `next` are the lines it leads to."""
    ops: tuple[int, ...]
    next: tuple[int, ...]


class Program:
    """Bytecode cut into basic blocks. A block is named by the index of its first instruction."""

    def __init__(self, code: bytes):
        self.whole = code
        self.code, self.note = split_metadata(code)
        self.ops: list[Op] = ops(self.code)
        doors = {op.at: i for i, op in enumerate(self.ops) if op.code == JUMPDEST}
        before = Counter(a.code for a, b in zip(self.ops, self.ops[1:]) if b.code in (JUMP, JUMPI) and a.push)
        width = before.most_common(1)[0][0] if before else 0x61  # solc writes all jump targets equally wide
        self.targets = {
            i: doors[int.from_bytes(op.push, "big")]
            for i, op in enumerate(self.ops)
            if op.code == width and int.from_bytes(op.push, "big") in doors
            and not (i + 1 < len(self.ops) and self.ops[i + 1].code in NUMERIC)
        }
        cuts = {0, len(self.ops)} | set(doors.values())
        cuts |= {i + 1 for i, op in enumerate(self.ops) if op.code in STOPS or op.code == JUMPI}
        cuts = sorted(cuts)
        self.end = dict(zip(cuts, cuts[1:]))
        self.live = set(self.walk(0)) if self.ops else set()
        self.ids = {id: i for id, i in dispatch(code).items() if self.block_of(i) in self.live}
        self.functions = {id: entry for id, i in self.ids.items() if (entry := self._entry(i)) is not None}

    def block_of(self, i: int) -> int:
        while i not in self.end:
            i -= 1
        return i

    def _entry(self, i: int) -> int | None:
        jump = next(k for k in range(i + 1, len(self.ops)) if self.ops[k].code == JUMPI)
        codes = [op.code for op in self.ops[i + 1 : jump]]
        jumps_when_equal = (EQ in codes) != (codes.count(ISZERO) % 2 == 1)
        return self.targets.get(jump - 1) if jumps_when_equal else jump + 1

    def next(self, block: int) -> list[int]:
        """Where control can go: every jump target pushed here counts, so return addresses do too."""
        end = self.end[block]
        after = [end] if self.ops[end - 1].code not in STOPS and end in self.end else []
        return after + [self.targets[i] for i in range(block, end) if i in self.targets]

    def walk(self, block: int, closed=()) -> list[int]:
        """The blocks reachable from here."""
        order: dict[int, None] = {}
        todo = [block]
        while todo:
            here = todo.pop()
            if here in order or here in closed:
                continue
            order[here] = None
            todo += reversed(self.next(here))
        return list(order)

    @cached_property
    def parts(self) -> dict[str, list[int]]:
        """Function id -> its blocks. "" is the dispatcher with receive and fallback."""
        doors = set(self.functions.values())
        return {"": self.walk(0, doors)} | {id: self.walk(entry) for id, entry in self.functions.items()}

    @cached_property
    def tail(self) -> int:
        """Behind this offset there is only data."""
        last = max((self.end[b] for b in self.live), default=0)
        return self.ops[last - 1].at + 1 + len(self.ops[last - 1].push) if last else 0

    @cached_property
    def tokens(self) -> list[str]:
        """Instructions without what moves when something else gets longer."""
        ids, found = {int(id, 16) for id in self.ids}, []
        for i, op in enumerate(self.ops):
            value, soon = int.from_bytes(op.push, "big"), self.ops[i + 1 : i + 7]
            if not op.push:
                found.append(op.name)
            elif i in self.targets:
                found.append("PUSH @")
            elif op.code == PUSH32 and op.push[0] == 0:  # solc never pads other constants
                found.append("PUSH32 immutable")
            elif i in self.ids.values() or (value in ids and soon and soon[0].code in (0x10, 0x11)):
                found.append("PUSH function id")
            elif self.tail <= value <= len(self.whole) and op.code >= 0x61 and any(o.code == CODECOPY for o in soon):
                found.append("PUSH data " + self._stored_text(value, soon[0]))
            else:
                found.append(str(op))
        return found

    def _stored_text(self, offset: int, size: Op) -> str:
        """Long texts of older compilers lie behind the code; the size is pushed right after the offset."""
        raw = self.whole[offset : offset + int.from_bytes(size.push, "big")]
        return json.dumps(raw.decode()) if raw and raw.isascii() and raw.decode().isprintable() else "offset"

    def _is_ending(self, block: int) -> bool:
        """Runs straight to a return or a stop."""
        while block in self.end:
            end = self.end[block]
            if self.ops[end - 1].code == JUMPI or any(i in self.targets for i in range(block, end)):
                return False
            if self.ops[end - 1].code in STOPS:
                return True
            block = end
        return False

    @cache
    def line(self, block: int) -> Line:
        """solc stores equal endings once, and who shares one with whom depends on the order of the
        functions, so on their names. Here every block gets its own copy of the ending it runs into."""
        found: list[int] = []
        here: int | None = block
        while here is not None:
            end, last = self.end[here], self.end[here] - 1
            part, follow = [i for i in range(here, end) if self.ops[i].code != JUMPDEST], None
            if self.ops[last].code == JUMP and last - 1 >= here and self._is_ending(self.targets.get(last - 1, -1)):
                part, follow = part[:-2], self.targets[last - 1]
            elif self.ops[last].code not in STOPS and self.ops[last].code != JUMPI and self._is_ending(end):
                follow = end
            found, here = found + part, follow
        after = (end,) if self.ops[last].code not in STOPS and end in self.end else ()
        return Line(tuple(found), after + tuple(self.targets[i] for i in found if i in self.targets))

    def text(self, block: int) -> tuple[str, ...]:
        return tuple(self.tokens[i] for i in self.line(block).ops)

    def _key(self, block: int):
        """Equal endings are one and the same."""
        return block if self.line(block).next else self.text(block)

    @cached_property
    def flows(self) -> dict[str, list[int]]:
        """Like `parts`, but in lines and in an order that does not depend on where anything lies."""
        doors = set(self.functions.values())
        found = {}
        for id, entry in {"": 0, **self.functions}.items():
            order: dict = {}
            todo = [entry]
            while todo:
                here = todo.pop()
                if (id or here not in doors) and self._key(here) not in order:
                    order[self._key(here)] = here
                    todo += reversed(self.line(here).next)
            found[id] = list(order.values())
        return found

    def shape(self, id: str) -> tuple:
        """Equal for two functions exactly when they are the same but for where they lie."""
        place = {self._key(b): n for n, b in enumerate(self.flows[id])}
        return tuple((self.text(b), tuple(place.get(self._key(n), -1) for n in self.line(b).next)) for b in self.flows[id])

    def grams(self, blocks) -> Counter:
        """Runs of four instructions; what two programs share of them tells how alike they are."""
        found: Counter = Counter()
        for b in blocks:
            line = self.text(b)
            found.update(line[i : i + 4] for i in range(max(1, len(line) - 3)))
        return found

    @cached_property
    def all_grams(self) -> Counter:
        return self.grams(dict.fromkeys(b for blocks in self.flows.values() for b in blocks))

    def items(self, block: int, names: Names | None = None) -> list[Item]:
        """One block with constants worked out: PUSH4 7abe9cdd PUSH1 e1 SHL is 0xf57d39ba<<224."""
        line: list[Item] = []
        for i in range(block, self.end[block]):
            op = self.ops[i]
            if i in self.targets:
                line.append(Item(f"@{self.ops[self.targets[i]].at:04x}"))
            elif op.push or op.code == PUSH0:
                value = int.from_bytes(op.push, "big")
                if self.tokens[i].startswith("PUSH data "):
                    line.append(Item(f"data@{value:04x}" + (f"<{text}>" if (text := self.tokens[i][10:]) != "offset" else "")))
                elif op.code == PUSH32 and op.push[0] == 0:
                    line.append(Item(f"immutable({_short(value)})"))
                else:
                    line.append(Item(describe(value, names, op.code), value))
            elif op.code in FOLD and len(line) > 1 and None not in (line[-1].value, line[-2].value):
                value = FOLD[op.code](line[-1].value, line[-2].value) % WORD
                line[-2:] = [Item(describe(value, names), value)]
            elif op.code == 0x19 and line and line[-1].value is not None:
                value = WORD - 1 - line[-1].value
                line[-1:] = [Item(describe(value, names), value)]
            elif op.code != JUMPDEST:
                line.append(Item(op.name))
        return line

    def constants(self) -> Counter:
        return Counter(i.value for b in self.live for i in self.items(b) if i.value is not None and i.value > 0xFF)

    def learn(self, names: Names) -> None:
        """Ask for the names of everything in here that looks like an id."""
        functions, events = list(self.ids), []
        for value in self.constants():
            if value >> 224 and not value % (1 << 224):
                functions.append(f"0x{value >> 224:08x}")
            elif 0xFFFFFF < value < 0xFFFFFFFF:
                functions.append(f"0x{value:08x}")
            elif _is_hash(value) and value not in WORDS:
                events.append(f"0x{value:064x}")
        names.learn(functions, events)


def _short(value: int) -> str:
    """Addresses keep their zeros, everything else is as short as it gets."""
    return f"0x{value:040x}" if 1 << 128 <= value < 1 << 160 else hex(value)


def _is_hash(value: int) -> bool:
    raw = value.to_bytes(32, "big")
    return value >> 240 > 0 and len(set(raw)) > 16 and _text(value) is None


def _text(value: int) -> str | None:
    """A word that holds the beginning of a string."""
    raw = value.to_bytes(32, "big").rstrip(b"\0")
    if len(raw) < 3:
        return None
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        return None
    return json.dumps(text) if all(c.isprintable() or c in "\n\r\t\u200b" for c in text) else None


def describe(value: int, names: Names | None = None, pushed: int = 0) -> str:
    """A constant the way a person would write it. `pushed` is the opcode when it was one instruction."""
    if value in WORDS:
        return f"0x{value >> 224:08x}…<{WORDS[value]}>"
    if value in (0xFFFFFFFF, 0xFFFFFFFF << 224):  # masks, though somebody registered a name with this id
        return "0xffffffff" + "<<224" * (value > 0xFFFFFFFF)
    if value and not value % (1 << 224):
        id = f"0x{value >> 224:08x}"
        known = names.function(id) if names else []
        text = _text(value)
        return f"{id}<<224" + (f"<{' or '.join(known[:2])}>" if known else f"<{text}>" if text else "")
    if value >> 224 and (text := _text(value)):
        return text
    if pushed == PUSH4 and names and (known := names.function(f"0x{value:08x}")):
        return f"0x{value:08x}<{' or '.join(known[:2])}>"
    if value in ADDRESSES:
        return f"{_short(value)}<{ADDRESSES[value]}>"
    if _is_hash(value):
        known = names.event(f"0x{value:064x}") if names else []
        return f"0x{value >> 224:08x}…<{' or '.join(known[:2])}>" if known else f"0x{value:064x}"
    bits = value.bit_length()
    if bits >= 32 and value == (1 << bits) - 1:
        return f"2^{bits}-1"
    if bits >= 32 and value == 1 << (bits - 1):
        return f"2^{bits - 1}"
    if 160 <= (low := WORD - value).bit_length() < 256 and not low & (low - 1):
        return f"~(2^{low.bit_length() - 1}-1)"
    if WORD - value < 1 << 160:
        return "~" + (hex(rest) if (rest := WORD - 1 - value) > 9 else str(rest))
    if value > 9 and not value % 100:
        zeros = len(str(value)) - len(str(value).rstrip("0"))
        return f"{str(value)[:-zeros]}e{zeros}" if zeros > 5 else str(value)
    return str(value) if value < 10 else _short(value)


# ---------------------------------------------------------------- what one program tells


# From this compiler version on, this is the default.
DEFAULT_EVM = (((0, 8, 31), "osaka"), ((0, 8, 30), "prague"), ((0, 8, 25), "cancun"), ((0, 8, 20), "shanghai"),
               ((0, 8, 18), "paris"), ((0, 8, 7), "london"), ((0, 8, 5), "berlin"), ((0, 5, 14), "istanbul"),
               ((0, 5, 5), "petersburg"), ((0, 0, 0), "byzantium"))


def default_evm(version: str) -> str:
    return next(name for since, name in DEFAULT_EVM if tuple(int(p) for p in version.split(".")) >= since)


def settings_hints(program: Program) -> list[str]:
    """Rules of thumb, checked against solc 0.6 to 0.8. `missing check` tries the neighbours anyway."""
    live = [i for b in program.live for i in range(b, program.end[b])]
    used = Counter(program.ops[i].name for i in live)
    line = " ".join("PUSH" if op.push else op.name for op in program.ops)
    total, found = len(live) or 1, []

    if used["CLZ"]:
        evm = "osaka or later (CLZ)"
    elif any(used[n] for n in ("MCOPY", "TLOAD", "TSTORE", "BLOBHASH", "BLOBBASEFEE")):
        evm = "cancun or later (" + ", ".join(n for n in ("MCOPY", "TLOAD", "TSTORE") if used[n]) + ")"
    elif used["PUSH0"]:
        evm = "shanghai or later (PUSH0, but no MCOPY or TLOAD)"
    elif used["SELFBALANCE"] or used["CHAINID"]:
        evm = "istanbul to paris (SELFBALANCE or CHAINID, no PUSH0)"
    elif "ADDRESS BALANCE" in line or "ADDRESS PUSH AND BALANCE" in line:
        evm = "before istanbul (ADDRESS BALANCE instead of SELFBALANCE)"
    else:
        evm = "paris or earlier (no PUSH0)"
    version = solc_version(program.whole)
    found.append("evmVersion: " + evm + (f"; the default of {version} is {default_evm(version)}" if version else ""))

    if "CALLDATASIZE LT ISZERO" in line:
        off = used["JUMPDEST"] / total > 0.11
        found.append("viaIR: yes; optimizer: " + ("off (very many short blocks)" if off else "on"))
    elif "CALLDATASIZE LT" in line:
        off = line.count("SWAP1 POP") / total > 0.009
        found.append("viaIR: no; optimizer: " + ("off (many SWAP1 POP)" if off else "on"))
    else:
        return found + ["viaIR, optimizer: cannot tell, there is no usual dispatcher"]
    if off:
        return found

    low, high, why = 0, 0, []
    pushed = [program.ops[i].push for i in live]
    if any(len(p) == 32 and p[4:] == bytes(28) and any(p[:4]) for p in pushed):
        low, why = 300, ["selectors are pushed as whole words"]
    elif any(v >> 224 and not v % (1 << 224) for v in program.constants()):
        high, why = 1000, ["selectors are shifted into place"]
    sizes = _dispatch_sizes(program)
    if "viaIR: no" in found[-1] and len(program.functions) > 4 and sizes:
        # The dispatcher becomes a tree when runs * 6 * (functions - 4) > 17 * 200.
        n = len(program.functions)
        if len(sizes) > 1:
            low, why = max(low, 3400 // (6 * (n - 4)) + 1), why + ["the dispatcher is a tree"]
        if max(sizes) > 4:
            limit = 3400 // (6 * (max(sizes) - 4))
            high, why = min(high or limit, limit), why + [f"it compares up to {max(sizes)} ids in a row"]
    if b"\xff" * 20 in pushed:
        low, high, why = max(low, 217), 0, why + ["the address mask is pushed as 20 bytes, often a sign of 10000 or more"]
    if why:
        span = f"about {low} to {high}" if low and high else f"about {low} or more" if low else f"about {high} or less"
        found.append(f"runs: {span} ({'; '.join(why)})")
    return found


def _dispatch_sizes(program: Program) -> list[int]:
    """How many ids are compared in a row, for each such row of the dispatcher."""
    rows, last = [], None
    for i in sorted(program.ids.values()):
        rows = rows[:-1] + [rows[-1] + 1] if last is not None and i - last <= 6 else rows + [1]
        last = i
    return rows


def immutables(program: Program) -> Counter:
    return Counter(
        int.from_bytes(op.push, "big") for b in program.live for op in program.ops[b : program.end[b]]
        if op.code == PUSH32 and op.push[0] == 0
    )


def fixed_target(code: bytes) -> str | None:
    """The address a minimal proxy (EIP-1167 and its relatives) hands every call to."""
    found = re.search(rb"\x73(.{20}).{0,3}\x5a\xf4", code, re.DOTALL) if len(code) < 200 else None
    return "0x" + found[1].hex() if found else None


def traits(program: Program, id: str) -> str:
    """What can be said about a function from the instructions it can reach."""
    blocks = program.parts[id]
    used = {program.ops[i].name for b in blocks for i in range(b, program.end[b])}
    start = [program.ops[i] for b in blocks[:2] for i in range(b, program.end[b])]  # viaIR jumps once first
    refuses = any(REFUSES.search(" ".join("PUSH" if op.push else op.name for op in some)) for some in (start, program.ops[:12]))
    found = [] if refuses else ["payable"]
    if not used & {"SSTORE", "TSTORE", "CALL", "DELEGATECALL", "CREATE", "CREATE2", "SELFDESTRUCT"} | (used & {f"LOG{n}" for n in range(5)}):
        found.append("reads only")
    if "DELEGATECALL" in used:
        found.append("DELEGATECALL")
    if "SELFDESTRUCT" in used:
        found.append("SELFDESTRUCT")
    return ", ".join(found)


def storage(address: str) -> list[str]:
    """The first 16 slots and the places where proxies keep their target. Needs an Ethereum node."""
    slots = list(range(16)) + [slot for slot, name in WORDS.items() if name.endswith(" slot") and "openzeppelin.storage" not in name]
    words = [int(w, 16) for w in ethereum.many([("eth_getStorageAt", [address, f"0x{s:064x}", "latest"]) for s in slots])]
    lines, plain = [], []
    for slot, word in zip(slots, words):
        if not word:
            continue
        if slot < 16:
            plain.append(f"  {slot}: {_stored(word)}")
            continue
        target = f"0x{word % (1 << 160):040x}"
        lines.append(f"proxy: {WORDS[slot]} holds {target}")
        if "implementation" in WORDS[slot]:
            lines.append(f"  the program its users call: missing show {target} --at {address}")
        if "beacon" in WORDS[slot]:
            try:
                lines.append(f"  the beacon points to 0x{ethereum.rpc('eth_call', {'to': target, 'data': '0x5c60da1b'}, 'latest')[-40:]}")
            except RuntimeError:
                pass
    return lines + (["storage slots 0-15 that are not zero:", *plain] if plain else ["storage slots 0-15 are zero"])


def _stored(word: int) -> str:
    raw = word.to_bytes(32, "big")
    size = raw[31] // 2
    if not raw[31] % 2 and 0 < size < 32 and not any(raw[size:31]):
        return f"{ascii(raw[:size].decode(errors='replace'))} (short string)"
    if 1 << 100 < word < 1 << 160:
        return f"0x{word:040x} " + (f"({ADDRESSES[word]})" if word in ADDRESSES else "(address?)")
    if word % 2 and 64 < word < 1 << 12:
        return f"{word} (or a string of {word // 2} bytes)"
    if word < 1 << 64:
        return str(word)
    return hex(word) + (" (several values packed? the first one is on the right)" if word < 1 << 248 else "")


def summary(program: Program, names: Names) -> str:
    version = solc_version(program.whole)
    made = sum(program.end[b] - b for b in program.live)
    lines = [
        f"{len(program.whole)} bytes, {made} live instructions, solc {version or 'unknown (not in the metadata)'}"
        f", metadata: {', '.join(sorted(program.note)) or 'none'}",
        *settings_hints(program),
    ]
    values = immutables(program)
    if values:
        lines.append("probably immutable: " + ", ".join(f"{_short(v)} ({n}x)" for v, n in values.most_common()))
    if (target := fixed_target(program.whole)):
        lines.append(f"minimal proxy: every call goes to {target}")
    elif made < 900 and len(program.functions) < 4 and any(program.ops[i].name == "DELEGATECALL" for b in program.live for i in range(b, program.end[b])):
        lines.append("probably a proxy: small, with a DELEGATECALL; its target is in the storage, in an immutable or comes from a beacon")
    lines.append(f"functions ({len(program.functions)}):")
    for id in program.functions:
        known = " or ".join(names.function(id)) or "?"
        lines.append(f"  {id}  {known}  {f'[{t}]' if (t := traits(program, id)) else ''}".rstrip())
    unknown = [v for v in program.constants() if _is_hash(v) and v not in WORDS and not names.event(f"0x{v:064x}")]
    if unknown:
        lines.append("32-byte constants without a known name (event, slot, role, type hash or immutable): "
                     + ", ".join(f"0x{v:064x}" for v in unknown))
    return "\n".join(lines)


def compact(program: Program, names: Names, only: str | None = None) -> str:
    """One basic block per line."""
    users: dict[int, list[str]] = {}
    for id, blocks in program.parts.items():
        for b in blocks:
            users.setdefault(b, []).append(id)
    title = lambda id: f"{id} {(names.function(id) or ['?'])[0]}" if id else "dispatcher, receive, fallback"  # noqa: E731
    lines, last = ["one block per line; a colon means it can be jumped to; @ is a jump target; constants are worked out"], None
    wanted = program.parts[only] if only else program.end
    for b in sorted(wanted):
        if b not in program.live:
            continue
        if users.get(b) != last:
            last = users.get(b) or []
            lines.append("-- " + (title(last[0]) if len(last) == 1 else
                                  f"shared by {len(last)}: " + ", ".join(id or "dispatcher" for id in last[:4]) + (" …" if len(last) > 4 else "")))
        mark = ":" if program.ops[b].code == JUMPDEST else " "
        lines.append((f"{program.ops[b].at:04x}{mark} " + " ".join(item.text for item in program.items(b, names))).rstrip())
    if not only:
        lines += _data(program)
    return "\n".join(lines)


def _data(program: Program) -> list[str]:
    lost = [b for b in program.end if b not in program.live and program.ops[b].at < program.tail]
    lines = []
    if lost:
        lines.append(f"-- {len(lost)} blocks nothing seems to reach: " + ", ".join(f"{program.ops[b].at:04x}" for b in lost[:12]))
    rest = program.code[program.tail :]
    if len(rest) > 1:
        lines.append(f"-- {len(rest)} bytes of data from {program.tail:04x} on"
                     + (", with the creation code of another contract" if re.search(rb"\x60\x80\x60\x40[\x52\x81\x90]|\x60\x80\x80\x60\x40", rest) else ""))
        lines += [f"   {program.tail + m.start():04x} {json.dumps(m[0].decode())}" for m in re.finditer(rb"[ -~]{12,}", rest)][:20]
    return lines


# ---------------------------------------------------------------- comparing two programs


@dataclass
class Place:
    """Differing instructions with a few equal ones around them: (chain index, own index) per line."""
    rows: list[tuple[int | None, int | None]]
    size: int
    functions: list[str]
    rank: int  # 0 for the first difference of a function


@dataclass
class Report:
    pairs: dict[str, str]  # chain id -> own id
    equal: list[str]
    rewired: list[str]  # the same instructions, but jumps lead elsewhere
    places: list[Place]
    alike: float


def alike(chain: Program, own: Program) -> float:
    a, b = chain.all_grams, own.all_grams
    return 2 * (a & b).total() / max(1, a.total() + b.total())


def pair(chain: Program, own: Program) -> dict[str, str]:
    """Match functions by id, and those left over by how alike they are: a placeholder has the wrong id."""
    pairs = {id: id for id in chain.parts if id in own.parts}
    left = {id: own.grams(own.flows[id]) for id in own.parts if id not in pairs}
    for id in chain.parts:
        if id in pairs or not left:
            continue
        mine = chain.grams(chain.flows[id])
        score, best = max((2 * (mine & g).total() / max(1, mine.total() + g.total()), other) for other, g in left.items())
        if score > 0.4:
            pairs[id] = best
            del left[best]
    return pairs


def equal_functions(chain: Program, own: Program) -> int:
    same = [id for id in chain.parts if id in own.parts]
    return sum(chain.shape(id) == own.shape(id) for id in same)


def difference(chain: Program, own: Program, around: int = 4, seconds: float = 4) -> Report:
    pairs = pair(chain, own)
    report = Report(pairs, [], [], [], alike(chain, own))
    seen: dict[tuple, Place] = {}
    stop = time.monotonic() + seconds
    for id, other in pairs.items():
        if chain.shape(id) == own.shape(other):
            report.equal.append(id)
            continue
        if time.monotonic() > stop:
            continue
        places = _places(chain, own, chain.flows[id], own.flows[other], around)
        if not places:
            blocks_equal = [n for _, n in chain.shape(id)] == [n for _, n in own.shape(other)]
            (report.equal if blocks_equal else report.rewired).append(id)
        for place in places:
            key = next((i, j) for i, j in place.rows if not _same(chain, own, i, j))
            if key in seen:
                seen[key].functions.append(id)
            else:
                place.functions.append(id)
                seen[key] = place
    # The first difference of a function is mostly the cause of the later ones.
    report.places = sorted(seen.values(), key=lambda p: (p.rank, -len(p.functions), p.size))
    return report


def _same(chain: Program, own: Program, i: int | None, j: int | None) -> bool:
    if i is None or j is None:
        return False
    a, b = chain.tokens[i], own.tokens[j]
    return a == b or (b == "PUSH32 immutable" and a.startswith("PUSH32"))


def _places(chain: Program, own: Program, a: list[int], b: list[int], around: int) -> list[Place]:
    rows: list[tuple[int | None, int | None]] = []
    spread = lambda program, blocks: [i for b in blocks for i in program.line(b).ops]  # noqa: E731
    # Whole blocks first: it is quick, and it keeps the short ones that look alike in their places.
    for kind, i1, i2, j1, j2 in SequenceMatcher(None, [chain.text(x) for x in a], [own.text(x) for x in b], autojunk=False).get_opcodes():
        left, right = spread(chain, a[i1:i2]), spread(own, b[j1:j2])
        if kind == "equal":
            rows += zip(left, right)
            continue
        cut = len(left) > 1500 or len(right) > 1500
        left, right = left[:1500], right[:1500]
        steps = SequenceMatcher(None, [chain.tokens[i] for i in left], [own.tokens[j] for j in right], autojunk=False)
        for _, p1, p2, q1, q2 in steps.get_opcodes():
            for k in range(max(p2 - p1, q2 - q1)):
                rows.append((left[p1 + k] if p1 + k < p2 else None, right[q1 + k] if q1 + k < q2 else None))
        if cut:
            break
    wrong = [n for n, (i, j) in enumerate(rows) if not _same(chain, own, i, j)]
    places: list[Place] = []
    start = None
    for n, here in enumerate(wrong):
        start = here if start is None else start
        if n + 1 == len(wrong) or wrong[n + 1] - here > 2 * around:
            places.append(Place(rows[max(0, start - around) : here + around + 1], sum(start <= w <= here for w in wrong), [], len(places)))
            start = None
    return places


def show_place(chain: Program, own: Program, place: Place, names: Names, title=str, lines=None, limit: int = 30) -> str:
    """The two sides next to each other. `lines` finds the source line behind some of our instructions."""
    def side(program: Program, i: int | None) -> str:
        if i is None:
            return ""
        op = program.ops[i]
        if i in program.targets:
            return f"PUSH @{program.ops[program.targets[i]].at:04x}"
        if not op.push:
            return op.name
        value = int.from_bytes(op.push, "big")
        note = program.tokens[i][5:] if program.tokens[i].startswith("PUSH data ") else describe(value, names, op.code)
        return f"{op}" if note in (str(value), _short(value), hex(value)) else f"{op.name} {note}"

    where = place.functions
    head = f"in {title(where[0])}" + (f" and {len(where) - 1} more" if len(where) > 1 else "")
    ours = [j for i, j in place.rows if j is not None and not _same(chain, own, i, j)] or [j for _, j in place.rows if j is not None]
    out = [head + (f"; your {found}" if lines and (found := lines(ours)) else "")]
    out.append(f"    {'chain':<46}  yours")
    for i, j in place.rows[:limit]:
        left = f"{chain.ops[i].at:04x} {side(chain, i)}" if i is not None else ""
        right = f"{own.ops[j].at:04x} {side(own, j)}" if j is not None else ""
        width = 46 if len(right) < 60 else 0
        out.append(f"  {' ' if _same(chain, own, i, j) else '*'} {left:<{width}}  {right}")
    if len(place.rows) > limit:
        out.append(f"    … {len(place.rows) - limit} more lines")
    return "\n".join(out)


def constants_apart(chain: Program, own: Program, names: Names) -> list[str]:
    """Constants and telling instructions that only one side has: often the quickest hint."""
    a, b = chain.constants(), own.constants()
    ids = {int(id, 16) for p in (chain, own) for id in p.ids}
    out = []
    for title, only in (("only on the chain", a.keys() - b.keys()), ("only in yours", b.keys() - a.keys())):
        shown = [describe(v, names, PUSH4 if 0xFFFFFF < v < 1 << 32 else 0) for v in sorted(only) if v not in ids]
        if shown:
            out.append(f"constants {title}: " + ", ".join(shown[:12]) + (f" and {len(shown) - 12} more" if len(shown) > 12 else ""))
    count = lambda p: Counter(p.ops[i].name for x in p.live for i in range(x, p.end[x]))  # noqa: E731
    a, b = count(chain), count(own)
    apart = [f"{n} {a[n]}/{b[n]}" for n in TELLING if a[n] != b[n]]
    if apart:
        out.append("instructions, chain/yours: " + ", ".join(apart))
    return out


# ---------------------------------------------------------------- the same source under other settings

RUNS = (1, 200, 800, 1000, 10_000, 1_000_000)
# Versions in between make the same code as the one before them.
EVMS = ("byzantium", "petersburg", "istanbul", "shanghai", "cancun", "osaka")
ALL_EVMS = ("homestead", "tangerineWhistle", "spuriousDragon", "byzantium", "constantinople", "petersburg", "istanbul",
            "berlin", "london", "paris", "shanghai", "cancun", "prague", "osaka")


def quick_solc(answer: dict, settings: dict, seconds: float) -> SimpleNamespace | None:
    """Only the code and its source map, for looking around. The verdict always comes from `build`."""
    file, _, name = answer["contract"].rpartition(":")
    request = {
        "language": "Solidity", "sources": {n: {"content": t} for n, t in answer["sources"].items()},
        "settings": {**settings, "outputSelection": {file: {name: ["evm.deployedBytecode"]}}},
    }
    try:
        run = subprocess.run([compiler(answer["compiler"]), "--standard-json"], input=json.dumps(request),
                             capture_output=True, text=True, timeout=max(0.1, seconds), env={}, cwd="/")
        out = json.loads(run.stdout)
        raw = out["contracts"][file][name]["evm"]["deployedBytecode"]
        code = bytes.fromhex(raw["object"])
    except (subprocess.TimeoutExpired, ValueError, KeyError):
        return None  # too slow, or a setting this compiler does not know
    holes = {k: [(r["start"], r["length"]) for r in v] for k, v in raw.get("immutableReferences", {}).items()}
    files = {s["id"]: n for n, s in out.get("sources", {}).items()}
    return SimpleNamespace(code=code, holes=holes, map=raw.get("sourceMap", ""), files=files, settings=settings) if code else None


def label(settings: dict, version: str) -> str:
    optimizer = settings.get("optimizer", {})
    return ", ".join([
        f"optimizer on, runs {optimizer.get('runs', 200)}" if optimizer.get("enabled") else "optimizer off",
        "viaIR on" if settings.get("viaIR") else "viaIR off",
        f"evmVersion {settings.get('evmVersion') or default_evm(version)}",
    ])


def neighbours(settings: dict, version: str) -> list[dict]:
    """The same settings with one thing changed."""
    optimizer, found = settings.get("optimizer", {}), []
    on, runs = optimizer.get("enabled", False), optimizer.get("runs", 200)
    if on:
        found.append({**settings, "optimizer": {"enabled": False}})
    found += [{**settings, "optimizer": {**optimizer, "enabled": True, "runs": r}} for r in RUNS if not on or r != runs]
    found.append({**settings, "viaIR": not settings.get("viaIR", False)})
    level = ALL_EVMS.index(evm) if (evm := settings.get("evmVersion") or default_evm(version)) in ALL_EVMS else 0
    here = max((n for n, e in enumerate(EVMS) if ALL_EVMS.index(e) <= level), default=0)
    found += [{**settings, "evmVersion": EVMS[n]} for n in (here - 1, here + 1, here - 2, here + 2) if 0 <= n < len(EVMS)]
    return found


@dataclass
class Trial:
    built: SimpleNamespace
    program: Program
    exact: bool
    equal: int
    alike: float

    @property
    def rank(self) -> tuple:
        return self.exact, self.alike


def try_settings(answer: dict, code: bytes, seconds: float = 14) -> tuple[Trial | None, Trial | None, int]:
    """Compile as given, then under the neighbouring settings, then around the best of them, until the
    time is over. -> (as given, best, how many others)"""
    stop = time.monotonic() + seconds
    chain, version = Program(code), answer["compiler"]
    done: dict[str, Trial | None] = {}

    def one(settings: dict) -> Trial | None:
        left = stop - time.monotonic() if done else 90
        built = quick_solc(answer, settings, left) if left > 0 else None
        if not built:
            return None
        program = Program(built.code)
        return Trial(built, program, compare(built, code).exact, equal_functions(chain, program), alike(chain, program))

    with ThreadPoolExecutor(4) as pool:
        def run(many: list[dict]) -> None:
            new = {label(s, version): s for s in many if label(s, version) not in done}
            done.update(zip(new, pool.map(one, new.values())))

        given = answer.get("settings", {})
        run([given])
        first = best = done[label(given, version)]
        while first and not best.exact and time.monotonic() < stop:
            run(neighbours(best.built.settings, version))
            better = max((t for t in done.values() if t), key=lambda t: t.rank)
            if better.rank <= best.rank:
                break
            best = better
    return first, best, sum(t is not None for t in done.values()) - 1


def source_lines(built: SimpleNamespace, sources: dict[str, str]):
    """A function that names the source line behind some instructions."""
    spots, here = [], ["0", "0", "-1"]
    for step in built.map.split(";"):
        for i, part in enumerate(step.split(":")[:3]):
            here[i] = part or here[i]
        spots.append(tuple(int(x) for x in here))

    def find(indices: list[int]) -> str | None:
        near = [spots[i] for i in indices if i < len(spots) and spots[i][2] in built.files]
        if not near:
            return None
        start, _, file = min(near, key=lambda s: s[1])  # the shortest range says the most
        raw = sources[built.files[file]].encode()
        number = raw[:start].count(b"\n") + 1
        text = raw.split(b"\n")[number - 1].decode(errors="replace").strip()
        return f"{built.files[file]}:{number}  {text[:100]}"

    return find
