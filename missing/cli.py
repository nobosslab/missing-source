"""missing: read, compile and check, from the command line."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import kit, reading, start
from .build import Rejected, Trouble, build, offline
from .bytecode import listing, live_code, solc_version, split_metadata
from .chain import code_at
from .compare import compare, inner_hash_bytes
from .names import Names, canonical, function_id, invent, spell
from .parts import alone
from .score import COMMON, FREE_ASSEMBLY, INEXACT, Verdict, compare_parts, hidden, judge


def _code(address: str, folder: Path, *, offline: bool = False) -> bytes:
    """Bytecode of a deployed contract rarely changes, so one copy is kept."""
    kept = folder / f"{address.lower()}.hex"
    if not kept.exists():
        if offline:
            raise SystemExit(f"offline. No saved code for {address} in {folder}")
        code = code_at(address)
        if not code:
            raise SystemExit(f"{address} holds no code")
        folder.mkdir(parents=True, exist_ok=True)
        kept.write_text(code.hex())
    return bytes.fromhex(kept.read_text())


def show(args) -> None:
    code = _code(args.address, args.data, offline=args.offline)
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


def init(args) -> None:
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.address):
        raise SystemExit("a contract's address is 0x and 40 characters")
    if args.out.exists():
        raise SystemExit(f"{args.out} is there already. Name another file with --out")
    code = _code(args.address, args.data, offline=args.offline)
    if target := kit.fixed_target(code):
        raise SystemExit(f"{args.address} only passes every call on to {target}. Start with that one")
    args.out.write_text(json.dumps(start.scaffold(args.address, code, Names(args.data, not args.offline)), indent=1) + "\n")
    print(f"{args.out}: the shape of an answer, with the compiler and the functions that the program itself names. The contract is still empty.")
    print("\n".join(kit.settings_hints(kit.Program(code))))
    if not solc_version(code):
        print('The code names no compiler, so "compiler" is empty: find the version first. An answer counts only with the right one.')
    print(f"next: uv run missing show {args.address}, then write, then uv run missing check {args.out}")


def _excluded(built, chain: bytes) -> str:
    """What the comparison leaves out, in bytes, so that a near miss can be told from the note at the end."""
    program = split_metadata(chain)[0]
    filled = {i for places in built.holes.values() for start, length in places
              for i in range(start, min(start + length, len(program))) if i >= 0}
    holes, hashes = len(filled), len(inner_hash_bytes(program) - filled)
    out = f"compared {len(program) - holes - hashes:,} of the {len(chain):,} bytes on the chain"
    if len(chain) > len(program):
        out += f"; left out: {len(chain) - len(program)} at the end, the compiler's note with a hash of the source text"
    if hashes:
        out += f"{',' if len(chain) > len(program) else '; left out:'} {hashes} in embedded source hashes"
    if holes:
        out += f"{',' if hashes or len(chain) > len(program) else '; left out:'} {holes} that the constructor fills in (immutables)"
    return out


def check(args) -> None:
    answer = start.load(args.answer)
    chain = _code(answer["address"], args.data, offline=args.offline)
    if (version := solc_version(chain)) and version != answer.get("compiler"):
        print(f"the chain's code was made by solc {version}, not by {answer.get('compiler')}: change that first, or it counts nothing")
    try:
        built = build(answer)
    except (Rejected, Trouble) as problem:
        raise SystemExit(f"rejected: {problem}") from None
    match = compare(built, chain)
    ours, theirs = split_metadata(built.code)[0], split_metadata(chain)[0]
    print(f"exact: {'YES' if match.exact else 'no'}   yours {len(ours)} bytes, chain {len(theirs)} bytes")
    print(_excluded(built, chain))
    if match.immutables:
        print("immutables:", json.dumps(match.immutables))
    if match.exact:
        if count := hidden(built, chain):
            print(f"{count} functions of the original are only in your assembly. That costs points: write them as functions.")
        print("Now read your comments and names once more: this check cannot see a wrong one. Mark every guess as a guess.")
        return
    _explain(args, answer, chain, built.selectors)
    _earns(args, built, chain, judge(answer, chain))
    sys.exit(1)


def _earns(args, built, code: bytes, verdict: Verdict) -> None:
    """What this answer would be paid as it is, function by function, and what each of the others would add."""
    names, parts = Names(args.data, False), compare_parts(built, code)
    print(f"\nScore with your settings: {verdict.score:.1%}. Only an improvement on an open contract can earn points.")
    if parts.extra:
        print(f"Nothing, because {verdict.why}. Take it out, or give it the right name.")
        return
    print(f"Paid are functions whose compiled code is equal, instruction by instruction: {verdict.share:.1%} of the code. "
          f"The first {COMMON:.0%} are never paid, the rest counts up to {INEXACT:.0%}. Exact is 100%.")
    reach, live = alone(code, list(parts.functions)), len(live_code(code)) or 1
    title = lambda id: f"{id} {(built.selectors.get(id) or (names.function(id) or ['?'])[0]).split('(')[0]}" if id else "the dispatcher, receive and fallback"  # noqa: E731
    equal = [id for id, function in parts.functions.items() if function.equal]
    if equal:
        print(f"equal ({len(equal)}): " + ", ".join(title(id) + (f" (a {f.assembly:.0%} part of it is assembly, that costs)" if (f := parts.functions[id]).assembly > FREE_ASSEMBLY else "")
                                                   for id in equal))
    adds = {id: len(reach[id] - parts.credit.keys()) / live for id in parts.functions if id in reach and id not in equal}
    for id in sorted(adds, key=lambda id: -adds[id]):
        function = parts.functions[id]
        place = f" at {function.at[0]:04x}, in yours at {function.at[1]:04x}" if function.at else ""
        print(f"  {adds[id]:6.1%} more of the code if equal: {title(id)}. Now: {function.why}{place}")
    if lost := [id for id in parts.functions if id not in reach]:
        print("too tangled for this check, so they count in an exact answer only: " + ", ".join(map(title, lost)))


def _answer(args) -> tuple[dict, str]:
    """An answer from a file, or for an address the best one that our validator has judged. And its digest."""
    from .wire import digest

    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.answer):
        if args.from_miner:
            raise SystemExit("--from-miner needs a contract address")
        raw = Path(args.answer).read_bytes()
        return json.loads(raw), digest(raw)
    if args.offline:
        raise SystemExit("offline. Name a local answer file instead of an address")
    from . import results

    try:
        row = results.find(args.answer, args.published, args.network, args.netuid).best
        if not row:
            raise SystemExit(f"no positively scored answer for {args.answer}. Name a file instead")
        found = results.answer(args.answer, row, None if args.from_miner else args.answers, args.network, args.netuid)
        if args.from_miner:
            print(f"Checked the miner's list at promise block {row['block']:,} and the answer digest.", file=sys.stderr)
        return found, row["digest"]
    except results.Unavailable as problem:
        raise SystemExit(f"cannot fetch that answer. {problem}") from None


def read(args) -> None:
    try:
        answer, name = _answer(args)
        if not isinstance(answer, dict) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(answer.get("address"))):
            raise Rejected("this is not an answer: it names no address")
        view = reading.read(answer, _code(answer["address"], args.data, offline=args.offline), Names(args.data, not args.offline), name, args.seconds)
    except (Rejected, Trouble, OSError, ValueError, RecursionError) as problem:
        raise SystemExit(f"cannot be shown: {reading.plain(str(problem))}") from None
    if args.html:
        args.html.write_text(reading.html(view), encoding="utf-8")
        print(f"{args.html}: {reading.status(view)}\n{reading.summary(view)}")
    else:
        print(reading.text(view, sys.stdout.isatty() and "NO_COLOR" not in os.environ, args.words))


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
    from .audit import get  # slow to load, and only needed here
    from .board import Board, build_board
    from .validator import PUBLISHED

    today = datetime.now(timezone.utc).date()
    if args.own or args.day or not args.out.exists() or Board.load(args.out).day < str(today):
        day, raw = args.day or today, None
        for one in [] if args.own else [day] if args.day else [day, day - timedelta(days=1)]:  # today's is there twenty minutes after midnight, UTC
            with contextlib.suppress(httpx.HTTPError):
                if raw := get(PUBLISHED, f"boards/{one}.json"):
                    break
        if raw:
            args.out.write_bytes(raw)
            print("made by our validator; with --own your computer makes the same one from Ethereum")
        else:
            try:
                build_board(day).save(args.out)
            except (RuntimeError, httpx.HTTPError) as problem:  # witness.Unsettled is one too
                raise SystemExit(f"No board of {day}: {problem}\nPublic Ethereum nodes are often busy for some minutes. Try again, or without --own take the one we published.")
    made = Board.load(args.out)
    print(f"{made.day}: {len(made.tasks)} listed contracts, {args.out}, digest {made.digest[:16]}")
    print("A listing may already be solved. Check prior scores before starting: uv run missing status ADDRESS")
    for task in made.tasks:
        behind = f"  behind {task.at}" if task.at.lower() != task.address.lower() else ""
        print(f"{task.worth:8.2f}  {task.address}  {task.users:4} users  {task.live:6} instructions  solc {task.solc}{behind}")


def audit(args) -> None:
    from .audit import run  # it needs the chain, the others do not

    run(args)


def status(args) -> None:
    from . import standings

    standings.run(args)


def doctor(args) -> None:
    start.doctor(args)


def simulate(args) -> None:
    from . import season  # it brings the whole validator along

    if not 100 <= args.rounds <= 1000:  # after two weeks the first contracts would have closed
        raise SystemExit("--rounds takes 100 to 1000")
    if not season.run(args.rounds, args.seed, progress=lambda text: print(f"  … {text}", file=sys.stderr, flush=True)):
        sys.exit(1)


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
    seven = todo.add_parser("read", help="show an answer without the miner's comments, and which names the deployed code confirms")
    seven.add_argument("answer", metavar="ADDRESS_OR_FILE", help="for an address, the best answer that our validator has judged")
    seven.add_argument("--html", type=Path, metavar="FILE", help="write one page that needs no script and nothing from outside")
    seven.add_argument("--words", action="store_true", help="print the miner's comments too, at the end")
    seven.add_argument("--seconds", type=float, default=reading.PATIENCE, help="how long to try which lines could be left out without changing the program")
    seven.add_argument("--published", default="https://nobosslab.github.io/missing-source-answers", metavar="URL", help="where verdicts lie")
    seven.add_argument("--network", default="test")
    seven.add_argument("--netuid", default=763, type=int)
    files = seven.add_mutually_exclusive_group()
    files.add_argument("--answers", default="https://raw.githubusercontent.com/nobosslab/missing-source-answers/main",
                       metavar="URL", help="where to fetch files by digest (default is the team's mirror)")
    files.add_argument("--from-miner", action="store_true",
                       help="verify the promise and contact the miner's server directly. It can see your IP and request")
    seven.set_defaults(run=read)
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
    four = todo.add_parser("board", help="contracts listed for one day, highest board value first")
    four.add_argument("--day", type=date.fromisoformat, default=None, help="YYYY-MM-DD, today when left out")
    four.add_argument("--own", action="store_true", help="make it from Ethereum instead of taking the one our validator published (about four minutes)")
    four.add_argument("--out", type=Path, default=Path("board.json"))
    four.set_defaults(run=board)
    six = todo.add_parser("audit", help="check published verdicts and weights at one final testnet block, without a key")
    six.add_argument("--slow", action="store_true", help="also repeat old partial checks and pricing boards, and search recent blocks for omitted orders")
    six.add_argument("--netuid", type=int, default=763)
    six.add_argument("--network", default="test")
    six.add_argument("--published", default="https://nobosslab.github.io/missing-source-answers", metavar="URL",
                     help="where our verdicts and boards lie; a folder with a copy works too")
    six.add_argument("--folder", type=Path, default=Path("data/audit"), help="what was downloaded is kept here")
    six.set_defaults(run=audit)
    eight = todo.add_parser("init", help="write an answer.json to fill in: compiler, settings and functions as the program names them")
    eight.add_argument("address")
    eight.add_argument("--out", type=Path, default=Path("answer.json"))
    eight.set_defaults(run=init)
    prior = todo.add_parser("status", help="check for a prior solution on testnet 763 before working or committing. No wallet")
    prior.add_argument("address", nargs="+", help="one or more Ethereum contract addresses")
    prior.add_argument("--published", help="public reports URL or a local copy with verdicts/one.json and verdicts/two.json")
    prior.add_argument("--json", action="store_true", help="one record per address in a JSON array")
    prior.set_defaults(run=status)
    nine = todo.add_parser("doctor", help="before a hand-in: keys, coins, seat, newest promise, upload, and the next command. Sends nothing")
    nine.add_argument("answer", nargs="?", help="also look at the shape of this answer")
    nine.add_argument("--wallet", default="miner1")
    nine.add_argument("--hotkey", default="default")
    nine.add_argument("--wallet-path", type=Path, default=Path("wallets"))
    nine.add_argument("--miner", type=Path, default=Path("data/miner"), help="the miner program's --data folder")
    nine.add_argument("--url", help="the miner program's --url: is your newest list there?")
    nine.add_argument("--checkout", type=Path, help="the folder your answers are pushed from: would a push work?")
    nine.add_argument("--published", help="with an answer on testnet 763, read the reports at this URL or local folder")
    nine.add_argument("--network", default="test")
    nine.add_argument("--netuid", default=763, type=int)
    nine.set_defaults(run=doctor)
    ten = todo.add_parser("simulate", help="two weeks of honest miners, a copier, junk, idle seats and a lying validator, without a network")
    ten.add_argument("--rounds", type=int, default=1000)
    ten.add_argument("--seed", type=int, default=2026, help="another number makes other contracts, prices and moments")
    ten.set_defaults(run=simulate)
    for each in (one, two, seven, eight):
        each.add_argument("--offline", action="store_true", help="use a local file, cached code and names, and installed solc only")
    args = parser.parse_args()
    token = offline.set(getattr(args, "offline", False))
    try:
        args.run(args)
    finally:
        offline.reset(token)


if __name__ == "__main__":
    main()
