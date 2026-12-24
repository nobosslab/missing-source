"""missing: read, compile and check, from the command line."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import kit
from .build import Rejected, Trouble, build
from .bytecode import listing, solc_version, split_metadata
from .chain import code_at
from .compare import compare
from .names import Names, canonical, function_id, invent, spell
from .score import hidden


def _code(address: str, folder: Path) -> bytes:
    """Bytecode of a deployed contract rarely changes, so one copy is kept."""
    kept = folder / f"{address.lower()}.hex"
    if not kept.exists():
        code = code_at(address)
        if not code:
            raise SystemExit(f"{address} holds no code")
        folder.mkdir(parents=True, exist_ok=True)
        kept.write_text(code.hex())
    return bytes.fromhex(kept.read_text())


def show(args) -> None:
    code = _code(args.address, args.data)
    if args.listing:
        print(listing(code))
        return
    program, names = kit.Program(code), Names(args.data, not args.offline)
    if args.function and args.function not in program.functions:
        raise SystemExit(f"no function {args.function}; there are: {' '.join(program.functions)}")
    program.learn(names)
    if not args.function:
        print(args.address)
        print(kit.summary(program, names))
        if not args.offline:
            try:
                print("\n".join(kit.storage(args.at or args.address)))
            except RuntimeError as problem:
                print(f"storage not read: {problem}")
    if not args.summary:
        print(kit.compact(program, names, args.function))


def check(args) -> None:
    answer = json.loads(Path(args.answer).read_text())
    chain = _code(answer["address"], args.data)
    if (version := solc_version(chain)) and version != answer.get("compiler"):
        print(f"the chain's code was made by solc {version}, not by {answer.get('compiler')}: change that first, or it counts nothing")
    try:
        built = build(answer)
    except (Rejected, Trouble) as problem:
        raise SystemExit(f"rejected: {problem}") from None
    match = compare(built, chain)
    ours, theirs = split_metadata(built.code)[0], split_metadata(chain)[0]
    print(f"exact: {'YES' if match.exact else 'no'}   yours {len(ours)} bytes, chain {len(theirs)} bytes")
    if match.immutables:
        print("immutables:", json.dumps(match.immutables))
    if match.exact:
        if count := hidden(built, chain):
            print(f"{count} functions of the original are only in your assembly. That costs points: write them as functions.")
        print("Now read your comments and names once more: this check cannot see a wrong one. Mark every guess as a guess.")
        return
    _explain(args, answer, chain, built.selectors)
    sys.exit(1)


def _explain(args, answer: dict, code: bytes, signatures: dict[str, str]) -> None:
    os.nice(5)
    chain, names = kit.Program(code), Names(args.data, not args.offline)
    chain.learn(names)
    first, best, tried = kit.try_settings(answer, code, 0 if args.quick else 14)
    if first is None:
        raise SystemExit("compiling took too long to look any closer")
    if best.exact:
        print(f"EXACT under other settings: {kit.label(best.built.settings, answer['compiler'])}")
        print(json.dumps({"settings": best.built.settings}))
        return
    print(f"{first.alike:.1%} of the instructions are alike with your settings ({kit.label(first.built.settings, answer['compiler'])})")
    if best.alike > first.alike + 0.01:
        print(f"{best.alike:.1%} with these, and everything below uses them: {kit.label(best.built.settings, answer['compiler'])}")
        print(json.dumps({"settings": best.built.settings}))
    else:
        best = first
        if tried:
            print(f"{tried} other settings are not clearly better")

    own = best.program
    report = kit.difference(chain, own, args.around)

    def title(id: str) -> str:
        if not id:
            return "the dispatcher, receive and fallback"
        return f"{id} {(signatures.get(report.pairs.get(id, id)) or (names.function(id) or ['?'])[0]).split('(')[0]}"

    for id, other in report.pairs.items():
        if id != other:
            print(f"wrong name: {signatures.get(other, other)} has the id {other}, but looks like {id}"
                  f" {' or '.join(names.function(id)) or '(name unknown: see `missing name`)'}")
    if missing := [id for id in chain.functions if id not in report.pairs]:
        print("functions still missing:", ", ".join(f"{id} {(names.function(id) or ['?'])[0]}" for id in missing))
    if extra := [id for id in own.functions if id not in report.pairs.values()]:
        print("functions the chain does not have:", ", ".join(f"{id} {signatures.get(id, '')}" for id in extra))
    different = [id for id in report.pairs if id not in report.equal + report.rewired]
    for what, ids in (("equal", report.equal), ("same instructions, but some jumps lead elsewhere", report.rewired), ("different", different)):
        if ids:
            print(f"{what} ({len(ids)}): " + ", ".join(title(id) for id in ids))
    for line in kit.constants_apart(chain, own, names):
        print(line)
    find = kit.source_lines(best.built, answer["sources"])
    for place in report.places[: args.places]:
        print("\n" + kit.show_place(chain, own, place, names, title, find))
    if len(report.places) > args.places:
        print(f"\n{len(report.places) - args.places} more differing places (--places N); many follow from the first ones")
    if not report.places and not report.rewired and len(report.pairs) == len(chain.parts) == len(own.parts):
        if any(a != b for a, b in report.pairs.items()):
            print("every function is equal: with the right ids this may be exact, because solc orders functions by id")
        else:
            _layout(chain, own, names, find)


def _layout(chain: kit.Program, own: kit.Program, names: Names, find) -> None:
    """Every function is equal, so the parts must lie in another order, or only data differs."""
    pairs = list(zip(chain.ops, own.ops))
    at = next((n for n, (a, b) in enumerate(pairs) if chain.tokens[n] != own.tokens[n] or a.at != b.at), None)
    if at is None or chain.ops[at].at >= chain.tail:
        print("every function is equal; only the data behind the code differs (a contract created with `new`, or a constant table)")
        return
    print("every function is equal, but they lie in another order (or only an id differs). The first place where the layout differs:")
    around = [(n, n) for n in range(max(0, at - 4), min(at + 8, len(pairs)))]
    print(kit.show_place(chain, own, kit.Place(around, 1, [""], 0), names, lambda id: "the whole program", find))


def name(args) -> None:
    try:
        found = invent(args.id.lower(), args.args, args.stem, args.data, args.threads)
        if not found:
            raise SystemExit("no name found; try another stem")
        signature = f"{found}({canonical(args.args)})"
    except (ValueError, RuntimeError) as problem:
        raise SystemExit(str(problem)) from None
    print(f"{signature}  {function_id(signature)}")


def words(args) -> None:
    try:
        wanted = [(id.lower(), types) for id, _, types in (each.partition(":") for each in args.wanted)]
        found = spell(wanted, [w for part in args.hints for w in part.split(",") if w], args.data, args.threads, args.deep)
    except (ValueError, RuntimeError) as problem:
        raise SystemExit(str(problem)) from None
    for id, names in found.items():
        print(id, "nothing" if not names else "")
        for each in sorted(names, key=len):
            print("   ", each)
    print("An event's hash cannot fit by chance. A function's id can: about one chance hit in ten searches, so judge whether the name makes sense.")


def board(args) -> None:
    from .board import Board, build_board  # slow to load, and only needed here

    if not args.out.exists() or args.day:
        build_board(args.day or datetime.now(timezone.utc).date()).save(args.out)
    made = Board.load(args.out)
    print(f"{made.day}: {len(made.tasks)} open contracts, {args.out}")
    for task in made.tasks:
        behind = f"  behind {task.at}" if task.at.lower() != task.address.lower() else ""
        print(f"{task.worth:8.2f}  {task.address}  {task.users:4} users  {task.live:6} instructions  solc {task.solc}{behind}")


def audit(args) -> None:
    from .audit import run  # it needs the chain, the others do not

    run(args)


def main() -> None:
    parser = argparse.ArgumentParser(prog="missing", description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/code"))
    todo = parser.add_subparsers(required=True)
    one = todo.add_parser("show", help="what the bytecode tells: settings, functions, storage, and a compact listing")
    one.add_argument("address")
    one.add_argument("--summary", action="store_true", help="without the listing")
    one.add_argument("--function", metavar="ID", help="list only what this function reaches")
    one.add_argument("--at", metavar="PROXY", help="read the storage of this address instead")
    one.add_argument("--listing", action="store_true", help="every single instruction, nothing worked out")
    one.set_defaults(run=show)
    two = todo.add_parser("check", help="compile an answer and compare it with the chain")
    two.add_argument("answer")
    two.add_argument("--places", type=int, default=3, help="how many differing places to show")
    two.add_argument("--around", type=int, default=4, help="equal instructions shown around each")
    two.add_argument("--quick", action="store_true", help="do not try other settings")
    two.set_defaults(run=check)
    three = todo.add_parser("name", help="make up a function name that has a wanted id")
    three.add_argument("id")
    three.add_argument("--args", default="", help='argument types, like "address,uint256"')
    three.add_argument("--stem", default="unknown", help="what the name begins with")
    three.add_argument("--threads", type=int, help="at most half of the cores are used")
    three.set_defaults(run=name)
    five = todo.add_parser("words", help="search real names for ids nobody knows, out of common words and yours")
    five.add_argument("wanted", nargs="+", metavar="ID:TYPES", help='like "0x13af4035:address"; an event with its whole hash')
    five.add_argument("--hints", nargs="*", default=[], help="words of this project, from its strings, errors and known names")
    five.add_argument("--deep", action="store_true", help="three common words too: some minutes instead of seconds")
    five.add_argument("--threads", type=int, help="at most half of the cores are used")
    five.set_defaults(run=words)
    four = todo.add_parser("board", help="the open contracts of a day, best paid first (takes some minutes)")
    four.add_argument("--day", type=date.fromisoformat, default=None, help="YYYY-MM-DD, today when left out")
    four.add_argument("--out", type=Path, default=Path("board.json"))
    four.set_defaults(run=board)
    six = todo.add_parser("audit", help="judge again what the subnet has judged and compare, without a key (about a minute)")
    six.add_argument("--slow", action="store_true", help="also what takes long: answers that are not exact, the boards, every order")
    six.add_argument("--netuid", type=int, default=763)
    six.add_argument("--network", default="test")
    six.add_argument("--published", default="https://nobosslab.github.io/missing-source-answers", metavar="URL",
                     help="where our verdicts and boards lie; a folder with a copy works too")
    six.add_argument("--folder", type=Path, default=Path("data/audit"), help="what was downloaded is kept here")
    six.set_defaults(run=audit)
    for each in (one, two):
        each.add_argument("--offline", action="store_true", help="use only names and code already fetched")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
