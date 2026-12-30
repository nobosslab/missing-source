# The incentive mechanism

One sentence: a miner is paid for how much closer the best known source of a contract gets to the program
on the chain, and for nothing else. Who earns what when somebody copies, sits on seats, sends junk or lies: [one command](INCENTIVES.md).

## What is asked

Every day at 00:00 UTC each validator makes the same board from Ethereum itself (`missing/board.py`):

1. The random number in the first block of the day chooses 300 blocks of the last 14 days.
2. All contracts called there are collected, proxies are followed to the code behind them.
3. What has no source on Sourcify or on Etherscan's mirror goes on the board. Equal code counts once, also while it is
   open at another address.
4. `worth = (1 + log2(users)) × live instructions / 1000`, but **capped using half the estimated base fees over these two weeks**. This uses a separate hourly sample. The estimate can exceed actual fees. That limit holds from the board of December 26, 2026 on.

The board of a day stays open for two weeks. Besides, whoever needs a certain contract can [order it](#buyers).

Nobody picks the tasks of the board, not even the subnet's owner. No hidden answer decides a score: the chain is the
answer key. But somebody can hold a source before its contract comes up, and be paid for it without new work. We can too. We keep ten exact
sources unpublished ([why](../README.md)). On December 23, 2026, our miner promised three answers in block 8,722,554
that we had already found in [our own trial](../README.md). The validator graded them in block 8,722,598.
The [first testnet payout](https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/8723247) came in block 8,723,247.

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
| every byte compared under the exact match rule below agrees | 1 |
| the same, but functions of the original are hidden in inline assembly | falls with the share of assembly, to 0 |
| another program, but some of its functions compile to the same code | up to 0.5, by how much of the original they cover |
| names another compiler than the chain's code does, does not compile, or has an extra public function | 0 |

**Exact.** Every byte of the compiled code that we compare must match the deployed program.
We exclude compiler metadata and source hashes. We read immutable values set at deployment from the chain
and check that the same value appears at each location the compiler marks for that variable.
See [the comparison](../missing/compare.py).
Assembly in such a source is fine as long as the original had it too. We see that it had not when solc's own table of
functions stands in the chain's code, and the source does not name those functions but builds that table in assembly.

**Equal functions.** For a source that is close, but not the program. The compiler stays the only judge. Both programs are walked side by
side from the entry of a function, into every branch and into every internal function it calls (`missing/parts.py`). The function is equal
when every instruction and every constant on the way is the same. Three things may differ, as in an exact answer: where the pieces lie,
the hashes of source texts, and the values of immutables, if each has one value everywhere. Nothing is run, and no Ethereum node
is asked. The biggest contract we have takes a second.

    share = the original's live instructions that lie in equal functions / all of its live instructions
    score = 0.5 × (share − 1/4) / (3/4), and 0 below a quarter

- One difference costs the whole function. An internal function that a wrong and a right one both call is paid with the right one,
  and only once.
- A function that stands as inline assembly in the source counts less, down to nothing, by the same measure as above. That is
  reckoned for each function, so the rest of the source does not hide it.
- **The first quarter is never paid.** Getters, Ownable and token functions from a library can be filled in by a program that has read
  nothing. On the board of December 25 that could have brought up to 3.7% of all points (our reckoning). With this rule it is up to 0.34%.
- Where the walk cannot follow a jump, the function is not equal. In the 88 programs on our first three boards that is so for 18 of 2,185
  functions, in 5 programs. They count in an exact answer only.

`missing check` tells a miner which functions are equal, what the answer would earn, and what each of the others would add.

**What this replaces, and why.** Until December 25, 2026 such a source was run against the original on many calls, and was paid for the code that
behaved the same. That had a hole: **a source that carries the bytecode as data and runs it behaves the same too, and nobody has read
anything.** On eight contracts drawn by lot it came to about 5% of what they are worth. A review by an agent who had not written the code
found it, on December 25. Nobody used it: only two inexact answers were ever judged by that rule, both ours, handed in to show what the
rules do. Answers promised in a block of December 26, 2026, 00:00 UTC or later are judged by equal functions. The two older ones
keep their verdict. The quick audit uses those two scores. Keep the old check in `missing/behaviour.py` for
`missing audit --slow` even after those boards close.

## Who is paid

`missing/ledger.py`. For each contract the best score so far is remembered.

    points = worth × (new score − best score before)

- The sum over one contract is at most its worth, however many answers there are and whoever sends them.
- Weight of a miner = its points of the last 7 days / max(all points, 500). It goes to the seat that the miner holds when the weights are
  sent. Whoever has lost his seat gets nothing, and neither does the next one in it.
- The part nobody earned goes to the owner's uid, where the chain burns it. A quiet week makes the coin scarcer, it
  does not make somebody rich.

## Who was first

1. The miner writes one digest on chain: of a list with the digests of all its answers (`SetChannelCommitment`).
2. When that block is final, it publishes the files under any https address. File name = digest.
3. The validator dates each answer by the block of the promise and pays in that order.

A copy can only be made after step 2, so it is always later. No server has to be open to the validators, no request has
to be answered in time, a miner can sit behind a home router.

**Nobody waits for somebody else's junk** (`missing/validator.py`). Judging an answer is one look of some seconds: fetch, compile,
compare. So a validator looks at everything new, then sends weights.

- The answers for one contract stand in a line, the oldest promise first.
- Miners take turns: who used the least time today is next. All who have not earned a point yet share 120 seconds of a
  round, all others 300.
- A miner's unseen answers hold their places for 600 seconds of looks a day. After five answers in a row without pay
  a miner's files are looked at last for a day, and for about those 600 seconds. They keep their places, except a file on which the
  check itself fails.
- Only for inexact answers from before December 26, 2026: they need the old check, which takes minutes. It has the time between two rounds.
  Meanwhile the answer keeps its place, and an exact one behind it is paid at once as if the first were worth nothing. At most ten
  of one miner hold a place that way, and a check ends after 30 minutes.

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

Check without a wallet first. The command looks up the program behind a proxy. It shows the remaining points
from this order after the best score so far. The pool limit is an estimate based on 5% price movement.
On December 24, 2026 that was 0.031 test TAO. `--fit` lowers the amount before checking the five-coin minimum.
`--top-up` permits a smaller order for a task you have verified is open. It names the implementation directly.

Before opening a wallet, the command requires a report from the last three hours. It stops for an unreadable
report, a pending answer or a full score. For networks other than testnet 763, supply `--published` with a
report that names the matching `network` and `netuid`. A recent report might still be incomplete.
Neither the status nor the price is locked. The burn is public and irreversible, even if the task never opens.

Use `missing read ADDRESS` to try the mirror. With `--from-miner` your computer asks the chain for the miner's
commitment at the reported block and checks the list, address and file digest. This needs historical state
and contacts the miner's server. That server can see your IP and request. The reader recompiles the source.
Use `missing audit` to check scores.

## What we tried against it

One point is 1/500 of the miners' pay in a quiet week: 41 coins, or 27 USD if the coin cost as much as the middle one of 143
subnet coins on the main network that day (0.0039 TAO). On the test network it is worth nothing.

| attack | what it earns | test |
|---|---|---|
| put your own contract on the board | half of what we estimate your calls burned: about 5 USD for 16 USD in our example, [reckoned below](#planting-your-own-contract). On the boards of December 23 to 25 it was 35 points | `test_board.py`, `test_fees.py` |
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
| name another miner's file under a wrong contract, to have it thrown out or to be paid for it there | 0, and only your own entry goes. **Until December 27, 2026 it was paid while the file waited**, see [below](#found-on-december-27) | `test_round.py`, `test_season.py` |
| **a source that carries the bytecode as data and runs it** | 0. **Until December 25, 2026 it was paid, about 5% of a board's worth**, see [above](#how-one-answer-is-scored) | `test_parts.py` |
| wrap the bytecode into a source and deploy it from there, or forward all calls to a copy of the original | 0: no function is equal | `test_parts.py`, `test_attacks.py` |
| store the original's code as data and jump into it, with one line of assembly | 0: every instruction there is equal, but the compiler did not make it from the source | `test_parts.py` |
| fill in only what a library or a pattern gives: getters, Ownable, token functions | next to nothing, because the first quarter is not paid: at most 0.34% of a board for all of its contracts together | `test_parts.py` |
| the names of all functions, with nothing behind them | 0 | `test_parts.py` |
| hide a wrong internal function behind a right outer one | the outer one counts as wrong too | `test_parts.py`, 6 faults, 5 ways to compile |
| hand in one function twice, under two names | the wrong name is not equal, and shared code is paid once | `test_parts.py` |
| write a single function down as assembly | it falls with its own share of assembly, however long the rest is | `test_parts.py` |
| write the bytecode down as raw assembly, one line for each instruction | 0: only compilers before 0.5 allow it, and no compiler before 0.5.9 names itself in the code. Where the code names none: 0.018, though every byte agrees | `test_score.py` |
| an empty contract, or one that always reverts | 0 | `test_parts.py` |
| a source that is nearly right, plus an extra function | 0, and the verdict names the function | `test_parts.py` |
| **the right source with a false comment** ("safe", and it is not) | **full pay. No rule stops it.** `missing read` shows the source without the miner's words, see [known limits](#known-limits) | `test_reading.py`, for the page |
| flood validators with junk | 0. A miner without a point can hold up others by about ten minutes a day | `test_round.py` |
| junk that takes long to check | 0. The comparison ends after a fixed number of steps, some seconds. For answers from before December 26: exact ones behind it are paid first | `test_parts.py`, `test_round.py` |
| an answer made to crash the check, or to run for hours | 0. It is tried once more after five minutes. When the check breaks in the same place again, that was it, and only its own contract waits. The comparison cannot run for hours; the old check is stopped after 30 minutes | `test_parts.py`, `test_settle.py`, `test_score.py` |
| a server that is silent, so that the miner behind it loses his place for a day | nothing. **Until the evening of December 27, 2026 one such file cost him his next right answer**, see [below](#repaired-the-same-evening) | `test_settle.py` |
| a file name with half a character in it, which passes as JSON and which no program can print | 0, it is no answer. **Until the evening of December 27, 2026 each such file ended a round before the weights were sent**, see [below](#repaired-the-same-evening) | `test_settle.py` |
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

<a id="found-on-december-27"></a>
**Found on December 27, 2026**, by a review of our own code ([what the first one was worth](INCENTIVES.md#what-it-found)): a file that waited behind another answer could be
claimed under a dearer contract, and its author got nothing. Five useless answers in a row cost a miner his place for a day, so a copier
could be paid for his next right one. A
seat that changed hands during a round could get the pay of the miner before. The quick audit took over a score that no rule allows. All four are
repaired, each with a test that fails on the old code. Nobody had used the first two, and all 16 verdicts kept their scores and points.

<a id="repaired-the-same-evening"></a>
**Repaired the same evening.** Four more, two of them limits that had stood here in the open for some hours:

- One file whose server did not answer was asked for in every round, and each wait counted against its miner. After two to five hours his next
  right answer had no place in line, and whoever copied it could be paid. Now only the first question counts. The later ones, one in each round, go out
  on the side, before anything is looked at, so a file that comes back gets its place before its copies are read.
- A file on which the check broke was tried six times in four hours, while everything behind it waited. Now twice in the same place is enough.
- A file name with half a character in it stopped the validator when it printed the verdict. Each such file cost everybody one round.
- A compiler that the system had stopped, for example because memory was short, gave the answer 0 at once. Now the first time does not count.

Our first repair of the missing files was worse than the fault: a review by an agent who had not written it paid a copier in four of the eight outages it played.
It never ran on the subnet. Nobody had used any of the four, and each has a test that fails on the old code.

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

**In this example the trick loses about two thirds of what it costs.** A contract is worth at most half of the fees we estimate its calls burned. The estimate reads one block an hour, so it can come out too high or too low.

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
- An inexact answer says nothing about its other functions. They can be wrong, or a trap. The verdict names them, and that is why such a
  source gets half at most.
- "Equal" depends on the compiler's settings. With another number of optimizer runs nearly every function differs, and a source that
  reads right earns nothing. Our own example of a near miss, paid 0.094 by the old rule, gets 0 by the new one. `missing check` tries the neighbouring settings.
  With `viaIR` a wrong function can also change how a right one is compiled, so more is lost there than one function.
- The code of contracts that a program creates counts in an exact answer only.
- Some contracts do not sort calls by function id the way solc does, but take them apart in their own `fallback`. To this check such a contract is
  one single function, so all of it must be right. That is so for 2 of the 88 programs on our first three boards.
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
  looks the order up later opens nothing. `missing audit` compiles the answer again all the same and says "public by now", not "differs".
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
  - For inexact answers from before December 26, 2026 the old check reads its state from one node. A lie there can move their score, between
    0 and 0.5. Later answers need nothing from a node but the contract's code.
  - A board made from such a lie has another digest than an honest one. But all validators ask the same node first, so one lie can reach
    them all. Whoever has an Ethereum node of his own names it in `ETH_RPC`; it is then
    asked first for the blocks.
- An order that names a proxy counts when a validator has looked it up. If the public nodes refuse one validator for half an hour, it
  can pay an answer from that time without the order.
- A miner whose files took 600 seconds of checking in a day can be overtaken with what he hands in after that. An exact file takes a second or
  two, so this needs hundreds of them, or a few slow ones, or **some twenty new files whose server is silent**, because the first question for each
  counts. A validator that starts late reads two weeks at once, and there it can happen sooner.
- Whoever has files on a server that is up for a few minutes at a time can lose them to a copier. A validator asks once in a round, every two to ten
  minutes, and what was never there when it asked has no place in line. While servers are silent a round waits for them, one minute at most.
- When this machine is to blame for a failed check, because it cannot get a compiler, or its disk is full, a file is tried six times and holds
  up its contract for about four hours.
- One new miner can hold up others by about ten minutes a day, and each further registered seat by as much. A seat costs
  a registration.
- A source published somewhere other than the explorers, for example in a repository, is still paid for once. Buyers get what
  they asked for: the source next to the address, checked.
- One validator decides today, and it is the owner's. `missing audit` lets everybody judge its verdicts again.
- `missing audit` reads the lists and files from the miners' own servers. When a miner has gone offline, his answers can only be named as not repeated, and if
  he was paid, the weights do not add up either. The answers that were paid until December 27, 2026 lie on GitHub, ours in our repository and the others in their authors'.
