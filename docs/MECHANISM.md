# The incentive mechanism

One sentence: a miner is paid for how much closer the best known source of a contract gets to the program
on the chain, and for nothing else.

## What is asked

Every day at 00:00 UTC each validator makes the same board from Ethereum itself (`missing/board.py`):

1. The random number in the first block of the day chooses 300 blocks of the last 14 days.
2. All contracts called there are collected, proxies are followed to the code behind them.
3. What has no source on Sourcify or on Etherscan's mirror goes on the board. Equal code counts once, also while it is
   open at another address.
4. `worth = (1 + log2(users)) × live instructions / 1000`, but **at most half of the base fees that its callers burned in
   these two weeks**. That limit holds from the board of December 26, 2026 on.

The board of a day stays open for two weeks. Besides, whoever needs a certain contract can [order it](#buyers).

Nobody picks the tasks of the board, not even the subnet's owner, and nobody holds a hidden answer. The chain is the
answer key.

A validator that starts late makes the boards it missed, back to the subnet's first day (December 23, 2026). It gets the
same ones with one exception: the mirror does not say when a source came in, so a contract whose source appeared there
after the day itself is missing from a board made later. `missing audit --slow` holds our boards against Ethereum again and
names what differs.

When a source of data is silent for hours, the board of the day comes late, and the others stay open. If it is still missing
the next day, nothing new is judged until it is there, because an older board fixes prices. What was paid before still counts.

## How one answer is scored

`missing/score.py`, the same number for every validator:

| the answer | score |
|---|---|
| compiles to the program on the chain, byte for byte | 1 |
| the same, but functions of the original are hidden in inline assembly | falls with the share of assembly, to 0 |
| behaves the same in what was run, but is another program | up to 0.5 |
| names another compiler than the chain's code does, does not compile, has an extra public function, or proves nothing | 0 |

**Exact.** The compiled code must equal the chain's code. Two things are left out because no source can fix them:
the hashes of the source text that solc appends, and the values of immutables, which the constructor filled in and
which are read from the chain. If a program has ten thousand instructions and all agree, nobody has to be trusted.
Assembly in such a source is fine as long as the original had it too. We see that it had not when solc's own table of
functions stands in the chain's code, and the source does not name those functions but builds that table in assembly.

**Behaviour.** For the hard cases. Both programs are put at the same address on a copy of Ethereum's state and get the
same calls: real ones from the chain first, then a guided search for calls that reach new code. Compared are result,
returned data, events, every changed storage slot, every balance and which other contracts were touched. The score is
half the share of the original's instructions that were run in functions that agreed every time. So:

- code nobody managed to run earns nothing,
- one difference costs the whole function,
- a function that was only seen to revert earns nothing, because an empty one reverts too.

The questions come from the hash of a Bittensor block made after the answer was promised. A check of this kind takes
minutes. The longest took 25, nearly all of it waiting for public Ethereum nodes: repeated from saved state it took 78
seconds and gave the same score.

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
3. The validator dates each answer by the block of the promise and pays in that order.

A copy can only be made after step 2, so it is always later. No server has to be open to the validators, no request has
to be answered in time, a miner can sit behind a home router.

**Nobody waits for somebody else's slow answer** (`missing/validator.py`). An exact answer is recognised in about a second, one
that is not exact needs minutes. So a validator first looks at everything new, then sends weights, and uses the time
between two rounds for the long checks, one after the other.

- The answers for one contract stand in a line, the oldest promise first. An answer that waits for its long check keeps
  its place, and the exact one behind it is paid at once as if the first were worth nothing. When the check is done, the
  first gets its part and the weights are corrected.
- Miners take turns: who used the least time today is next. All who have not earned a point yet share 120 seconds of a
  round, all others 300.
- A miner's unseen answers hold their places for 600 seconds of looks a day, and ten of them while they wait for long
  checks. Five answers in a row without pay, and the miner waits a day. A long check ends after 30 minutes.

## Buyers

Whoever needs a contract read buys the subnet's coin and burns it, naming the contract in the same transaction
(`missing/orders.py`). The contract's worth goes up by

    0.5 × burned coins × 500 / (coins the miners get in a week)

At that rate an order brings the miners at most half of what was burned, so ordering from yourself loses money at any
size and any price.

- **Any contract can be ordered** if it has no public source and its code names a Solidity compiler. It does not have to be on
  a board, and it may have been deployed an hour ago. Naming a proxy orders the program behind it.
- It opens at the first final Ethereum block after the order, for 14 days, and is worth the order alone. The points for
  users and size are left out, or an order would be the cheap way to put a contract of one's own on the board.
- An order counts for answers promised after it, or at most 25 blocks before it, so that every validator pays the same,
  whenever it read the order. An answer for a contract that only the order opened counts also when it was promised earlier.
- Every validator has to look such a contract up. So an order that opens one needs 5 coins, and five are looked up at a
  time, the largest orders first.

The command says before anything is bought whether the contract can be opened, whether it is solved already, and how much the
pool of the coin takes: an order that moves the price by more than 5% is refused as a whole. On December 24, 2026 that
was 0.031 test TAO. `--fit` lowers the amount to it, and a larger sum needs several orders.

## What we tried against it

One point is 1/500 of the miners' pay in a quiet week: 41 coins, or 27 USD if the coin cost as much as the middle one of 143
subnet coins on the main network that day (0.0039 TAO). On the test network it is worth nothing.

| attack | what it earns | test |
|---|---|---|
| put your own contract on the board | at most half of what your calls burned: about 5 USD for 16 USD, [reckoned below](#planting-your-own-contract). On the boards of December 23 to 25 it was 35 points | `test_board.py`, `test_fees.py` |
| wait for the board that happened to see too many of your calls | half on average, whichever board it is: what was burned is drawn once for all boards, apart from the sample that lists contracts | `test_fees.py`, 400 calls in one day |
| call ten contracts of your own in one transaction | the fee counts for the one address the transaction was sent to | `test_fees.py` |
| one busy proxy that lends its calls to a new program every day | nothing: it must point to the same program at the start of every day of the two weeks | `test_board.py` |
| build the blocks yourself, so that your fees come back | nothing: tips come back, the base fee is burned for everybody, and only it counts | `test_fees.py` |
| push the price in the pool that turns ETH into TAO | nothing after six of fourteen days: the middle one of 42 readings counts. [What it costs](#planting-your-own-contract) | `test_fees.py` |
| order from yourself | at most half of what you burned | `test_round.py` |
| flood validators with orders | nothing. Each costs 5 coins, and only five are looked up at a time, the largest first. A flood delays smaller orders | `test_round.py` |
| hand in a published answer again, with new names | 0 | `test_round.py`, `test_ledger.py` |
| hand in the same source for the same program at another address | 0 while the first is open. When its two weeks are over, the second can open and is paid | `test_round.py` |
| split the work over many identities | the sum per contract stays the same | `test_ledger.py`, 300 random splits |
| promise early, publish late | the promise holds no place once somebody else is paid | `test_round.py` |
| change the file after the promise | 0, its name no longer fits | `test_wire.py` |
| point to another miner's list | 0, the hotkey is inside the list | `test_wire.py` |
| name another miner's file under a wrong contract, to have it thrown out | 0, and only your own entry goes | `test_round.py` |
| forward all calls to a copy of the original elsewhere | 0, another contract is touched | `test_attacks.py` |
| wrap the bytecode itself into a source | 0, a new contract appears | `test_attacks.py` |
| write the bytecode down as raw assembly, one line for each instruction | 0: only compilers before 0.5 allow it, and no compiler before 0.5.9 names itself in the code. Where the code names none: 0.018, though every byte agrees | `test_score.py` |
| an empty contract, or one that always reverts | under 0.01 | `test_attacks.py` |
| the right source plus a hidden extra function | 0, and the verdict names the function | `test_attacks.py` |
| **the right source with a false comment** ("safe", and it is not) | **full pay. No rule stops it.** `missing read` shows the source without the miner's words, see [known limits](#known-limits) | `test_reading.py`, for the page |
| flood validators with junk | 0. A miner without a point can hold up others by about ten minutes a day | `test_round.py` |
| junk that takes long to check | 0. Exact answers behind it are paid before it is checked | `test_round.py`, 30 slow answers in front |
| an answer made to crash the check, or to run for hours | 0. It is tried five more times and stopped after 30 minutes each time. Only its own contract waits | `test_round.py`, `test_score.py` |
| a server that sends one byte now and then | 0, after 30 seconds the file counts as absent | `test_wire.py` |
| send the validator into its own network | 0, only public addresses, and only the one that was checked | `test_wire.py` |
| import files from the validator's disk | 0, the compiler runs in an empty folder with a time limit | `test_score.py` |
| run one of the five public Ethereum nodes, and show another code for a contract, or a busy proxy that points to a program of yours, or fees that nobody burned | 0. Nodes of other companies are asked too. When they differ nobody is paid, and the next try goes without the one that is outvoted | `test_witness.py`, 7 lies, each told always and only once |
| run two of them, and tell the same lie | nothing while three others answer, unless it is about the burned fees. **Full pay when at most one other answers**, see [known limits](#known-limits) | `test_witness.py` |
| copy other validators' weights | commit-reveal is on, so weights open an epoch later and a copy is always old | `test_chain.py`, reads the test network |

Writing these tests showed faults that were open until December 24, 2026: a deeply nested file stopped the whole round for
everybody, naming another miner's file under a wrong contract removed that miner's answer, and one answer that was not
exact held up all weights for up to 25 minutes. They are repaired, and nothing that was paid changed: all six verdicts were
judged again from saved state with the same scores and points.

## Planting your own contract

Somebody can deploy a contract, keep its source, have own wallets call it until it is on the board, and hand the source in.
Prices are from December 24, 2026, and the result is an estimate.

| what it costs | gas |
|---|---|
| 900 calls spread over two weeks, about 25,000 gas each. That gives an even chance to be listed on a given day | 22.5 million |
| 50 wallets that sent five transactions before, and the money to start them | 6.3 million |
| deploying a contract of nearly the largest size | about 5.5 million |
| **sum, at 0.3 gwei and 1,568 USD per ETH** | **about 34 million, 0.01 ETH, 16 USD** |

In the blocks we read, the base fee was 0.21 gwei on average. At that price it is 11 USD.

What it brings, with three users and 13,500 live instructions:

| | worth | coins | at 0.0039 TAO a coin |
|---|---|---|---|
| until the board of December 25 | 35 points | 1,446 | up to 950 USD |
| from the board of December 26 on | 0.14 to 0.20 points | 6 to 8 | 4 to 5 USD |

**So the trick now loses about two thirds of what it costs.** The rule is the one for orders: whoever makes the calls himself is
the one who burned the fees, and gets half back at most.

**What it does to honest contracts.** We made both real boards again with the rule:

| | contracts | cut | gone, no fee seen | middle worth before | middle worth after |
|---|---|---|---|---|---|
| December 23 | 60 | 49 | 2 | 33.6 | 4.2 |
| December 24 | 58 | 50 | 4 | 33.8 | 4.6 |

4.6 points are 192 coins, 126 USD at the price above. The model time to solve one was 0.50 to 12 USD.

**How the fees are read** (`missing/fees.py`). One block of every hour is drawn, for each day once, by a random number that comes 20
minutes after the last block it can draw. The gas of each transaction in it, times the base fee, counts for the address the
transaction was sent to. Reckoning from the 300 blocks of the board itself would be simpler, and wrong: each board draws
anew, the planter waits for the one that lists him, and that is one that saw more of his calls than there were. With 400
calls in one day, half of that estimate gives him back 1.16 times what he burned.

**The prices.** ETH into TAO: the pool of wrapped TAO on Ethereum, the middle one of 42 readings in two weeks. To move it, somebody
must hold it at a wrong price for more than a week. Selling 5,000 TAO at once moves it by 73% and loses about 120,000 USD to
those who trade it back, and that would raise the limit of contracts that are worth a few points each. TAO into the
subnet's coin: Bittensor's own price at one drawn block of each day. The middle price of the two weeks or the last one counts,
whichever is higher, because only a low price raises the pay.

**On the test network** the coin has no price that means anything, so a fixed 0.0039 TAO stands in for it: the middle price on the
main network on December 24, 2026. The pay is worth nothing there anyway. The number shows what the rule would do.

**What remains:**

- The fees must be burned by the planter himself for this to hold. Whoever gets *others* to call his contract, with a game or a
  token, gets up to half of what they burned, for a source he had all along. So does a real owner who kept his source
  back. We want the source to become public, so we pay for it, but it is pay without work.
- Who makes the last blocks before midnight can leave some out and so draw again. That pays only from a third of all
  blocks on.
- If trade in the pool of wrapped TAO dries up, or the wrapped coin loses its value, the limit is wrong until we name
  another source.
- The boards of December 23 to 25 keep the old worth. The last of them closes on January 8, 2027.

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

- **A false comment in a right source gets the full score.** A compiler does not read names and comments. Function names can be
  checked through their four-byte ids, the rest is the miner's reading, and our prompt asks to mark guesses as guesses.
  No rule can take the pay away, so there is a way to read an answer that does not lean on the miner's words:
  `missing read ADDRESS --html page.html` (`missing/reading.py`). It takes the comments out, compiles what is left and shows
  only that. A name is bold when an id in the deployed code fits it, and pale when it is the miner's word. Shaded is what the
  deployed code does not contain: constructors, starting values, other contracts in the file, a `require(true)` that the compiler
  dropped. The comments lie closed at the end, under "The miner's words. Nobody has checked them."
  **What it still cannot do.** An id has four bytes, so a search finds other names that fit; the page says so, and names those that no
  public list has. It does not know whether a function does what its name says: an `onlyOwner` that checks the wrong thing is
  only pale. Without the optimizer the compiler keeps useless checks, and then they are not shaded. The search for dropped checks stops after a minute (`--seconds`); the page says so when it did. And it helps only those who use it:
  whoever opens the miner's file itself reads the miner's comments first.
- The behaviour score says "these calls agreed", not "these programs are equal". That is why it pays half at most.
- Contracts not written in Solidity, or without solc's version note (it exists since 0.5.9), are left out.
- A source that names all functions but fills them with assembly still gets full pay when every byte agrees. The verdict
  says how large the share of assembly is.
- A validator that starts late does not know what was paid for contracts that have closed since. Its weights differ
  from the others' for a week at most, as long as points count.
- The public node of the test network gives only about 30 blocks a minute that are older than two days, so two weeks of them take
  two days. A late validator therefore begins with the blocks in which another validator's published list names orders (`--orders-from`),
  reads the amounts there itself, and searches all other blocks meanwhile. If the list left an order out, an answer judged in those two
  days is paid without it. With a node of your own (`--network ws://…`) the search takes about a quarter of an hour.
- The oldest open board sets the price. When it closes at midnight, a contract that is on a later board too gets that one's
  price. Two validators that judge the same answer before and after such a midnight pay different amounts. The step is
  largest from January 6 to 8, 2027, when the boards with the old worth close.
- The mirror's missing date matters for orders too. If a maker publishes the source there after an order, a validator that
  looks the order up later opens nothing. `missing audit` then says "public by now", not "differs".
- **Ethereum is read from five free public nodes, and no single one is believed where money hangs on it** (`missing/witness.py`).
  At least two companies' nodes must say the same about the first block of a day, the code of each contract on a board or in an
  order, the program behind each proxy, the fees that were burned and the price of TAO. When they differ, nobody is paid on it.
  The validator says who stands against whom, leaves out whoever is outvoted for a day, and tries again minutes later. When only
  one answers, it waits an hour, then goes on and marks what it pays as not checked. What stays open:
  - Two nodes that lie together are believed when at most one other answers. The burned fees are much to read, so only two nodes
    are asked for them, and the others when these differ. If those two lie together, nobody notices.
  - Which calls were made in the 300 blocks, how old the senders are, and whether a proxy pointed elsewhere in between, one node
    says alone. It can leave a contract out, so that a right answer for it is not paid, or invent calls for one of its own.
    From the board of December 26 on invented calls bring next to nothing, because the burned fees limit the worth. A validator
    that makes the boards before that one late has no such limit for them.
  - The long check reads its state from one node. A lie there can move the score of an answer that is not exact, between 0 and 0.5.
  - A board made from such a lie has another digest than an honest one. But all validators ask the same node first, so one lie can reach
    them all. Whoever has an Ethereum node of his own names it in `ETH_RPC`; it is then
    asked first for the blocks.
- An order that names a proxy counts when a validator has looked it up. If the public nodes refuse one validator for half an hour, it
  can pay an answer from that time without the order.
- One new miner can hold up others by about ten minutes a day, and each further registered seat by as much. A seat costs
  a registration.
- A source published somewhere other than the explorers, for example in a repository, is still paid for once. Buyers get what
  they asked for: the source next to the address, checked.
- One validator decides today, and it is the owner's. `missing audit` lets everybody judge its verdicts again.
