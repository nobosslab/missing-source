"""Which functions of an answer are the ones on the chain, instruction by instruction?

For an answer that is not the whole program. Nothing is run and nothing is asked: both programs are walked side by side from
the entry of a function, into every branch and into every internal function it calls. A function is equal when every
instruction and every constant on the way is the same. Three things may differ, as in compare.py: where a piece lies (so
the targets of jumps, a jump that only joins two pieces, and where stored data begins, if the data are the same), the
hashes of source texts, and immutables, which must have one value everywhere.

It is strict where it cannot see: a jump that does not lead to a place both programs have put on the stack themselves, or a
walk that does not end within LIMIT steps, and the function is not equal."""
from __future__ import annotations

from dataclasses import dataclass, field

from .build import Built
from .bytecode import NAMES, ops, split_metadata
from .compare import without_hashes

LIMIT = 400_000  # steps for one answer, a step being a piece that is entered. The same count on every machine, unlike seconds
TALLEST = 1024  # the EVM's own stack
JUMP, JUMPI, JUMPDEST, CODECOPY, CODESIZE, PC, POP, AND = 0x56, 0x57, 0x5B, 0x39, 0x38, 0x58, 0x50, 0x16
ENDS = {0x00, 0xF3, 0xFD, 0xFE, 0xFF}
# What an instruction takes from the stack and puts there. DUP and SWAP are handled apart, PUSH takes nothing.
TAKES = {0x00: 0, 0x08: 3, 0x09: 3, 0x15: 1, 0x19: 1, 0x1E: 1, 0x20: 2, 0x31: 1, 0x35: 1, 0x37: 3, 0x39: 3, 0x3B: 1, 0x3C: 4, 0x3E: 3,
         0x3F: 1, 0x40: 1, 0x49: 1, 0x50: 1, 0x51: 1, 0x52: 2, 0x53: 2, 0x54: 1, 0x55: 2, 0x56: 1, 0x57: 2, 0x5B: 0, 0x5C: 1,
         0x5D: 2, 0x5E: 3, 0xF0: 3, 0xF1: 7, 0xF2: 7, 0xF3: 2, 0xF4: 6, 0xF5: 4, 0xFA: 6, 0xFD: 2, 0xFE: 0, 0xFF: 1}
TAKES |= {op: 2 for op in (*range(0x01, 0x08), 0x0A, 0x0B, *range(0x10, 0x15), 0x16, 0x17, 0x18, 0x1A, 0x1B, 0x1C, 0x1D)}
TAKES |= {op: 0 for op in (0x30, 0x32, 0x33, 0x34, 0x36, 0x38, 0x3A, 0x3D, *range(0x41, 0x49), 0x4A, 0x58, 0x59, 0x5A)}
TAKES |= {0xA0 + n: 2 + n for n in range(5)}
# Where these find a place in memory and its length: no matter which place, if the length is zero.
MEMORY = {0xF3: [(0, 1)], 0xFD: [(0, 1)], 0xF1: [(3, 4), (5, 6)], 0xF2: [(3, 4), (5, 6)], 0xF4: [(2, 3), (4, 5)], 0xFA: [(2, 3), (4, 5)]}
MEMORY |= {0xA0 + n: [(0, 1)] for n in range(5)}
GIVES_NONE = {0x00, 0x37, 0x39, 0x3C, 0x3E, 0x50, 0x52, 0x53, 0x55, 0x56, 0x57, 0x5B, 0x5D, 0x5E, *range(0xA0, 0xA5), 0xF3, 0xFD, 0xFE, 0xFF}
WORD = 1 << 256
FOLD = {
    0x01: lambda a, b: a + b, 0x02: lambda a, b: a * b, 0x03: lambda a, b: a - b, 0x04: lambda a, b: a // b if b else 0,
    0x10: lambda a, b: a < b, 0x11: lambda a, b: a > b, 0x14: lambda a, b: a == b, 0x16: lambda a, b: a & b, 0x17: lambda a, b: a | b,
    0x18: lambda a, b: a ^ b, 0x1B: lambda a, b: b << a if a < 256 else 0, 0x1C: lambda a, b: b >> a if a < 256 else 0,
}
FAR = "end"  # what CODESIZE gives: reading code from there gives zeros in both programs, any other use tells them apart
BACK = "back"  # the place at the bottom of a frame, see Pair.walk
APART = (-1, -2)  # two values that are not the same and no place either


