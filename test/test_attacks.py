"""The old check, for answers promised before December 26, 2026 (behaviour.py says when both can be deleted): answers that try to
be paid without the source being recovered. The state of the network at one block is kept in test/data/klik-state.json;
RECORD=1 reads it again. The attacks against the check that holds now are in test_parts.py."""
import json
import os
from pathlib import Path

import pytest

from missing.behaviour import Call, Effort
from missing.score import FREE_ASSEMBLY, INEXACT, judge, plainness

from test_score import change, example

HERE = Path(__file__).parent
STATE = HERE / "data" / "klik-state.json"
BLOCK = json.loads((HERE / "data" / "klik-block.json").read_text())
CALLS = [Call(c["caller"], bytes.fromhex(c["data"]), c["value"]) for c in json.loads((HERE / "data" / "klik-calls.json").read_text())]
COPY = "0xE592427A0AEce92De3Edee1F18E0157C05861564"


pytestmark = pytest.mark.slow
QUICK, THOROUGH = Effort(tries=20, traces=25, each=30), Effort(tries=150, traces=150, each=60)


def score(answer, code, effort=QUICK):
    return judge(answer, code, parts=False, block=BLOCK, seed="a block hash", state=STATE, offline=not os.environ.get("RECORD"),
                 calls=CALLS, effort=effort)


def fake(body, **more):
    answer, code = example("klik-router")
    text = "pragma solidity 0.8.25; contract Fake { " + body + " }"
    return {**answer, "contract": "Main.sol:Fake", "sources": {"Main.sol": text}, **more}, code


def not_exact(answer):
    """The same behaviour from other bytecode: compiled for another number of runs."""
    return answer | {"settings": answer["settings"] | {"optimizer": {"enabled": True, "runs": 1}}}


def test_the_same_behaviour_earns_up_to_half():
    answer, code = example("klik-router")
    verdict = score(not_exact(answer), code, THOROUGH)
    assert not verdict.exact and not verdict.failed
    assert 0.05 < verdict.score <= INEXACT


def test_a_changed_rule_costs_its_function():
    answer, code = example("klik-router")
    bad = score(not_exact(change(answer, "require(msg.sender == owner", "require(msg.sender != owner")), code)
    assert bad.failed == {"0xcb963728": "one succeeds, the other reverts"} and bad.score < 0.05


def test_inline_assembly_lowers_the_score():
    """Compiled code can be handed back as assembly instead of being read. The more of it, the less it earns."""
    answer, code = example("klik-router")
    plain = score(not_exact(answer), code)
    block = " ".join(f"sstore({i}, {i})" for i in range(1, 1001))
    dressed = score(not_exact(change(answer, "receive() external payable {}",
                                     f"receive() external payable {{ assembly {{ if lt(gas(), 2) {{ {block} }} }} }}")), code)
    assert plain.assembly < FREE_ASSEMBLY < 0.4 < dressed.assembly
    assert not dressed.failed and dressed.share == plain.share  # it does behave the same
    assert 0 < dressed.score == pytest.approx(plain.score * plainness(dressed.assembly), abs=1e-4)
    assert plainness(dressed.assembly) < 0.7 and plainness(1.0) == 0


def test_a_back_door_earns_nothing():
    answer, code = example("klik-router")
    text = answer["sources"]["Main.sol"].rstrip()
    assert text.endswith("}")
    answer["sources"]["Main.sol"] = text[:-1] + "function rescue(address payable to) external { to.transfer(address(this).balance); } }"
    verdict = score(answer, code)
    assert verdict.score == 0 and "rescue(address) is not in the original" in verdict.why


@pytest.mark.parametrize("body", [
    "",  # nothing at all
    "fallback() external payable {}",
    "fallback() external payable { revert(); }",
    # calls some copy of the original somewhere else
    f"fallback() external payable {{ (bool ok, bytes memory r) = address({COPY}).delegatecall(msg.data); "
    "if (!ok) assembly { revert(add(r, 32), mload(r)) } assembly { return(add(r, 32), mload(r)) } }",
])
def test_hollow_answers_earn_nothing(body):
    assert score(*fake(body)).score < 0.01


def test_the_bytecode_itself_in_a_source_earns_nothing():
    _, code = example("klik-router")
    creation = "61" + f"{len(code):04x}" + "80600a5f395ff3" + code.hex()
    body = f'fallback() external payable {{ bytes memory c = hex"{creation}"; address a; assembly {{ a := create(0, add(c, 32), mload(c)) }} ' \
           "(bool ok, bytes memory r) = a.delegatecall(msg.data); " \
           "if (!ok) assembly { revert(add(r, 32), mload(r)) } assembly { return(add(r, 32), mload(r)) } }"
    assert score(*fake(body)).score < 0.01
