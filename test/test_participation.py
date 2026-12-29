"""Recount a frozen set of promises against later reports, then simulate matching their history."""
import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as Record

import pytest

from missing import wire

spec = importlib.util.spec_from_file_location("participation", Path(__file__).parent.parent / "script" / "participation.py")
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)


@pytest.fixture
def trace(monkeypatch):
    example = json.loads(proof.TRACE.read_text())
    example["commitments"] = [c for c in example["commitments"] if c["block"] == 8740703]
    assert len(example["commitments"]) == 1
    c = example["commitments"][0]
    c["hotkey"] = "miner"
    rows = [dict(block=c["block"], hotkey=c["hotkey"], contract=s["address"], digest=s["digest"], score=1,
                 exact=True, why="same", points=1, share=1) for s in c["submissions"]]
    rows.append(rows[0] | dict(hotkey="new", block=example["throughBlock"]+1))
    rows.append(rows[1] | dict(hotkey=next(iter(example["labKeys"]))))
    monkeypatch.setattr(proof.results, "report", lambda *_, **__: (rows,None))
    return example


def test_reports_ignore_our_keys_and_later_entries_but_not_substitutions(trace):
    counts = proof.summary(proof.indexes(trace, None))
    assert counts == dict(keys=1, commitments=1, submissions=2, distinct_digests=2, full_scores=2,
                          scoring_keys=1, contracts_solved=2, skipped_as_solved=0)
    trace["commitments"][0]["submissions"][0]["digest"] = "wrong"
    with pytest.raises(ValueError):
        proof.indexes(trace, None)


def test_changed_outcome(trace):
    trace["commitments"][0]["submissions"][0]["outcome"] = "skipped"
    with pytest.raises(ValueError, match="outcome"):
        proof.indexes(trace, None)


@pytest.mark.parametrize("problem", ["ok", "chain_only", "wrong_miner", "wrong_block", "lost", "missing", "extra", "altered"])
def test_verify(monkeypatch, trace, problem):
    c = trace["commitments"][0]
    class Chain:
        async def finalized_block(self):
            return 8761400
        async def channel_commitment(self, **args):
            assert args == dict(netuid=763, hotkey_ss58="miner", block=c["block"], **wire.CHANNEL)
            return Record(data=f"ms1:{c['listDigest']}:https://answers.example", block=c["block"])

    async def raw_block(chain, number):
        return ("wrong" if problem == "wrong_block" else c["blockHash"], [])

    def fetch(base, name):
        assert problem != "chain_only"
        if problem == "lost":
            raise wire.Unreachable("gone")
        rows = [dict(address=s["address"], sha256=s["digest"]) for s in c["submissions"]]
        if problem == "missing":
            rows.pop()
        if problem == "extra":
            rows.append(rows[0])
        if problem == "altered":
            rows[0]["sha256"] = "0"*64
        return wire.pack(dict(answers=rows, hotkey="else" if problem == "wrong_miner" else "miner"))

    chain = Chain()
    chain.identity = chain
    monkeypatch.setattr(wire, "raw_block", raw_block)
    monkeypatch.setattr(wire, "promised_in", lambda *args: True)
    monkeypatch.setattr(wire, "fetch", fetch)
    job = proof.verify(chain, trace, problem != "chain_only")
    if problem in ("wrong_miner","wrong_block","missing","altered"):
        with pytest.raises(ValueError):
            asyncio.run(job)
    else:
        assert asyncio.run(job) == int(problem=="lost")