class Differs(Exception):
    """The two programs are not the same here. Where: the instruction's number in the original and in the answer."""

    def __init__(self, why: str, a: int, b: int):
        super().__init__(why)
        self.a, self.b = a, b


class Lost(Exception):
    """The walk was given up: too long."""


class Side:
    """One of the two programs."""

    def __init__(self, code: bytes, holes: dict[str, list[tuple[int, int]]] | None = None):
        self.code = without_hashes(split_metadata(code)[0])
        found = ops(self.code)
        self.at = [op.at for op in found]
        self.op = [op.code for op in found] + [0]  # behind its end a program stops
        self.push = [int.from_bytes(op.push, "big") if op.push or op.code == 0x5F else None for op in found] + [None]
        self.doors = {op.at: i for i, op in enumerate(found) if op.code == JUMPDEST}
        self.last = max(self.doors, default=0)  # what is stored as data lies behind the last place one can jump to
        starts = {start - 1: name for name, places in (holes or {}).items() for start, length in places if length == 32}
        self.holes = {i: starts[op.at] for i, op in enumerate(found) if op.at in starts}
        self.odd = any(length != 32 for places in (holes or {}).values() for _, length in places)
        self.paths: dict[int, tuple[int, tuple[int, ...]]] = {}  # what `onward` has found, kept no longer than the program

    def onward(self, i: int) -> tuple[int, tuple[int, ...]]:
        """The next instruction that does something. A mark one can jump to does nothing, and neither does a plain jump to a
        fixed place: whether a piece is jumped to or lies right behind the last one is up to the compiler's layout."""
        if i in self.paths:
            return self.paths[i]
        start, passed = i, []
        while i < len(self.at):
            if self.op[i] == JUMPDEST:
                passed.append(i)
                i += 1
            elif self.push[i] is not None and self.op[i + 1] == JUMP and self.push[i] in self.doors and i not in passed:
                passed += [i, i + 1]
                i = self.doors[self.push[i]]
            else:
                break
        self.paths[start] = i, tuple(passed)
        return self.paths[start]

    def entrance(self, id: str) -> tuple[int, list[tuple[int, tuple | None]]] | None:
        """Where a call of this function leaves the dispatcher, and what lies on the stack then: (value, where it is from,
        None for a constant). It follows a call that begins with this id up to the comparison that finds it. None when no
        comparison does, or when something is asked on the way that no dispatcher of solc asks."""
        wanted, stack, i = int(id, 16), [], 0
        call = {0x34: (0, ("value",)), 0x36: (1 << 20, ("size",))}
        found = {wanted, wanted << 224}
        try:
            for _ in range(5_000):
                op = self.op[i]
                if self.push[i] is not None:
                    stack.append((self.push[i], None))
                elif op in call:
                    stack.append(call[op])
                elif op == 0x35 and stack[-1] == (0, None):
                    stack[-1] = wanted << 224, ("call",)
                elif 0x80 <= op < 0x90:
                    stack.append(stack[0x7F - op])
                elif 0x90 <= op < 0xA0:
                    stack[-1], stack[0x8E - op] = stack[0x8E - op], stack[-1]
                elif op == POP:
                    stack.pop()
                elif op == 0x52:
                    del stack[-2:]
                elif op == 0x15 or op == 0x19:
                    value, source = stack.pop()
                    source = source and (source if source[0] == "found" else (op, source))
                    stack.append((int(not value) if op == 0x15 else WORD - 1 - value, source))
                elif op in FOLD:
                    (a, x), (b, y) = stack.pop(), stack.pop()
                    hit = op in (0x03, 0x14, 0x18) and a == b and a in found and (x is None) != (y is None) and not {"value", "size"} & {(x or y)[0]}
                    stack.append((int(FOLD[op](a, b)) % WORD, ("found", op) if hit else (op, x or a, y or b) if x or y else None))
                elif op == JUMP:
                    i = self.doors[stack.pop()[0]]
                    continue
                elif op == JUMPI:
                    (place, _), (yes, source) = stack.pop(), stack.pop()
                    i = self.doors[place] if yes else i + 1
                    if source and source[0] == "found":
                        return i, stack
                    continue
                elif op != JUMPDEST:
                    return None
                i += 1
        except (IndexError, KeyError):  # not a dispatcher
            pass
        return None


