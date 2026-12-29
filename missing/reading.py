"""A view of a source in which the miner's words cannot pass for facts.

The compiler proves the program, not the words. So the comments are taken out, and what is left is compiled again: the
page shows the very text that makes the bytes. Every name is the miner's word unless an id in the deployed code fits it.
What leaves no instruction, and what only the constructor does, is marked: the deployed code says nothing about it."""
from __future__ import annotations

import base64
import hashlib
import re
import time
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from html import escape

from eth_hash.auto import keccak

from . import kit
from .build import Built, Rejected, Trouble, build, check_shape, walk
from .bytecode import NAMES, dispatch, split_metadata
from .compare import compare, without_hashes
from .names import Names, function_id
from .score import hidden

# Where solc ends a line comment, and that is not only at a line feed: behind a lone carriage return the code goes on.
_END = "\n\r\v\f\x85\u2028\u2029"
_TOKEN = re.compile(rf"""
    (?P<comment>//[^{_END}]*+|/\*[\s\S]*?\*/)
  | (?P<open>/\*[\s\S]*+)
  | (?P<text>(?:hex|unicode)?(?:"(?:\\(?:\r\n|[\s\S])|[^"\\\n\r])*+"|'(?:\\(?:\r\n|[\s\S])|[^'\\\n\r])*+'))
  | (?P<broken>["'][^\n\r]*+)
  | (?P<name>[A-Za-z_$][A-Za-z0-9_$]*+)
  | (?P<number>[0-9][0-9A-Za-z_.]*+)
  | (?P<blank>[ \t]++)
  | (?P<line>\r?\n)
  | (?P<sign>[\s\S])""", re.X)

KEYWORDS = set("""abstract address anonymous as assembly bool break byte bytes calldata case catch constant constructor continue contract
    days default delete do else emit enum ether event external fallback false finney fixed for function gwei hex hours if immutable
    import indexed int interface internal is let library mapping memory minutes modifier new override payable pragma private public
    pure receive return returns seconds storage string struct switch szabo throw true try type ufixed uint unchecked unicode using
    var view virtual weeks wei while years""".split())
_SIZED = re.compile(r"(u?int(8|16|24|32|40|48|56|64|72|80|88|96|1\d\d|2[0-4]\d|25[0-6])|bytes([1-9]|[12]\d|3[0-2]))")
BUILTIN = set("""abi addmod assert block blobhash blockhash ecrecover erc7201 gasleft keccak256 log0 log1 log2 log3 log4 msg mulmod now require
    revert ripemd160 selfdestruct sha256 sha3 suicide super this tx type""".split())
MEMBERS = set("""address balance basefee blobbasefee call callcode chainid code codehash coinbase concat creationCode data decode delegatecall
    difficulty encode encodeCall encodeError encodePacked encodeWithSelector encodeWithSignature gas gaslimit gasprice interfaceId length
    max min name number origin pop prevrandao push runtimeCode selector send sender sig staticcall timestamp transfer unwrap value wrap""".split())
YUL = {name.lower() for name in NAMES.values()} | set("""datacopy dataoffset datasize difficulty linkersymbol loadimmutable
    memoryguard setimmutable verbatim sha3 suicide""".split())
DECLARING = {"FunctionDefinition", "ModifierDefinition", "VariableDeclaration", "StructDefinition", "EnumDefinition", "EnumValue", "EventDefinition",
             "ErrorDefinition", "ContractDefinition", "UserDefinedValueTypeDefinition", "YulFunctionDefinition", "YulTypedName"}

GONE = "Not in the program: no instruction comes from {}."
BORN = "Not in the program: a constructor runs once, before the code is there. {} the miner’s guess, and nobody can check it here."
GIVEN = "Not in the program: this was handed to a constructor before the code was there. It is the miner’s guess."
START = "Not in the program: this starting value was set before the code was there. It is the miner’s guess."
IDLE = "Not in the program: nothing in it uses this."
CHECK = "Not in the program: it is the same when {} is left out."
PATIENCE = 60  # seconds for leaving out one doubtful line after the other
KEPT = "The value on the chain: {}"
HERE = "This is the contract at {}."
MEANT = "This is what was handed in for {}. It is another program."


@dataclass
class Token:
    kind: str
    at: int  # in bytes, as the compiler counts
    text: str
    line: int = 1
    mark: str = ""  # known, fits, word, lang; for a text: bytes or word
    why: str = ""
    gone: bool = False

    @property
    def end(self) -> int:
        return self.at + len(self.text.encode(errors="surrogatepass"))


@dataclass
class Page:
    """One file of the answer."""
    name: str
    tokens: list[Token]
    labels: dict[int, list[tuple[str, str]]] = field(default_factory=lambda: defaultdict(list))  # line -> (kind, text)

    def __post_init__(self):
        self.starts = [t.at for t in self.tokens]

    def between(self, start: int, end: int) -> list[Token]:
        return self.tokens[bisect_left(self.starts, start) : bisect_left(self.starts, end)]

    def at(self, start: int) -> Token | None:
        i = bisect_left(self.starts, start)
        return self.tokens[i] if i < len(self.starts) and self.starts[i] == start else None

    def ending(self, end: int) -> Token | None:
        i = bisect_left(self.starts, end) - 1
        return self.tokens[i] if i >= 0 and self.tokens[i].end == end else None

    def near(self, start: int, step: int) -> Token | None:
        """The next token that says something, from here on or before."""
        i = bisect_left(self.starts, start) - (step < 0)
        while 0 <= i < len(self.tokens) and self.tokens[i].kind in ("comment", "blank", "line"):
            i += step
        return self.tokens[i] if 0 <= i < len(self.tokens) else None

    @property
    def comments(self) -> list[tuple[int, str]]:
        return [(t.line, t.text) for t in self.tokens if t.kind in ("comment", "open")]

    def lines(self) -> list[list[Token]]:
        """Line by line without the comments. A comment inside a line leaves one blank, and no code is pushed out of sight."""
        rows: list[list[Token]] = [[]]
        for token in self.tokens:
            if token.kind in ("comment", "open"):
                blank = Token("blank", token.at, " ", token.line)
                rows[-1] += [blank] if rows[-1] and rows[-1][-1].kind != "blank" else []
                rows += [[] for _ in range(token.text.count("\n"))]
            elif token.kind == "line":
                rows.append([])
            else:
                first, *rest = token.text.split("\n")  # a string may go on behind a backslash
                rows[-1].append(replace(token, text=first))
                rows += [[replace(token, text=part)] for part in rest]
        for row in rows:
            while row and row[-1].kind == "blank":
                row.pop()
        return rows


