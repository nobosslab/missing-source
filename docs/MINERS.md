# Who submitted work on testnet 763?

**14 miner keys submitted 59 answers by December 28, 2026, after we excluded Lab’s six declared keys.** A miner can hold several keys. All 59 entries were for six orders we placed for [Elgora 19](https://elgora.ai/bounties/19). We put 25 USDC in escrow. Each of two keys solved three orders. The validator skipped the other 53 submissions once a full score stood. We have no grade for those 53.

The first place to look as a miner is [the score check](https://nobosslab.com/missing-source/#status). Try order 1. In this sample, the first answer to earn a full score was promised in block [8,740,703](https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/8740703). No later answer could improve it. A full score does not guarantee a payment. Elgora has its own rules and ten places, all taken on December 28.

## Would a lookup have helped?

[Replay each promise](https://nobosslab.com/missing-source/#replay) against the two earlier reports. At commitment time 36 of 53 skips could have drawn a warning. For six more the reports disagreed. An hour before commitment the count falls to 28 warnings. The six submissions that earned full scores were never flagged in any of the three runs. We added the lookup after those promises. A warning at submission time may come too late to save any work.

[Repeat the calculation](CHECKS.md#repeat-the-lookup) without a wallet. [Count later submissions](CHECKS.md#did-anyone-come-back) separately. We show a new grade on an ordinary board only when there was no prior order for that address.

## What one miner told us

[The author of issue 15](https://github.com/nobosslab/missing-source/issues/15) reported matching all six programs for the bounty. They also described having to read our code to learn the file format, pointing at the wrong wallet folder and worrying that a new submission would lose the place of an earlier one.

[Our December 26 changes](https://github.com/nobosslab/missing-source/commit/fff7a82fa6f96cb4e6d2494468766bda6de447b2) added a starter file with `missing init` and a preflight check with `missing doctor`. [The miner’s reply](https://github.com/nobosslab/missing-source/issues/15#issuecomment-8086705532) singled out two things that helped. The check now says how many bytes counted. The instructions say when a resubmission preserves the block of an earlier promise.

There are three different results here.

- **Local check.** A miner can reproduce all six programs and check them locally. We take the six matches above from that miner’s own report.
- **Subnet score.** The validator rewarded the first full score for each order. It skipped later answers, so this sample cannot tell us whether they also matched. We do not associate the GitHub author with a particular key.
- **Bounty.** The [rules explained in the same thread](https://github.com/nobosslab/missing-source/issues/15#issuecomment-8099896154) count the earliest qualifying promises among eligible entries. [The miner confirmed](https://github.com/nobosslab/missing-source/issues/15#issuecomment-8100050249) they would leave the submission in place. A local match or a subnet score alone cannot establish a prize.

Our December 28 [score lookup](https://nobosslab.com/missing-source/#status) addresses an earlier decision in this process. Before spending time or test coins, check whether a full score already stands. If the reports are missing, stale or disagree, the current result is unknown.

## From test coins to submissions

At testnet block 8,761,395, **14 of 16 wallets that received public grants held seats**. Mining keys linked to 12 of these wallets submitted **54 of the 59 answers**. Two wallets accounted for all six full scores. The other five answers came from keys outside this sample of grants. We count public receipts only. The sequence of a grant and a registration cannot establish how the seat was paid for.

We checked 16 transfers of 0.03 test TAO each. That is 0.48 test TAO with no cash value. We split them at the block of the last submission that earned full marks.

| Transfer block | Recipients | Held a seat | Submitted | Answers | Recipients with a full score |
|---|---:|---:|---:|---:|---:|
| Through 8,740,978 | 8 | 8 | 6 | 29 | 2 |
| After 8,740,978 | 8 | 6 | 6 | 25 | 0 |
| **Total** | **16** | **14** | **12** | **54** | **2** |

The last promise to earn a full score was in [block 8,740,978](https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/8740978), December 25 at 21:59:24 UTC. The six submitters in the second row sent **25 answers** that the subnet skipped. They may have started before anyone saw a result. An Elgora entry can have a reason to submit even after a subnet score is final. Check [both reports](https://nobosslab.com/missing-source/#status) before deciding whether to spend time or coins.

### Repeat the grant check

```sh
uv run python script/participation.py --grants
```

This includes the commitment check below. It reads public testnet records and prints counts. No wallet or miner file host is needed. The [script](../script/participation.py) lists the block and transaction index of each grant we confirmed in a [public test coin request](https://github.com/nobosslab/missing-source/issues?q=is%3Aissue%20is%3Aclosed%20%22Test%20coins%22%20in%3Atitle). Examples include [the first transfer](https://github.com/nobosslab/missing-source/issues/1#issuecomment-8076343611) and [the corrected receipt](https://github.com/nobosslab/missing-source/issues/17#issuecomment-8096623823). The sample excludes private requests.

We check a successful transfer from a Lab funding key, then look for seats on subnet 763 at block 8,761,395. A funding key is a coldkey. Each seat has a mining key called a hotkey. All 14 matching seats had a registration after the relevant grant. We check the registration event and count the recipient once if any of its seated keys submitted an answer. Missing seats at that block tell us nothing about earlier attempts. A wallet can have more than one key. A person can run several wallets.

### A registration price can move

At the block **before** each of those 14 registrations the quoted burn ranged from 0.0005 to 0.002250399 test TAO. The actual transaction fees ranged from 0.001084617 to 0.001089641 test TAO. The reported ranges use 1,000,000,000 rao per test TAO. The previous block gives a price someone could have read. The final charge can differ.

Our old setup estimate used 0.0017 test TAO for a seat including its fee. [Check before joining](../README.md#mine) with `missing doctor`. It reads the burn from a finalized block, allows 0.0012 for the registration fee and budgets another 0.0144 for one promise. With an existing seat it omits the registration costs. If the burn is unavailable for a new seat, it reports an unknown estimate and exits with a nonzero status.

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

## How many keys tried each order?

All 59 outside submissions had different combinations of mining key and order. The six orders drew 14, 12, 9, 9, 10 and 5 keys respectively. Five keys submitted on all six orders. A miner can use several keys, reuse prior work or share results. A submitted answer tells us neither the cost of producing it nor whether the work began after the order arrived.

After the report check above, run this from the repository root to reproduce the counts for [the price estimates](PITCH.md#the-price-per-contract).

```sh
python3 - <<'PY'
from collections import Counter
import json
from pathlib import Path
sample = json.loads(Path("web/miners.json").read_text())
pairs = [(entry["hotkey"], answer["address"])
         for entry in sample["commitments"] for answer in entry["submissions"]]
assert len(pairs) == len(set(pairs)) == 59
per_order = Counter(address for _, address in pairs)
per_key = Counter(key for key, _ in pairs)
assert set(per_order) == set(sample["orders"])
print("Keys per order", [per_order[a] for a in sample["orders"]])
print("Keys on every order", sum(n == len(per_order) for n in per_key.values()))
PY
```

## What still checks out independently?

At finalized testnet block 8,761,930 we matched **39 of 39 commitments** to the channel at their stated blocks. This checks who posted each list digest. To repeat the extra step of checking the contents of those lists, use the following command. It contacts each public file host, which can see your IP address.

```sh
uv run python script/participation.py --lists
```

We retrieved **38 lists covering 58 submissions by 13 keys**. We checked their digests, the miner key in each list and the address and digest of each reported answer. The host for block 8,753,157 did not resolve from our worker on two attempts. Its commitment was on chain. We cannot currently repeat the link between that commitment and the 59th submission on our machines. The script exits with code 2 if a list cannot be verified. No missing list is counted as a match.

The list check reads no source files. For verifying files, compiling answers and repeating grades, see [the audit](../README.md#check-it-yourself). That check can also report work that cannot be repeated.
