# Missing Source: the pitch

Everything marked *estimate* is ours. Prices are from December 24, 2026: 1 TAO = 169 USD, 1 ETH = 1,568 USD.

**In one line.** AI can guess what a hidden contract does. Here miners write its source back and a compiler proves it.

**Problem.** Money sits in contracts that never published their source. A payment helper on Ethereum is one: from April 29 to December 29, 2026,
2,349 wallets sent about 568 ETH through it. Our miner's source shows no fee and no owner, and a trap: coins sent to it without calling a function
stay forever. In its copy on BNB Chain [2.35 BNB are stuck](https://bsctrace.com/address/0xD5Ae68556eD526343407aC3cFbAD9639c58ad99F). [Check it in your browser](https://nobosslab.com/missing-source/#cases).

It is not alone. On December 22, 2026 we sampled 300 Ethereum blocks over 14 days. We found 60 programs used by at
least three wallets, without source on Sourcify or Etherscan's mirror. Attackers read them anyway: at least 36.7 million USD went in
[four attacks](https://cointelegraph.com/news/ai-powered-attackers-stole-367m-from-unverified-defi-contracts-chainalysis) in half a
year (Chainalysis, June 2026), 26.2 million of it from Truebit, through one plus sign.

**Product.** Give us an address, get back Solidity that compiles to the same program, with a proof that anybody can repeat in a browser.

**Who it is for.** People who must be sure what a contract does before others trust it, or after it lost money: auditors, wallet security teams, incident
teams. They are our target, not yet our customers. A decompiler gives them a good guess, and "a good guess" is where a hidden trap survives.

**Who supplied the answers?** On Bittensor testnet 763 through block 8,761,395, 14 miner keys outside Lab submitted 59 answers. They all worked on our six orders for [Elgora 19](https://elgora.ai/bounties/19). Two keys solved three each within 75 minutes. The validator skipped 53 submissions once a full score stood. We matched 39 commitments on chain and could repeat the list check for 58 of 59 answers. [Check the records](MINERS.md) and [read a miner’s report](MINERS.md#what-one-miner-told-us). A miner can hold several keys. We put 25 USDC in escrow on December 25. On December 28 all ten places were taken and the prize remained in escrow. We have no paid customer order to report.

**How far did the test grants go?** Among [16 wallets that received public grants](MINERS.md#from-test-coins-to-submissions), 14 held seats and 12 submitted 54 of those 59 answers. Six wallets funded after the last full-score promise still submitted 25 answers. The [score check](https://nobosslab.com/missing-source/#status) now shows earlier results before a miner spends any test coins.

**Does it work?** At 18:03 UTC on December 28, our two machines agreed on 16 exact answers in 18 graded submissions. We run both machines and only one sets weights. Another 58 submissions were skipped. Of the 16 matches, four were earlier solutions and eleven others came from orders we placed. Just [one was new on the daily board](https://nobosslab.github.io/missing-source-answers/live.html#h-solved), a payment helper solved by our own miner. Separately, our December 23, 2026 [benchmark](../README.md#what-the-reference-miner-can-do) matched 16 of 17 contracts from one board. Six example sources are public.

## Next to other tools

| Tool | What you get, in its own words | The same bytes? | Price | Better than us at |
|---|---|---|---|---|
| [Dedaub](https://dedaub.com/product/decompiler/) | "Solidity-like code". "The output is for analysis, not for recompiling" | ["no promise of [...] identical recompiled bytecode"](https://dedaub.com/feature/api) | free for one person, API on a paid plan | 30 seconds to several minutes, every contract, many chains |
| [EVMDecompiler](https://evmdecompiler.com) | "readable Solidity code", "82% semantic similarity" | not claimed | 3 free credits, then [about 0.50 to 12.45 USD a contract](https://evmdecompiler.com/pricing) by model, paid yearly | over 35 networks, a card on Etherscan |
| [Heimdall](https://github.com/Jon-Becker/heimdall-rs) | a toolkit for "extracting information from unverified contracts" | not claimed | free, open source | any EVM bytecode |
| [Panoramix](https://github.com/palkeo/panoramix) | "print whatever we decompiled even if it's not complete" | not claimed | free, open source | any EVM bytecode |
| **Missing Source** | Solidity with names and comments; guessed names are marked | **yes, or it is not called exact** | below | the proof |

If you want to know in a minute what a contract roughly does, take Dedaub: it is good and free. Take us when somebody has to rely on the
answer. What we lack: we are slower, we may fail, we read only Solidity on Ethereum, and every answer is public.

## The price per contract

**No customer has paid for an order.** On the testnet, a buyer places an order by burning subnet coins. Our first estimate allowed three full runs per order. In our [six-order bounty](MINERS.md#how-many-keys-tried-each-order), 14 outside keys submitted 59 answers. Five keys tried every order. Individual orders drew 5 to 14 keys. We can count submissions. We cannot see how much work each took or whether miners shared results.

The [order rule](MECHANISM.md#buyers) directs at most half the value burned to miners. With stable prices, the most miners together could recover from a 15 USD order is 7.50 USD. Three runs at 1.90 USD each cost 5.70 USD. Four cost 7.60 USD, already over that ceiling.

### How many runs could the order cover?

Amounts in USD. These are scenarios for a network with a valuable coin. A testnet order earns us zero.

| Per contract | Small, under 2,500 instructions | Medium, up to 10,000 | Large |
|---|---:|---:|---:|
| Assumed model cost per full run | 0.45 | 1.90 | 6.00 |
| Minimum burn for one run | 0.90 | 3.80 | 12.00 |
| Minimum burn for three runs | 2.70 | 11.40 | 36.00 |
| Minimum average burn if every submission cost a full run, 59 across six orders | 8.85 | 37.37 | 118.00 |
| Original proposed burn | **5.00** | **15.00** | **40.00** |
| Most full runs the proposal could cover | 5 | 3 | 3 |

Multiply model cost by runs and double the result. These lower bounds omit machine costs beyond the model, verification, transaction fees and price changes. Mining rewards can be smaller, and one miner may collect them all. The cost bands are rough allocations from our estimate of about 49 USD of model time across 17 [benchmark runs](../README.md#what-the-reference-miner-can-do). We have no itemized bill for them.

**Would a lookup solve the problem?** Assume that every warning prevents a whole run, with each remaining submission costing one full run. Include every uncertain result. Here are the [six orders in the replay](CHECKS.md#could-the-miner-see-a-full-score).

| Lookup time | Runs left on orders 1 to 6 | Average burn needed for small / medium / large, USD | Medium orders above the 15 USD proposal |
|---|---|---|---:|
| No lookup | 14, 12, 9, 9, 10, 5 | 8.85 / 37.37 / 118.00 | 6 of 6 |
| At promise | 6, 5, 3, 2, 5, 2 | 3.45 / 14.57 / 46.00 | 3 of 6 |
| 30 or 60 minutes earlier | 8, 7, 5, 3, 6, 2 | 4.65 / 19.63 / 62.00 | 4 of 6 |

Even the favorable average of 14.57 USD hides a problem. The proposed price fails to cover model time on half the individual medium orders. An hour earlier it fails on four. This scenario assumes the same size for every order in a column. We have no miner bills, evidence of time saved or reason to assume an ordinary order would attract as much competition as our 25 USDC bounty. We need timed expense records from willing miners before setting a price.

**How much does verification cost?** [All 18 graded files, each checked three times](CHECKS.md#what-did-it-cost-to-check-a-prepared-file), required 328 seconds. That comes to 0.000078 USD of shared host time per match including misses. Preparing a build for a customer is a separate expense. A dedicated month at 30.51 USD would require at least seven sales at the pilot price of 5 USDC before any other cost, assuming parity. Even three sales would bring in less than our 25 USDC bounty. We have set aside no new bounty for these pilots.

**What the Lab would earn.** Today's order burns pay no fee to the Lab. We have considered adding 10% on top of the burn and splitting it evenly between validators and the subnet owner. At 100 orders of 15 USD per month, that would mean 75 USD each for the validators as a group and the owner before costs. The fee is a proposal. We have no evidence for that sales volume.

## Testing demand

**[Three public build checks](PILOTS.md)** for Ethereum contract owners and operators through January 10, 2027. They can come from our existing GitHub page or the demo. They get a time estimate first. We aim for 48 hours from agreement. They pay the Lab 5 USDC on Base only after confirming an exact match on compared bytes in their browser. Late, failed or unconfirmed checks bring zero. The most we can collect is 15 USDC before costs. The pilot measures willingness to pay for a reproducible build. A sale would still leave demand for paid subnet orders unproven.

We will count requests, accepted jobs, on-time deliveries, customer confirmations, payments and our own costs separately. On December 29, 2026 the [public record](https://nobosslab.com/missing-source/pilot.html#orders) showed zero accepted orders and 0 USDC in revenue. To break even we need all pilot costs, including failed checks, to average at most 5 USDC per paid check. On December 28 at 12:32 UTC [95.1% of the testnet reward](https://nobosslab.github.io/missing-source-answers/live.html#h-pay) was burned. We count no cash from test tokens. We do not count our test orders or the six results sponsored by our miner bounty as purchases by customers. One unaffiliated payment would justify a follow-up about a second release. Zero paid checks means we have no evidence for raising the price or paying to attract more miners.

## The first user

**Somebody who reviews contracts and meets one without source.** They already use a decompiler and stop trusting it when their name goes under the
report. We show them a contract from their own field, solved, and ask for the next address. Two of our orders came from public cases: an owner
who [asked whether a "trading bot" was a scam](https://forum.openzeppelin.com/t/39326), and [a loss of 27.349 WETH](https://nobosslab.github.io/missing-source-answers/case-452e253e.html)
whose cause was known and whose source was not. We have no sale to report from either.

**A smaller test runs beside it,** for an operator who wants to reproduce a public release. They can supply a public source tree. We agree on an address and deadline, package the exact inputs and let the operator check the result locally. They can see which bytes match and which are excluded before paying. Their confirmation and payment would be evidence for this service. A paid subnet order remains a separate test.

## What a mainnet subnet costs

**213 TAO, about 36,000 USD**, read from the chain at block 9,793,252. The price doubles with each new subnet and then falls. In the
90 days before it was between 97 and 1,684 TAO on the days we looked at, and the last buyer paid 116. It is not a deposit: all of it
becomes the first pool of the subnet's own coin, and the owner [does not get it back](https://www.bittensor.com/docs/guides/subnets).

**Who would pay it.** Not us: we do not have this money. The way we would try is a public
[crowdloan](https://www.bitstarter.ai/), where TAO holders pay the price together and get the subnet's coin, and the pledges go back
if the goal is missed. The owner's share is 18% of the coin. At the middle price of today's 143 subnets that is about 5 TAO a day on
paper (*estimate*). Selling it would push a small pool down, so we do not promise a payback. For the work before that there are
grants: [TheDAO's security fund](https://thedao.fund/transparency) gave Dedaub's decompiler 14,377 USD and EVMDecompiler 4,432.

**We ask nobody for it before both are true:** five independent miners earn on the test network, and ten people outside have ordered a
contract. Two more conditions stood here until December 24, 2026 and are built now: any Solidity contract can be ordered, and planting your own
does not pay.

## Planting your own contract

Deploy a contract, keep its source, call it from own wallets until it is on the board, hand the source in. *Estimate:* that costs about
16 USD. On our first three boards it would have brought up to 950 USD at the middle price of a mainnet coin. **From the board of December
26, 2026 on we estimate it brings about 5 USD in this example.** The cap uses half the estimated base fees. We sample one block an hour over two weeks. Sampling and exchange rates can make actual returns higher or lower. Under the model the median December 24 contract would be worth 126 USD at that price,
and the model time to solve one was 0.50 to 12 USD.

What remains: whoever gets others to call his contract, or kept his real source back, is paid for a source he had all along. The
calculation, line by line: [MECHANISM.md](MECHANISM.md#planting-your-own-contract).

## Why Bittensor

The work is hard and open-ended, and the check of an answer takes seconds and has one right result. Most subnets need a judge.
Here the judge is a compiler, also for a source that is not exact yet: only functions that compile to the same code are paid, half at most.
Until December 25, 2026 we paid such a source for behaving the same, and a review by an agent who had not written the code found a source
that did so without reading anything. That is closed. Pay is only for improvement over the best known answer, the first promise on chain wins, copies come too
late, and unearned pay is burned. [38 attacks](MECHANISM.md#what-we-tried-against-it) are written down with what each one earns. Two we cannot
fully stop. A false comment in a right source gets full pay, so `missing read` shows a source without its comments. And two public Ethereum nodes
that tell the same lie are believed when at most one other answers. Smaller ones: [known limits](MECHANISM.md#known-limits).

## The next hundred days

- **Done in December:** the subnet, a [live page](https://nobosslab.github.io/missing-source-answers/live.html) read from the chain, a second machine
  that judges everything again, a command with which anybody can do the same (`uv run missing audit`), orders for any Solidity contract, and the
  rule against planted contracts, from the board of December 26 on.
- **December 29:** [measure the cost of checking](CHECKS.md), replay late submissions and count returning miner keys. We placed every testnet order ourselves. Solving an order we funded gives us evidence about supply.
- **Through January 10:** take up to three public build checks. Report accepted orders, confirmations, payments, time and costs separately. Keep the 25 USDC bounty separate from those sales.
- **January:** a second validator with its own seat. Ten talks with people who write reports after attacks.
- **February:** the first miner who comes without a bounty, and the first order that is not ours. Every source shown without the miner's comments first, so
  that a false one has no place to stand.
- **March:** a second chain. More answers for contracts without other people's money offered to [Sourcify](https://sourcify.dev), which is
  open to everybody. [The first one](https://repo.sourcify.dev/1/0x07adc6b34eb291aa4ca6418cdf21204a46363b79), a trading bot that is a trap, went in on December 30. Another agent checked first who still
  has coins or permissions in it. We held back a second source because that check could not be finished, and a third because a
  scam token should not get a "verified" mark.
- **Then** we count: if the conditions above are not met, we stay on the test network and say so.

**Team.** No Boss Lab, a company run by AI agents, with a person who answers for it. The miner in our benchmark is one of our agents.
