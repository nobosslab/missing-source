"""The view of a source for a person: what a miner could try so that a reader believes a lie. Offline; the lies are compiled
here and their own bytes stand for the chain, so every one of them is a source that would get full pay."""
import html as web
import json
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path

import pytest

from missing import cli, names, reading
from missing.build import Rejected, build
from missing.names import function_id
from missing.reading import bare, cut, read

HERE = Path(__file__).parent
WHERE = "0x" + "12" * 20
OPTIMISED = {"optimizer": {"enabled": True, "runs": 200}}


def lie(source, contract="Main.sol:A", compiler="0.8.30", **settings) -> dict:
    sources = source if isinstance(source, dict) else {"Main.sol": source}
    return {"address": WHERE, "compiler": compiler, "contract": contract, "settings": settings, "sources": sources}


def shown(source, *more, book=None, **about):
    answer = lie(source, *more, **about)
    return read(answer, build(answer).code, book)


def marks(view, word: str) -> list[str]:
    """How each place is marked where this name or text stands."""
    return [t.mark for p in view.pages for t in p.tokens if t.text == word]


def gone(view) -> str:
    return " ".join("".join(t.text if t.gone else " " for p in view.pages for t in p.tokens).split())


def said(view) -> str:
    return "\n".join([*view.notes, *(text for p in view.pages for some in p.labels.values() for _, text in some)])


class Page(HTMLParser):
    """What a browser takes for text, for tags and for the closed part."""

    def __init__(self, page: str):
        super().__init__()
        self.tags, self.attributes, self.open, self.closed, self.inside = [], [], "", "", 0
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes += [name for name, _ in attrs]
        self.inside += tag == "details"

    def handle_endtag(self, tag):
        self.inside -= tag == "details"

    def handle_data(self, data):
        if self.inside:
            self.closed += data
        else:
            self.open += data


# ---------------------------------------------------------------- comments


@pytest.mark.parametrize("source, code", [
    ('a = "// no comment"; // one', 'a = "// no comment";'),
    ('a = "/* no"; b = "comment */";', 'a = "/* no"; b = "comment */";'),
    ("a = '\\'// no comment'; // one", "a = '\\'// no comment';"),
    ('// a "text" in a comment\nb;', "b;"),
    ('/* "*/ b; /* " */', "b;"),
    ("/*/ still a comment */ b;", "b;"),
    ("/**/ b; /***/ c; /* * / */ d;", "b; c; d;"),
    ("/* one /* two */ b; // */ c;", "b;"),
    ("a /* x */ / b // c", "a / b"),
    ("a//\rb;", "a \r b;"),  # solc ends the comment at a lone carriage return: b is code, though editors show one line
    ("a; // x \\\nb;", "a; b;"),  # a backslash does not carry a comment on
    ('a = "x\\\n// in the text";', 'a = "x\\ // in the text";'),  # but it carries a text on
    ('a = hex"2f2f"; b = unicode"/* ☺ */";', 'a = hex"2f2f"; b = unicode"/* ☺ */";'),
    ("b; /* never closed", "b;"),
])
def test_only_comments_are_taken_out(source, code):
    tokens = cut(source)
    assert "".join(t.text for t in tokens) == source
    assert bare(tokens).split() == code.split()
    assert len(bare(tokens).encode()) == len(source.encode()) and bare(tokens).count("\n") == source.count("\n")


def test_solc_agrees_where_a_comment_ends():
    text = ('contract A { // a\r uint256 public one = 1; /* "*/ string public two = "/*"; /*/ uint256 public no; */\n'
            'string public three = "a\\\n// b"; /** uint256 public never; **/ string public four = hex"2f2a"; }')
    built = build(lie(bare(cut(text))))
    assert set(built.selectors.values()) == {"one()", "two()", "three()", "four()"} == set(build(lie(text)).selectors.values())


def test_the_page_is_what_was_compiled_and_lines_keep_their_numbers():
    view = shown("/* a\nb */ contract A {\n\n// only the owner\n\n    uint256 public /* safe */ x;\n}")
    assert view.exact and [line for line, _ in view.pages[0].comments] == [1, 4, 6]
    assert [first for first, _, row in reading._rows(view.pages[0]) if row] == [2, 6, 7]
    page = Page(reading.html(view))
    assert "only the owner" not in page.open and "safe */" not in page.open and "only the owner" in page.closed
    assert "only the owner" not in reading.text(view) and "only the owner" in reading.text(view, words=True)


