# On the test network

What the chain asked for on December 23, 2026 (block 8,721,356): 1.0 test TAO for a subnet, no stake to set weights, 763 of 1,024
places taken. With fees and one miner 1.5 test TAO is enough.

1. `uv run python script/open_subnet.py WALLETS` makes the keys and shows the addresses. Send the test TAO to `owner`, 0.2 of it to `miner1`.
2. `uv run python script/open_subnet.py WALLETS --open` registers, writes the identity, starts it as soon as the chain allows. Repeat until
   `StartCall: ok`; the line `start:` says when.
3. `uv run python script/open_subnet.py WALLETS --join miner1`
4. The validator, for good:
   `uv run python -m missing.validator --netuid N --wallet owner --wallet-path WALLETS --data data/live`
5. The miner, with answers it has:
   `uv run python -m missing.miner --netuid N --wallet miner1 --wallet-path WALLETS --data data/live-miner --url https://HOST/PATH --after "./upload.sh" --add benchmark/0x*.json`
   `--url` is where `data/live-miner/public` appears; it must be https on a public address. Nobody's own internet address goes on chain.
6. Put N into README.md, web/index.html and docs/PITCH.md.
