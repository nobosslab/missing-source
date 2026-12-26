"""Open the subnet and keep it running. Every step can be repeated; what is done already is skipped.

    uv run python script/open_subnet.py WALLETS                 # makes the keys, shows who needs how much
    uv run python script/open_subnet.py WALLETS --open          # registers the subnet, names it, starts it when the chain allows
    uv run python script/open_subnet.py WALLETS --netuid N --join miner1   # one more miner"""
import argparse
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path

import bittensor as bt

NAMES = ("owner", "miner1")
IDENTITY = dict(
    subnet_name="Missing Source", github_repo="https://github.com/nobosslab/missing-source", subnet_contact="hello@nobosslab.com",
    subnet_url="https://nobosslab.com/missing-source/",
    description="Miners write back the source code of deployed contracts that never published it. Validators compile and compare byte by byte.",
)


def wallet(folder: Path, name: str) -> bt.Wallet:
    made = bt.Wallet(name=name, hotkey="default", path=str(folder))
    if not (folder / name).exists():
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with contextlib.redirect_stdout(io.StringIO()):  # it prints the seed words
            made.create_new_coldkey(use_password=False, overwrite=False)
            made.create_new_hotkey(use_password=False, overwrite=False)
    return made


async def main(args) -> None:
    wallets = {name: wallet(args.wallets, name) for name in {*NAMES, *([args.join] if args.join else [])}}
    state = args.wallets / f"{args.network.split('//')[-1].replace(':', '-')}.json"
    netuid = args.netuid or (json.loads(state.read_text())["netuid"] if state.exists() else None)
    print(f"keys lie in {args.wallets.resolve()}, one folder for each name. Never commit or upload them.")
    async with bt.Subtensor(args.network) as chain:
        async def do(intent, who) -> bool:
            try:
                result = await chain.execute(intent, who)
            except Exception as problem:
                raise SystemExit(f"{type(intent).__name__}: no answer from the chain ({str(problem)[:200] or type(problem).__name__}). "
                                 "It may have arrived or not. Run the same command again: it looks on the chain first.") from None
            print(f"{type(intent).__name__}: {'ok' if result.success else result.message}")
            return result.success

        print("a new subnet costs", await chain.subnets.subnet_registration_cost())
        for name, each in sorted(wallets.items()):
            address = each.coldkeypub.ss58_address
            print(f"{name:8} coldkey {address} holds {await chain.balances.get(address)}, hotkey {each.hotkey.ss58_address}")
        owner = wallets["owner"]
        if args.open and netuid is None:
            before = {s.netuid for s in await chain.subnets.all()}
            if not await do(bt.RegisterSubnet(), owner):
                return
            for new in sorted({s.netuid for s in await chain.subnets.all()} - before):
                if (await chain.subnets.metagraph(new)).owner_hotkey == owner.hotkey.ss58_address:
                    netuid = new
            if netuid is None:
                raise SystemExit("registered, but the new netuid was not found: look it up and pass --netuid")
            state.write_text(json.dumps({"netuid": netuid}))
        if netuid is None:
            return
        print("netuid", netuid)
        if args.open:
            await do(bt.SetSubnetIdentity(netuid=netuid, **IDENTITY), owner)
            print("start:", await chain.subnets.subnet_start_schedule(netuid))
            await do(bt.StartCall(netuid=netuid), owner)  # too early or done already: the chain says so, nothing is lost
        if args.join:
            members = {n.hotkey for n in (await chain.subnets.metagraph(netuid)).neurons}
            if wallets[args.join].hotkey.ss58_address in members:
                print(args.join, "is in already")
            else:
                await do(bt.BurnedRegister(netuid=netuid), wallets[args.join])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("wallets", type=Path)
    parser.add_argument("--network", default="test")
    parser.add_argument("--netuid", type=int)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--join")
    os.umask(0o077)
    asyncio.run(main(parser.parse_args()))