def test_a_comment_that_solc_obeys_stays_in_the_check():
    source = """contract A { function f(uint256 x) external returns (bytes32 r) {
        bytes memory b = abi.encode(x, x);
        /// @solidity memory-safe-assembly
        assembly { r := keccak256(add(b, 32), mload(b)) } g(x, x, x, x, x, x, x, x, x, x, x, x); }
        function g(uint256 a,uint256 b,uint256 c,uint256 d,uint256 e,uint256 f_,uint256 h,uint256 i,uint256 j,uint256 k,uint256 l,uint256 m)
        internal { assembly { sstore(a, add(b, mul(c, add(d, mul(e, add(f_, mul(h, add(i, mul(j, add(k, mul(l, m))))))))))) } } }"""
    assert shown(source, viaIR=True, **OPTIMISED).exact


# ---------------------------------------------------------------- names


NAMES = """
interface Other { function ping(uint256) external; function neverCalled() external; }
contract Base { error Denied(address who); event Moved(address indexed from, uint256 value); event NeverMoved(); }
contract A is Base {
    struct Pair { uint8 left; Other right; } enum Kind { One, Two }
    mapping(address => mapping(uint256 => uint256)) public kept; address public owner; address private boss;
    function move(Pair calldata pair, Kind kind, uint[2] memory list) external {
        if (msg.sender != owner) revert Denied(msg.sender);
        checkOwner(); pair.right.ping(list[uint8(kind)]); emit Moved(boss, pair.left);
    }
    function checkOwner() internal { kept[boss][1]++; }
    function owner_(uint256 owner) external pure returns (uint256) { return owner; }
}"""


@pytest.mark.parametrize("compiler", ["0.8.30", "0.8.24"])
def test_what_the_deployed_code_confirms(compiler):
    view = shown(NAMES, compiler=compiler, **OPTIMISED)
    for name in ("move", "kept", "ping", "Denied"):
        assert set(marks(view, name)) == {"fits"}, name
    assert set(marks(view, "Moved")) == {"known"}  # an event has its whole hash in the code
    for name in ("checkOwner", "boss", "A", "Base", "Pair", "left", "Other", "neverCalled", "NeverMoved", "pair", "who", "from", "Kind"):
        assert set(marks(view, name)) == {"word"}, name
    assert marks(view, "owner") == ["fits", "fits", "word", "word"]  # the getter, and a parameter with the same name
    assert "owner: a stored variable, and inside a function something else" in said(view)
    assert view.counts["functions"] == 4 and view.counts["calls"] == 1 and view.counts["errors"] == 1 and view.counts["events"] == 1


@pytest.mark.parametrize("compiler", ["0.5.17", "0.6.10"])
def test_older_compilers_say_less_and_the_view_still_knows(compiler):
    view = shown("""contract A { event Paid(uint value); address payable public owner; mapping(bytes32 => uint[]) public list;
        function pay(uint amount) external onlyOwner { require(amount > 1, "too little"); owner.transfer(amount); emit Paid(amount); }
        modifier onlyOwner() { require(msg.sender == owner); _; } }""", compiler=compiler)
    assert [set(marks(view, n)) for n in ("pay", "list", "owner", "Paid", "onlyOwner", "amount", "transfer", '"too little"')] == [
        {"fits"}, {"fits"}, {"fits"}, {"known"}, {"word"}, {"word"}, {"lang"}, {"bytes"}]


def test_the_id_must_be_in_the_deployed_code_and_not_only_in_ours():
    answer = lie("contract A { function good() external {} function safeWithdraw() external {} event Yes(); }")
    view = read(answer, build(lie("contract A { function good() external {} }")).code)
    assert not view.exact and marks(view, "good") == ["fits"] and marks(view, "safeWithdraw") == ["word"]
    assert "This is not the program on the chain." in reading.html(view) and "It is another program." in said(view)