@dataclass
class View:
    address: str
    compiler: str
    exact: bool
    pages: list[Page]
    counts: Counter
    notes: list[str]
    digest: str = ""


# ---------------------------------------------------------------- the text


def cut(source: str) -> list[Token]:
    found, at, line = [], 0, 1
    for match in _TOKEN.finditer(source):
        found.append(Token(match.lastgroup, at, match[0], line))
        at, line = found[-1].end, line + match[0].count("\n")
    return found


def bare(tokens: list[Token], keep=lambda text: False) -> str:
    """The source without its comments. Everything else stays at its byte."""
    return "".join(
        re.sub(r"[^\r\n]", lambda c: " " * len(c[0].encode(errors="surrogatepass")), t.text)
        if t.kind in ("comment", "open") and not keep(t.text) else t.text for t in tokens)


_TWINS = dict(zip("АВЕЅІЈКМНОРСТУХаеорсухіјѕһԁԛԝѵҮӏΑΒΕΖΗΙΚΜΝΟΡΤΥΧνοαρυιɑɡıǃ՝ՏՕօսոԼʼ‚‐‑–—−∕⁄∗", "ABESIJKMHOPCTYXaeopcyxijshdqwvYlABEZHIKMNOPTYXvoapuiagi!'SOounL',-----//*"))


def strange(char: str, word: str = "") -> str:
    """Why a character must not stand there without its name: "hidden" or "twin", or nothing."""
    if char.isascii():
        return "" if char.isprintable() or char in "\n\t" else "hidden"
    kind, name = unicodedata.category(char), unicodedata.name(char, "")
    if kind[0] in "CZ" or kind in ("Mn", "Me") or "FILLER" in name or "BLANK" in name or unicodedata.bidirectional(char) in ("R", "AL", "AN"):
        return "hidden"
    plain = unicodedata.normalize("NFKC", char)
    if char.isalpha() and not name.startswith("LATIN"):  # inside another language a letter stands for itself
        return "twin" if re.search("[A-Za-z]", word) or all(c in _TWINS or not c.isalpha() for c in word) else ""
    return "twin" if char in _TWINS or (plain != char and plain.isascii()) else ""


def called(char: str) -> str:
    return f"U+{ord(char):04X} {unicodedata.name(char, 'control character' if unicodedata.category(char) == 'Cc' else 'no name').lower()}"


def spelled(text: str) -> list[tuple[bool, str]]:
    """Pieces of a text; those with True are names of characters, to be shown instead of, or behind, the character."""
    if text.isascii() and text.replace("\n", "").replace("\t", "").isprintable():
        return [(False, text)]
    pieces: list[tuple[bool, str]] = []
    for word in re.findall(r"\w+|\W", text):
        for char in word:
            why = strange(char, word)
            if why != "hidden":
                if pieces and not pieces[-1][0]:
                    pieces[-1] = (False, pieces[-1][1] + char)
                else:
                    pieces.append((False, char))
            if why:
                pieces.append((True, called(char)))
    return pieces


def plain(text: str) -> str:
    """A stranger's text for a terminal: no character in it can move the cursor or hide."""
    return "".join(f"<{piece}>" if named else piece for named, piece in spelled(text))


def _skeleton(name: str) -> str:
    return re.sub("_{2,}", "__", name.translate(str.maketrans("I10", "llO")).replace("rn", "m").replace("vv", "w"))


# ---------------------------------------------------------------- ids


class _Ids:
    """What the deployed code holds: ids of its own functions, ids it sends or reverts with, whole hashes, texts."""

    def __init__(self, code: bytes, built: Built):
        clean = without_hashes(code)
        self.inner = {key: bytes.fromhex(text) for key, (_, text) in built.maps.items()
                      if re.fullmatch(r"([0-9a-f]{2})+", text) and bytes.fromhex(text) != built.code}
        self.inner = {key: raw for key, raw in self.inner.items() if without_hashes(raw) in clean}  # contracts that this one makes
        self.raw, self.own, self.values = code, set(), set()
        for each in (code, *self.inner.values()):
            self.own |= set(dispatch(each))
            self.values |= set(kit.Program(each).constants())
        short = {v >> 224 for v in self.values if not v % (1 << 224)} | self.values
        self.sent = {f"0x{v:08x}" for v in short if 0xFFFF < v < 0xFFFFFFFF}

    def text(self, raw: bytes) -> bool:
        parts = [raw[i : i + 32].ljust(32, b"\0") for i in range(0, len(raw), 32)]
        return (all(int.from_bytes(part, "big") in self.values for part in parts) or (len(raw) > 3 and raw in self.raw)
                or int.from_bytes(keccak(raw), "big") in self.values)


def _type(node: dict, known: dict[int, dict]) -> str:
    """A type as it is hashed. Whatever has no such form raises KeyError."""
    match node["nodeType"]:
        case "ElementaryTypeName":
            return {"uint": "uint256", "int": "int256", "byte": "bytes1"}.get(node["name"], node["name"])
        case "ArrayTypeName":
            size = re.search(r"\[(\d*)\]( \w+)*$", node["typeDescriptions"]["typeString"])
            return f"{_type(node['baseType'], known)}[{size[1] if size else '?'}]"
        case "FunctionTypeName":
            return "function"
        case "UserDefinedTypeName":
            meant = known[node["referencedDeclaration"]]
            match meant["nodeType"]:
                case "ContractDefinition":
                    return "address"
                case "EnumDefinition":
                    return "uint8"
                case "UserDefinedValueTypeDefinition":
                    return _type(meant["underlyingType"], known)
                case "StructDefinition":
                    return "(" + ",".join(_type(m["typeName"], known) for m in meant["members"]) + ")"
    raise KeyError(node["nodeType"])


