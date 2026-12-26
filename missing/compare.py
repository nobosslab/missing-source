"""Is the compiled answer the same program as the one on the chain?"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .build import Built, Rejected
from .bytecode import ops, split_metadata


# A contract that creates others carries their code, each with a hash of its own source text.
_INNER = re.compile(rb"(\xa2dipfsX\x22\x12\x20|\xa2ebzzr1X\x20|\xa1ebzzr0X\x20|\xa2ebzzr0X\x20)(.{32})(?=dsolcC|\x00\x29)", re.S)


def inner_hash_bytes(code: bytes) -> set[int]:
    """Offsets masked by without_hashes inside the runtime program."""
    return {i for m in _INNER.finditer(code) for i in range(*m.span(2))}


def without_hashes(code: bytes) -> bytes:
    return _INNER.sub(lambda found: found[1] + bytes(32), code)


@dataclass(frozen=True)
class Match:
    exact: bool
    equal_ops: int
    ops: int
    first_difference: int | None
    immutables: dict[str, str]


def compare(built: Built, chain_code: bytes) -> Match:
    """Compare byte by byte, except for two things no source can fix: the hashes of the
    source text, and the immutable values that the constructor filled in."""
    ours = without_hashes(split_metadata(built.code)[0])
    theirs = without_hashes(split_metadata(chain_code)[0])
    masked = bytearray(theirs)
    values: dict[str, str] = {}
    honest = True
    for name, places in built.holes.items():
        seen = set()
        for start, length in places:
            value = theirs[start : start + length]
            seen.add(value)
            masked[start : start + length] = bytes(len(value))
        honest &= len(seen) == 1 and all(len(v) == 32 for v in seen)
        values[name] = "0x" + next(iter(seen)).hex()
    exact = bytes(masked) == ours and (honest or not built.holes)
    first = next((i for i, (a, b) in enumerate(zip(ours, masked)) if a != b), None)
    if first is None and len(ours) != len(masked):
        first = min(len(ours), len(masked))
    a, b = [str(o) if not o.push else o.name for o in ops(ours)], [str(o) if not o.push else o.name for o in ops(theirs)]
    same = 0
    while same < min(len(a), len(b)) and a[same] == b[same]:
        same += 1
    return Match(exact, same, len(b), None if exact else first, values if exact else {})


def with_immutables(built: Built, values: dict[str, str]) -> bytes:
    """The runtime code as the constructor would have left it."""
    code = bytearray(built.code)
    for name, places in built.holes.items():
        try:
            word = bytes.fromhex(str(values.get(name, "0x")).removeprefix("0x").zfill(64))[-32:]
        except ValueError:
            raise Rejected(f"the immutable {name} needs a hex value") from None
        for start, length in places:
            code[start : start + length] = word[-length:]
    return bytes(code)
