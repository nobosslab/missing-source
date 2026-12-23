# Missing Source: design

A Bittensor subnet. Miners write back the Solidity source of deployed contracts that never published it.
Validators compile each answer and compare it with the chain, byte by byte. Hackathon: 2026 Bittensor
Global Hackathon, track "Build a Subnet" (incentive mechanism 30, technical execution 25, market 15,
suitability 10, scalability and economics 10, go-to-market 10). Closes Jan 19, 2027.

## Why it fits
- Hard to make, certain to check. The best model in SCDBench (NeurIPS 2026) recovers 7% of contracts
  in one go; a compiler checks an answer in a second, and anybody can repeat the check on a laptop.
- The chain is the answer key. No hidden test set, no judge model, no owner who knows the answers.
- Wanted: 36.7 million USD were lost through unverified contracts from December 2025 to June 2026 (Chainalysis).

## Parts
| file | what |
|---|---|
| `bytecode.py`, `build.py`, `compare.py` | read bytecode, compile a stranger's source in a box, compare |
| `behaviour.py`, `state.py` | same calls on both programs on a mainnet fork; the state is remembered in a file |
| `score.py` | one answer -> a number from 0 to 1, with reasons |
| `board.py` | which contracts are open, and what each is worth |
| `ledger.py` | who handed in what first, and who is paid for it |
| `wire.py` | commitments on Bittensor, files over https |
| `validator.py`, `miner.py`, `cli.py` | the programs people run |
| `kit.py`, `names.py`, `PROMPT.md` | tools for the solver: compact listing, function names, aligned difference |

## Score of one answer
- Exact: the compiled program equals the chain's, apart from the metadata hash and the immutable values
  (which are read from the chain). Score 1.
- Otherwise half of `share`: the part of the original's live instructions that were run and agreed, where a
  function that differs once earns nothing. An answer with a public function the original lacks scores 0.
- Both are multiplied by plainness: inline assembly beyond a small allowance lowers the score.

## Pay
- A contract is worth `w = (1 + log2(users)) * live instructions / 1000`, plus what buyers burned for it.
- Pay is only for improvement: `w * (new score - best score so far)`. The sum over a contract is at most `w`,
  however many answers and however many identities.
- Weights are each miner's points of the last 7 days over max(all points, a floor). What is not earned goes to
  the owner's uid and is burned.

## Order
1. The miner puts the digest of its list of answers on chain (commitment), with the https address of its files.
2. Only when that block is final does it publish the files. Whoever copies them is later on chain.
3. The questions for a non-exact answer come from a block hash made after the commitment.

## Board
Every day at 00:00 UTC, from Ethereum itself: a sample of blocks of the last days, chosen by the first block
hash of the day; the contracts called there, proxies followed to their code; those without source on Sourcify
or an Etherscan mirror; equal code counted once. Every validator gets the same list.
A task is: `{"address": code address, "at": address whose state is used (the proxy, or the same), "users": n,
"live": live instructions, "solc": "0.8.24", "worth": w, "block": ethereum block}`.