def _signature(node: dict, known: dict[int, dict]) -> str | None:
    """What the chain keeps a hash of, or nothing for a name that leaves no trace there."""
    try:
        match node["nodeType"]:
            case "FunctionDefinition" if node.get("kind") == "function" and node["visibility"] in ("public", "external"):
                types = [p["typeName"] for p in node["parameters"]["parameters"]]
            case "ErrorDefinition":
                types = [p["typeName"] for p in node["parameters"]["parameters"]]
            case "EventDefinition" if not node.get("anonymous"):
                types = [p["typeName"] for p in node["parameters"]["parameters"]]
            case "VariableDeclaration" if node.get("stateVariable") and node["visibility"] == "public":
                types, here = [], node["typeName"]
                while here["nodeType"] in ("Mapping", "ArrayTypeName"):
                    types.append(here["keyType"] if here["nodeType"] == "Mapping" else {"nodeType": "ElementaryTypeName", "name": "uint256"})
                    here = here["valueType"] if here["nodeType"] == "Mapping" else here["baseType"]
            case _:
                return None
        return f"{node['name']}({','.join(_type(t, known) for t in types)})"
    except (KeyError, TypeError, RecursionError):
        return None


# ---------------------------------------------------------------- the view


def _place(node: dict) -> tuple[int, int]:
    start, length = (int(x) for x in node["src"].split(":")[:2])
    return start, start + length


def _steps(source_map: str) -> set[tuple[int, int, int]]:
    here, found = ["0", "0", "-1"], set()
    for step in source_map.split(";"):
        for i, part in enumerate(step.split(":")[:3]):
            if part:
                here[i] = part
        found.add((int(here[0]), int(here[0]) + int(here[1]), int(here[2])))
    return found


def _compile(answer: dict, pages: list[Page], code: bytes, notes: list[str]):
    """Compiled without the comments, so that nothing on the page rests on our own idea of what a comment is."""
    built = build(answer | {"sources": {p.name: bare(p.tokens) for p in pages}})
    match = compare(built, code)
    if match.exact:
        return built, match
    if any("@solidity" in text for p in pages for _, text in p.comments):  # the one kind of comment that solc obeys
        other = build(answer | {"sources": {p.name: bare(p.tokens, lambda text: "@solidity" in text) for p in pages}})
        if (found := compare(other, code)).exact:
            notes.append("The bytes only agree while the comments with “@solidity” stay in: they tell the compiler how to treat assembly.")
            return other, found
    if any(p.comments for p in pages) and compare(build(answer), code).exact:
        notes.append("With its comments this source is exact, without them it is not. We do not know why, so do not trust this view.")
    return built, match


def read(answer: dict, code: bytes, names: Names | None = None, digest: str = "", patience: float = PATIENCE) -> View:
    check_shape(answer)
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(answer.get("address"))):
        raise Rejected("the answer names no address")
    pages, notes = [Page(name, cut(text)) for name, text in answer["sources"].items()], []
    built, match = _compile(answer, pages, code, notes)
    ids = _Ids(code, built)
    nodes = [(page, node) for page in pages for node in walk(built.ast[page.name])]
    known = {node["id"]: node for _, node in nodes if "id" in node}

    # which contract a thing stands in, and the contract itself with all it inherits from
    home = {child["id"]: n["id"] for _, n in nodes if n["nodeType"] == "ContractDefinition" for child in n["nodes"] if "id" in child}
    file, _, name = answer["contract"].rpartition(":")
    family = set(next(n for p, n in nodes if p.name == file and n["nodeType"] == "ContractDefinition" and n["name"] == name)["linearizedBaseContracts"])

    # which declarations the deployed code confirms
    sure: dict[int, tuple[str, str]] = {}  # id of the node -> (mark, why)
    kinds: dict[str, set[str]] = defaultdict(set)
    if names:
        names.learn({i for _, n in nodes if (s := _signature(n, known)) and (i := function_id(s)) in ids.own | ids.sent})
    for _, node in nodes:
        if not (signature := _signature(node, known)):
            continue
        if node["nodeType"] == "EventDefinition":
            if int.from_bytes(keccak(signature.encode()), "big") in ids.values:
                sure[node["id"]] = ("known", f"{signature}: its whole hash is in the deployed code")
                kinds["events"].add(node["name"])
            continue
        id = function_id(signature)
        if node["nodeType"] == "ErrorDefinition":
            what = "errors" if id in ids.sent else ""
        else:
            what = "functions" if id in ids.own and home.get(node["id"]) in family else "calls" if id in ids.own | ids.sent else ""
        if what:
            others = names.function(id) if names else []
            sure[node["id"]] = ("known" if signature in others else "fits", f"{signature} fits {id}" + {
                "functions": ", one of its functions", "calls": ", an id in its code", "errors": ", an error"}[what])
            kinds[what].add(node["name"])
            rest = [other for other in others if other != signature]
            if rest or names and signature not in others and id in names.kept["function"]:
                note = f"{_short(node['name'])} fits {id}, but " + (f"public lists of names have {_listed(rest)} for it{' too' if signature in others else ''}."
                                                                   if rest else "no public list of names has it: it may be made up to fit.")
                notes += [note] if note not in notes else []

    declared = {node.get("name") for _, node in nodes if node["nodeType"] in DECLARING}
    declared |= {node.get("unitAlias") for _, node in nodes} | {a.get("local") for _, n in nodes for a in n.get("symbolAliases") or []}
    for page, node in nodes:
        _mark(page, node, known, sure, ids, declared)
    for page in pages:
        for token in page.tokens:
            if token.kind == "name" and not token.mark:
                word = token.text
                token.mark = "lang" if (word in KEYWORDS or _SIZED.fullmatch(word)) and word not in declared else "word"
            elif token.kind in ("text", "path") and not token.mark:
                token.mark = "word"

    _regions(answer, built, match, ids, pages, nodes, known, home, family, notes, patience)
    notes[:0] = _warnings(pages, nodes, declared, home, family, built, code, match.exact, str(answer["compiler"]), answer.get("settings", {}))
    for i, kind in enumerate(order := ("functions", "events", "errors", "calls")):  # every name counts once
        kinds[kind] = kinds[kind].difference(*(kinds[k] for k in order[:i]))
    marks = {mark: {t.text for p in pages for t in p.tokens if t.kind == "name" and t.mark in some}
             for mark, some in (("fit", ("known", "fits")), ("word", ("word",)))}
    counts = Counter({kind: len(found) for kind, found in kinds.items()}
                     | {"fit": len(marks["fit"]), "word": len(marks["word"]), "comments": sum(len(p.comments) for p in pages),
                        "texts": sum(t.kind == "text" and t.mark == "bytes" for p in pages for t in p.tokens),
                        "loose texts": sum(t.kind == "text" and t.mark == "word" for p in pages for t in p.tokens)})
    return View(answer["address"].lower(), str(answer["compiler"]), match.exact, pages, counts, notes, digest)


