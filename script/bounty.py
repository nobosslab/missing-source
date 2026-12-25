"""Judges the bounty for outside miners: which answers of each Submission count, and how many.

    uv run python script/bounty.py SUBMISSION_FOLDER 0xSOLVER [SUBMISSION_FOLDER 0xSOLVER ...]

A Submission holds what the miner program wrote: `public/` and `last.json` from its data folder, and `miner.txt` with the hotkey.
The script asks an Ethereum node for the programs and Bittensor's test network for the promises. It trusts no list of ours.
Give it all Submissions at once: a contract counts only for the one that promised an exact answer first."""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from missing import wire
from missing.chain import code_at
from missing.score import judge

GENESIS = "0x8f9cf856bf558a14440e75569c9e58594757048d7b3a84b5d25f6bd978263105"  # Bittensor's test network
FIRST, END = 8_740_000, 1_799_258_400  # the first block that is looked at; the last second, January 6, 2027, 18:00 UTC
CONTRACTS = {"0x9cbe55fbdea69cd48d597e3f84368c041ac8c47a": 4_714, "0xb020ba9a95d2e8e5ed72fce4915299533144b0ff": 7_303,
             "0x063713a30832dd89a3868a88affa76dd36ee1cfb": 11_629, "0x5bd8e480270880ff2c02c7b30610d6823eb1748a": 15_735,
             "0xe50226fefcc9ccbd3a216b5256679f9df1e37132": 4_084, "0x7ce1079149934e10bc8812a8cf58fede1b133c6f": 15_714}


def lists(folder: Path, hotkey: str):
    """Every list the miner says it promised, the newest first: (block, digest of the list, its rows)."""
    last, seen = json.loads((folder / "last.json").read_text()), set()
    block, name = int(last["block"]), str(last["digest"])
    while name not in seen and re.fullmatch(r"[0-9a-f]{64}", name):
        seen.add(name)
        file = folder / "public" / f"{name}.json"
        if not file.is_file() or wire.digest(file.read_bytes()) != name:
            return
        rows, before = wire.read_list(file.read_bytes(), hotkey)
        yield block, name, rows
        if not before:
            return
        block, name = before


async def promised(chain, block: int, hotkey: str, name: str) -> int | None:
    """The place in its block of this hotkey's promise of this list, if the block is in time."""
    if block < FIRST:
        return None
    texts = (await wire.raw_block(chain, block))[1]
    if wire.made_at(texts) > END:
        return None
    return next((i for i, text in enumerate(texts) if wire.promised_in([text], hotkey, name)), None)


async def look(chain, folder: Path, solver: str, say=print) -> dict[str, tuple[int, int]]:
    """Contract -> block and place of the earliest promise of an exact answer that names the solver's wallet."""
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", solver):
        raise SystemExit(f"{solver}: not a wallet address")
    hotkey, found, good = (folder / "miner.txt").read_text().split()[0], {}, {}
    for block, name, rows in lists(folder, hotkey):
        place = await promised(chain, block, hotkey, name)
        if place is None:
            say(f"  block {block}: no promise of list {name[:12]} by this hotkey in time")
            continue
        for contract, digest in rows:
            if contract not in CONTRACTS:
                continue
            if digest not in good:
                file = folder / "public" / f"{digest}.json"
                raw = file.read_bytes() if file.is_file() else b""
                answer = json.loads(raw) if raw and wire.digest(raw) == digest else None
                why = ("the file is missing" if answer is None else "another contract" if answer["address"].lower() != contract
                       else "the solver's wallet is in none of its sources" if not any(solver.lower() in text.lower() for text in answer["sources"].values())
                       else "" if judge(answer, code_at(contract)).exact else "not exact")
                good[digest] = not why
                say(f"  {contract}: {why or 'exact'} ({digest[:12]})")
            if good[digest]:
                found[contract] = min(found.get(contract, (block, place)), (block, place))
    return found


def count(submissions: list[dict[str, tuple[int, int]]]) -> list[list[str]]:
    """The contracts that count for each Submission."""
    first = {c: min(s[c] for s in submissions if c in s) for s in submissions for c in s}
    return [sorted(c for c in s if s[c] == first[c]) for s in submissions]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pairs", nargs="+", metavar="FOLDER 0xSOLVER")
    pairs = parser.parse_args().pairs
    if len(pairs) % 2:
        parser.error("give a folder and a wallet address for each Submission")
    import bittensor as bt
    async with bt.Subtensor("test") as chain:
        genesis = await chain._substrate.raw.rpc_request("chain_getBlockHash", [0])
        if genesis != GENESIS:
            raise SystemExit(f"another chain: its first block is {genesis}")
        seen = []
        for folder, solver in zip(pairs[::2], pairs[1::2]):
            print(solver)
            try:
                seen.append(await look(chain, Path(folder), solver))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as trouble:
                print(f"  cannot be read: {type(trouble).__name__} {trouble}")
                seen.append({})
    print("\nWallet, contracts that count, their program sizes added up")
    for solver, own in sorted(zip(pairs[1::2], count(seen)), key=lambda row: (-len(row[1]), -sum(CONTRACTS[c] for c in row[1]))):
        print(solver, len(own), sum(CONTRACTS[c] for c in own), *own)


if __name__ == "__main__":
    asyncio.run(main())
