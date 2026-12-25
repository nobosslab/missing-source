"""The script that judges the bounty for outside miners: script/bounty.py. No network."""
import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from bittensor.keyfiles import Keypair

from missing import wire

spec = importlib.util.spec_from_file_location("bounty", Path(__file__).parent.parent / "script" / "bounty.py")
bounty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bounty)
ONE, TWO = list(bounty.CONTRACTS)[:2]
ANN, BOB = "0x" + "a1" * 20, "0x" + "b2" * 20


@pytest.fixture
def chain(monkeypatch):
    blocks: dict[int, list[bytes]] = {}

    async def raw_block(_, number):
        return "0x", blocks[number]
    monkeypatch.setattr(wire, "raw_block", raw_block)
    monkeypatch.setattr(bounty, "code_at", lambda _: b"")
    monkeypatch.setattr(bounty, "judge", lambda answer, _: SimpleNamespace(exact="right" in answer["sources"]["Main.sol"]))
    return blocks


def hand_in(folder: Path, blocks: dict, key: Keypair, steps: list[tuple[int, dict]], when: int = bounty.END - 100) -> Path:
    """A miner that promises one more answer in each block. The answers are public after it, as the miner program does it."""
    (folder / "public").mkdir(parents=True)
    (folder / "miner.txt").write_text(key.ss58_address + "\n")
    answers, before = [], None
    for block, answer in steps:
        answers.append(answer)
        listing = wire.make_list(key.ss58_address, answers, before)
        for raw in [*map(wire.pack, answers), listing]:
            (folder / "public" / f"{wire.digest(raw)}.json").write_bytes(raw)
        time = b"\x28\x05\x00\x0b" + (when * 1000).to_bytes(6, "little")
        blocks.setdefault(block, [time]).append(key.public_key + b"ms1:" + wire.digest(listing).encode() + b":https://x.org")
        before = (block, wire.digest(listing))
    (folder / "last.json").write_text(json.dumps({"block": before[0], "digest": before[1], "answers": len(answers)}))
    return folder


def answer(contract: str, text: str) -> dict:
    return {"address": contract, "sources": {"Main.sol": text}}


def look(blocks, folder, solver):
    return asyncio.run(bounty.look(blocks, folder, solver, say=lambda _: None))


ANNA, BERT = Keypair.create_from_uri("//Anna"), Keypair.create_from_uri("//Bert")
B = bounty.FIRST


def test_the_first_promise_of_an_exact_answer_counts(chain, tmp_path):
    a = look(chain, hand_in(tmp_path / "a", chain, ANNA, [(B + 5, answer(ONE, f"right // {ANN}")), (B + 9, answer(TWO, f"right // {ANN}"))]), ANN)
    b = look(chain, hand_in(tmp_path / "b", chain, BERT, [(B + 5, answer(TWO, f"right // {BOB}")), (B + 7, answer(ONE, f"right // {BOB}"))]), BOB.upper().replace("X", "x"))
    assert a == {ONE: (B + 5, 1), TWO: (B + 9, 1)} and b == {ONE: (B + 7, 1), TWO: (B + 5, 2)}
    assert bounty.count([a, b]) == [[ONE], [TWO]]
    assert bounty.count([a, {}]) == [sorted([ONE, TWO]), []]


@pytest.mark.parametrize("text", ["wrong // " + ANN, "right", "right // " + BOB])
def test_what_does_not_count(chain, tmp_path, text):
    assert look(chain, hand_in(tmp_path / "a", chain, ANNA, [(B, answer(ONE, text))]), ANN) == {}


def test_a_better_answer_counts_from_its_own_block(chain, tmp_path):
    steps = [(B + 1, answer(ONE, f"wrong // {ANN}")), (B + 8, answer(ONE, f"right // {ANN}"))]
    assert look(chain, hand_in(tmp_path / "a", chain, ANNA, steps), ANN) == {ONE: (B + 8, 1)}


def test_dates_come_from_the_chain(chain, tmp_path):
    good = answer(ONE, f"right // {ANN}")
    assert look(chain, hand_in(tmp_path / "late", chain, ANNA, [(B, good)], when=bounty.END + 1), ANN) == {}
    assert look(chain, hand_in(tmp_path / "early", chain, ANNA, [(B - 1, good)]), ANN) == {}
    liar = hand_in(tmp_path / "liar", chain, ANNA, [(B + 50, good)])
    (liar / "last.json").write_text((liar / "last.json").read_text().replace(str(B + 50), str(B)))
    chain[B] = chain[B][:1]
    assert look(chain, liar, ANN) == {}


def test_nobody_takes_another_miners_folder(chain, tmp_path):
    folder = hand_in(tmp_path / "a", chain, ANNA, [(B, answer(ONE, f"right // {ANN}"))])
    (folder / "miner.txt").write_text(BERT.ss58_address)
    with pytest.raises(ValueError):
        look(chain, folder, BOB)