def _mark(page: Page, node: dict, known: dict, sure: dict, ids: _Ids, declared: set) -> None:
    """Only what is marked here is more than the miner's word."""
    kind = node["nodeType"]
    if "src" not in node:
        return
    start, end = _place(node)

    def tokens(of: str) -> list[Token]:
        return [t for t in page.between(start, end) if t.kind == of]

    if node.get("storageLocation") == "transient":
        for token in tokens("name")[:-1]:
            token.mark = "lang" if token.text == "transient" else token.mark
    if kind in ("ErrorDefinition", "RevertStatement", "PlaceholderStatement"):
        if (first := page.at(start)) and first.text in ("error", "revert", "_"):
            first.mark = "lang"
    if node.get("id") in sure and node.get("name"):
        spot = node.get("nameLocation", "-1:-1:-1").split(":")[0]
        if spot != "-1":
            token = page.at(int(spot))
        else:
            named = [t for t in tokens("name") if t.text == node["name"]]
            if kind == "VariableDeclaration" and node.get("value"):
                named = [t for t in named if t.at < _place(node["value"])[0]]
            token = (named[-1] if kind == "VariableDeclaration" else named[0]) if named else None
        if token and token.text == node["name"]:
            token.mark, token.why = sure[node["id"]]
    elif kind in ("Identifier", "MemberAccess"):
        token, name = (page.at(start), node.get("name")) if kind == "Identifier" else (page.ending(end), node.get("memberName"))
        meant = known.get(node.get("referencedDeclaration"))
        if not token or token.text != name:
            return
        if meant and meant["id"] in sure and meant["name"] == name:  # an import can give a thing another name
            token.mark, token.why = sure[meant["id"]]
        elif not meant and name in (BUILTIN if kind == "Identifier" else MEMBERS) and (kind == "MemberAccess" or name not in declared):
            token.mark = "lang"
    elif kind == "Literal" and node.get("kind") in ("string", "hexString", "unicodeString"):
        raw = bytes.fromhex(node.get("hexValue") or "")
        for token in tokens("text"):
            token.mark = "bytes" if not raw or ids.text(raw) else "word"
    elif kind == "InlineAssembly":
        inside = [t for t in page.between(start, end) if t.kind not in ("blank", "line", "comment")]
        own = {b.text for a, b in zip(inside, inside[1:]) if a.text == "function"}
        for a, b in zip(inside, inside[1:]):
            if a.kind == "text" and (a.text == '"memory-safe"' or ids.text(a.text[1:-1].encode(errors="surrogatepass"))):
                a.mark = "bytes"
            if a.kind == "name" and (a.text in YUL and b.text == "(" and a.text not in own or a.text == "leave"):
                a.mark = "lang"
    elif kind == "PragmaDirective":
        for token in tokens("name"):
            token.mark = "lang"
    elif kind == "ImportDirective":
        for word, path in zip([None, *(inside := [t for t in page.between(start, end) if t.kind in ("name", "text", "sign")])], inside):
            if path.kind == "text":
                path.kind = "path"
                if word and word.text == "from":
                    word.mark = "lang"
    elif kind == "UsingForDirective":
        if (last := tokens("name")) and last[-1].text == "global":
            last[-1].mark = "lang"


def _refers(node) -> set[int]:
    """The declarations that a piece of the source uses."""
    found = set()
    for each in walk(node):
        found |= {each.get("referencedDeclaration"), each.get("function") if "Operation" in each["nodeType"] else None}  # a sign can be a function
        for other in each.get("externalReferences") or []:  # from assembly
            found |= {one["declaration"] for one in ([other] if "declaration" in other else other.values())}
    return {id for id in found if isinstance(id, int)}


