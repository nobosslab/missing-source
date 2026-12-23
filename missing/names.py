"""Names for ids: known ones from public databases, made-up ones for functions nobody knows."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from eth_hash.auto import keccak

SERVICES = (
    "https://api.openchain.xyz/signature-database/v1/lookup",
    "https://api.4byte.sourcify.dev/signature-database/v1/lookup",
)
BATCH = 50
ASK_AGAIN = 7 * 86400  # an id nobody knew may be known a week later
SIGNATURE = re.compile(r"[A-Za-z_$][\w$]*\([\w$,()\[\]]*\)", re.ASCII)
TYPE = re.compile(r"(address|bool|string|function|bytes([1-9]|[12]\d|3[0-2])?|u?int(\d+)?)(\[\d*\])*")

ERRORS = {"0x08c379a0": ["Error(string)"], "0x4e487b71": ["Panic(uint256)"]}
ADDRESSES = {
    0xC02AAA39B223FE8D0A0E5C4F27EAD9083C756CC2: "WETH",
    0xA0B86991C6218B36C1D19D4A2E9EB0CE3606EB48: "USDC",
    0xDAC17F958D2EE523A2206206994597C13D831EC7: "USDT",
    0x6B175474E89094C44DA98B954EEDEAC495271D0F: "DAI",
    0x5C69BEE701EF814A2B6A3EDD4B1652CB9CC5AA6F: "UniswapV2Factory",
    0x7A250D5630B4CF539739DF2C5DACB4C659F2488D: "UniswapV2Router02",
    0x1F98431C8AD98523631AE4A59F267346EA31F984: "UniswapV3Factory",
    0xE592427A0AECE92DE3EDEE1F18E0157C05861564: "UniswapV3 SwapRouter",
    0x000000000022D473030F116DDEE9F6B43AC78BA3: "Permit2",
    0xEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEE: "native coin placeholder",
}


def _hash(text: str) -> int:
    return int.from_bytes(keccak(text.encode()), "big")


def _known_words() -> dict[int, str]:
    words = {
        _hash(f"eip1967.proxy.{what}") - 1: f"EIP-1967 {what} slot"
        for what in ("implementation", "admin", "beacon", "rollback")
    }
    words[_hash("PROXIABLE")] = 'keccak256("PROXIABLE"), EIP-1822 slot'
    words[_hash("org.zeppelinos.proxy.implementation")] = "old OpenZeppelin implementation slot"
    words[_hash("")] = 'keccak256("")'
    for role in ("MINTER", "PAUSER", "BURNER", "UPGRADER", "ADMIN", "OPERATOR", "MANAGER", "KEEPER", "SNAPSHOT",
                 "PROPOSER", "EXECUTOR", "CANCELLER", "TIMELOCK_ADMIN", "GOVERNOR", "GUARDIAN", "WITHDRAWER"):
        words[_hash(role + "_ROLE")] = f'keccak256("{role}_ROLE")'
    for store in ("Initializable", "Ownable", "Ownable2Step", "AccessControl", "AccessControlEnumerable", "Pausable",
                  "ReentrancyGuard", "ERC20", "ERC721", "ERC721Enumerable", "ERC721URIStorage", "ERC1155", "ERC4626",
                  "EIP712", "Nonces", "Votes", "ERC20Capped", "ERC2981"):
        inner = (_hash(f"openzeppelin.storage.{store}") - 1).to_bytes(32, "big")
        words[int.from_bytes(keccak(inner), "big") & ~0xFF] = f"openzeppelin.storage.{store} slot"
    for text in (
        "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)",
        "EIP712Domain(string name,uint256 chainId,address verifyingContract)",
        "Permit(address owner,address spender,uint256 value,uint256 nonce,uint256 deadline)",
        "Delegation(address delegatee,uint256 nonce,uint256 expiry)",
    ):
        words[_hash(text)] = f'keccak256("{text}")'
    return words


WORDS = _known_words()


class Names:
    """Answers are kept in one file, so the same id is asked once."""

    def __init__(self, folder: Path, online: bool = True):
        self.path = folder / "names.json"
        self.online = online
        self.kept: dict[str, dict] = {"function": {}, "event": {}}
        try:
            self.kept |= json.loads(self.path.read_text())
        except (OSError, ValueError):
            pass

    def learn(self, functions=(), events=()) -> None:
        """Fetch what is not known yet. Without network everything goes on, only without new names."""
        old = time.time() - ASK_AGAIN
        for kind, ids in (("function", functions), ("event", events)):
            kept = self.kept[kind]
            ask = [i for i in dict.fromkeys(ids) if not (kept.get(i, {}).get("names") or kept.get(i, {}).get("asked", 0) > old)]
            for start in range(0, len(ask), BATCH):
                self._ask(kind, ask[start : start + BATCH])

    def _ask(self, kind: str, ids: list[str]) -> None:
        found: dict[str, list[str]] = {}
        heard = 0
        for service in SERVICES if self.online else ():
            left = [i for i in ids if not found.get(i)]
            if not left:
                break
            try:
                answer = httpx.get(service, params={kind: ",".join(left), "filter": "true"}, timeout=15)
                answer.raise_for_status()
                rows = answer.json()["result"][kind]
                found |= {i: _sound(i, rows.get(i)) for i in left}
                heard += 1
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as problem:
                print(f"no names from {service.split('/')[2]}: {type(problem).__name__}", file=sys.stderr)
        if self.online and not heard:
            self.online = False  # do not wait for the next batches either
        # "Nobody knows it" is only worth keeping when both were asked.
        fresh = {i: {"names": found.get(i, []), "asked": int(time.time())} for i in ids if found.get(i) or heard == len(SERVICES)}
        if fresh:
            self.kept[kind] |= fresh
            self.path.parent.mkdir(parents=True, exist_ok=True)
            part = self.path.with_suffix(f".{os.getpid()}.part")
            part.write_text(json.dumps(self.kept, indent=0, sort_keys=True))
            part.replace(self.path)

    def function(self, id: str) -> list[str]:
        return ERRORS.get(id) or self.kept["function"].get(id, {}).get("names", [])

    def event(self, id: str) -> list[str]:
        return self.kept["event"].get(id, {}).get("names", [])


def _sound(id: str, rows) -> list[str]:
    """Anybody can add to these databases, so a name must look like one and really have the id."""
    rows = rows or []
    rows = [row for row in rows if row.get("hasVerifiedContract")] or rows
    names = [row["name"] for row in rows if isinstance(row.get("name"), str)]
    return [n for n in names if len(n) < 400 and SIGNATURE.fullmatch(n) and "0x" + keccak(n.encode()).hex()[: len(id) - 2] == id][:5]


def canonical(args: str) -> str:
    """The argument types as they are hashed: `uint` is uint256, and there are no blanks or names."""
    args = args.strip()
    if args.startswith("(") and args.endswith(")") and args.count("(") == 1:
        args = args[1:-1]
    parts = []
    for part in re.split(r"([(),])", args):
        word = re.sub(r"\s+payable$", "", part.strip())
        word = re.sub(r"^(u?int)(?=\[|$)", r"\g<1>256", word)
        if word and word not in "()," and not TYPE.fullmatch(word) and not re.fullmatch(r"(\[\d*\])+", word):
            raise ValueError(f"{word!r} is not an ABI type (write a struct as a tuple, an enum as uint8, a contract as address)")
        parts.append(word)
    text = "".join(parts)
    if text.count("(") != text.count(")") or re.search(r",,|\(,|,\)|^,|,$", text):
        raise ValueError("the argument list is not well formed")
    return text


def function_id(signature: str) -> str:
    return "0x" + keccak(signature.encode())[:4].hex()


def invent(id: str, args: str, stem: str, folder: Path, threads: int | None = None) -> str | None:
    """A name `stem_xxxxxx` whose function has the wanted id. Four billion hashes on average, so C does it."""
    if not re.fullmatch(r"0x[0-9a-f]{8}", id):
        raise ValueError("the id must look like 0x75ea0582")
    if not re.fullmatch(r"[A-Za-z_$][\w$]*", stem, re.ASCII):
        raise ValueError("the stem must be a Solidity name")
    tail = f"({canonical(args)})"
    if function_id(stem + tail) == id:
        return stem
    program = _program(folder)
    threads = max(1, min(threads or 64, (os.cpu_count() or 2) // 2))
    # Six characters are 57 billion names, 13 times what a hit takes on average.
    for length in (6, 7):
        run = subprocess.run([*_gently(), program, id, f"{stem}_", tail, str(length), str(threads)], stdout=subprocess.PIPE, text=True)
        if run.returncode not in (0, 1):
            raise RuntimeError("the search program failed")
        name = f"{stem}_{run.stdout.strip()}"
        if run.returncode == 0:
            if function_id(name + tail) != id:
                raise RuntimeError(f"the search program returned a wrong name: {name}")
            return name
    return None


def spell(wanted: list[tuple[str, str]], hints: list[str], folder: Path, threads: int | None = None, deep: bool = False) -> dict[str, list[str]]:
    """Real words put together until they fit: two of the common words and `hints` (three with `deep`, some minutes), up to five of the hints alone.
    `wanted` holds (id, argument types); 0x and 8 digits is a function or an error, 64 digits an event."""
    for id, _ in wanted:
        if not re.fullmatch(r"0x([0-9a-f]{8}|[0-9a-f]{64})", id):
            raise ValueError(f"{id} is neither a function id nor an event hash")
    hints = list(dict.fromkeys(hints))
    if any(not re.fullmatch(r"[A-Za-z0-9$]{1,30}", word) for word in hints):
        raise ValueError("a word may only hold letters and digits")
    common = Path(__file__).with_name("words.txt").read_text().split()
    program, found = _program(folder, "wordsearch.c"), {id: [] for id, _ in wanted}
    threads = max(1, min(threads or 64, (os.cpu_count() or 2) // 2))
    rounds = [(list(dict.fromkeys([*hints, *common])), 1, 3 if deep else 2)]
    if hints:
        rounds.append((hints, 4 if deep else 3, next((n for n in (5, 4) if len(hints) ** n < 3e8), 3)))
    with tempfile.TemporaryDirectory() as place:
        words, targets = Path(place, "words"), Path(place, "targets")
        # An error is written like an event and has an id like a function, so an id of 8 digits is tried both ways.
        targets.write_text("".join(f"{id[2:]} {kind} ({canonical(args)})\n" for id, args in wanted for kind in ("fe" if len(id) == 10 else "e")))
        for vocabulary, least, most in rounds:
            if most < least:
                continue
            words.write_text("\n".join(vocabulary) + "\n")
            run = subprocess.run([*_gently(), program, str(words), str(targets), str(least), str(most), str(threads)],
                                 stdout=subprocess.PIPE, text=True, check=True)
            for line in run.stdout.splitlines():
                id, name = line.split()
                if "0x" + keccak(name.encode()).hex()[: len(id)] == f"0x{id}" and name not in found[f"0x{id}"]:
                    found[f"0x{id}"].append(name)
    return found


def _gently() -> list[str]:
    """In the background: on a Mac this means the slow cores only, so a search never gets in anybody's way."""
    return ["taskpolicy", "-b"] if sys.platform == "darwin" else ["nice", "-n", "19"]


def _program(folder: Path, name: str = "idsearch.c") -> str:
    source, shared = Path(__file__).with_name(name), Path(__file__).with_name("keccak.h")
    made = folder / f"{source.stem}-{hashlib.sha256(source.read_bytes() + shared.read_bytes()).hexdigest()[:12]}"
    if not made.exists():
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not compiler:
            raise RuntimeError("a C compiler (cc) is needed to search for a name")
        folder.mkdir(parents=True, exist_ok=True)
        part = made.with_name(f"{made.name}.{os.getpid()}")
        subprocess.run([compiler, "-O3", "-pthread", "-o", str(part), str(source)], check=True)
        part.replace(made)
    return str(made.resolve())
