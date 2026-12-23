"""Build a subnet on a private chain: an owner who validates, and two miners.

docker run -d --name ms-chain -p 127.0.0.1:9954:9944 ghcr.io/raofoundation/subtensor-localnet:testnet
Remove the container when you are done (`docker rm -f ms-chain`): it keeps calling peers of the public network, and
after an hour of that a home router refused connections for everybody behind it."""
import asyncio
import contextlib
import io
import sys
from pathlib import Path

import bittensor as bt
from bittensor.keyfiles import Keypair

URL = "ws://127.0.0.1:9954"


async def main(folder: Path) -> None:
    alice = Keypair.create_from_uri("//Alice")
    wallets = {}
    for name in ("owner", "miner1", "miner2"):
        wallet = bt.Wallet(name=name, hotkey="default", path=str(folder))
        if not (folder / name).exists():
            with contextlib.redirect_stdout(io.StringIO()):  # it prints the seed words
                wallet.create_new_coldkey(use_password=False, overwrite=True)
                wallet.create_new_hotkey(use_password=False, overwrite=True)
        wallets[name] = wallet

    async with bt.Subtensor(URL) as chain:
        async def do(intent, wallet):
            result = await chain.execute(intent, wallet)
            print(type(intent).__name__, "ok" if result.success else result.message)
            return result

        for wallet in wallets.values():
            await do(bt.Transfer(dest_ss58=wallet.coldkeypub.ss58_address, amount_tao=5000), alice)
        before = {s.netuid for s in await chain.subnets.all()}
        await do(bt.RegisterSubnet(), wallets["owner"])
        netuid = ({s.netuid for s in await chain.subnets.all()} - before).pop()
        print("netuid", netuid)
        for name in ("miner1", "miner2"):
            await do(bt.BurnedRegister(netuid=netuid), wallets[name])


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
