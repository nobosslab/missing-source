# Does parallel compilation save time?

**On 32 new local orders, two build workers took 3.40 seconds and one took 4.90 seconds for the same 21 matches.** The pair used nine extra builds and 8% more compiler CPU time. A different fixed search order on a single worker found **27 matches**. There is no evidence here that adding workers improves the number of matches or the cost per match.

## What we measured

We wrote [the protocol](../script/race/protocol.md) and recorded its fingerprint before generating any fixtures on December 29, 2026. A separate process generated a hidden target for each of 32 orders. Each target came from a toy subtotal function written by us. The inventory supplied four versions and two optimizer settings. A guess compiled one version under one setting. Only matching every byte of deployed runtime counted. We disabled metadata and audited all eight combinations after scoring. All eight were distinct on every order.

Each search had at most six guesses and 12 seconds per order. A went through versions in order. B tried the optimized settings first, starting with the last version. We then interleaved their guesses, skipping repeats, and compared the same queue one build at a time and two at a time. Both builds in a pair count and both must finish, even if the first wins.

| Search order | Exact out of 32 | Builds | Elapsed, seconds | Compiler CPU, seconds per match |
| --- | ---: | ---: | ---: | ---: |
| A on one worker | 23 | 142 | 3.976 | 0.188 |
| B on one worker | 27 | 132 | 5.022 | 0.204 |
| Interleaved on one worker | 21 | 147 | 4.902 | 0.259 |
| Same queue in pairs | 21 | 156 | 3.396 | 0.280 |

Totals include misses. The pair finished earlier on 18 of 21 shared matches and later on three. Median elapsed time among those 21 fell from 140 to 89 milliseconds. No deadline was reached. With the same six guesses and no timeouts, equal coverage follows from the design. B's result is for this inventory and seed. We have no reason to expect the same lead on another batch.

We used one machine with two CPUs and warm Solidity 0.8.24 processes. The coordinator sent the next scheduled source and settings and checked equality. Each order ran all four searches in shuffled order. Time is summed across orders. Compiler CPU measures the two Node processes during compilation and output parsing. Worker startup, preparation of targets and the final audit are separate. See [check costs](CHECKS.md#what-did-it-cost-to-check-a-prepared-file) for cold runs of the actual grader on 18 prepared files.

**This experiment measures selecting a build from a supplied inventory.** There were no outside miners, reserve answers, payments or live contracts. It cannot price writing source, measure network delays or tell us how a particular miner would fare. The [six live bounty orders](MINERS.md) are separate. The two outside keys with full scores could belong to the same person.

## Check the records

With Python 3.11 or newer, from the repository root, run

```sh
python3 script/race/report.py script/race/record
```

The [original run metadata](../script/race/record/run.json) keeps the fingerprints recorded at launch. In this public copy we omitted a final paragraph on our publication process from the protocol. The driver differs from the measured version in one line, the expected SHA-256 of that document. Replacing the value of PROTOCOL with the original value from run.json restores the measured driver byte for byte. The search, timing and scoring code are unchanged.

The [verifier](../script/race/report.py) checks the source values, hidden targets, shuffled order, every group of attempts, stopping points and elapsed cutoffs. The audit covers all 256 candidates after the 577 scored builds. It checks consistency of the saved records. For an independent check of the compiler output, rebuild from the pinned compiler.

## Repeat the experiment

Use Node 24, Python 3.11 or newer and two available CPU cores. Supply the official [compiler](https://binaries.soliditylang.org/bin/soljson-v0.8.24+commit.e11b9ed9.js) locally in an isolated environment. The driver checks its SHA-256 before use. It never needs a wallet or network access.

```sh
python3 script/race/round.py /path/to/soljson-v0.8.24+commit.e11b9ed9.js /tmp/build-round
python3 script/race/report.py /tmp/build-round
```

Use a new empty directory. Results include all guesses, the hidden target index for each order, CPU times, per-wave elapsed times, processes, seeds and post-run builds. Timing varies by machine and other load. A different result from running this again is a separate round.
