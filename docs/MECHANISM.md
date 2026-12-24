# The incentive mechanism

One sentence: a miner is paid for how much closer the best known source of a contract gets to the program
on the chain, and for nothing else.

## What is asked

Every day at 00:00 UTC each validator makes the same board from Ethereum itself (`missing/board.py`):

1. The random number in the first block of the day chooses 300 blocks of the last 14 days.
   Every board of the last two weeks stays open. A validator that starts late makes the boards it missed, back to
   the subnet's first day (December 23, 2026), so all validators see the same open contracts.
2. All contracts called there are collected, proxies are followed to the code behind them.
3. What has no source on Sourcify or Etherscan's mirror goes on the board. Equal code counts once.
4. `worth = (1 + log2(users)) × live instructions / 1000`.

Nobody picks the tasks, not even the subnet's owner, and nobody holds a hidden answer. The chain is the answer key.

## How one answer is scored

`missing/score.py`, the same number for every validator:

| the answer | score |
|---|---|
| compiles to the program on the chain, byte for byte | 1 |
| behaves the same in what was run, but is another program | up to 0.5 |
| does not compile, has an extra public function, or proves nothing | 0 |

**Exact.** The compiled code must equal the chain's code. Two things are left out because no source can fix them:
the hashes of the source text that solc appends, and the values of immutables, which the constructor filled in and
which are read from the chain. If a program has ten thousand instructions and all agree, nobody has to be trusted.

**Behaviour.** For the hard cases. Both programs are put at the same address on a copy of Ethereum's state and get the
same calls: real ones from the chain first, then a guided search for calls that reach new code. Compared are result,
returned data, events, every changed storage slot, every balance and which other contracts were touched. The score is
half the share of the original's instructions that were run in functions that agreed every time. So:

- code nobody managed to run earns nothing,
- one difference costs the whole function,
- a function that was only seen to revert earns nothing, because an empty one reverts too.

The questions come from the hash of a Bittensor block made after the answer was promised.

## Who is paid

`missing/ledger.py`. For each contract the best score so far is remembered.

    points = worth × (new score − best score before)

- The sum over one contract is at most its worth, however many answers there are and whoever sends them.
- Weight of a miner = its points of the last 7 days / max(all points, 500).
- The part nobody earned goes to the owner's uid, where the chain burns it. A quiet week makes the coin scarcer, it
  does not make somebody rich.

## Who was first

1. The miner writes one digest on chain: of a list with the digests of all its answers (`SetChannelCommitment`).
2. When that block is final, it publishes the files under any https address. File name = digest.
3. The validator dates each answer by the block of the promise and judges in that order.

A copy can only be made after step 2, so it is always later. No server has to be open to the validators, no request has
to be answered in time, a miner can sit behind a home router.

## Buyers

Whoever needs a contract read buys the subnet's coin and burns it, naming the contract in the same transaction
(`missing/orders.py`). The contract's worth goes up by

    0.5 × burned alpha × 500 / (alpha the miners get in a week)

At that rate an order brings the miners at most half of what was burned, so ordering from yourself loses money at any
size and any price.

## What we tried against it