def _regions(answer: dict, built: Built, match, ids: _Ids, pages: list[Page], nodes: list, known: dict, home: dict[int, int], family: set[int],
             notes: list[str], patience: float) -> None:
    """What the deployed code says nothing about."""
    number = {name: i for i, name in built.files.items()}
    file, _, name = answer["contract"].rpartition(":")
    steps = defaultdict(set)
    for key in {(file, name), *ids.inner}:
        for start, end, where in _steps(built.maps[key][0]):
            steps[where].add((start, end))
    ordered = {name: sorted(steps[i]) for name, i in number.items()}
    contracts = {(p.name, n["name"]): n for p, n in nodes if n["nodeType"] == "ContractDefinition"}
    inner = {base for key in ids.inner for base in contracts[key]["linearizedBaseContracts"]}
    regions: list[tuple[Page, int, int]] = []

    def traced(page: Page, node: dict) -> bool:
        (start, end), some = _place(node), ordered[page.name]
        for i in range(bisect_left(some, (start, 0)), len(some)):
            if some[i][0] >= end:
                break
            if some[i][1] <= end:
                return True
        return False

    def label(page: Page, node: dict, kind: str, text: str, spot: Token | None = None) -> None:
        start, end = _place(node)
        inside = [t for t in page.between(start, end) if t.kind not in ("comment", "blank", "line")]
        if not inside or any(p is page and a <= start < b for p, a, b in regions):
            return
        first, last = inside[0].line, inside[-1].line
        span = f"line {first}" if first == last else f"lines {first} to {last}"
        before, after = page.near(start, -1), page.near(end, 1)
        if after and after.text == ";" and (node["nodeType"] == "VariableDeclaration" or node["nodeType"].endswith("Statement")):
            inside.append(after)
            after = page.near(after.end, 1)
        beside = before and before.line == first or after and after.line == last
        one = first == last or beside
        span = "the marked part of " + span if beside else span
        page.labels[(spot or inside[0]).line].append((kind, text.format(span[0].upper() + span[1:] + (" is" if one else " are") if text is BORN else span)))
        if kind == "gone":
            regions.append((page, start, inside[-1].end))
            for token in inside:
                token.gone = True

    def starting(node: dict) -> bool:
        return node.get("kind") == "constructor" or bool(node.get("isConstructor"))

    # Which functions and variables the program can use at all: from what is traced, along every use.
    units = {n["id"]: (p, n) for p, n in nodes if n["nodeType"] in ("FunctionDefinition", "ModifierDefinition") and n.get("body") and not starting(n)
             or n["nodeType"] == "VariableDeclaration" and (n.get("stateVariable") or n.get("constant"))}
    alias = defaultdict(set)  # a call can lead to any function of the family that has this name
    for id, (_, node) in units.items():
        if home.get(id) in family | inner:
            alias[node["name"]].add(id)
    kinds = {n["id"]: n["contractKind"] for _, n in nodes if n["nodeType"] == "ContractDefinition"}
    todo = [id for id, (page, node) in units.items() if home.get(id) in family | inner and node.get("visibility") in ("public", "external")  # also when it was melted into an equal one
            or node["nodeType"] != "VariableDeclaration" and traced(page, node)]
    for _, node in nodes:  # a contract that this one makes brings its constructor along
        if home.get(node.get("id")) in inner and (node["nodeType"] == "FunctionDefinition" and starting(node) or node["nodeType"] == "VariableDeclaration"):
            todo += [id for id in _refers(node) if id in units]
    used = set()
    while todo:
        if (id := todo.pop()) in used or home.get(id, 0) not in family | inner and kinds.get(home.get(id)) == "contract":
            continue  # another contract's code is not in this one, also when it is called; only libraries lend theirs
        used.add(id)
        node = units[id][1]
        for other in _refers(node if node["nodeType"] != "VariableDeclaration" or node.get("constant") else {}):
            todo += [i for i in {other} | (alias[known[other]["name"]] if home.get(other) in family | inner and known[other].get("name") else set()) if i in units]

    for page, node in nodes:
        id = node.get("id")
        if node is contracts[file, name]:
            label(page, node, "here", (HERE if match.exact else MEANT).format(answer["address"].lower()))
        elif node["nodeType"] == "ContractDefinition" and id not in family | inner and node["contractKind"] != "interface":
            own = {child["id"] for child in node["nodes"] if "id" in child}
            if not own & used and any(child in units or starting(known[child]) for child in own):
                label(page, node, "gone", GONE)
        elif node["nodeType"] == "FunctionDefinition" and node.get("body") and starting(node) and home.get(id) not in inner:
            label(page, node, "gone", BORN)
        elif id in units and id not in used:
            if node["nodeType"] == "VariableDeclaration":
                label(page, node, "gone", IDLE)
            elif not _idle(node):
                label(page, node, "gone", GONE)

    # What is used can still have been dropped, like `require(true)`. Only leaving it out can tell, one piece after the other: of
    # two equal checks the compiler needs one. What the compiler traces nothing to comes first, because time can run out.
    settings = answer.get("settings", {})
    eager = settings.get("viaIR") or (settings.get("optimizer") or {}).get("enabled")
    somewhere = set().union(*(_refers(tree) for tree in built.ast.values()))
    doubtful = []
    for page, node in nodes:
        kind, silent, spot, instead = node["nodeType"], not traced(page, node), node, "{}"
        if kind in ("FunctionDefinition", "ModifierDefinition"):
            if node["id"] not in used or home.get(node["id"]) in inner or _idle(node) or not silent and (not eager or node["visibility"] in ("public", "external")):
                continue
            spot, instead = node["body"], "{}" if kind == "FunctionDefinition" else "{_;}"
        elif kind == "ExpressionStatement":
            if not silent and not (eager and node["expression"]["nodeType"] == "FunctionCall"):
                continue
        elif kind == "VariableDeclarationStatement":
            if any(d and d["id"] in somewhere for d in node["declarations"]) or not (silent or eager):
                continue
        elif kind not in ("IfStatement", "RevertStatement", "EmitStatement", "InlineAssembly") or not (silent or eager):
            continue
        doubtful.append(((not silent, not silent and spot is not node), page, node, *_place(spot), instead))
    end, left_out = time.monotonic() + patience, []
    doubtful.sort(key=lambda one: one[0])
    whole = len(doubtful)
    for turn, (order, page, node, start, stop, instead) in enumerate(doubtful):
        if any(p is page and a <= start < b for p, a, b in regions):
            continue
        if time.monotonic() > end:
            notes.append(f"Lines that change nothing were searched for {patience:.0f} seconds, and not all were tried. A check that is not marked can still be an empty one.")
            break
        after = page.near(stop, 1)
        if after and after.text == ";" and node["nodeType"].endswith("Statement"):
            stop = after.end
        if _same_without(answer, pages, [*left_out, (page, start, stop, instead)], built):
            left_out.append((page, start, stop, instead))
            label(page, node, "gone", CHECK)
        elif instead != "{}" or node["nodeType"] == "FunctionDefinition":
            if turn < whole and not (order[0] and node["visibility"] in ("public", "external")):
                doubtful.append((order, page, node, start, stop, instead))  # once more at the end, when its callers may be out

    variables = [(p, n) for p, n in nodes if n["nodeType"] == "VariableDeclaration" and n.get("stateVariable")]
    repeated = Counter(n["name"] for _, n in variables if n.get("mutability") == "immutable")
    for page, node in variables:
        if node.get("mutability") == "immutable":
            if node["name"] in match.immutables and repeated[node["name"]] == 1:
                value = match.immutables[node["name"]]
                label(page, node, "chain", KEPT.format("0x" + value[-40:] if re.match("address|contract ", node["typeDescriptions"]["typeString"]) else value))
        if node.get("value") and not node.get("constant") and home.get(node["id"]) in family - inner:
            label(page, node["value"], "gone", START, page.at(_place(node)[0]))
    for page, node in nodes:
        if node["nodeType"] == "InheritanceSpecifier" and node.get("arguments"):
            for each in node["arguments"]:
                label(page, each, "gone", GIVEN)


