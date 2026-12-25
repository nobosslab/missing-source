"""What can be read from runtime bytecode without any source."""
from __future__ import annotations

import io
from dataclasses import dataclass

import cbor2

PUSH0, PUSH1, PUSH32 = 0x5F, 0x60, 0x7F
NAMES = {
    0x00: "STOP", 0x01: "ADD", 0x02: "MUL", 0x03: "SUB", 0x04: "DIV", 0x05: "SDIV", 0x06: "MOD", 0x07: "SMOD",
    0x08: "ADDMOD", 0x09: "MULMOD", 0x0A: "EXP", 0x0B: "SIGNEXTEND", 0x10: "LT", 0x11: "GT", 0x12: "SLT",
    0x13: "SGT", 0x14: "EQ", 0x15: "ISZERO", 0x16: "AND", 0x17: "OR", 0x18: "XOR", 0x19: "NOT", 0x1A: "BYTE",
    0x1B: "SHL", 0x1C: "SHR", 0x1D: "SAR", 0x1E: "CLZ", 0x20: "KECCAK256", 0x30: "ADDRESS", 0x31: "BALANCE",
    0x32: "ORIGIN", 0x33: "CALLER", 0x34: "CALLVALUE", 0x35: "CALLDATALOAD", 0x36: "CALLDATASIZE",
    0x37: "CALLDATACOPY", 0x38: "CODESIZE", 0x39: "CODECOPY", 0x3A: "GASPRICE", 0x3B: "EXTCODESIZE",
    0x3C: "EXTCODECOPY", 0x3D: "RETURNDATASIZE", 0x3E: "RETURNDATACOPY", 0x3F: "EXTCODEHASH", 0x40: "BLOCKHASH",
    0x41: "COINBASE", 0x42: "TIMESTAMP", 0x43: "NUMBER", 0x44: "PREVRANDAO", 0x45: "GASLIMIT", 0x46: "CHAINID",
    0x47: "SELFBALANCE", 0x48: "BASEFEE", 0x49: "BLOBHASH", 0x4A: "BLOBBASEFEE", 0x50: "POP", 0x51: "MLOAD",
    0x52: "MSTORE", 0x53: "MSTORE8", 0x54: "SLOAD", 0x55: "SSTORE", 0x56: "JUMP", 0x57: "JUMPI", 0x58: "PC",
    0x59: "MSIZE", 0x5A: "GAS", 0x5B: "JUMPDEST", 0x5C: "TLOAD", 0x5D: "TSTORE", 0x5E: "MCOPY", 0x5F: "PUSH0",
    0xF0: "CREATE", 0xF1: "CALL", 0xF2: "CALLCODE", 0xF3: "RETURN", 0xF4: "DELEGATECALL", 0xF5: "CREATE2",
    0xFA: "STATICCALL", 0xFD: "REVERT", 0xFE: "INVALID", 0xFF: "SELFDESTRUCT",
}
NAMES |= {0x60 + i: f"PUSH{i + 1}" for i in range(32)}
NAMES |= {0x80 + i: f"DUP{i + 1}" for i in range(16)}
NAMES |= {0x90 + i: f"SWAP{i + 1}" for i in range(16)}
NAMES |= {0xA0 + i: f"LOG{i}" for i in range(5)}


@dataclass(frozen=True)
class Op:
    at: int
    code: int
    push: bytes

    @property
    def name(self) -> str:
        return NAMES.get(self.code, f"0x{self.code:02x}")

    def __str__(self) -> str:
        return f"{self.name} 0x{self.push.hex()}" if self.push else self.name


def ops(code: bytes) -> list[Op]:
    found, i = [], 0
    while i < len(code):
        op = code[i]
        size = op - PUSH1 + 1 if PUSH1 <= op <= PUSH32 else 0
        found.append(Op(i, op, code[i + 1 : i + 1 + size]))
        i += 1 + size
    return found


def live_code(code: bytes) -> set[int]:
    """Where the instructions stand that can run at all: data after a dead end do not count."""
    found, live = set(), True
    for op in ops(split_metadata(code)[0]):
        live = live or op.code == 0x5B
        if live:
            found.add(op.at)
        if op.code in (0x00, 0x56, 0xF3, 0xFD, 0xFE, 0xFF):
            live = False
    return found


def split_metadata(code: bytes) -> tuple[bytes, dict]:
    """Separate the program from the note solc appends to it.

    The note holds the compiler version and a hash of the original source text. The hash
    can never be recovered, and it has no effect on what the contract does."""
    if len(code) < 4:
        return code, {}
    size = int.from_bytes(code[-2:], "big")
    if not 0 < size <= len(code) - 2:
        return code, {}
    raw = io.BytesIO(code[-2 - size : -2])
    try:
        note = cbor2.load(raw)
    except Exception:  # cbor2 raises many kinds; any of them means "this is not a note"
        return code, {}
    if raw.read(1) or not isinstance(note, dict) or not note or not all(isinstance(k, str) for k in note):
        return code, {}
    return code[: -2 - size], note


def solc_version(code: bytes) -> str | None:
    version = split_metadata(code)[1].get("solc")
    if isinstance(version, bytes) and len(version) == 3:
        return ".".join(str(part) for part in version)
    return None


def dispatch(code: bytes) -> dict[str, int]:
    """The ids the dispatcher compares with, and the index of the instruction that pushes each."""
    program = ops(split_metadata(code)[0])
    found: dict[str, int] = {}
    for i, op in enumerate(program):
        if not 0x61 <= op.code <= 0x63:
            continue
        # The id is compared (EQ, SUB or XOR) and the result decides a jump.
        codes = [o.code for o in program[i + 1 : i + 7]]
        if 0x57 not in codes:
            continue
        before_jump = {c for c in codes[: codes.index(0x57)] if not 0x5F <= c <= 0x7F}
        if not before_jump <= {0x14, 0x03, 0x18, 0x15, 0x80, 0x81, 0x82, 0x90, 0x91} or not before_jump & {0x14, 0x03, 0x18}:
            continue
        if op.code != 0x63:
            # solc drops leading zero bytes: 0x0012aa02 is PUSH3. A plain number looks the same,
            # so it only counts next to another id or right after the id was cut from the call data.
            around = [o.code for o in program[max(0, i - 9) : i + 10]]
            if before_jump != {0x14} or not 0x80 <= program[i - 1].code <= 0x83 or not {0x63, 0x1C} & set(around):
                continue
        found.setdefault("0x" + op.push.hex().zfill(8), i)
    return found


def has_table(code: bytes) -> bool:
    """Whether solc made the dispatcher: its own begins by asking if the call data is shorter than an id. A dispatcher
    that somebody wrote by hand in a fallback function does not."""
    start = [op.code for op in ops(code[:64])[:16]]
    return (0x36, 0x10) in zip(start, start[1:])  # CALLDATASIZE LT


def selectors(code: bytes) -> list[str]:
    """The four-byte names of the public functions, read from the dispatcher."""
    return list(dispatch(code))


def listing(code: bytes) -> str:
    return "\n".join(f"{op.at:05x}  {op}" for op in ops(split_metadata(code)[0]))
