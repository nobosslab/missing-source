"""Recount testnet 763 submissions through block 8,761,395. No keys, registration or payments.

    uv run python script/participation.py           # two public Lab reports and the frozen list of keys
    uv run python script/participation.py --chain   # also check historical commitments and block hashes
    uv run python script/participation.py --lists   # includes --chain, contacts miners for public lists only

The last option reveals your IP address to the file hosts. No source file is downloaded or compiled.
Use missing audit for independent grading. The declaration of which keys we run is ours.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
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


async def verify(chain, trace, lists):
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


async def online(trace, lists):
    import bittensor as bt
    async with bt.Subtensor("test") as chain:
        return await verify(chain, trace, lists)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", help="URL or local directory with verdicts/one.json and verdicts/two.json")
    parser.add_argument("--chain", action="store_true", help="verify the commitment records on the Bittensor test network")
    parser.add_argument("--lists", action="store_true", help="also read public lists from miners. Their servers can see your IP")
    args = parser.parse_args()
    trace = json.loads(TRACE.read_text())
    try:
        counts = summary(indexes(trace, args.published))
        print(f"Two Lab reports, through {trace['throughBlock']:,}. Excluded our {len(trace['labKeys'])} declared keys.")
        print(json.dumps(counts, indent=2))
        if args.chain or args.lists:
            if asyncio.run(online(trace, args.lists)):
                raise SystemExit(2)
        else:
            print("No chain or miner request. Use --chain to check the commitments.")
    except ValueError as e:
        raise SystemExit(f"Could not verify: {e}") from None


if __name__ == "__main__":
    main()
