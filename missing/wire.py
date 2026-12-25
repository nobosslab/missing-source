"""How answers travel: a digest on Bittensor first, the files over https afterwards.

A miner keeps one growing list of answers. Files are named by their SHA-256, so a file that was
changed after the commitment simply does not exist for a validator."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from bittensor.keyfiles import Keypair

CHANNEL = dict(mechid=0, channel=0)
MAX_FILE = 2_000_000
MAX_LIST = 2_000
MAX_SECONDS = 30  # for one file; a server that sends a byte now and then would hold everybody up
FREE = 12_000  # blocks: the public node of the test network gives these at any speed, older ones about 30 a minute
_NOTE = re.compile(r"ms1:([0-9a-f]{64}):(https?://[^\s]{4,200})")


class Unreachable(Exception):
    pass


@dataclass(frozen=True)
class Note:
    """What a miner writes on chain."""
    digest: str
    base: str

    def text(self) -> str:
        return f"ms1:{self.digest}:{self.base}"

    @staticmethod
    def parse(text: str | None) -> "Note | None":
        found = _NOTE.fullmatch(text or "")
        return Note(found[1], found[2].rstrip("/")) if found else None


def pack(value) -> bytes:
    """One way to write a file, so that equal content has an equal digest."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def make_list(hotkey: str, answers: list[dict], before: tuple[int, str] | None = None) -> bytes:
    """The hotkey is inside, so nobody can point at another miner's list and call it theirs. `before` is the
    block and the digest of the miner's previous list: with it the date of every answer can be proved later."""
    return pack({"hotkey": hotkey, "before": list(before) if before else None,
                 "answers": [{"address": a["address"].lower(), "sha256": digest(pack(a))} for a in answers]})


def read_list(raw: bytes, hotkey: str) -> tuple[list[tuple[str, str]], tuple[int, str] | None]:
    listed = json.loads(raw)
    if not isinstance(listed, dict) or listed.get("hotkey") != hotkey or not isinstance(listed.get("answers"), list):
        raise ValueError("not this miner's list")
    rows = []
    for row in listed["answers"][:MAX_LIST]:
        if isinstance(row, dict) and re.fullmatch(r"0x[0-9a-f]{40}", str(row.get("address"))) \
                and re.fullmatch(r"[0-9a-f]{64}", str(row.get("sha256"))):
            rows.append((row["address"], row["sha256"]))
    match listed.get("before"):
        case [int(block), str(name)] if block > 0 and re.fullmatch(r"[0-9a-f]{64}", name):
            return rows, (block, name)
    return rows, None


async def patient(ask):
    """When a node wants us to go slower, we wait: up to five minutes for one answer."""
    for pause in [10] * 30 + [0]:
        try:
            return await ask()
        except Exception as problem:
            if not pause or "rate limit" not in str(problem):
                raise
            await asyncio.sleep(pause)


async def raw_block(chain, number: int) -> tuple[str, list[bytes]]:
    """Hash and plain transactions of a block. Every node keeps them, also when it dropped the old state."""
    async def ask():
        node = chain._substrate.raw  # the SDK has no public way to these bytes; its version is pinned
        name = await node.rpc_request("chain_getBlockHash", [number])
        block = await node.rpc_request("chain_getBlock", [name])
        return name, [bytes.fromhex(text[2:]) for text in block["block"]["extrinsics"]]
    return await patient(ask)


def made_at(texts: list[bytes]) -> float:
    """When a block was made: its first entry is always the time, in thousandths of a second."""
    if texts[0][-7] != 0x0B:  # says that a number of six bytes follows
        raise ValueError("this block does not begin with its time")
    return int.from_bytes(texts[0][-6:], "little") / 1000


async def time_of(chain, number: int) -> float:
    return made_at((await raw_block(chain, number))[1])


async def block_at(chain, moment: float, head: int) -> int:
    """The first block made at or after a moment. `head` is any block after it."""
    late = made_at((await raw_block(chain, head))[1]) - moment
    low, high = max(1, head - int(late // 12) - 1), head  # blocks are at least 12 seconds apart
    while low < high:
        middle = (low + high) // 2
        if made_at((await raw_block(chain, middle))[1]) < moment:
            low = middle + 1
        else:
            high = middle
    return low


def promised_in(transactions: list[bytes], hotkey: str, name: str) -> bool:
    """Did this hotkey's promise of this list stand in the block?"""
    key = Keypair(ss58_address=hotkey).public_key
    return any(b"ms1:" + name.encode() + b":" in text and key in text for text in transactions)


def fetch(base: str, name: str, *, local: bool = False) -> bytes:
    """Get one file and check it against its name. Addresses inside a private network are refused,
    and the connection goes to the very address that was checked."""
    url = urlsplit(f"{base}/{name}.json")
    host = url.hostname or ""
    headers, extensions, target = {}, {}, url.geturl()
    if not local:
        if url.scheme != "https":
            raise Unreachable("only https")
        try:
            found = {info[4][0] for info in socket.getaddrinfo(host, url.port or 443, type=socket.SOCK_STREAM)}
        except OSError as problem:
            raise Unreachable(str(problem)) from None
        if not found or not all(ipaddress.ip_address(ip).is_global for ip in found):
            raise Unreachable("not a public address")
        ip = sorted(found)[0]
        target = url._replace(netloc=(f"[{ip}]" if ":" in ip else ip) + f":{url.port or 443}").geturl()
        headers, extensions = {"host": url.netloc}, {"sni_hostname": host}
    raw, end = bytearray(), time.monotonic() + MAX_SECONDS
    try:
        with (httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client,
              client.stream("GET", target, headers=headers, extensions=extensions) as answer):
            if answer.status_code != 200:
                raise Unreachable(f"status {answer.status_code}")
            for part in answer.iter_bytes():
                raw += part
                if len(raw) > MAX_FILE:
                    raise Unreachable("too large")
                if time.monotonic() > end:
                    raise Unreachable("too slow")
    except httpx.HTTPError as problem:
        raise Unreachable(str(problem) or type(problem).__name__) from None
    if digest(bytes(raw)) != name:
        raise Unreachable("the file is not what was promised")
    return bytes(raw)