@dataclass
class Piece:
    """What two equal straight pieces do to the stack, whatever lies on it. A number is what lay so deep before."""
    deep: int  # how far down they reach
    out: list  # what they leave instead: a number, a pair of constants, FAR, or None for a value that is worked out
    plain: set[int]  # these must be the same value in both, because something is done with them
    data: list[tuple[int, int]]  # stored data are read from there, so many bytes
    jump: object  # where the piece jumps to: like `out`. False: it does not jump
    next: tuple[int, int] | None  # the pieces behind it
    here: tuple[int, ...]  # the instructions of the original, and of the answer
    there: tuple[int, ...]
    filled: list[tuple[str, int]]  # immutables and the value the chain has there


class Frame:
    """The part of a walk that lies above one place on the stack, until it jumps there."""

    def __init__(self, start: tuple | None):
        self.start = start  # where it begins, and the stack from that place up. None: the function itself
        self.seen: set[tuple] = set()
        self.waiting: dict[tuple, None] = {}  # who goes on after it: a frame, the stack below, the place
        self.left: dict[tuple, None] = {}  # what lay on the stack when it jumped there
        self.wrong = False


class Pair:
    """The original and an answer, side by side."""

    def __init__(self, chain: Side, own: Side, made: int = 1 << 30):
        self.chain, self.own, self.pieces, self.walked = chain, own, {}, 0
        self.made = made  # so many instructions of the answer the compiler made; behind them lies what the source stored

    def piece(self, i: int, j: int) -> Piece:
        if (i, j) not in self.pieces:
            try:
                self.pieces[i, j] = done = self._piece(i, j)
                self.count(len(done.here) // 8)
            except Differs as problem:
                self.pieces[i, j] = problem
        if isinstance(found := self.pieces[i, j], Differs):
            raise found
        return found

    def count(self, steps: int) -> None:
        self.walked += steps
        if self.walked > LIMIT:
            raise Lost

    def _piece(self, i: int, j: int) -> Piece:
        a, b = self.chain, self.own
        stack, plain, data, filled, here, there, deep = [], set(), [], [], [], [], 0

        def need(n: int) -> None:
            nonlocal deep
            while len(stack) < n:
                stack.insert(0, deep)
                deep += 1

        def same(value) -> None:
            """Something is done with this value, so it must be the same in both programs."""
            if isinstance(value, int):
                plain.add(value)
            elif value == FAR or (value and value[0] != value[1]):
                raise Differs("another constant" if value != FAR else "the length of the program is used", i, j)

        def take(op: int) -> None:
            need(TAKES.get(op, 0))
            values = [stack.pop() for _ in range(TAKES.get(op, 0))]
            empty = {start for start, size in MEMORY.get(op, ()) if values[size] == (0, 0)}
            for n, value in enumerate(values):
                if not (n in empty and value == FAR):
                    same(value)

        while True:
            op = a.op[i]
            here.append(i), there.append(j)
            if a.push[i] is not None and b.push[j] is not None:
                x, y = a.push[i], b.push[j]
                if j in b.holes:
                    if op != 0x7F or b.op[j] != 0x7F:
                        raise Differs("an immutable stands where the original has none", i, j)
                    filled.append((b.holes[j], x))
                    stack.append(None)
                elif (x, op) == (y, b.op[j]) or (x in a.doors and y in b.doors) or (a.last < x <= len(a.code) and b.last < y <= len(b.code)):
                    stack.append((x, y))
                else:
                    raise Differs("another constant", i, j)
            elif op != b.op[j]:
                raise Differs("another instruction", i, j)
            elif 0x80 <= op < 0x90:
                need(op - 0x7F)
                stack.append(stack[0x7F - op])
            elif 0x90 <= op < 0xA0:
                need(op - 0x8E)
                stack[-1], stack[0x8E - op] = stack[0x8E - op], stack[-1]
            elif op == POP:
                need(1)
                stack.pop()
            elif op == CODESIZE:
                stack.append(FAR)
            elif op == CODECOPY:
                need(3)
                to, start, size = stack.pop(), stack.pop(), stack.pop()
                same(to), same(size)
                if start != FAR:
                    if not isinstance(size, tuple) or start is None:
                        raise Differs("reads code from a place that cannot be told", i, j)
                    data.append((start, size[0]))
                    if isinstance(start, tuple):
                        self._stored(start, size[0], i, j)
            elif op == PC:
                raise Differs("its own place in the program is used", i, j)
            elif op in (JUMP, JUMPI):
                need(TAKES[op])
                place = stack.pop()
                if op == JUMPI:
                    same(stack.pop())
                return Piece(deep, stack, plain, data, place, (i + 1, j + 1) if op == JUMPI else None, tuple(here), tuple(there), filled)
            elif op in ENDS or op not in TAKES:  # an unknown instruction ends a call like INVALID
                take(op)
                return Piece(deep, [], plain, data, False, None, tuple(here), tuple(there), filled)
            elif op == AND and len(stack) > 1 and all(isinstance(v, tuple) for v in stack[-2:]):
                (x, y), (p, q) = stack.pop(), stack.pop()  # solc cuts the place of a function to four bytes before it jumps there
                stack.append((x & p, y & q))
            else:
                take(op)
                if op not in GIVES_NONE:
                    stack.append(None)
            i, j = i + 1, j + 1
            if a.onward(i)[1] or b.onward(j)[1]:
                return Piece(deep, stack, plain, data, False, (i, j), tuple(here), tuple(there), filled)

    def _stored(self, start: tuple[int, int], size: int, i: int, j: int) -> None:
        a, b = (side.code[x : x + size] for side, x in zip((self.chain, self.own), start))
        if a != b or len(a) != size:
            raise Differs("other stored data", i, j)

    def walk(self, i: int, j: int, stack: tuple = (), stop: frozenset = frozenset()) -> tuple[set[int], set[int], dict[str, int]]:
        """Everything that can be reached from here: the instructions of both, and the immutables. Raises Differs.

        A function that is called many times, or calls itself, is walked once for each kind of stack it is given. For that
        the stack is cut at the uppermost place to jump to, most often the place to return to: what lies above it is a
        Frame. What the frame leaves behind when it jumps there goes to everybody who is waiting for it."""
        a, b = self.chain, self.own
        here, there, filled = set(), set(), {}
        frames: dict[tuple, Frame] = {}
        shown: dict[tuple[int, int], int] = {}  # where a frame did look below its place: how many places it must be left
        todo: list[tuple[Frame, int, int, tuple]] = []

        def enter(frame: Frame, i: int, j: int, stack: tuple) -> None:
            (i, before), (j, ours) = a.onward(i), b.onward(j)
            self.count(1 + (len(stack) + len(before) + len(ours)) // 16)
            here.update(before), there.update(ours)
            if (i, j) in stop:
                return
            # Numbers are forgotten between two pieces, or the walk would see a new stack each time; places are kept.
            is_place = lambda v: v.__class__ is tuple and v[0] in a.doors and v[1] in b.doors  # noqa: E731
            stack = tuple(v if v in (None, FAR, BACK) or v[0] != v[1] or a.last < v[0] <= len(a.code) or is_place(v) else None for v in stack)
            places, hidden = [n for n, v in enumerate(stack) if is_place(v)], shown.get((i, j), 0)
            cut = places[-1 - hidden] if len(places) > hidden else None
            if cut is None or BACK in stack[cut:]:  # nothing to cut at, or the frame's own place lies above it
                if (i, j, stack) not in frame.seen:
                    frame.seen.add((i, j, stack))
                    todo.append((frame, i, j, stack))
                return
            top = (i, j, (BACK, *stack[cut + 1 :]))
            if top not in frames:
                frames[top] = Frame(top)
                frames[top].seen.add(top)
                todo.append((frames[top], *top))
            waiting = frame, stack[:cut], stack[cut]
            if waiting not in frames[top].waiting:
                frames[top].waiting[waiting] = None
                for left in list(frames[top].left):
                    resume(waiting, left)

        def resume(waiting: tuple, left: tuple) -> None:
            frame, below, place = waiting
            enter(frame, a.doors[place[0]], b.doors[place[1]], below + tuple(place if v == BACK else v for v in left))

        enter(Frame(None), i, j, stack)
        while todo:
            frame, i, j, stack = todo.pop()
            if frame.wrong:
                continue
            piece = self.piece(i, j)
            uses = {*piece.plain, *(start for start, _ in piece.data if isinstance(start, int))}
            if piece.deep > len(stack) or any(stack[-1 - depth] == BACK for depth in uses):
                if not frame.start:
                    raise Differs("reads what lies under its own part of the stack", i, j)
                # It was no place to return to, or the frame ends further down: cut lower for everybody who waits.
                frame.wrong = True
                i, j, top = frame.start
                shown[i, j] = shown.get((i, j), 0) + 1
                for parent, below, place in list(frame.waiting):
                    enter(parent, i, j, (*below, place, *top[1:]))
                continue
            for depth in piece.plain:
                if (value := stack[-1 - depth]) == FAR or (value and value[0] != value[1]):
                    raise Differs("another constant", i, j)
            for start, size in piece.data:
                if isinstance(start, int):
                    if (place := stack[-1 - start]) is None or place == FAR:
                        raise Differs("reads code from a place that cannot be told", i, j)
                    self._stored(place, size, i, j)
            for name, value in piece.filled:
                if filled.setdefault(name, value) != value:
                    raise Differs(f"the immutable {name} has two values", i, j)
            here.update(piece.here), there.update(piece.there)
            real = lambda v: stack[-1 - v] if isinstance(v, int) else v  # noqa: E731
            after = stack[: len(stack) - piece.deep] + tuple(map(real, piece.out))
            if len(after) > TALLEST:
                raise Differs("the stack grows without end", i, j)
            if piece.next:
                enter(frame, *piece.next, after)
            if piece.jump is not False:
                place = real(piece.jump)
                if place == BACK:
                    if after not in frame.left:
                        frame.left[after] = None
                        for waiting in list(frame.waiting):
                            resume(waiting, after)
                elif place is None or place == FAR or place[0] not in a.doors or place[1] not in b.doors:
                    raise Differs("a jump that cannot be followed", piece.here[-1], piece.there[-1])
                else:
                    enter(frame, a.doors[place[0]], b.doors[place[1]], after)
        here.discard(len(a.at)), there.discard(len(b.at))
        if there and max(there) >= self.made:  # with a line of assembly a source can jump into its own data
            raise Differs("it runs stored data as code", min(here), max(there))
        return here, there, filled


@dataclass
class Function:
    """What became of one function of the original. The id is "" for the dispatcher with receive and fallback."""
    equal: bool
    size: int = 0  # instructions of the original it reaches, if it is equal
    assembly: float = 0.0  # share of them that stands as assembly in the answer
    why: str = ""
    at: tuple[int, int] | None = None  # the first difference: bytes from the start, in the original and in the answer


@dataclass
class Parts:
    functions: dict[str, Function] = field(default_factory=dict)
    credit: dict[int, float] = field(default_factory=dict)  # instruction of the original -> how much of it counts
    extra: list[str] = field(default_factory=list)  # public functions of the answer that the original does not have


def _doors(side: Side, ids) -> dict[str, tuple]:
    return {id: door for id in sorted({*ids} - {""}) if (door := side.entrance(id))}


def alone(code: bytes, ids: list[str]) -> dict[str, set[int]]:
    """The instructions each function of the original reaches, "" being the dispatcher with receive and fallback. A function
    that this check cannot follow is left out: it counts in an exact answer only."""
    side, found = Side(code), {}
    pair, doors = Pair(side, side), _doors(side, ids)
    starts = {id: (i, i, tuple(_alike(v, v) for v in stack), frozenset()) for id, (i, stack) in doors.items()}
    starts[""] = 0, 0, (), frozenset((side.onward(i)[0],) * 2 for i, _ in doors.values())
    for id, start in starts.items():
        try:
            found[id] = pair.walk(*start)[0]
        except (Differs, Lost):
            pass
    return found


def match(built: Built, code: bytes, ids: list[str], plainness) -> Parts:
    """`ids` are the public functions of the original, `plainness` says what a share of assembly leaves of the pay."""
    chain, own = Side(code), Side(built.code, built.holes)
    pair, found, known = Pair(chain, own, built.made), Parts(), {}
    doors = _doors(chain, [*ids, *built.selectors])
    found.extra = sorted(built.selectors.keys() - doors.keys() - set(ids))
    entries: dict[str, tuple[int, int]] = {}

    def judge(id: str, i: int, j: int, stack: tuple, stop: frozenset = frozenset()) -> None:
        try:
            here, there, filled = pair.walk(i, j, stack, stop)
            if wrong := [name for name, value in filled.items() if known.get(name, value) != value]:
                raise Differs(f"the immutable {wrong[0]} has another value than elsewhere", i, j)
        except Differs as problem:
            place = lambda side, n: side.at[n] if n < len(side.at) else len(side.code)  # noqa: E731
            found.functions[id] = Function(False, why=str(problem), at=(place(chain, problem.a), place(own, problem.b)))
            return
        except Lost:
            found.functions[id] = Function(False, why="too long to follow")
            return
        known.update(filled)
        share = len(there & built.inside) / len(there) if there else 0.0
        found.functions[id] = Function(True, len(here), share)
        for n in here:
            found.credit[n] = max(found.credit.get(n, 0.0), plainness(share))

    for id, (i, a) in doors.items():
        if id not in built.selectors:
            found.functions[id] = Function(False, why="missing")
        elif own.odd or (mine := own.entrance(id)) is None:
            found.functions[id] = Function(False, why="its entry cannot be found")
        else:
            j, b = mine
            entries[id] = chain.onward(i)[0], own.onward(j)[0]
            judge(id, i, j, tuple(_alike(x, y) for x, y in zip(a[max(0, len(a) - len(b)) :], b[max(0, len(b) - len(a)) :])))
    if entries.keys() == found.functions.keys():
        judge("", 0, 0, (), frozenset(entries.values()))
    else:
        found.functions[""] = Function(False, why="it leads to functions that are missing")
    return found


def _alike(x: tuple, y: tuple) -> tuple[int, int] | None:
    """What lies on the stack when a function begins, (value, where it is from) in both programs."""
    if x[1] != y[1]:
        return APART
    return (x[0], y[0]) if x[1] is None else None
