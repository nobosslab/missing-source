# On the test network

What the chain asked for on December 23, 2026 (block 8,721,356): 1.0 test TAO for a subnet, no stake to set weights, 763 of 1,024
places taken. With fees and one miner 1.5 test TAO is enough.

1. `uv run python script/open_subnet.py WALLETS` makes the keys and shows the addresses. Send the test TAO to `owner`, 0.2 of it to `miner1`.
2. `uv run python script/open_subnet.py WALLETS --open` registers, writes the identity, starts it as soon as the chain allows. Repeat until
   `StartCall: ok`; the line `start:` says when.
3. `uv run python script/open_subnet.py WALLETS --join miner1`
4. The validator, for good:
   `uv run python -m missing.validator --netuid N --wallet owner --wallet-path WALLETS --data data/live`
5. A public place for the files: an empty public GitHub repository, cloned next to this one, for example `../answers`.
   The miner, with answers it has:
   `uv run python -m missing.miner --netuid N --wallet miner1 --wallet-path WALLETS --data data/live-miner --url https://raw.githubusercontent.com/OWNER/REPO/main --after "script/upload.sh data/live-miner/public ../answers" --add benchmark/0x*.json`
   `--url` is where the files appear; it must be https on a public address. Nobody's own internet address goes on chain.
   The validator runs on a machine that never sleeps; the miner only when it has something new.
6. Put N into README.md, web/index.html and docs/PITCH.md.
