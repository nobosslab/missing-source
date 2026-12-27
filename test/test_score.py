"""Real contracts, real state. RECORD=1 reads the state from the network once and saves it."""
import copy
import json
import os
import socket
import subprocess
import time
from pathlib import Path

import pytest

from missing import build as compiling
from missing.build import Killed, Trouble, build
from missing.bytecode import dispatch, ops, solc_version, split_metadata
from missing.score import FREE_ASSEMBLY, judge, judge_apart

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
    answer |= {"sources": {"Main.sol": text}, "contract": "Main.sol:A", "compiler": version, "settings": {}}
    verdict = judge(answer, split_metadata(code)[0])  # without the note that names the right compiler
    assert verdict.score == 0 and "ParserError: Source" in verdict.why and "localhost" not in verdict.why
    assert "Expected pragma" not in verdict.why  # that would be the compiler reading the file


def transcribed(code):
    """One line of raw assembly for each instruction, as a program can write it without understanding anything. Compilers
    before 0.5 allow that. After each jump the stack must look the same to them, hence the filling."""
    takes = dict.fromkeys("ADD MUL SUB DIV EXP LT GT EQ AND KECCAK256 MSTORE SSTORE JUMPI REVERT RETURN".split(), 2) \
        | dict.fromkeys("ISZERO NOT CALLDATALOAD MLOAD SLOAD POP JUMP".split(), 1) | {"CALL": 7, "RETURNDATACOPY": 3}
    gives_none = {"MSTORE", "SSTORE", "JUMPI", "REVERT", "RETURN", "POP", "JUMP", "RETURNDATACOPY", "JUMPDEST", "STOP"}
    program, lines, height = ops(split_metadata(code)[0])[3:-1], [], 0  # the compiler adds the first three and the last itself
    places = {op.at for op in program if op.name == "JUMPDEST"}
    for op in program:
        number = int.from_bytes(op.push, "big")
        if op.push:
            lines.append(f"l{number}" if number in places and len(op.push) == 2 else hex(number))
        else:
            lines.append(f"l{op.at}:" if op.name == "JUMPDEST" else op.name.lower())
        height += 0 if op.name.startswith("SWAP") else (op.name not in gives_none) - takes.get(op.name, 0)
        if op.name in ("JUMP", "STOP", "RETURN", "REVERT"):
            lines += ["pop"] * (height - 60) + ["0"] * (60 - height)
            height = 60
    return "contract A { function() external payable { assembly {\n" + "\n".join([*lines, *["pop"] * height]) + "\n} } }"


def test_bytecode_written_down_as_assembly_earns_next_to_nothing():
    text = """contract A { mapping(address => uint) paid; address owner = msg.sender;
        function pay() external payable { require(msg.value > 1 ether); paid[msg.sender] += msg.value; }
        function take(uint n) external { require(msg.sender == owner); msg.sender.transfer(n); } }"""
    answer = {"address": "0x0", "compiler": "0.4.26", "contract": "A.sol:A", "sources": {"A.sol": text}, "settings": {}}
    code = build(answer).code
    assert judge(answer, code).score == 1
    verdict = judge(answer | {"sources": {"A.sol": transcribed(code)}}, code)
    assert verdict.exact and verdict.score < 0.02 and "2 functions are only in its assembly" in verdict.why


def test_only_the_compiler_that_the_code_names_counts():
    """So the trick above ends with 0.5: a compiler that writes its name into the code (from 0.5.9 on) knows no raw jumps."""
    answer, code = example("truebit")
    assert solc_version(code) == "0.6.10"
    verdict = judge(answer | {"compiler": "0.4.26", "sources": {"Main.sol": transcribed(code)}, "contract": "Main.sol:A"}, code)
    assert verdict.score == 0 and "compiler was solc 0.6.10" in verdict.why


def test_a_dispatcher_that_was_assembly_in_the_original_may_be_assembly():
    text = """contract A { fallback() external payable { assembly {
        switch shr(224, calldataload(0)) case 0x4fd9efc4 { sstore(0, caller()) } case 0x1b9265b8 { mstore(0, sload(0)) return(0, 32) }
        default { revert(0, 0) } } } }"""
    answer = {"address": "0x0", "compiler": "0.8.24", "contract": "A.sol:A", "sources": {"A.sol": text}, "settings": {}}
    verdict = judge(answer, build(answer).code)
    assert verdict.score == 1 and verdict.assembly > 0.5


@pytest.mark.parametrize("version, more", [("0.8.28", {}), ("0.8.28", {"viaIR": True}), ("0.6.12", {})])
def test_a_number_that_looks_like_a_function_costs_nothing(version, more):
    """Honest code with much assembly that compares four bytes, in Solidity and in the assembly."""
    text = """contract A { uint256 n; uint32 m;
        function f(uint32 x) external { if (x == 0xffffffff) n = 1; else n = x; }
        function g(uint x) external { require(uint32(x) != 0x12345678); m = uint32(x);
            assembly { sstore(9, add(x, 1)) sstore(10, mul(x, 3)) sstore(11, xor(x, 5)) sstore(12, div(x, 7)) sstore(13, add(x, 9)) } }
        function h(uint x) external { require(x > 77 && x < 1000 && x != 500 && x != 600 && x != 700 && x != 800);
            assembly { if eq(x, 0x1626ba7e) { sstore(14, x) } } } }"""
    settings = {"optimizer": {"enabled": True, "runs": 200}, **more}
    answer = {"address": "0x0", "compiler": version, "contract": "A.sol:A", "sources": {"A.sol": text}, "settings": settings}
    code = build(answer).code
    assert dispatch(code).keys() - build(answer).selectors.keys()  # they do look like functions
    verdict = judge(answer, code)
    assert verdict.assembly > FREE_ASSEMBLY and verdict.score == 1 and verdict.why == "the same program"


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


def test_a_compiler_that_the_system_stops_says_nothing_about_the_answer(tmp_path, monkeypatch):
    """Too little memory here, or limits that cannot be set. Until the evening of December 27, 2026 a right answer got 0 for the first at once."""
    answer, code = example("truebit")
    (fake := tmp_path / "solc").write_text("#!/bin/sh\nkill -9 $$\n")
    fake.chmod(0o755)
    monkeypatch.setattr(compiling, "compiler", lambda version: str(fake))
    with pytest.raises(Killed):
        judge(answer, code)

    def box():
        raise ValueError("not allowed to raise maximum limit")
    monkeypatch.setattr(compiling, "_box", box)
    with pytest.raises(Trouble) as problem:
        judge(answer, code)
    assert not isinstance(problem.value, Killed)


def test_a_check_that_takes_too_long_is_stopped_with_all_it_started(tmp_path, monkeypatch):
    """Everything that is not in the saved state is asked at a node that takes the call and never answers, so no machine is fast enough to finish."""
    silent = socket.create_server(("127.0.0.1", 0))
    monkeypatch.setenv("ETH_RPC", f"http://127.0.0.1:{silent.getsockname()[1]}")
    answer, code = not_exact()
    block, state = json.loads((HERE / "data" / "klik-block.json").read_text()), tmp_path / "stopped.json"
    state.write_text((HERE / "data" / "klik-state.json").read_text())
    with pytest.raises(Trouble, match="not finished after 4 seconds"):
        judge_apart(answer, code, 4, at=answer["address"], block=block, seed="", calls=[], state=state)
    silent.close()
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