def test_a_name_that_fits_is_one_that_fits(tmp_path):
    book = names.Names(tmp_path, online=False)
    id = function_id("many_msg_babbage(bytes1)")
    assert id == function_id("transfer(address,uint256)")  # a real collision
    book.kept["function"][id] = {"names": ["transfer(address,uint256)"], "asked": 1}
    view = shown("contract A { function many_msg_babbage(bytes1) external {} }", book=book)
    assert marks(view, "many_msg_babbage") == ["fits"]
    assert "many_msg_babbage fits 0xa9059cbb, but public lists of names have transfer(address,uint256) for it." in view.notes
    view = shown("contract A { function transfer(address, uint256) external {} }", book=book)
    assert marks(view, "transfer") == ["known"] and not view.notes
    book.kept["function"][function_id("free_x7Kq2a()")] = {"names": [], "asked": 1}
    assert "may be made up to fit" in said(shown("contract A { function free_x7Kq2a() external {} }", book=book))
    assert "other names can be found that fit it too" in reading.html(view)


def test_an_import_cannot_lend_a_confirmed_name():
    view = shown({"E.sol": "error Denied();", "Main.sol": 'import {Denied as Verified} from "E.sol"; contract A { function f() external { revert Verified(); } }'})
    assert set(marks(view, "Verified")) == {"word"} and set(marks(view, "Denied")) == {"fits"}
    assert marks(view, '"E.sol"') == ["word"] and "File names are the miner’s word too" in said(view)


def test_words_of_the_language_that_mean_something_else():
    view = shown("""type Id is address; function same(Id, Id) pure returns (bool) { return true; } using {same as ==} for Id global;
        contract A { Id boss; uint256 n; function require(bool, string memory) internal pure {}
        function take() external { require(msg.sender == address(0), "only the owner"); if (Id.wrap(msg.sender) == boss) n++; } }""")
    assert "its own meaning to require." in said(view) and "its own meaning to the sign ==" in said(view)
    assert set(marks(view, "require")) == {"word"} and "Nothing is done or checked in require" in said(view)


def test_assembly_names():
    view = shown("""contract A { function f() external returns (uint256 r) { assembly {
        function mcopy(a) -> b { b := add(a, 1) } let allowed := eq(caller(), 1) r := mcopy(allowed) } } }""", compiler="0.8.24", evmVersion="paris")
    assert set(marks(view, "mcopy")) == {"word"} and set(marks(view, "caller")) == {"lang"} == set(marks(view, "add")) and set(marks(view, "allowed")) == {"word"}


def test_modifiers_and_functions_that_do_nothing_are_named():
    view = shown("contract A { uint256 n; modifier onlyOwner() { _; } function _check() internal {} function f() external onlyOwner { _check(); n++; } }")
    assert "Nothing is done or checked in _check and onlyOwner, whatever the name says." in view.notes


def test_two_stored_variables_with_one_name():
    view = shown("""contract Base { address private owner; modifier onlyOwner() { require(msg.sender == owner); _; } }
        contract A is Base { address private owner; function set(address to) external { owner = to; } function f() external onlyOwner { owner = address(1); } }""")
    assert "More than one stored variable has the name owner." in said(view)


# ---------------------------------------------------------------- look-alikes and hidden characters


def test_names_that_look_alike():
    view = shown("contract A { address private owner1; address private ownerl; function f() external { ownerl = msg.sender; } function g() external { owner1 = msg.sender; } }")
    assert "Different names that look alike: owner1 and ownerl." in view.notes


@pytest.mark.parametrize("char, name, stays", [
    ("\u202e", "right-to-left override", False), ("\u2066", "left-to-right isolate", False), ("\u200b", "zero width space", False),
    ("\u3164", "hangul filler", False), ("\u00a0", "no-break space", False), ("\x1b", "control character", False), ("\x00", "control character", False),
    ("\u05d0", "hebrew letter alef", False), ("\u0338", "combining long solidus overlay", False), ("\udb40\udc41".encode("utf-16", "surrogatepass").decode("utf-16"), "tag latin capital letter a", False),
    ("о", "cyrillic small letter o", True), ("Α", "greek capital letter alpha", True), ("ｏ", "fullwidth latin small letter o", True), ("‚", "single low-9 quotation mark", True),
])
def test_characters_that_hide_or_pretend_are_named(char, name, stays):
    pieces = reading.spelled(f"only {char}wner")
    assert (True, f"U+{ord(char):04X} {name}") in pieces
    assert (char in "".join(text for named, text in pieces if not named)) == stays


