# Who submitted work on testnet 763?

**14 miner keys submitted 59 answers by December 28, 2026, after we excluded Lab’s six declared keys.** A miner can hold several keys. All 59 entries were for six orders we placed for [Elgora 19](https://elgora.ai/bounties/19). We put 25 USDC in escrow. Each of two keys solved three orders. The validator skipped the other 53 submissions once a full score stood. We have no grade for those 53.

The first place to look as a miner is [the score check](https://nobosslab.com/missing-source/#status). Try order 1. In this sample, the first answer to earn a full score was promised in block [8,740,703](https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/8740703). No later answer could improve it. A full score does not guarantee a payment. Elgora has its own rules and ten places, all taken on December 28.

## What one miner told us

[The author of issue 15](https://github.com/nobosslab/missing-source/issues/15) reported matching all six programs for the bounty. They also described having to read our code to learn the file format, pointing at the wrong wallet folder and worrying that a new submission would lose the place of an earlier one.

[Our December 26 changes](https://github.com/nobosslab/missing-source/commit/fff7a82fa6f96cb4e6d2494468766bda6de447b2) added a starter file with `missing init` and a preflight check with `missing doctor`. [The miner’s reply](https://github.com/nobosslab/missing-source/issues/15#issuecomment-8086705532) singled out two things that helped. The check now says how many bytes counted. The instructions say when a resubmission preserves the block of an earlier promise.

There are three different results here.

- **Local check.** A miner can reproduce all six programs and check them locally. We take the six matches above from that miner’s own report.
- **Subnet score.** The validator rewarded the first full score for each order. It skipped later answers, so this sample cannot tell us whether they also matched. We do not associate the GitHub author with a particular key.
- **Bounty.** The [rules explained in the same thread](https://github.com/nobosslab/missing-source/issues/15#issuecomment-8099896154) count the earliest qualifying promises among eligible entries. [The miner confirmed](https://github.com/nobosslab/missing-source/issues/15#issuecomment-8100050249) they would leave the submission in place. A local match or a subnet score alone cannot establish a prize.

Our December 28 [score lookup](https://nobosslab.com/missing-source/#status) addresses an earlier decision in this process. Before spending time or test coins, check whether a full score already stands. If the reports are missing, stale or disagree, the current result is unknown.

## Repeat the count

In a checkout with [uv](https://docs.astral.sh/uv/), run the first command for the same count as the website. The second additionally checks the commitment channel on the Bittensor test network at each block. Neither command needs a wallet or contacts a miner's server.

```sh
uv run python script/participation.py
uv run python script/participation.py --chain
```

[The sample](../web/miners.json) fixes the cutoff at block 8,761,395. We used the [validator](https://nobosslab.github.io/missing-source-answers/verdicts/one.json) round of 18:01:26 UTC and the [second Lab machine](https://nobosslab.github.io/missing-source-answers/verdicts/two.json) round of 18:00:10 UTC. They agreed after joining submissions by block, miner key and answer digest. We excluded the six keys we declared, our validator and five miners. That leaves 14 keys with 39 commitments and 59 distinct answer digests. One commitment can cover several new answers.

The count depends on our declaration of which keys we run. The two reports are ours. Their agreement cannot prove independence, customer demand, or how many people took part. The script checks the historical sample against the reports as they stand now. Missing submissions, altered outcomes and discrepancies between the two machines fail the check. Later commitments fall outside it. Use `--published DIR` with local copies in `DIR/verdicts/` to repeat the report comparison offline after setup.

| Order | Outside submissions | First promise with a full score | Skipped as already solved |
|---|---:|---:|---:|
| 1 | 14 | 8,740,703 | 13 |
| 2 | 12 | 8,740,736 | 11 |
| 3 | 9 | 8,740,746 | 8 |
| 4 | 9 | 8,740,772 | 8 |
| 5 | 10 | 8,740,703 | 9 |
| 6 | 5 | 8,740,978 | 4 |
| **Total** | **59** | **6 full scores** | **53** |

## What still checks out independently?

At finalized testnet block 8,761,930 we matched **39 of 39 commitments** to the channel at their stated blocks. This checks who posted each list digest. To repeat the extra step of checking the contents of those lists, use the following command. It contacts each public file host, which can see your IP address.

```sh
uv run python script/participation.py --lists
```

We retrieved **38 lists covering 58 submissions by 13 keys**. We checked their digests, the miner key in each list and the address and digest of each reported answer. The host for block 8,753,157 did not resolve from our worker on two attempts. Its commitment was on chain. We cannot currently repeat the link between that commitment and the 59th submission on our machines. The script exits with code 2 if a list cannot be verified. No missing list is counted as a match.

The list check reads no source files. For verifying files, compiling answers and repeating grades, see [the audit](../README.md#check-it-yourself). That check can also report work that cannot be repeated.
