# Do the incentives hold? One command

```sh
uv sync && uv run missing simulate      # no key. Under a minute. The first run downloads four Solidity compilers, after that it needs no network
```

It plays two weeks of the subnet, 1,000 rounds, on the code that our validator runs, and prints who earned what. It ends with an error
if a promise below does not hold. `--seed 7` plays other contracts, prices and moments. We tried 24 seeds.

| player | seats | what it does | answers | judged | points | share of the miners' pay, all rounds |
|---|---|---|---|---|---|---|
| honest miners | 2 | solve a contract, sometimes with one mistake first. One of them sends five empty files in round 101 | 100 | 100 | **583.80** | **42.96%** |
| copier | 4 | hands in the 95 honest files that are worth something, five blocks later: as it is, as a new file, and named for the dearest open contract | 285 | 12 | **0** | 0 |
| junk sender | 200 | is first at every new contract with twelve files. They are right but for one function too many, or empty, or do not compile, and each is charged the 90 seconds after which the compiler is stopped | 1,200 | 1,200 | **0** | 0 |
| idle seats | 20 | nothing | 0 | 0 | **0** | 0 |
| burned | | what nobody earned | | | | 57.04% |

What is not judged came when the contract was already solved, or was thrown out because it names another contract.

**Why work pays more than copying, sitting or junk.** Points are given for a rise of the best score of a contract, and for nothing else. A
copy raises nothing, because its promise can only stand in a later block than the original's. A seat that hands in nothing has no score.
A file in which no function equals one of the contract's has the score 0, and so has one with a public function too many. Every seat
still costs a registration and every promise a fee, so all three lose money at any price of the coin.
Junk also takes the validator's time. The validator spends at least 120 seconds a round on new miners' files while there are any, so these
twelve can delay an honest answer by nine rounds. Here it was six. Whoever pays for more seats can delay it longer.

**Why validators agree without trusting us.** A verdict needs the contract's code, the file and the block of the promise. A second validator
starts here after 60% of the time and looks only every second round. It reads the old promises back from the chain and ends with the same
weights, in the units that the chain stores. A third one lies and gives everything to the copier:

| the liar's share of the stake | 10% | 30% | 49% | 51% |
|---|---|---|---|---|
| the copier's share of the pay | 0 | 0 | 0 | **100%** |

This is [Bittensor's formula](https://www.bittensor.com/docs/internals/consensus): a weight that less than half of the stake supports is cut. The
comparison that `missing audit` uses names the liar, and both others as right.

Both validators get the same contracts, prices and code here, and no contract closes. On the real subnet they make the board from Ethereum
themselves, and there are cases in which two honest ones differ for some days, for example when a price changes at midnight. They are
in the [known limits](MECHANISM.md#known-limits).

## What it found

A review of our own code on December 27, 2026 found a hole, and the simulation shows what it was worth. **Until then a copier could be paid.** When an exact answer waited behind
somebody's unchecked junk, the validator already kept its verdict, under the name of the file alone. Whoever named the same file for another
contract got that verdict there, and the author got nothing. Three more
faults came out of the same review. With the first two in the table, the old code pays the copier 86.02 points in the season above, 14% of all.
[The tests](../test/test_season.py) put each of the two old rules back to see the simulation fail.

| fault | now | test |
|---|---|---|
| a verdict was kept for a file, not for a file and its contract | a file named for the wrong contract is thrown out, whatever else waits | `test_round.py`, `test_season.py` |
| after five useless answers in a row a miner had no place in line for a day. His next right answer was public by then, and a copier was paid for it. The day also began at another moment for a validator that started later, so the two paid different people | he keeps his place. His files are looked at after those of the others, for about ten minutes a day | `test_settle.py`, `test_season.py` |
| a seat that changed hands during a round could get the pay of the miner before | weights go by who holds the seat when they are sent | `test_round.py` |
| the quick audit took over any score we published for an answer from before December 26 | only one that the rules allow | `test_audit.py` |

Nobody had used the first two on our test subnet: among its 74 promised answers no file was named for two contracts, and nobody had two
useless answers in a row. All 16 verdicts kept their scores and points.

## What it does not show

- **What a miner will earn.** Four real contracts stand behind 100 made-up addresses, and prices, moments and players come from a random number.
- **A liar with half of the stake decides**, as on every subnet. Today one validator sets weights here, and it is ours. A second machine of ours
  repeats its verdicts without a vote. `missing audit` lets you find a lie. It does not undo it.
- Bonds, what validators earn, and the delay of commit-reveal are left out. The chain, the file servers, the Ethereum nodes and the clock are pretended.
- Miners who plant contracts, order from themselves or run lying Ethereum nodes are not in it. What those attacks earn, and the two that we
  cannot fully stop, stand in the [table of attacks](MECHANISM.md#what-we-tried-against-it).

The players and the pretended chain: [`missing/season.py`](../missing/season.py). That the simulation notices a broken rule: [`test/test_season.py`](../test/test_season.py).
