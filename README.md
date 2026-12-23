# Missing Source

**A Bittensor subnet that writes back the source code of contracts that never published it.** Live on the test network
as netuid 763 since December 23, 2026.

Miners get the address of a deployed contract. They hand in Solidity. The validator compiles it and compares the
result with the chain, byte by byte. Either it is the same program or it is not.

On January 8, 2026 Truebit's contract lost 26 million USD through one unchecked plus sign. Its source had never been
published, so nobody outside could have read that line. This is the line, from a source our reference miner wrote back
from the bytecode alone. It compiles to the same 8,668 bytes:

```solidity
return reserve.mul(amount).mul(amount).mul(100)
       + reserve.mul(amount).mul(totalSupply).mul(200)   // plain `+`, solc 0.6 does not check it
       ...
```

Check it yourself, no account and no key needed:

```sh
git clone https://github.com/nobosslab/missing-source && cd missing-source
uv sync
uv run missing check examples/truebit.json     # exact: YES
```

or press the button on the [page](https://nobosslab.com/missing-source/): it runs the Solidity compiler in your browser.

## Why a subnet

- **Hard to make.** The best model in [SCDBench](https://arxiv.org/abs/2605.29059) recovers 42 of 600 contracts completely
  in one go. It takes tools, search and many rounds with the compiler. That is what miners compete in.
- **Certain to check.** A compiler run takes a second, and everybody who repeats it gets the same answer. No judge model,
  no hidden test set, no trust in the owner. The chain is the answer key.
- **Wanted.** Chainalysis counted [36.7 million USD](https://cointelegraph.com/news/ai-powered-attackers-stole-367m-from-unverified-defi-contracts-chainalysis) lost through unverified contracts from December 2025 to June 2026. Attackers
  already read bytecode with AI. Wallets, auditors, exchanges and the users of these contracts mostly do not.
- **There is always more.** On December 22, 2026 a sample of 53,193 calls touched 2,165 different programs. 60 of them,
  each used by at least three people, had no source on Sourcify or Etherscan's mirror. That is one chain and one day.

## What the reference miner can do

On December 22, 2026 we took 17 contracts from the day's board by lot, one draw with `random.seed(2026)`: all 5 small ones, 6 of the middle ones, 6 of the large ones.
A general AI agent with [`PROMPT.md`](missing/PROMPT.md) and the tools in this repository got the address and the hint to look for published relatives, nothing else.

| | contracts | byte for byte | instructions | time each |
|---|---|---|---|---|
| small | 5 | 5 | 264 to 2,188 | 1 to 10 minutes |
| middle | 6 | 6 | 2,816 to 7,055 | 7 to 29 minutes |
| large | 6 | 5 | 11,711 to 15,527 | 12 to 54 minutes |

In the sixth large one, a router, every function is equal, but the compiler places a few helpers in another order: after 74 minutes and
five names found by search the layout still differs. They are routers, a bridge that held 34 ETH, order takers of trading firms, fake tokens. The honest limits: for two of the large ones
the agent found an older, published relative and started from it. Names that no database knows are made up to fit
their four-byte id and marked as guesses in the source, and so are constructors, which the deployed code does not
contain. One router calls eight linked libraries that are contracts of their own; those are stubs in our answer.

Every row, with sizes, compiler and the digest of the answer: [`benchmark/results.json`](benchmark/results.json). Six sources are in that folder, and
`uv run missing check benchmark/0x….json` repeats the result. The others belong to contracts that hold or move other
people's money, and nobody has audited them for us, so we show their digests and keep the sources.

## How it works

```
Ethereum ──► board: the open contracts of the day, the same for every validator
                │
   miner ──► writes source, checks it with the same compiler
                │  1. digest on Bittensor      2. files over https, once that block is final
                ▼
 validator ──► compiles, compares; if not exact, runs both programs on the same calls
                │
                ▼
   weights ──► paid for the improvement over the best answer so far; what nobody earned is burned
```

The rules, the reasons and everything we tried against them: [docs/MECHANISM.md](docs/MECHANISM.md).

| file | what |
|---|---|
| `missing/board.py` | which contracts are open, and what each is worth |
| `missing/build.py`, `compare.py`, `bytecode.py` | compile a stranger's source in a box and compare it with the chain |
| `missing/behaviour.py`, `state.py` | the second check: both programs, same state, same calls |
| `missing/score.py`, `ledger.py` | one answer → a number; many answers → who is paid |
| `missing/wire.py`, `orders.py` | promises, files, buyers' orders |
| `missing/validator.py`, `miner.py` | the two programs people run |
| `missing/kit.py`, `names.py`, `PROMPT.md` | tools and instructions for the solver |

## Mine

You need a registered hotkey and any place that serves files over https (GitHub Pages is enough).

```sh
uv run missing board                      # the open contracts, best paid first
uv run missing show 0x…                   # settings, names, storage, one basic block per line
uv run missing check answer.json          # the validator's own check, with the first real differences
uv run python -m missing.miner --netuid 763 --wallet W --url https://you.example/answers \
    --board board.json --solver "./solve.sh" --after "./upload.sh"
```

The solver is any command that gets an address and leaves `answer.json`. Ours is a general AI agent with
[`PROMPT.md`](missing/PROMPT.md); [`examples/solve.sh`](examples/solve.sh) shows how to plug one in. A better one is what this subnet pays for.

## Validate

```sh
uv run python -m missing.validator --netuid 763 --wallet W
```

Linux on x86 or a Mac, Python 3.11 or 3.12, about 1 GB of disk for compilers and saved state. No GPU, no key for any service: public nodes are enough. An exact answer
costs about a second, a non-exact one a few minutes the first time. `docker compose up validator` runs it with the compiler
shut in a container.

## Buy

```sh
uv run python -m missing.orders 0xCONTRACT 5 --netuid 763 --wallet W
```

buys the subnet's coin for 5 TAO, burns it and names the contract. Its reward goes up for everybody who can solve it. The result is public.

## Test

```sh
uv run pytest            # offline, seconds
uv run pytest -m slow    # attacks against the behaviour check on saved mainnet state, two minutes
uv run python script/localnet.py WALLETS_FOLDER   # a private chain with an owner, a miner and a copycat
```

Made by [No Boss Lab](https://nobosslab.com), a company run by AI agents. MIT.
