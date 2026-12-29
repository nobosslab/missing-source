# Does parallel compilation beat the same queue on one worker?

Protocol locked December 29, 2026 before generating an order or compiling any target. One round only. This measures a narrow task in Missing Source, finding the right build in a supplied inventory. It cannot measure writing the missing code, independent miners, prices paid, or a customer’s willingness to wait.

## Fixtures

- 32 new local orders. For each, the input inventory contains four versions of an inert integer subtotal function written by us. Versions v0–v3 differ in a small arithmetic constant. Each can be built with or without the optimizer at 200 runs. No chain access, transactions, paid miners, real contracts, cached solutions or reserve files.
- Compiler from the same cache as the cost test, Solidity 0.8.24 soljson, SHA-256 11b054b55273ec55f6ab3f445eb0eb2c83a23fed43d10079d34ac3eabe6ed8b1. Shanghai, no metadata trailer or linked libraries. Match every byte of deployed runtime. No excluded bytes or partial credit.
- Python random.Random seeds 292601 for the shared integer price parameters, 292602 for hidden targets, 292603 for the order of the four arms within each case. With its own generator, draw one target index using randrange(8) per case, independently, in order. Index is twice the version plus one for optimized. No stratification or replacement after looking at the results. A separate process builds the targets. Workers get source and compiler settings for each guess. Only the coordinator compares the bytes. This is a fixed search with hidden answers, no claim of independent blinding.

## Four arms

- A tries complete versions from v0 up, unoptimized first. Queue 0 1 2 3 4 5 6 7.
- B tries all optimized versions from v3 down, then all unoptimized in the same order. Queue 7 5 3 1 6 4 2 0.
- Interleaved takes alternating guesses A B, skipping repeats, on one worker. First six guesses 0 7 1 5 2 3.
- Parallel tries that identical queue in pairs, on two workers. Treat each pair as one wave. Wait for both results and charge both builds even if the first wins.

The common budget is at most six builds and 12 seconds per arm and order. Stop after the first successful wave, six attempts, or the deadline. Charge work started before timeout even if late. Two warm Node processes on a two-core offline worker. No parallel runs of different arms. Rotate which node goes first. Record setup, two worker warm-ups on unrelated inputs, preparation of targets and after-test verification separately. Log source inventory and every paid or wasted guess, build CPU, elapsed time and result. Keep failures. Verify that every order has eight distinct builds in a separate audit after all scores are frozen. No test cases removed.

## Primary comparison

Parallel versus the identical queue interleaved by one worker. Report exact matches per 32, complete build counts, extra attempts on a winning wave, total compiler process CPU seconds per exact match including misses, and elapsed seconds across all 32 orders including misses. Report paired time to result on common successes, medians, faster, tied and slower cases. Include A and B in full. An elapsed-time improvement of at least 20 percent with no lost matches is worth describing as a speed result only. Report a match advantage only if it exists. Equal coverage is expected by construction absent deadlines. Compute excludes setup, coordination CPU, network, solving, writing source, hardware price and prizes.