def test_more_keys_do_not_mean_more_grant_recipients():
    seats = {hot: Record(coldkey=cold, block_at_registration=block) for hot, cold, block in (
        ("a", "wallet", 7), ("b", "wallet", 8), ("c", "late", 30), ("d", "other", 2))}
    transfers = {"wallet": 3, "late": 20, "unused": 25}
    rows = {(11, "a", "first"): ("a", 1, True), (13, "b", "also"): ("b", 1, True),
            (31, "c", "later"): ("b", None, False), (20, "d", "other"): ("a", None, False)}
    got = proof.counts_by_recipient(rows, seats, transfers, 32)
    assert got["last_full_score_promise"] == 13
    assert got["all"] == dict(recipients=3, with_seat=2, submitted=2, answers=3, earned_full_score=1, full_scores=2)
    assert got["through_that_promise"]["submitted"] == 1
    assert got["after_that_promise"] == dict(recipients=2, with_seat=1, submitted=1, answers=1, earned_full_score=0, full_scores=0)
    seats["c"].block_at_registration = 32
    with pytest.raises(ValueError, match="seat history"):
        proof.counts_by_recipient(rows, seats, transfers, 32)
    seats["c"].block_at_registration = 20
    with pytest.raises(ValueError, match="registration outside"):
        proof.counts_by_recipient(rows, seats, transfers, 32)


@pytest.mark.parametrize("problem", ["ok", "tip", "missing", "amount", "other_sender", "self", "again",
                                      "extrinsic", "reverted", "registration", "fee", "burn", "undeclared"])
def test_check_grant_receipts(monkeypatch, problem):
    import bittensor as bt
    monkeypatch.setattr(proof, "RECEIPTS", ((11, 6), (19, 1)))
    trace = dict(labKeys={"lab": "one"}, throughBlock=30)
    def event(module, name, index, info):
        return dict(module_id=module, event_id=name, extrinsic_idx=index, attributes=info)

    class Chain:
        async def finalized_block(self):
            return 29 if problem == "tip" else 31

        async def metagraph(self, netuid, block):
            assert netuid == 763 and block == 30
            return Record(neurons=[Record(hotkey="lab", coldkey="team", uid=1, block_at_registration=1),
                                   Record(hotkey="miner", coldkey="team" if problem == "undeclared" else "to",
                                          uid=2, block_at_registration=14)])

        async def query(self, field, args=None, *, block):
            if field == bt.storage.SubtensorModule.Burn:
                assert block == 13 and args == [763]
                return -1 if problem == "burn" else 500000
            assert field == bt.storage.System.Events
            if block == 14:
                return [event("SubtensorModule", "NeuronRegistered", 2,
                              (762 if problem == "registration" else 763, 2, "miner")),
                        event("TransactionPayment", "TransactionFeePaid", 3 if problem == "fee" else 2,
                              {"who": "to", "actual_fee": 1085000})]
            assert block in [11, 19]
            if problem == "missing":
                return []
            i = 6 if block == 11 else 1
            return [event("Balances", "Transfer", i + int(problem == "extrinsic"), {
                "from": "other" if problem == "other_sender" else "team",
                "amount": 30000001 if problem == "amount" else 30000000,
                "to": "team" if problem == "self" else "to" if block == 11 or problem == "again" else "unused"}),
                event("System", "ExtrinsicFailed" if problem == "reverted" else "ExtrinsicSuccess", i, {})]

    chain = Chain()
    chain.subnets = chain
    task = proof.grants(chain, trace, {(18, "miner", "digest"): ("address", 1, True)})
    if problem != "ok":
        with pytest.raises(ValueError):
            asyncio.run(task)
    else:
        got = asyncio.run(task)
        assert got["all"] == dict(recipients=2, with_seat=1, submitted=1, answers=1, earned_full_score=1, full_scores=1)
        assert got["after_that_promise"]["with_seat"] == 0
        assert got["fee_range_rao"] == [1085000, 1085000]
        assert got["preceding_block_burn_range_rao"] == [500000, 500000]


def test_replay_time_including_milliseconds():
    from datetime import datetime

    class Chain:
        async def timestamp(self, number):
            assert number == 8762131
            return datetime.fromisoformat("2026-12-28T20:30:00.001+00:00")

    asyncio.run(proof.check_time(Chain(), 8762131, {"8762131": "2026-12-28T20:30:00.001Z"}))
    for times in ({}, {"8762131": "2026-12-28T20:30:00Z"}, {"8762131": "2026-12-28T20:30:00.001"}):
        with pytest.raises(ValueError, match="replay time"):
            asyncio.run(proof.check_time(Chain(), 8762131, times))