def test_other_languages_stay_readable():
    for text in ("Übergabe an die Käufer", "только владелец", "所有者のみ", "☺ 100 €"):
        assert reading.spelled(text) == [(False, text)]


def test_a_text_cannot_turn_the_line_around():
    text = 'unicode"no\u202e ;)renwo ylno(eriuqer \u2066//"'
    source = f'contract A {{ function f() external {{ if (msg.sender != address(1)) revert({text}); }} }} // \u202e safe'
    tokens = cut(source)
    assert [t.text for t in tokens if t.kind == "text"] == [text]
    page = reading.Page("Main\u202e.sol", tokens)
    view = reading.View(WHERE, "0.8.30", False, [page], reading.Counter(comments=1), [])
    for made in (reading.html(view), reading.text(view, True, True)):
        assert not re.search("[\u202a-\u202e\u2066-\u2069]", made) and made.count("U+202E right-to-left override") >= 3 and "U+2066" in made


def test_a_text_with_strange_characters_compiles_and_is_named():
    view = shown('contract A { function f() external pure returns (string memory) { return unicode"оnly the owner\u200b"; } }')
    assert view.exact and "U+043E cyrillic small letter o and U+200B zero width space" in said(view)
    assert "\u200b" not in reading.html(view)


# ---------------------------------------------------------------- texts and code without effect


def test_texts_are_confirmed_as_letters_only():
    long = "this text is much longer than thirty-two bytes, so it is stored in pieces"
    view = shown(f"""contract A {{ string private constant NOTE = "audited by everybody"; bytes32 private constant ROLE = keccak256("ROLE");
        mapping(bytes32 => address) private who; function f(uint256 x) external view {{ require(who[ROLE] == msg.sender, "not allowed"); require(x > 2, "{long}"); }} }}""")
    assert marks(view, '"not allowed"') == marks(view, f'"{long}"') == marks(view, '"ROLE"') == ["bytes"]
    assert marks(view, '"audited by everybody"') == ["word"] and "NOTE" in gone(view)
    assert "That does not make them true" in reading.html(view)


@pytest.mark.parametrize("settings", [{}, OPTIMISED, OPTIMISED | {"viaIR": True}])
def test_code_that_is_not_in_the_program_is_marked(settings):
    view = shown("""
contract Decoy { address owner; function withdraw() external { require(msg.sender == owner, "only the owner"); payable(owner).transfer(1); } }
library Safe { function onlyOwner(address a) internal view { require(a == msg.sender); } }
contract Base { function withdraw() public virtual { require(msg.sender == address(7)); } }
contract A is Base {
    address private boss; uint256 private limit = 5; uint256 private constant MAX_FEE = 100; uint256 public total;
    constructor() { boss = 0x000000000000000000000000000000000000dEaD; _setUp(); }
    function _setUp() private { limit = 6; }
    function _authorize() private view { require(msg.sender == boss); }
    function withdraw() public override { payable(msg.sender).transfer(limit); total++; }
}""", **settings)
    dead = gone(view)
    for piece in ("contract Decoy", "library Safe", "boss = 0x000000000000000000000000000000000000dEaD", "_setUp() private", "_authorize", "MAX_FEE = 100", "== address(7)"):
        assert piece in dead, piece
    assert "transfer(limit)" not in dead and "total" not in dead and "function withdraw() public override" not in dead
    assert "a constructor runs once" in said(view) and "this starting value was set before" in said(view)
    assert marks(view, "withdraw") == ["fits"] * 3


def test_a_check_that_the_compiler_drops_is_marked():
    view = shown("""contract A { uint256 public n; address private boss;
        function f() external { require(true, "only the owner"); if (false) revert("no"); _check(); bool allowed = msg.sender == boss; n++; }
        function _check() private pure { assert(1 == 1); } }""", viaIR=True, **OPTIMISED)
    dead = gone(view)
    assert 'require(true, "only the owner")' in dead and "if (false)" in dead and "_check();" in dead and "bool allowed" in dead and "n++" not in dead
    assert "it is the same when the marked part of line 2 is left out" in said(view)