def _idle(node: dict) -> bool:
    """A body in which nothing stands, or in a modifier nothing but `_`."""
    return all(s["nodeType"] == "PlaceholderStatement" for s in node["body"].get("statements", ()))


def _same_without(answer: dict, pages: list[Page], pieces: list[tuple[Page, int, int, str]], built: Built) -> bool:
    """Is it the same program when these pieces are left out?"""
    sources = {}
    for page in pages:
        raw = bare(page.tokens, lambda text: "@solidity" in text).encode(errors="surrogatepass")
        for start, end, instead in sorted(((a, b, new) for p, a, b, new in pieces if p is page), reverse=True):
            raw = raw[:start] + instead.encode() + raw[end:]
        sources[page.name] = raw.decode(errors="surrogatepass")
    try:
        other = build(answer | {"sources": sources})
    except (Rejected, Trouble):
        return False
    return without_hashes(split_metadata(other.code)[0]) == without_hashes(split_metadata(built.code)[0])


def _warnings(pages: list[Page], nodes: list, declared: set, home: dict, family: set, built: Built, code: bytes, exact: bool, compiler: str,
              settings: dict) -> list[str]:
    found, old = [], {f"log{i}" for i in range(5)} if not compiler.startswith(("0.4.", "0.5.", "0.6.", "0.7.")) else set()
    if taken := sorted(n for n in declared if n and (n in BUILTIN - old or n in KEYWORDS)):
        found.append(f"This source gives its own meaning to {_listed([_short(n) for n in taken])}. That is no longer what the language means by it.")
    if signs := sorted({f["operator"] for _, n in nodes if n["nodeType"] == "UsingForDirective" for f in n.get("functionList") or [] if "operator" in f}):
        found.append(f"This source gives its own meaning to the sign{'s' * (len(signs) > 1)} {_listed(signs)}, for types of its own.")
    idle = [n for _, n in nodes if n["nodeType"] in ("ModifierDefinition", "FunctionDefinition") and n.get("body") and n.get("kind") not in ("receive", "fallback", "constructor")
            and n["name"] and n.get("visibility") in ("internal", "private") and _idle(n)]
    if idle:
        found.append(f"Nothing is done or checked in {_listed(sorted({_short(n['name']) for n in idle}))}, whatever the name says.")
    stored = Counter(n["name"] for _, n in nodes if n["nodeType"] == "VariableDeclaration" and home.get(n["id"]) in family and n.get("stateVariable") and not n.get("constant") and n["name"] != "__gap")
    if twice := sorted(name for name, n in stored.items() if n > 1):
        found.append(f"More than one stored variable has the name {_listed([_short(n) for n in twice])}. A line about one says nothing about the other.")
    local = {d["name"] for _, n in nodes if n["nodeType"] == "FunctionDefinition" and n.get("body") and home.get(n["id"]) in family for d in walk(n) if d["nodeType"] == "VariableDeclaration"}
    if hiding := sorted(local & set(stored)):
        found.append(f"{_listed([_short(n) for n in hiding])}: a stored variable, and inside a function something else with the same name.")
    alike = defaultdict(set)
    for page in pages:
        for token in page.tokens:
            if token.kind == "name":
                alike[_skeleton(token.text)].add(token.text)
    for group in [sorted(g) for g in alike.values() if len(g) > 1][:20]:
        found.append(f"Different names that look alike: {_listed([_short(n) for n in group])}.")
    chars = Counter(c for p in pages for t in p.tokens if t.kind not in ("comment", "open") for w in re.findall(r"\w+|\W", t.text) if not w.isascii() or not w.isprintable()
                    for c in w if c not in "\n\t" and strange(c, w) and not (c == "\r" and t.kind == "line"))
    if chars:
        found.append("Hidden or look-alike characters in the code, each shown by its name: "
                     + _listed([f"{called(c)}{f' ({n} times)' if n > 1 else ''}" for c, n in chars.most_common()]) + ".")
    for name, where in sorted({(name, where) for some in (settings.get("libraries") or {}).values() for name, where in some.items()}):
        found.append(f"{_short(name)} is another contract, at {where}. If its source stands here, nobody compared it with that one.")
    if len(pages) > 1:
        found.append("File names are the miner’s word too. A file that is called like one of a known library was not compared with it.")
    if exact and (count := hidden(built, code)):
        found.append(f"{count} functions of the original are only in the assembly of this source, without a name.")
    elif not exact and (lost := sorted(set(dispatch(code)) - set(built.selectors))):
        found.append(f"The deployed code compares with ids that this source has no function for: {_listed(lost)}.")
    return found


def _short(name: str) -> str:
    return name if len(name) <= 80 else f"{name[:60]}... ({len(name)} letters)"


def _listed(words: list[str]) -> str:
    words = words if len(words) <= 12 else [*words[:12], f"{len(words) - 12} more"]
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


# ---------------------------------------------------------------- shown

WIDE, LONG = 60, 3  # a gap of more blanks is named, a run of as many empty lines is one line
WORDS = "The miner’s words. Nobody has checked them."


def status(view: View) -> str:
    if view.exact:
        return "Every byte we compared matched. We exclude compiler metadata and source hashes and account for values set at deployment. We compiled the source shown here without its comments."
    return "This is not the program on the chain. It compiles to something else, so do not read it as the source of this contract."


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


def summary(view: View) -> str:
    n = view.counts
    parts = [_many(n["functions"], "function"), _many(n["calls"], "function of another contract", "functions of other contracts"), _many(n["errors"], "error"), _many(n["events"], "event")]
    said = f"{_many(n['fit'], 'name fits', 'names fit')} an id in the deployed code" + (f" ({_listed([p for p in parts if p[0] != '0'])})" if n["fit"] else "") + "."
    said += f" {_many(n['word'], 'name is', 'names are')} the miner’s word."
    if n["texts"] or n["loose texts"]:
        said += f" {_many(n['texts'], 'text is', 'texts are')} in the deployed code" + (f", {n['loose texts']} not found there." if n["loose texts"] else ".")
    return said + f" {_many(n['comments'], 'comment is', 'comments are')} taken out."


