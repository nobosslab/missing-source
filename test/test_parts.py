"""An inexact answer is paid for the functions whose compiled code is equal, and for nothing else (parts.py)."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from missing import parts
from missing.build import build
from missing.bytecode import dispatch, live_code, ops
from missing.score import COMMON, INEXACT, compare_parts, judge, paid_share

from test_score import change, example

ON, IR, OFF = {"optimizer": {"enabled": True, "runs": 200}}, {"optimizer": {"enabled": True, "runs": 200}, "viaIR": True}, {}
WAYS = [("0.8.28", ON), ("0.8.28", IR), ("0.8.28", OFF), ("0.6.12", ON), ("0.5.17", ON)]
ways = pytest.mark.parametrize("version, settings", WAYS, ids=["optimized", "viaIR", "plain", "0.6", "0.5"])


def source(body, version="0.8.28", settings=ON, **more):
    return {"address": "0x0", "compiler": version, "contract": "A.sol:A", "settings": settings,
            "sources": {"A.sol": f"pragma solidity {version}; contract A {{ {body} }}"}, **more}


def both(original, answer, version="0.8.28", settings=ON):
    """The code of the original, the built answer, and what each function came to, by name."""
    code, built = build(source(original, version, settings)).code, build(source(answer, version, settings))
    found = compare_parts(built, code)
    return code, built, {built.selectors.get(id, id).split("(")[0]: function for id, function in found.functions.items()}, found


WORK = """uint total; mapping(uint => uint) paid; event Paid(uint indexed x, uint y);
    function _work(uint x) internal returns (uint y) {
        for (uint i = 0; i < x; i++) { y += paid[i] * 3 + i; paid[i] = y ^ x; } total += y; require(y > 7, "nothing to do here"); emit Paid(x, y); }
    function _rest(uint x) internal returns (uint y) { y = paid[x] / 7; paid[x + 1] = y; require(y < 1000, "too much of it"); total = y; }"""
A = "function a(uint x) external returns (uint) { return _work(x) + 1; }"
B = "function b(uint x) external returns (uint) { return _rest(x) + 2; }"
C = "function c(uint x) external returns (uint) { require(x > 5, 'too little'); return _rest(x) * 3; }"


# ---------------------------------------------------------------- what is right is paid


@ways
def test_one_wrong_function_costs_that_function_only(version, settings):
    code, _, functions, found = both(WORK + A + B + C, WORK + A + B + C.replace("* 3", "* 5"), version, settings)
    assert [functions[name].equal for name in "abc"] == [True, True, False] and functions[""].equal
    assert functions["c"].why == "another constant" and code[functions["c"].at[0]] == 0x60  # it points at the number
    reached = parts.alone(code, list(dispatch(code)))
    ids = {signature.split("(")[0]: id for id, signature in build(source(WORK + A + B + C, version, settings)).selectors.items()}
    assert found.credit.keys() == reached[ids["a"]] | reached[ids["b"]] | reached[""]
    assert reached[ids["c"]] - found.credit.keys()


@pytest.mark.parametrize("name, wrong", [
    ("klik-router", [("weth.withdraw(weth.balanceOf(address(this)))", "weth.withdraw(params.amountOutMinimum)"), ("msg.sender == owner", "msg.sender != owner")]),
    ("truebit", [("mul(100)", "mul(101)"), ("tru.burn(amount);", "tru.burn(retirePrice);")]),
    ("fake-usdc", [("0x79cc4247", "0x79cc4248"), ("not the owner", "not the boss")]),
])
def test_a_near_miss_is_paid_and_a_better_one_more(name, wrong):
    answer, code = example(name)
    one = judge(change(answer, *wrong[0]), code)
    two = judge(change(change(answer, *wrong[0]), *wrong[1]), code)
    assert INEXACT > one.score > two.score > 0.1 and not one.exact and len(one.failed) < len(two.failed)
    assert judge(answer, code).score == 1


def test_every_function_equal_and_still_another_program_is_half():
    """As a router came out for us: every function was equal, and the compiler had laid some helpers elsewhere."""
    text = source(WORK + A + B + C)
    verdict = judge(text, build(text).code + b"\x01" * 40)  # here it is data that nothing reads
    assert not verdict.exact and not verdict.failed and verdict.score == pytest.approx(INEXACT, abs=0.005) and verdict.score <= INEXACT


@ways
def test_equal_endings_that_the_compiler_merges_or_not(version, settings):
    """`a`, `b` and `c` end alike, so the optimizer stores that once. With a wrong `c` it has less to merge."""
    end = "require(x > 3, 'no'); paid[x] = 9; total = x; }"
    text = "uint total; mapping(uint => uint) paid;" + "".join(f"function {n}(uint x) external {{ x = x {o} 5; {end}" for n, o in zip("abc", "*/+"))
    _, _, functions, _ = both(text, text.replace("x + 5; require(x > 3, 'no'); paid[x] = 9;", "x + 5; require(x > 3, 'no'); paid[x] = 8;"), version, settings)
    assert [functions[name].equal for name in "abc"] == [True, True, False]


@ways
def test_functions_that_call_themselves_are_followed(version, settings):
    text = WORK + A + """function fib(uint n) public returns (uint) { total++; if (n < 2) return n; return fib(n - 1) + fib(n - 2); }
        function even(uint n) public returns (bool) { return n == 0 || odd(n - 1); } function odd(uint n) public returns (bool) { return n != 0 && even(n - 1); }"""
    _, _, functions, _ = both(text, text.replace("+ 1; }", "+ 9; }"), version, settings)
    assert {name for name, function in functions.items() if not function.equal} == {"a"}
    _, _, functions, _ = both(text, text.replace("n != 0 &&", "n != 1 &&"), version, settings)
    assert {name for name, function in functions.items() if not function.equal} == {"even", "odd"}


def test_an_immutable_has_one_value():
    text = "uint immutable p; uint immutable q; constructor(uint x, uint y) { p = x; q = y; } function f() external view returns (uint) { return p * 7; } function g() external view returns (uint) { return q / 3; }"
    built = build(source(text))
    code = bytearray(built.code)
    for name, value in (("p", 5), ("q", 6)):
        for start, length in built.holes[name]:
            code[start : start + length] = value.to_bytes(length, "big")
    assert judge(source(text), bytes(code)).score == 1
    right = compare_parts(build(source(text.replace("p * 7", "p * 8"))), bytes(code)).functions
    assert [f.equal for id, f in right.items() if id] .count(True) == 1
    mixed = compare_parts(build(source(text.replace("return q", "return p"))), bytes(code)).functions
    assert sorted(f.why for id, f in mixed.items() if id and not f.equal) == ["the immutable p has another value than elsewhere"]


# ---------------------------------------------------------------- what is not, is not


# Harmless, and small on purpose: it knows a handful of instructions. The point is the shape: the program is data, and one loop runs it.
RUNS_DATA = """function _run() internal { bytes memory c = hex"DATA"; uint[] memory s = new uint[](64); uint p; uint i;
    while (i < c.length) { uint8 op = uint8(c[i]); i++;
        if (op >= 0x60 && op < 0x80) { uint v; for (uint n = 0x5f; n < op; n++) { v = v * 256 + uint8(c[i]); i++; } s[p++] = v; }
        else if (op == 0x01) { p--; s[p - 1] = s[p] + s[p - 1]; } else if (op == 0x02) { p--; s[p - 1] = s[p] * s[p - 1]; }
        else if (op == 0x34) { s[p++] = msg.value; } else if (op == 0x50) { p--; } else if (op == 0x00) { return; } else { revert(); } } }"""


@pytest.mark.parametrize("name", ["klik-router", "sweep-helper"])
def test_a_source_that_carries_the_bytecode_as_data_and_runs_it_earns_nothing(name):
    """Until December 26, 2026 this shape was paid: it behaves like the original, and nobody has read anything."""
    answer, code = example(name)
    body = RUNS_DATA.replace("DATA", code.hex()) + "fallback() external payable { _run(); }"
    bare = judge(source(body, answer["compiler"], answer["settings"]), code)
    assert bare.score == bare.share == 0 and bare.why.startswith("another program, but 0 of")
    tuples = "struct P { address a; address b; uint24 c; address d; uint256 e; uint256 f; uint256 g; uint160 h; }"
    names = "".join(f"function {re.sub(r'[(]{2}.*[)]{2}', '(P calldata)', signature)} external payable {{ _run(); }}" for signature in build(answer).selectors.values())
    named = judge(source(tuples + body + names, answer["compiler"], answer["settings"]), code)  # under all the names of the original
    assert named.score == 0 and named.share < 0.1 and named.why.startswith("another program")


@pytest.mark.parametrize("name", ["klik-router", "sweep-helper"])
@pytest.mark.parametrize("does", [
    "", "revert();",
    "(bool ok, bytes memory r) = address(0xE592427A0AEce92De3Edee1F18E0157C05861564).delegatecall(msg.data); if (!ok) assembly { revert(add(r, 32), mload(r)) } assembly { return(add(r, 32), mload(r)) }",
    'bytes memory c = hex"CODE"; address a; assembly { a := create(0, add(c, 32), mload(c)) } (bool ok, bytes memory r) = a.delegatecall(msg.data); require(ok); assembly { return(add(r, 32), mload(r)) }',
], ids=["empty", "reverts", "forwards", "deploys"])
def test_hollow_answers_earn_nothing(name, does):
    answer, code = example(name)
    does = does.replace("CODE", "61" + f"{len(code):04x}" + "80600a5f395ff3" + code.hex())
    verdict = judge(source(f"fallback() external payable {{ {does} }}", answer["compiler"], answer["settings"]), code)
    assert verdict.score == verdict.share == 0 and verdict.why.startswith("another program")


@ways
def test_right_names_with_nothing_behind_them_earn_nothing(version, settings):
    text = WORK + A + B + C
    code, _, functions, _ = both(text, "".join(f"function {n}(uint) external returns (uint) {{}}" for n in "abc"), version, settings)
    assert not any(functions[name].equal for name in "abc")
    verdict = judge(source("".join(f"function {n}(uint) external returns (uint) {{}}" for n in "abc"), version, settings), code)
    assert verdict.score == 0 and verdict.share < COMMON


@ways
def test_what_ends_at_once_counts_for_its_own_few_instructions(version, settings):
    """`stop` is equal because both end at once, and that is all it is worth. An empty `a` is not equal to a full one."""
    text = WORK + "function stop() external {} function no() external { revert(); }"
    code, _, functions, found = both(text + A, text + "function a(uint) external returns (uint) { revert(); }", version, settings)
    assert functions["stop"].equal and not functions["a"].equal
    assert functions["stop"].size < 40 and functions["no"].size < 40 and len(found.credit) < 0.6 * len(live_code(code))


@ways
def test_one_body_under_two_names_is_paid_once(version, settings):
    twice = WORK + A + A.replace("function a", "function b")
    code, _, functions, found = both(twice + C, twice + C.replace("* 3", "* 5"), version, settings)
    assert functions["a"].equal and functions["b"].equal
    assert len(found.credit) <= len(live_code(code)) and sum(f.size for f in functions.values() if f.equal) >= len(found.credit)


@ways
def test_bodies_under_each_others_names_earn_nothing(version, settings):
    text = WORK + A + B
    _, _, functions, _ = both(text, WORK + A.replace("function a", "function b") + B.replace("function b", "function a"), version, settings)
    assert not functions["a"].equal and not functions["b"].equal


@ways
@pytest.mark.parametrize("right, wrong", [("* 3 + i", "* 3 - i"), ("y > 7", "y > 8"), ("paid[i] = y ^ x", "paid[i] = y | x"), ("nothing to do here", "nothing to do hers"),
                                          ("emit Paid(x, y)", "emit Paid(y, x)"), ("i < x", "i <= x")])
def test_a_wrong_internal_function_behind_an_equal_outer_one_is_seen(version, settings, right, wrong):
    text = WORK + A + B
    _, _, functions, _ = both(text, text.replace(right, wrong), version, settings)
    assert not functions["a"].equal and functions["b"].equal


def test_a_function_that_stands_as_assembly_is_worth_less():
    """The compiled code is equal, but this is no source that anybody can read. The rest of the program does not dilute it."""
    raw = "function raw(uint x) external returns (uint y) { assembly { let i := 0 for {} lt(i, x) { i := add(i, 1) } { mstore(0, i) sstore(keccak256(0, 32), xor(i, x)) y := add(y, mul(i, 7)) } sstore(4, y) } }"
    code, _, functions, found = both(WORK + A + B + C + raw, WORK + A + B + C.replace("* 3", "* 5") + raw)
    assert functions["raw"].equal and functions["raw"].assembly > 0.4 and functions["b"].assembly == 0
    counted = {round(share, 3) for share in found.credit.values()}
    assert len(counted) == 2 and max(counted) == 1 and min(counted) < 0.7


def test_an_extra_function_earns_nothing_and_is_named():
    answer, code = example("klik-router")
    text = change(answer, "weth.balanceOf(address(this))", "weth.balanceOf(owner)")["sources"]["Main.sol"].rstrip()
    answer["sources"]["Main.sol"] = text[:-1] + "function rescue(address payable to) external { to.transfer(address(this).balance); } }"
    verdict = judge(answer, code)
    assert verdict.score == 0 and verdict.why == "rescue(address) is not in the original"


def test_code_nobody_reaches_earns_nothing_and_lowers_nothing():
    text = WORK + A + B + C
    code, near = build(source(text)).code, text.replace("* 3; }", "* 5; }")
    plain = judge(source(near), code)
    unused = "function _never(uint x) internal returns (uint) { return _work(x) * 77; }"
    hidden = "bool never; fallback() external { if (never) total = _rest(_work(1)); }"
    assert judge(source(near + unused), code) == plain  # the compiler drops it
    more = compare_parts(build(source(near + hidden)), code)  # reachable in the answer, but the original has no such place
    assert not more.functions[""].equal and len(more.credit) < len(compare_parts(build(source(near)), code).credit)
    data = code + bytes.fromhex("5b600101") * 50  # an original with data that look like code: its price counts them, a walk does not
    assert compare_parts(build(source(near)), data).credit.keys() == compare_parts(build(source(near)), code).credit.keys()


def test_running_the_originals_code_out_of_the_answers_own_data_earns_nothing():
    """With one line of assembly a source can jump into a constant that it stores, and there the original's code can lie, with
    its jumps moved. Every instruction is equal, but the compiler made none of them from the source."""
    version = "0.8.28"
    original = WORK + "function a(uint x) external returns (uint) { return _work(x); }"
    code, other = build(source(original, version)).code, """uint total; mapping(uint => uint) paid; bytes constant D = hex"DATA";
        function _p() internal pure returns (function(uint) internal returns (uint) g) { assembly { g := PLACE } }
        function a(uint x) external returns (uint) { return _p()(x); }
        function _d() internal pure returns (bytes memory) { return D; } fallback() external { bytes memory z = _d(); assembly { log0(add(z, 32), mload(z)) } }"""
    side = parts.Side(code)
    program, doors = ops(side.code), side.doors
    first = build(source(other.replace("DATA", "5b" * len(side.code)).replace("PLACE", "0x1234"), version))
    base = first.code.index(b"\x5b" * len(side.code))
    moved = b"".join(bytes([op.code]) + ((int.from_bytes(op.push, "big") + base).to_bytes(2, "big") if len(op.push) == 2 and int.from_bytes(op.push, "big") in doors else op.push)
                     for op in program)
    entry, stack = side.entrance(next(iter(first.selectors)))
    calls = [i for i in sorted(parts.Pair(side, side).walk(entry, entry, tuple(None for _ in stack))[0]) if side.op[i] == 0x56 and side.push[i - 1] in doors]
    whys = set()
    for i in calls:  # one of these jumps leads to _work
        built = build(source(other.replace("DATA", moved.hex()).replace("PLACE", hex(side.push[i - 1] + base)), version))
        assert moved in built.code
        whys.add(compare_parts(built, code).functions[next(iter(first.selectors))].why)
        built.made = 1 << 30  # as if nobody had thought of it
        whys.add("equal" if compare_parts(built, code).functions[next(iter(first.selectors))].equal else "")
    assert "it runs stored data as code" in whys and "equal" in whys


def test_a_jump_that_cannot_be_followed_is_not_equal():
    """A place that was in storage: nobody can say where it leads, so not even the original is equal to itself."""
    text = WORK + A + "function() internal f; function set() external { f = go; } function go() internal { total = 7; } function g() external { f(); }"
    _, _, functions, _ = both(text, text.replace("+ 1; }", "+ 9; }"))
    assert not functions["g"].equal and functions["g"].why == "a jump that cannot be followed"


def test_other_text_or_data_behind_the_code_is_seen():
    """Before 0.8 long texts lie behind the code, and a created contract does so always. No instruction differs."""
    answer, code = example("truebit")
    built = build(change(answer, "does not match TRU order", "does not match TRU offer"))
    assert {f.why for f in compare_parts(built, code).functions.values() if not f.equal} == {"other stored data"}
    child = "function make() external returns (address) { return address(new Child()); }" + WORK + A
    make = lambda n, a=child: source(a) | {"sources": {"A.sol": f"pragma solidity 0.8.28; contract Child {{ uint public x = {n}; }} contract A {{ {a} }}"}}  # noqa: E731
    code = build(make(1)).code
    for n, equal in ((1, True), (2, False)):
        found = compare_parts(build(make(n, child.replace("+ 1; }", "+ 9; }"))), code)
        assert [f.equal for id, f in found.functions.items() if id].count(True) == equal


# ---------------------------------------------------------------- the same number for everybody


def test_it_ends_and_says_so(monkeypatch):
    answer, code = example("truebit")
    near = change(answer, "mul(100)", "mul(101)")
    monkeypatch.setattr(parts, "LIMIT", 400)
    found = compare_parts(build(near), code)
    assert "too long to follow" in {f.why for f in found.functions.values()} and any(f.equal for f in found.functions.values())


def test_the_same_number_in_every_process():
    """Python orders sets differently in each process. The verdict must not depend on that."""
    program = "import sys; sys.path[:0] = [sys.argv[1]]; from test_score import change, example; from missing.score import judge; " \
              "a, c = example('truebit'); print(judge(change(a, 'tru.burn(amount);', 'tru.burn(retirePrice);'), c))"
    said = {subprocess.run([sys.executable, "-c", program, str(Path(__file__).parent)], capture_output=True, text=True, check=True, cwd=Path(__file__).parent.parent,
                           env={**os.environ, "PYTHONHASHSEED": seed}).stdout for seed in ("1", "2", "3")}
    assert len(said) == 1 and "score=0.4" in said.pop()


def test_the_first_quarter_is_not_paid():
    assert [round(paid_share(share), 4) for share in (0, 0.1, 0.25, 0.4, 0.625, 1)] == [0, 0, 0, 0.2, 0.5, 1]


@pytest.mark.parametrize("name", ["truebit", "fake-usdc", "klik-router", "sweep-helper"])
def test_every_function_of_a_real_contract_can_be_followed(name):
    _, code = example(name)
    ids = list(dispatch(code))
    found = parts.alone(code, ids)
    assert found.keys() == {"", *ids} and len(set().union(*found.values())) > 0.99 * len(live_code(code))