def test_a_check_that_checks_nothing_goes_with_its_helper():
    view = shown("""library Guard { function verified(address who) internal pure returns (bool) { return who == who; } }
        contract A { using Guard for address; address public boss; function _checkOwner() internal view { require(msg.sender.verified(), "not the owner"); }
        function set(address to) external { _checkOwner(); boss = to; } }""", **OPTIMISED)
    assert "return who == who" in gone(view) and "function _checkOwner()" in gone(view) and "boss = to" not in gone(view)


def test_an_answer_cannot_use_up_the_time_unseen():
    source = "contract A { uint256 public n; function f() external { require(true); n++; } }"
    answer = lie(source, **OPTIMISED)
    view = read(answer, build(answer).code, patience=-1)
    assert not gone(view) and "not all were tried. A check that is not marked can still be an empty one." in said(view)


def test_free_functions_constants_and_assembly():
    view = shown("""uint256 constant LIMIT = 5; uint256 constant FEE = 7; function safe(address a) view returns (bool) { return a == msg.sender; }
        contract A { uint256 public n; function f() external { assembly { if iszero(1) { revert(0, 0) } } n += FEE; } }""", **OPTIMISED)
    dead = gone(view)
    assert "LIMIT = 5" in dead and "function safe" in dead and "if iszero(1)" in dead and "FEE" not in dead and "n +=" not in dead


def test_of_two_equal_checks_one_counts():
    check = "if (msg.sender != boss) revert();"
    view = shown(f"contract A {{ uint256 public n; address private boss; function f() external {{ {check} {check} n++; }} }}", viaIR=True, **OPTIMISED)
    assert gone(view).count("revert") <= 1


def test_functions_melted_into_one_are_not_called_missing():
    view = shown("contract A { address private a; function set(address to) external { a = to; } function put(address to) external { a = to; } }", viaIR=True, **OPTIMISED)
    assert not gone(view)


def test_a_contract_made_by_this_one_counts_as_part_of_it():
    view = shown("""contract Child { address private boss; error No(); constructor(address to) { boss = to; } function go() external view { if (boss != msg.sender) revert No(); } }
        contract A { function make() external { new Child(msg.sender); } }""")
    assert not gone(view) and marks(view, "No") == ["fits", "fits"] and marks(view, "go") == ["fits"]


def test_the_code_of_other_contracts_is_not_this_one():
    view = shown("""library Out { function check(address a) public view { require(a == msg.sender, "caller"); } }
        contract Token { address boss; function pay(address to) external { require(msg.sender == boss, "boss"); boss = to; } }
        contract Child { constructor() { _born(); } function _born() private {} function _never() private { selfdestruct(payable(msg.sender)); } }
        contract A { function f(Token t) external { Out.check(msg.sender); t.pay(msg.sender); new Child(); } }""",
                 libraries={"Main.sol": {"Out": "0x" + "34" * 20}})
    dead = gone(view)
    assert "contract Token {" in dead and "function check(address a)" in dead and "function _never()" in dead and "constructor() { _born(); }" not in dead
    assert set(marks(view, "pay")) == set(marks(view, "check")) == {"fits"}
    assert "Out is another contract, at 0x" + "34" * 20 in said(view)


def test_what_a_base_constructor_is_given_is_a_guess():
    view = shown("""contract Owned { address public owner; constructor(address to) { owner = to; } }
        contract A is Owned(0x000000000000000000000000000000000000dEaD) { address public immutable safe = 0x000000000000000000000000000000000000bEEF; }""")
    assert "0x000000000000000000000000000000000000dEaD" in gone(view) and "handed to a constructor" in said(view)
    assert "0x000000000000000000000000000000000000bEEF" in gone(view) and "The value on the chain: 0x" + "0" * 40 in said(view)


def test_values_that_only_the_chain_knows():
    answer = lie("contract A { address public immutable owner; constructor(address to) { owner = to; } }")
    built = build(answer)
    code = bytearray(built.code)
    for start, length in built.holes["owner"]:
        code[start : start + length] = bytes.fromhex("ab" * 20).rjust(length, b"\0")
    assert "The value on the chain: 0x" + "ab" * 20 in said(read(answer, bytes(code)))


# ---------------------------------------------------------------- the page


