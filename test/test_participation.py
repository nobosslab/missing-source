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
