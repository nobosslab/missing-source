"""Real contracts, real state. RECORD=1 reads the state from the network once and saves it."""
import copy
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from missing.build import Trouble, build
from missing.score import judge, judge_apart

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


def not_exact():
    """The right source compiled in another way: other bytes, so only the long check can tell what it is worth."""
    answer, code = example("klik-router")
    return answer | {"settings": answer["settings"] | {"optimizer": {"enabled": True, "runs": 1}}}, code


def test_a_check_that_takes_too_long_is_stopped_with_all_it_started(tmp_path):
    answer, code = not_exact()
    block, state = json.loads((HERE / "data" / "klik-block.json").read_text()), tmp_path / "stopped.json"
    state.write_text((HERE / "data" / "klik-state.json").read_text())
    with pytest.raises(Trouble, match="not finished after 4 seconds"):
        judge_apart(answer, code, 4, at=answer["address"], block=block, seed="", calls=[], state=state, offline=True)
    end = time.monotonic() + 10
    while (left := subprocess.run(["pgrep", "-f", str(state)], capture_output=True, text=True).stdout) and time.monotonic() < end:
        time.sleep(0.5)
    assert not left


def test_the_long_check_says_the_same_in_a_process_of_its_own(tmp_path):
    answer, code = example("fake-usdc")
    more = dict(at=answer["address"], block={"number": "0x1"}, seed="", calls=[], state=tmp_path / "state.json", offline=True)
    assert judge_apart(answer, code, 60, **more) == judge(answer, code)
    broken = change(answer, "contract", "contrakt")
    assert judge_apart(broken, code, 60, **more) == judge(broken, code)
    answer, code = not_exact()
    with pytest.raises(Trouble, match="saved state"):  # nothing is known about this block
        judge_apart(answer, code, 60, **more)