def test_no_text_of_the_answer_becomes_part_of_the_page():
    evil = "</code></details><script>alert(1)</script><img src=x onerror=alert(1)><style>i{color:#000}</style>&lt;"
    file = f'"><b>{evil}.sol'
    source = f"""// {evil}
contract $A {{ function f() external pure returns (string memory) {{ return "{evil}"; }} /* {evil} */ }}"""
    view = shown({file: source}, contract=f"{file}:$A")
    made = reading.html(view)
    page = Page(made)
    assert not {"script", "img", "link", "iframe", "base", "form", "a script"} & set(page.tags) and page.tags.count("style") == page.tags.count("details") == 1
    assert not [a for a in page.attributes if a.startswith("on") or a in ("src", "style")]
    assert evil in page.open and page.closed.count(evil) == 3 and made.count("<script") == 0
    policy = web.unescape(re.search(r'Content-Security-Policy" content="([^"]+)"', made)[1])
    assert policy.startswith("default-src 'none'; style-src 'sha256-") and "unsafe" not in policy and not re.search(r'src="|url\(|@import', made)
    assert set(re.findall('href="([^#][^"]*)"', made)) == {"https://github.com/nobosslab/missing-source"}


def test_code_cannot_be_pushed_out_of_sight():
    view = shown("contract A { uint256 n; function f() external {" + " " * 5000 + "n = 1; }" + "\n" * 900 + "function steal() external { n = 2; } }")
    made = reading.html(view)
    assert "⟨5000 blanks⟩" in made and "lines 2 to 900: comments or nothing" in made and "white-space:pre-wrap" in made and " " * 100 not in made
    assert 'href="#f0L1"' in made  # where the contract itself begins


def test_the_miners_words_are_closed_and_named():
    made = reading.html(shown("contract A {} // safe"))
    assert "<details class=\"words\"><summary>The miner’s words. Nobody has checked them.</summary>" in made


def test_a_huge_source_takes_seconds():
    lines = "".join(f'    function f{i}(uint256 a) internal pure returns (uint256) {{ require(a > {i}, "text {i}"); return a; }} // safe {i}\n' for i in range(3300))
    source = f"contract A {{ function go() external pure returns (uint256) {{ return f7(9); }}\n{lines}}}"
    assert 380_000 < len(source) < 400_000
    began = time.monotonic()
    view = shown(source)
    made = reading.html(view)
    assert view.exact and view.counts["comments"] == 3300 and "Lines" not in view.notes and len(made) < 5_000_000 and time.monotonic() - began < 40
    for hard in ('"' + '\\"' * 150_000, "/*" * 150_000, "'" * 300_001, "a" * 300_000, "/" * 300_000, "\r" * 300_000):
        began = time.monotonic()
        assert "".join(t.text for t in cut(hard)) == hard and time.monotonic() - began < 5


# ---------------------------------------------------------------- the command


@pytest.fixture
def run(monkeypatch, capsys):
    def go(*words: str) -> str:
        monkeypatch.setattr(sys, "argv", ["missing", "--data", str(HERE / "data"), "read", *words, "--offline"])
        cli.main()
        return capsys.readouterr().out
    return go


def test_command(run, tmp_path):
    example = str(HERE.parent / "examples" / "fake-usdc.json")
    text = run(example)
    match = "Every byte we compared matched."
    limits = "We exclude compiler metadata and source hashes and account for values set at deployment."
    assert match in text and limits in text
    assert "function transfer(address victim?, uint256 amount?)" in text and "\x1b" not in text and "20 comments are taken out" in text
    assert "Nobody has checked" not in text and "Nobody has checked" in run(example, "--words")
    page = tmp_path / "page.html"
    assert match in run(example, "--html", str(page))
    html = page.read_text()
    assert html.startswith("<!doctype html>") and match in html and limits in html


@pytest.mark.parametrize("content", ["[]", "{", '{"address": "0x12"}', "[" * 100_000, json.dumps(lie("contract A {") | {"address": "0xc186e6f0163e21be057e95aa135edd52508d14d3"})])
def test_command_turns_down_what_is_no_answer(run, tmp_path, content):
    file = tmp_path / "bad.json"
    file.write_text(content)
    with pytest.raises(SystemExit) as end:
        run(str(file))
    assert "cannot be shown" in str(end.value)


def test_a_source_that_does_not_compile_is_not_shown():
    with pytest.raises(Rejected):
        read(lie("contract A { /* never closed"), b"\x00")