def _rows(page: Page):
    """(first line, last line, tokens or None for a run of empty lines)"""
    rows, i = page.lines(), 0
    while i < len(rows):
        end = i
        while end < len(rows) and not rows[end]:
            end += 1
        if end - i >= LONG:
            yield i + 1, end, None
            i = end
        else:
            yield i + 1, i + 1, rows[i]
            i += 1


def _pieces(token: Token) -> list[tuple[bool, str]]:
    if token.kind == "blank" and len(token.text) > WIDE:
        return [(False, " "), (True, f"{len(token.text)} blanks"), (False, " ")]
    return spelled(token.text)


def _safe(text: str) -> str:
    return "".join(f"<em>⟨{escape(piece)}⟩</em>" if named else escape(piece) for named, piece in spelled(text))


def _span(token: Token) -> str:
    text = "".join(f"<em>⟨{escape(piece)}⟩</em>" if named else escape(piece) for named, piece in _pieces(token))
    if token.mark in ("known", "fits"):
        return f"<b{' class=k' * (token.mark == 'known')} title=\"{escape(token.why)}\">{text}</b>"
    return f"<i>{text}</i>" if token.mark == "word" else text


def _code(row: list[Token]) -> str:
    out, i = [], 0
    while i < len(row):
        end = i
        while end < len(row) and (row[end].gone == row[i].gone or row[end].kind == "blank" and end + 1 < len(row) and row[end + 1].gone == row[i].gone):
            end += 1
        text = "".join(map(_span, row[i:end]))
        out.append(f"<s>{text}</s>" if row[i].gone else text)
        i = end
    return "".join(out)


STYLE = """
:root{color-scheme:light dark;--paper:#fff;--ink:#111;--weak:#666;--line:#d9d9d6;--gone:#efefec;--red:#c01c0c}
@media (prefers-color-scheme:dark){:root{--paper:#121212;--ink:#f1f1ee;--weak:#999;--line:#3a3a3a;--gone:#262626;--red:#ff8370}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0 auto;max-width:1120px;padding:28px clamp(14px,4vw,56px) 72px;background:var(--paper);color:var(--ink);font:17px/1.5 "Libre Franklin","Franklin Gothic",Arial,sans-serif}
p,ul,h1,h2,h3,pre{margin:0;padding:0}
.top{font-weight:700}
h1{font-size:clamp(24px,4vw,44px);line-height:1.08;letter-spacing:-.02em;font-weight:900;margin:28px 0 6px}
.at{font:14px/1.5 ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}
.is{font-size:clamp(18px,2vw,22px);line-height:1.35;font-weight:600;max-width:46ch;margin-top:20px}
.no{color:var(--red)}
.sum{margin-top:14px;max-width:68ch}
.key{list-style:none;margin-top:24px;border-top:2px solid;max-width:860px}
.key li{display:grid;grid-template-columns:minmax(0,11em) minmax(0,1fr);gap:4px 20px;padding:9px 0;border-bottom:1px solid var(--line);font-size:16px;line-height:1.4}
code,.words pre{font-family:ui-monospace,Menlo,Consolas,monospace;font-variant-ligatures:none;tab-size:4;direction:ltr;unicode-bidi:bidi-override;white-space:pre-wrap;overflow-wrap:anywhere}
.l code{padding-left:6ch;text-indent:-6ch}
.key code{font-size:14px;line-height:1.6}
b{font-weight:800}
b.k{text-decoration:underline;text-underline-offset:.22em;text-decoration-thickness:1px}
code i{color:var(--weak)}
s{text-decoration:none;background:var(--gone);color:var(--weak)}
s b,s b.k{font-weight:400}
em{font-style:normal;font-weight:700;color:var(--red)}
.look{margin-top:26px;border-left:4px solid var(--red);padding-left:16px;max-width:80ch}
.look h2{font-size:18px}
.look ul{padding-left:1.1em}
.look li{margin-top:6px;overflow-wrap:anywhere}
.file{margin-top:44px}
.file h2{font-size:16px;font-weight:400;border-bottom:2px solid;padding-bottom:6px;margin-bottom:8px}
.l{display:grid;grid-template-columns:4.2ch minmax(0,1fr);gap:0 14px;font:13.5px/1.6 ui-monospace,Menlo,Consolas,monospace}
.n{color:var(--weak);text-align:right;user-select:none;-webkit-user-select:none}
.l:target{outline:2px solid}
.say{font-size:14px;line-height:1.4;margin:10px 0 3px calc(4.2ch + 8px);padding-left:10px;border-left:3px solid var(--weak);max-width:80ch;overflow-wrap:anywhere}
.here{border-color:var(--ink);font-weight:700}
.void{color:var(--weak);font-size:13px;margin:3px 0 3px calc(4.2ch + 8px);padding-left:10px}
details{margin-top:48px;border:2px solid;padding:0 16px}
summary{position:sticky;top:0;background:var(--paper);font-weight:800;font-size:18px;line-height:1.3;padding:14px 0;cursor:pointer}
.words h3{font-size:15px;font-weight:400;margin-top:18px}
.words div{display:grid;grid-template-columns:5.5em minmax(0,1fr);gap:2px 14px;border-top:1px solid var(--line);padding:8px 0;font-size:14px}
.words pre{font-size:13px;line-height:1.5}
.end{margin-top:40px;border-top:2px solid;padding-top:14px;max-width:72ch;font-size:16px}
.end p+p{margin-top:10px}
a{color:inherit;text-underline-offset:3px}
:focus-visible{outline:3px solid;outline-offset:3px}
@media (max-width:560px){.l{font-size:12px;grid-template-columns:3.4ch minmax(0,1fr);gap:0 9px}.l code{padding-left:3ch;text-indent:-3ch}.say,.void{margin-left:0}.key li,.words div{grid-template-columns:minmax(0,1fr)}}
@media print{details{display:none}}
"""