| attack | what happens | test |
|---|---|---|
| hand in a published answer again, with new names | improvement 0, pay 0 | `test_round.py`, `test_ledger.py` |
| split the work over many identities | the sum per contract stays the same | `test_ledger.py`, 300 random splits |
| promise early, publish late | the promise holds no place once somebody else is paid | `test_round.py` |
| change the file after the promise | its name no longer fits, it does not exist | `test_wire.py` |
| point to another miner's list | the hotkey is inside the list | `test_wire.py` |
| forward all calls to a copy of the original elsewhere | another contract is touched: 0 | `test_attacks.py` |
| wrap the bytecode itself into a source | a new contract appears: 0 | `test_attacks.py` |
| an empty contract, or one that always reverts | proves nothing: under 0.01 | `test_attacks.py` |
| the right source plus a hidden extra function | 0, and the function is named in the verdict | `test_attacks.py` |
| write it all in inline assembly | the score falls with the share of assembly | `test_attacks.py` |
| send the validator into its own network | only public addresses, and only the one that was checked | `test_wire.py` |
| import files from the validator's disk | the compiler runs in an empty folder with a time limit | `test_score.py` |
| an answer made to crash the check | it is tried five more times, holds up only its own contract, then counts 0 | `test_round.py` |
| flood validators with junk | 10 answers a round; five useless ones in a row and the miner waits a day. The others are judged and paid meanwhile | `test_round.py` |
| put your own contract on the board | needs aged wallets, about 900 calls over two weeks and code older than the sample. That is a price, not a wall: [the numbers](#planting-your-own-contract) | `test_board.py` |
| copy other validators' weights | commit-reveal is on, so weights open an epoch later and a copy is always old | `test_chain.py`, reads the test network |

Until December 24, 2026 four of these attacks named no test. Writing the one against junk showed a fault: the day of
waiting was counted from the promise and not from the last useless answer, so a long list of junk was read on without a pause
after the first day. That is corrected.

## Planting your own contract

Somebody can deploy a contract, keep its source, have own wallets call it until it is on the board, and hand the source in.
Prices are from December 24, 2026, and the result is an estimate.

| what it costs | gas |
|---|---|
| 900 calls spread over two weeks, about 25,000 gas each. That gives an even chance to be listed on a given day | 22.5 million |
| 50 wallets that sent five transactions before, and the money to start them | 6.3 million |
| deploying a contract of nearly the largest size | about 5.5 million |
| **sum, at 0.3 gwei and 1,568 USD per ETH** | **about 34 million, 0.01 ETH, 16 USD** |

What it brings: with three users and 13,500 live instructions it is worth 35 points. In a quiet week the miners' pay is shared
by 500 points, so 35 points are 7% of it, or 1,446 of the 20,664 alpha that miners get in a week.

- On the test network that is worth nothing.
- On mainnet the middle one of 143 subnet coins cost 0.0039 TAO, or 0.66 USD, that day. At that price the trick would bring up
  to 960 USD for 16 USD. **So with this rule we would not open on mainnet.**

**What has to change first (planned, not built):** a contract from the board brings its solver at most half of the base fees
that the calls to it burned in the two weeks of the sample. That is the rule for orders again: whoever plants a contract gets back
at most half of what the calls cost. Still open: one price of TAO in ETH that every validator reads the same way. Honest contracts stay worth solving: by our estimate
from 112 blocks, the callers of the 58 contracts on the board of December 24 burned about 29,000 USD in two weeks, 220 USD for
the middle one. The model time to solve one was 0.50 to 12 USD.

## Is it right to publish such a source?

The program is public already: it sits on the chain, and those who steal read bytecode with AI today. What is
missing is the version its users can read. Still, a source makes a fault easier to find for everybody, and the first
reader may not be a friend. So:

- The board asks for sources, never for faults. There is no field for an exploit and no pay for one.
- Whoever publishes a source keeps the contract off all later boards, which is what we want most. Boards of the
  last two weeks stay open until they run out.
- We hold back what we recovered ourselves for contracts with other people's money until somebody has audited it.
  A miner on the subnet cannot do that and be paid, because validators must see the file. This is a cost
  of the design. We name it instead of hiding it.

## Known limits

- Names and comments cannot be checked by a compiler. Function names are, through their four-byte ids. The rest is the
  miner's reading, and our prompt asks to mark guesses as guesses.
- The behaviour score says "these calls agreed", not "these programs are equal". That is why it pays half at most.
- Contracts not written in Solidity, or without solc's version note, are left out for now.
- Putting your own contract on the board has a price, not a wall, and at mainnet prices the wall is too low. The section above has
  the numbers and the change that must come first.
- An order counts only for a contract that is on the board. One that is not there yet waits until it is.
- A source published somewhere other than the explorers, for example in a repository, is still paid for once. Buyers get what
  they asked for: the source next to the address, checked.
