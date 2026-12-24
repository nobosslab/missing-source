"""One answer in, one number out. Every validator that runs this gets the same number."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .behaviour import Bench, Call, Effort, Prober, find_cast, trial
from .build import Built, Rejected, Trouble, build
from .bytecode import dispatch, has_table, solc_version
from .compare import compare, with_immutables
from .state import Node

BEHAVIOUR = 0.5  # the most an answer can earn that behaves the same but is not the same program
OTHER = "not the same program"  # it compiles, but to other bytes; how much of it is right only the long check can tell
FREE_ASSEMBLY = 0.1  # more of it costs points: bytecode dressed up as inline assembly helps no reader
GAP = 60  # instructions between two entries of solc's table at most; the most we saw on two boards is 24


@dataclass
class Verdict:
    score: float
    exact: bool = False
    share: float = 0.0  # of the original's live code, run and agreed
    assembly: float = 0.0
    why: str = ""
    failed: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


def plainness(assembly: float) -> float:
    return 1.0 if assembly <= FREE_ASSEMBLY else max(0.0, 1 - (assembly - FREE_ASSEMBLY) / (1 - FREE_ASSEMBLY))


def hidden(built: Built, code: bytes) -> int:
    """Functions that solc's own table on the chain has and this source only has as assembly. The original had none there:
    solc writes the table only for functions. Only the table counts, which stands in one piece at the start, and only what
    comes from assembly: `x == type(uint32).max` compiles to the same instructions as an entry and is no function."""
    if not has_table(code):
        return 0
    ids = sorted((at, name) for name, at in dispatch(code).items())
    end = next((i for i in range(1, len(ids)) if ids[i][0] - ids[i - 1][0] > GAP), len(ids))
    return sum(at in built.inside and name not in built.selectors for at, name in ids[:end])


def judge(answer: dict, code: bytes, *, at: str | None = None, block: dict | None = None, seed: str = "",
          calls: list[Call] = (), state: Path | None = None, offline: bool = False, effort: Effort = Effort()) -> Verdict:
    """`code` is what the chain holds at answer["address"]. Without `block` only an exact answer can score."""
    version = solc_version(code)
    if version and version != answer.get("compiler"):
        return Verdict(0.0, why=f"the compiler was solc {version}, as the chain's code says itself")
    try:
        built = build(answer)
    except Rejected as problem:
        return Verdict(0.0, why=str(problem))
    match = compare(built, code)
    plain = plainness(built.assembly)
    if match.exact:
        if count := hidden(built, code):
            return Verdict(round(plain, 6), True, 1.0, round(built.assembly, 4), f"the same program, but {count} functions are only in its assembly")
        return Verdict(1.0, True, 1.0, round(built.assembly, 4), "the same program")  # any assembly in it the original had too
    if block is None or state is None:
        return Verdict(0.0, assembly=round(built.assembly, 4), why=OTHER)
    return _by_behaviour(built, answer, code, plain, at or answer["address"], block, seed, calls, state, offline, effort)


def _by_behaviour(built: Built, answer, code, plain, at, block, seed, calls, state, offline, effort) -> Verdict:
    values = answer.get("immutables", {})
    if not isinstance(values, dict):
        return Verdict(0.0, why="immutables must map names to values")
    if set(built.holes) - set(values):
        return Verdict(0.0, why=f"immutables without a value: {', '.join(sorted(set(built.holes) - set(values)))}")
    try:
        filled = with_immutables(built, values)
    except Rejected as problem:
        return Verdict(0.0, why=str(problem))
    with Node(state, offline) as url:
        cast, stored = find_cast(url, block, at, code)
        original = Bench(url, block, at, code, cast)
        copy = Bench(url, block, at, filled, cast)
        prober = Prober(original, code, cast, stored, seed + at.lower(), calls, effort)
        result = trial(original, copy, code, built.selectors, prober)
    score = 0.0 if result.foul else round(BEHAVIOUR * plain * result.share, 6)
    why = result.foul or f"{len(result.passed)} functions agreed, {len(result.failed)} did not, in {result.calls} calls"
    return Verdict(score, False, round(result.share, 4), round(built.assembly, 4), why, result.failed)


def judge_apart(answer: dict, code: bytes, seconds: float, *, at: str, block: dict, seed: str, calls: list[Call], state: Path,
                offline: bool = False) -> Verdict:
    """The same in a process of its own, because an answer can be written to run for hours, and only a process can be
    stopped. What was read from Ethereum until then is kept, so the next try has less to wait for."""
    task = dict(answer=answer, code=code.hex(), at=at, block=block, seed=seed, state=str(state), offline=offline,
                calls=[(c.caller, c.data.hex(), c.value) for c in calls])
    try:
        run = subprocess.run([sys.executable, "-m", "missing.score"], input=json.dumps(task), stdout=subprocess.PIPE,
                             text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise Trouble(f"not finished after {seconds:.0f} seconds") from None
    said = json.loads(run.stdout.splitlines()[-1]) if run.stdout.strip() else {"trouble": f"the check ended with code {run.returncode}"}
    if "trouble" in said:
        raise Trouble(said["trouble"])
    return Verdict(**said)


def _end_with(parent: int) -> None:
    while os.getppid() == parent:
        time.sleep(2)
    os._exit(1)


def main() -> None:
    threading.Thread(target=_end_with, args=[os.getppid()], daemon=True).start()
    task = json.load(sys.stdin)
    calls = [Call(caller, bytes.fromhex(data), value) for caller, data, value in task.pop("calls")]
    try:
        said = judge(task.pop("answer"), bytes.fromhex(task.pop("code")), calls=calls, state=Path(task.pop("state")), **task).as_dict()
    except Exception as problem:  # a node that is down, or an answer made to break the check
        said = {"trouble": str(problem)[:300] or type(problem).__name__}
    print("\n" + json.dumps(said))


if __name__ == "__main__":
    main()
