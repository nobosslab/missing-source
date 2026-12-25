"""The miner: solve open contracts, promise the answers on chain, then publish them.

The solver is any command. It gets the contract's address and has to leave `answer.json` in its
folder. Ours is an AI agent with PROMPT.md; a better one is what this subnet pays for."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

import bittensor as bt

from . import wire
from .board import Board
from .chain import code_at
from .score import judge


class Miner:
    def __init__(self, netuid: int, network: str, wallet, folder: Path, base: str, *, say=print):
        self.netuid, self.network, self.wallet, self.folder, self.base, self.say = netuid, network, wallet, Path(folder), base, say
        self.answers, self.public = self.folder / "answers", self.folder / "public"
        for place in (self.answers, self.public):
            place.mkdir(parents=True, exist_ok=True)

    @property
    def hotkey(self) -> str:
        return self.wallet.hotkey.ss58_address

    def solve(self, address: str, command: str, minutes: float) -> bool:
        """Run the solver and keep its answer if it is exact. The check is the validator's own."""
        work = self.folder / "work" / address.lower()
        work.mkdir(parents=True, exist_ok=True)
        words = shlex.split(command)
        if words and "/" in words[0]:  # it starts in another folder, so a path is taken from the one we are in
            words[0] = str(Path(words[0]).expanduser().resolve())
        try:
            subprocess.run([*words, address], cwd=work, timeout=minutes * 60, check=False)
        except subprocess.TimeoutExpired:
            self.say(f"{address[:10]}: no answer in {minutes:g} minutes")
        file = work / "answer.json"
        return file.exists() and self.keep(json.loads(file.read_text()))

    def keep(self, answer: dict, *, exact_only: bool = True) -> bool:
        verdict = judge(answer, code_at(answer["address"]))
        self.say(f"{answer['address'][:10]}: {'exact' if verdict.exact else verdict.why.splitlines()[0][:120]}")
        if exact_only and not verdict.exact:
            return False
        listed = self._listed()
        raw = wire.pack(answer)
        if wire.digest(raw) not in {wire.digest(wire.pack(a)) for a in listed}:
            (self.answers / f"{len(listed):05}.json").write_bytes(raw)  # the order of the list never changes
        return True

    def _listed(self) -> list[dict]:
        return [json.loads(file.read_text()) for file in sorted(self.answers.glob("*.json"))]

    async def hand_in(self, chain) -> str | None:
        """First the digest, and the files only when its block is final."""
        answers = self._listed()
        last = self.folder / "last.json"  # block and digest of the previous promise
        before = json.loads(last.read_text()) if last.exists() else {"block": 0, "digest": None, "answers": 0}
        if len(answers) <= before["answers"]:
            return None
        listing = wire.make_list(self.hotkey, answers, (before["block"], before["digest"]) if before["block"] else None)
        note = wire.Note(wire.digest(listing), self.base)
        result = await chain.execute(bt.SetChannelCommitment(netuid=self.netuid, data=note.text(), **wire.CHANNEL), self.wallet)
        if not result.success:
            raise RuntimeError(f"the commitment was refused: {result.message}")
        promised = int(result.extrinsic_id.split("-")[0])
        while await chain.finalized_block() < promised:
            await asyncio.sleep(1)
        for raw in [*map(wire.pack, answers), listing]:
            (self.public / f"{wire.digest(raw)}.json").write_bytes(raw)
        last.write_text(json.dumps({"block": promised, "digest": note.digest, "answers": len(answers)}))
        self.say(f"block {promised}: promised {len(answers)} answers as {note.digest[:12]}, now published")
        return note.digest


def main() -> None:
    parser = argparse.ArgumentParser(prog="missing.miner", description=__doc__)
    parser.add_argument("--netuid", type=int, required=True)
    parser.add_argument("--network", default="test")
    parser.add_argument("--wallet", default="default")
    parser.add_argument("--hotkey", default="default")
    parser.add_argument("--wallet-path", default="~/.bittensor/wallets")
    parser.add_argument("--data", type=Path, default=Path("data/miner"))
    parser.add_argument("--url", required=True, help="public https address of DATA/public")
    parser.add_argument("--after", help="command that uploads the folder, for example an rsync")
    parser.add_argument("--board", type=Path, help="open contracts; see `missing board`")
    parser.add_argument("--solver", help="command that is given an address and leaves answer.json")
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--limit", type=int, default=5, help="contracts to try in this run")
    parser.add_argument("--add", type=Path, nargs="*", default=[], help="finished answers to hand in")
    parser.add_argument("--any", action="store_true", help="hand in --add even if it is not exact")
    args = parser.parse_args()
    wallet = bt.Wallet(name=args.wallet, hotkey=args.hotkey, path=os.path.expanduser(args.wallet_path))
    miner = Miner(args.netuid, args.network, wallet, args.data, args.url.rstrip("/"),
                  say=lambda text: print(time.strftime("%H:%M:%S", time.gmtime()), text, flush=True))

    async def run() -> None:
        async with bt.Subtensor(args.network) as chain:
            async def out() -> None:
                await miner.hand_in(chain)
                if args.after and any(miner.public.glob("*.json")):  # also without news: the last upload may have failed
                    subprocess.run(shlex.split(args.after), check=True)

            for file in args.add:
                miner.keep(json.loads(file.read_text()), exact_only=not args.any)
            await out()
            if args.solver and args.board:
                done = {a["address"].lower() for a in miner._listed()}
                todo = [t for t in Board.load(args.board).tasks if t.address.lower() not in done]
                for task in todo[: args.limit]:
                    if await asyncio.to_thread(miner.solve, task.address, args.solver, args.minutes):
                        await out()  # at once: the first to promise is the one who is paid

    asyncio.run(run())


if __name__ == "__main__":
    main()