def _way(view: View) -> str:
    """Where the contract itself begins, however much stands before it."""
    for number, page in enumerate(view.pages):
        for line, labels in page.labels.items():
            if any(kind == "here" for kind, _ in labels):
                return f'<p class="sum"><a href="#f{number}L{line}">The contract itself begins in line {line} of <code><i>{_safe(page.name)}</i></code>.</a></p>'
    return ""


def html(view: View) -> str:
    """One page that needs nothing else: no script, nothing from outside. All text of the answer goes through _safe or _span."""
    policy = f"default-src 'none'; style-src 'sha256-{base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()}'; base-uri 'none'; form-action 'none'"
    marks = {t.mark for p in view.pages for t in p.tokens}
    key = [("<b>rescue_x7Kq2a</b>", "This name fits an id in the deployed code. An id has only four bytes, so other names can be found that fit it too.")]
    if "known" in marks:
        key.append(("<b class=k>transfer</b>", "Underlined: public lists of names have it for this id as well." if view.counts["events"] == 0 else
                    "Underlined: public lists of names have it for this id as well, or it is an event, whose whole hash is in the code."))
    key.append(("<i>checkOwner</i>", "The miner’s word. Nothing in the deployed code confirms it."))
    if view.counts["texts"] + view.counts["loose texts"]:
        key.append(("&quot;a text&quot; <i>&quot;a text&quot;</i>", "Upright: these letters are in the deployed code. That does not make them true. Slanted and pale: they were not found there."))
    if any(t.gone for p in view.pages for t in p.tokens):
        key.append(("<s>owner = msg.sender;</s>", "Shaded: this is not in the program."))
    out = [f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex">
<title>{escape(view.address)}: a source without the miner’s comments</title>
<style>{STYLE}</style>
</head>
<body>
<p class="top">Missing Source</p>
<main>
<h1>The code first. The miner’s words last.</h1>
<p class="at">{escape(view.address)}, solc {_safe(view.compiler)}{f"<br>answer {escape(view.digest)}" if view.digest else ""}</p>
<p class="is{"" if view.exact else " no"}">{status(view)}</p>
<p class="sum">{escape(summary(view))}</p>
{_way(view)}
<ul class="key">""", *(f"<li><code>{sample}</code><span>{text}</span></li>" for sample, text in key), "</ul>"]
    if view.notes:
        out += ["<section class=\"look\"><h2>Look twice</h2><ul>", *(f"<li>{_safe(note)}</li>" for note in view.notes), "</ul></section>"]
    for number, page in enumerate(view.pages):
        out.append(f"<section class=\"file\"><h2>File <code><i>{_safe(page.name)}</i></code></h2>")
        for first, last, row in _rows(page):
            if row is None:
                out.append(f"<p class=\"void\">lines {first} to {last}: comments or nothing</p>")
                continue
            out += [f"<p class=\"say {kind}\">{_safe(text)}</p>" for kind, text in page.labels.get(first, ())]
            out.append(f"<div class=\"l\" id=\"f{number}L{first}\"><span class=\"n\">{first}</span><code>{_code(row)}</code></div>")
        out.append("</section>")
    if view.counts["comments"]:
        out.append(f"<details class=\"words\"><summary>{WORDS}</summary>")
        for number, page in enumerate(view.pages):
            if page.comments:
                out.append(f"<h3>In <code>{_safe(page.name)}</code></h3>")
                out += [f"<div><span>line {line}</span><pre>{_safe(text)}</pre></div>" for line, text in page.comments]
        out.append("</details>")
    out.append("""<div class="end">
<p>A name that fits is still only a name. Nothing makes a function do what it is called. What it does stands in its lines.</p>
<p>The compiler proves the program and says nothing about words. This page takes them out of the way. It does not say whether the program is safe.</p>
<p>Anybody can make it again from the answer and the chain, with <code>missing read</code> from <a href="https://github.com/nobosslab/missing-source">our code</a>.</p>
</div>
</main>
</body>
</html>
""")
    return "\n".join(out)


def text(view: View, colour: bool = False, words: bool = False) -> str:
    """The same for a terminal. Without colours a question mark stands behind the miner's word."""
    def paint(code: str, what: str) -> str:
        return f"\x1b[{code}m{what}\x1b[0m" if colour and what else what

    def show(token: Token) -> str:
        what = "".join(f"<{piece}>" if named else piece for named, piece in _pieces(token))
        if token.mark in ("known", "fits"):
            return paint("1;4" if token.mark == "known" else "1", what)
        if token.mark == "word":
            return paint("2;3", what) if colour else what + "?"
        return paint("2", what) if token.gone else what

    def line(row: list[Token]) -> str:
        if colour or all(t.gone for t in row if t.kind != "blank") or not any(t.gone for t in row):
            return "".join(map(show, row))
        said, inside = "", False
        for token in row:
            if token.gone != inside and token.kind != "blank":
                said, inside = said + ("[-" if token.gone else "-]"), token.gone
            said += show(token)
        return said + "-]" * inside

    out = [f"{view.address}  solc {plain(view.compiler)}", status(view), summary(view)]
    out.append(("Bold: the name fits an id of four bytes in the deployed code; others can fit it too. Underlined: public lists have it as well, or it is an event.\n"
                "Pale: the miner’s word." if colour else "A question mark behind a name: the miner’s word. No mark: it fits an id of four bytes in the deployed code; others can fit it too.")
               + " A name that fits is still only a name.\nA bar beside a line: it, or its part in [- -], is not in the program.")
    out += [f"! {plain(note)}" for note in view.notes]
    for page in view.pages:
        out.append(f"\n===== {plain(page.name)}")
        for first, last, row in _rows(page):
            if row is None:
                out.append(paint("2", f"      lines {first} to {last}: comments or nothing"))
                continue
            out += [f"      -- {plain(said)}" for _, said in page.labels.get(first, ())]
            out.append(f"{first:5} {'|' if any(t.gone for t in row) else ' '} " + line(row))
    if words and view.counts["comments"]:
        out.append(f"\n===== {WORDS}")
        out += [f"{plain(page.name)}, line {line}: {plain(said)}" for page in view.pages for line, said in page.comments]
    elif view.counts["comments"]:
        out.append("\nThe comments are left out. --words prints them: they are the miner’s words, and nobody has checked them.")
    return "\n".join(out)
