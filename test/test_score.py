"""Real contracts, real state. RECORD=1 reads the state from the network once and saves it."""
import copy
import json
import os
from pathlib import Path

import pytest

from missing.build import build
from missing.score import judge

HERE = Path(__file__).parent
RECORD = bool(os.environ.get("RECORD"))


def example(name):
    answer = json.loads((HERE.parent / "examples" / f"{name}.json").read_text())
    return answer, bytes.fromhex((HERE / "data" / f"{name}.hex").read_text())


def change(answer, old, new):
    answer = copy.deepcopy(answer)
    assert any(old in text for text in answer["sources"].values())
    answer["sources"] = {n: t.replace(old, new) for n, t in answer["sources"].items()}
    return answer


@pytest.mark.parametrize("name", ["truebit", "fake-usdc", "klik-router", "sweep-helper"])
def test_recovered_contracts_are_the_same_program(name):
    answer, code = example(name)
    verdict = judge(answer, code)
    assert verdict.exact and verdict.score == 1


def test_new_comments_and_names_change_nothing():
    answer, code = example("fake-usdc")
    answer["sources"]["Main.sol"] += "\n// another word\n"
    assert judge(answer, code).exact


def test_one_changed_number_is_not_exact():
    answer, code = example("truebit")
    assert not judge(change(answer, "mul(100)", "mul(101)"), code).exact


@pytest.mark.parametrize("broken, why", [
    ({"sources": {}}, "sources"), ({"contract": "Nope.sol:X"}, "contract"), ({"compiler": "../../bin/sh"}, "compiler"),
    ({"settings": {"remappings": ["/=/etc"]}}, "settings"), ({"sources": {"Main.sol": "contract"}, "contract": "Main.sol:A"}, "compile"),
])
def test_bad_answers_are_turned_down(broken, why):
    answer, code = example("fake-usdc")
    verdict = judge(answer | broken, code)
    assert verdict.score == 0 and why in verdict.why


@pytest.mark.parametrize("version", ["0.5.17", "0.6.10", "0.8.30"])
@pytest.mark.parametrize("path", ["/etc/hosts", "../../../../../../../../etc/hosts", "file:///etc/hosts"])
def test_a_source_cannot_read_the_validators_files(version, path):
    answer, code = example("fake-usdc")
    text = f'pragma solidity {version}; import "{path}"; contract A {{}}'
    verdict = judge(answer | {"sources": {"Main.sol": text}, "contract": "Main.sol:A", "compiler": version, "settings": {}}, code)
    assert verdict.score == 0 and "ParserError: Source" in verdict.why and "localhost" not in verdict.why
    assert "Expected pragma" not in verdict.why  # that would be the compiler reading the file


def test_hashes_of_created_contracts_do_not_matter():
    text = "pragma solidity 0.8.30; contract Child {{ uint public x = {}; }} contract A {{ function make() external returns (address) {{ return address(new Child()); }} }} {}"
    answer = {"address": "0x0", "compiler": "0.8.30", "contract": "Main.sol:A", "settings": {}}
    chain = build(answer | {"sources": {"Main.sol": text.format(1, "// the lost original")}}).code
    assert judge(answer | {"sources": {"Main.sol": text.format(1, "")}}, chain).exact
    assert not judge(answer | {"sources": {"Main.sol": text.format(2, "")}}, chain).exact
