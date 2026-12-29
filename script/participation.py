"""Recount testnet 763 submissions through block 8,761,395. No keys, registration or payments.

    uv run python script/participation.py           # two public Lab reports and the frozen list of keys
    uv run python script/participation.py --chain   # also check historical commitments and block hashes
    uv run python script/participation.py --times   # include --chain, check block times used in the replay
    uv run python script/participation.py --grants  # include --chain, check public test grants and seats
    uv run python script/participation.py --lists   # includes --chain, contacts miners for public lists only

The last option reveals your IP address to the file hosts. No source file is downloaded or compiled.
Use missing audit for independent grading. The declaration of which keys we run is ours.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from missing import results, wire

TRACE = Path(__file__).resolve().parents[1] / "web" / "miners.json"


def indexes(trace, where):
    def report(machine):
        rows, _ = results.report(where, "test", 763, machine, named=True)
        index = {}
        for v in rows:
            if v["block"] > trace["throughBlock"] or v["hotkey"] in trace["labKeys"]:
                continue
            key = v["block"], v["hotkey"], v["digest"]
            if key in index:
                raise ValueError("duplicate report row")
            index[key] = (v["contract"], v["score"], v["exact"], v["why"] if v["score"] is None else None,
                          v["points"], v["share"])
        return index

    if trace["network"] != "test" or trace["netuid"] != 763 or trace["throughBlock"] != 8761395:
        raise ValueError("wrong network or cutoff")
    if len(trace["labKeys"]) != 6 or len(set(trace["orders"])) != 6:
        raise ValueError("unexpected key list or order list")
    a, b = report("one"), report("two")
    if a != b:
        raise ValueError("different submissions or grades in the two reports")
    entries, lists = {}, set()
    for c in trace["commitments"]:
        k = c["block"], c["hotkey"]
        if k in lists or not c["submissions"]:
            raise ValueError("duplicate or empty commitment")
        lists.add(k)
        for row in c["submissions"]:
            key = (*k, row["digest"])
            if key in entries or row["address"] not in trace["orders"]:
                raise ValueError("duplicate or unexpected submission")
            entries[key] = row["address"]
    if {key: value[0] for key, value in a.items()} != entries:
        raise ValueError("the records and the December 28 sample differ")
    for c in trace["commitments"]:
        for row in c["submissions"]:
            _, score, exact, why, _, _ = a[c["block"], c["hotkey"], row["digest"]]
            if ((row["outcome"] == "full" and score == 1 and exact) or
                    (row["outcome"] == "skipped" and score is None and why == "not judged, solved before")):
                continue
            raise ValueError("the outcome and the December 28 sample differ")
    return a


def summary(rows):
    full = {k: v for k, v in rows.items() if v[1] == 1 and v[2]}
    skipped = sum(score is None and reason == "not judged, solved before" for _, score, _, reason, _, _ in rows.values())
    return dict(keys=len({k[1] for k in rows}), commitments=len({k[:2] for k in rows}),
                submissions=len(rows), distinct_digests=len({k[2] for k in rows}), full_scores=len(full),
                scoring_keys=len({k[1] for k in full}), contracts_solved=len({v[0] for v in full.values()}),
                skipped_as_solved=skipped)


async def check_time(chain, number, times):
    stamp = await wire.patient(lambda: chain.timestamp(number))
    expected = times.get(str(number))
    if not expected or stamp.tzinfo is None or stamp != datetime.fromisoformat(expected):
        raise ValueError(f"replay time does not match at {number}")


async def verify(chain, trace, lists, times=None):
    """Match the channel state at the stated block and find the miner key and digest in the block."""
    head = await chain.finalized_block()
    successes, downloads, matched, missing = 0, 0, 0, 0
    confirmed_keys, listed_keys = set(), set()
    for c in trace["commitments"]:
        number, miner = c["block"], c["hotkey"]

        async def lookup():
            return await chain.identity.channel_commitment(netuid=763, hotkey_ss58=miner, block=number, **wire.CHANNEL)

        if not 0 < number <= head:
            raise ValueError("block is not final")
        commit = await wire.patient(lookup)
        note = wire.Note.parse(commit.data) if commit and commit.block == number else None
        if not note or note.digest != c["listDigest"]:
            raise ValueError(f"no matching commitment on subnet 763 at {number}")
        block_hash, transactions = await wire.raw_block(chain, number)
        if c["blockHash"] != block_hash or not wire.promised_in(transactions, miner, note.digest):
            raise ValueError(f"chain record does not match at {number}")
        if times is not None:
            await check_time(chain, number, times)
        successes += 1
        confirmed_keys.add(miner)
        if not lists:
            continue
        try:
            raw = wire.fetch(note.base, note.digest)
        except wire.Unreachable:
            print(f"List at {number} unavailable or digest not verified. Cannot repeat this part.")
            missing += 1
            continue
        entries, _ = wire.read_list(raw, miner)
        required = Counter((s["address"], s["digest"]) for s in c["submissions"])
        if required - Counter(entries):
            raise ValueError(f"the list at {number} lacks a reported answer")
        matched += sum(required.values())
        downloads += 1
        listed_keys.add(miner)
    print(f"Final block {head}. Matched {successes} commitments by {len(confirmed_keys)} keys.")
    if lists:
        print(f"Read {downloads} lists covering {matched} submissions by {len(listed_keys)} keys. Missing lists: {missing}.")
    return missing


# (block, extrinsic index) for the public 0.03 test TAO receipts in December.
# The list excludes private requests. Report counts only, without names or a key directory.
RECEIPTS = (
    (8740688, 6), (8740706, 6), (8740724, 6), (8740727, 6), (8740745, 7), (8740763, 7),
    (8740902, 6), (8740965, 6), (8741028, 6), (8741031, 6), (8741198, 7), (8741231, 7),
    (8741968, 6), (8742874, 6), (8746180, 6), (8747514, 6),
)


def counts_by_recipient(rows, seats, transfers, through):
    """Match the funding keys of seats at the sample block. Several seats can share a funding key."""
    full = [b for (b, _, _), v in rows.items() if v[1] == 1 and v[2]]
    if not full or any(h not in seats or not 0 < seats[h].block_at_registration <= b <= through
                       for b, h, _ in rows):
        raise ValueError("the seat history cannot explain these promises")
    for seat in seats.values():
        if seat.coldkey in transfers and not transfers[seat.coldkey] < seat.block_at_registration <= through:
            raise ValueError("registration outside the interval after the transfer and through the cutoff")

    def cohort(wallets):
        seated = {n.coldkey for n in seats.values()} & wallets
        received = [(seats[h].coldkey, v[1]) for (_, h, _), v in rows.items() if seats[h].coldkey in seated]
        scored = [c for c, score in received if score == 1]
        return dict(recipients=len(wallets), with_seat=len(seated), submitted=len({c for c, _ in received}),
                    answers=len(received), earned_full_score=len(set(scored)), full_scores=len(scored))

    after = {c for c, b in transfers.items() if b > max(full)}
    return dict(last_full_score_promise=max(full), all=cohort(set(transfers)),
                through_that_promise=cohort(set(transfers) - after), after_that_promise=cohort(after))


async def grants(chain, trace, rows):
    """Check receipt events, registration times and actual seat fees. No external file hosts."""
    import bittensor as bt
    cutoff = trace["throughBlock"]
    if cutoff > await chain.finalized_block():
        raise ValueError("the sample block is not final")
    graph = await wire.patient(lambda: chain.subnets.metagraph(763, block=cutoff))
    seats = {n.hotkey: n for n in graph.neurons}
    if len(seats) != len(graph.neurons) or not set(trace["labKeys"]) <= set(seats):
        raise ValueError("duplicate or absent seats")
    ours = {seats[h].coldkey for h in trace["labKeys"]}
    if any(n.coldkey in ours for h, n in seats.items() if h not in trace["labKeys"]):
        raise ValueError("another seat has a Lab funding key")

    async def events(block):
        return await wire.patient(lambda: chain.query(bt.storage.System.Events, block=block))

    transfers, senders = {}, set()
    for block, index in RECEIPTS:
        if not 0 < block <= cutoff:
            raise ValueError("grant outside sample")
        tx = [e for e in await events(block) if e["extrinsic_idx"] == index]
        amounts = [e["attributes"] for e in tx if e["module_id"] == "Balances" and e["event_id"] == "Transfer"
                   and e["attributes"]["from"] in ours and e["attributes"]["amount"] == 30_000_000]
        if len(amounts) != 1 or not any(e["module_id"] == "System" and e["event_id"] == "ExtrinsicSuccess" for e in tx):
            raise ValueError(f"unconfirmed grant at {block}-{index}")
        recipient = amounts[0]["to"]
        if not recipient or recipient in transfers or recipient in ours:
            raise ValueError("duplicate, missing or Lab recipient")
        senders.add(amounts[0]["from"])
        transfers[recipient] = block
    if len(senders) != 1:
        raise ValueError("unexpected grant sender count")

    report = counts_by_recipient(rows, seats, transfers, cutoff)
    fees, burns = [], []
    for n in seats.values():
        if n.coldkey not in transfers:
            continue
        block = n.block_at_registration
        history = await events(block)
        registered = [e for e in history if e["module_id"] == "SubtensorModule" and e["event_id"] == "NeuronRegistered"
                      and e["attributes"] == (763, n.uid, n.hotkey)]
        if len(registered) != 1:
            raise ValueError(f"registration not found in block {block}")
        tx = registered[0]["extrinsic_idx"]
        costs = [e["attributes"]["actual_fee"] for e in history if e["extrinsic_idx"] == tx
                 and e["module_id"] == "TransactionPayment" and e["event_id"] == "TransactionFeePaid"
                 and e["attributes"]["who"] == n.coldkey]
        if len(costs) != 1:
            raise ValueError(f"registration fee missing at {block}")
        fees.append(costs[0])
        burn = await wire.patient(lambda: chain.query(bt.storage.SubtensorModule.Burn, [763], block=block - 1))
        if type(burn) is not int or burn < 0:
            raise ValueError(f"no burn quote before {block}")
        burns.append(burn)
    if fees:
        report.update(registrations_checked=len(fees), fee_range_rao=[min(fees), max(fees)],
                      preceding_block_burn_range_rao=[min(burns), max(burns)])
    return report


async def online(trace, rows, check_grants, lists, check_times=False):
    import bittensor as bt
    async with bt.Subtensor("test") as chain:
        times = json.loads(TRACE.with_name("lookup.json").read_text())["times"] if check_times else None
        missing = await verify(chain, trace, lists, times)
        if check_times:
            cutoff = {"8762130": "2026-12-28T20:29:48Z", "8762131": "2026-12-28T20:30:00.001Z"}
            for block in cutoff:
                await check_time(chain, int(block), cutoff)
            print("Matched every commitment time and both blocks around the return cutoff.")
        if check_grants:
            print("Public transfers of 0.03 test TAO. Counts of funding keys, not people or eligibility.")
            print(json.dumps(await grants(chain, trace, rows), indent=2))
        return missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", help="URL or local directory with verdicts/one.json and verdicts/two.json")
    parser.add_argument("--chain", action="store_true", help="verify the commitment records on the Bittensor test network")
    parser.add_argument("--times", action="store_true", help="check the replay and return cutoff times. Includes --chain")
    parser.add_argument("--grants", action="store_true", help="also check public test grants and seats. Includes --chain")
    parser.add_argument("--lists", action="store_true", help="also read public lists from miners. Their servers can see your IP")
    args = parser.parse_args()
    trace = json.loads(TRACE.read_text())
    try:
        rows = indexes(trace, args.published)
        counts = summary(rows)
        print(f"Two Lab reports, through {trace['throughBlock']:,}. Excluded our {len(trace['labKeys'])} declared keys.")
        print(json.dumps(counts, indent=2))
        if args.chain or args.grants or args.lists or args.times:
            if asyncio.run(online(trace, rows, args.grants, args.lists, args.times)):
                raise SystemExit(2)
        else:
            print("No chain or miner request. Use --chain to check the commitments.")
    except ValueError as e:
        raise SystemExit(f"Could not verify: {e}") from None


if __name__ == "__main__":
    main()
