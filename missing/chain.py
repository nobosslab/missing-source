"""Reading Ethereum over plain JSON-RPC."""
import json
import os
import time

import httpx
from eth_hash.auto import keccak

from .witness import Unsettled, company, put_aside, usable

RPC = os.environ.get("ETH_RPC", "https://ethereum-rpc.publicnode.com")
# These serve old state without a key. The first one is used, the others stand in.
ARCHIVES = [
    "https://gateway.tenderly.co/public/mainnet",
    "https://eth.drpc.org",
    "https://rpc.mevblocker.io",
    "https://eth-mainnet.public.blastapi.io",
]
LONGEST, BYTES = 60, 2**26  # seconds and bytes of one reply; four full blocks are about 8 MB
_http = httpx.Client(timeout=40, limits=httpx.Limits(max_connections=8))


def post(http: httpx.Client, url: str, body, timeout: float):
    """The timeout of httpx is for each piece. A node that sends a byte now and then could hold a caller for ever."""
    end, raw = time.monotonic() + LONGEST, bytearray()
    with http.stream("POST", url, json=body, timeout=timeout) as reply:
        for piece in reply.iter_bytes():
            raw += piece
            if time.monotonic() > end or len(raw) > BYTES:
                raise httpx.ReadTimeout("the reply does not end")
        if not isinstance(said := json.loads(raw), list):  # an error for the whole batch
            reply.raise_for_status()
            raise ValueError(str(said)[:200])
    return said


def rpc_many(calls: list[tuple[str, list]], url: str | None = None) -> list:
    """Send one batch and return the results in the order asked."""
    body = [dict(jsonrpc="2.0", id=i, method=m, params=p) for i, (m, p) in enumerate(calls)]
    error: object = None
    for attempt in range(5):
        try:
            rows = {row["id"]: row for row in post(_http, url or RPC, body, 40)}
            bad = [row["error"] for row in rows.values() if "error" in row]
            if bad:
                raise RuntimeError(bad[0])
            return [rows[i]["result"] for i in range(len(calls))]
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as problem:
            error = problem
            time.sleep(0.5 * 2**attempt)
    raise RuntimeError(f"the Ethereum node did not answer: {error}")


def many(calls: list[tuple[str, list]], url: str | None = None, size: int = 50) -> list:
    return [row for i in range(0, len(calls), size) for row in rpc_many(calls[i : i + size], url)]


def rpc(method: str, *params, url: str | None = None):
    return rpc_many([(method, list(params))], url)[0]


def old(method: str, *params):
    """The same for old state: the first archive that answers."""
    for url in usable(ARCHIVES):
        try:
            return rpc(method, *params, url=url)
        except RuntimeError as problem:
            error = problem
    raise error


def code_at(address: str, block: int | str = "latest", *, archive: bool = False) -> bytes:
    tag = hex(block) if isinstance(block, int) else block
    return bytes.fromhex((old if archive else rpc)("eth_getCode", address, tag)[2:])


def code_with(true: str, address: str, block: int, sure: bool = True, say=print) -> bytes:
    """The code that has this hash, from whichever node gives it. Deployed code stays as it is, so today's will do, which every
    node has. The archives are asked at the block, in case the contract is gone. Not `sure`: only one node told the hash, so
    another code is one word against another."""
    end: object = None
    for url, tag in [(RPC, "latest"), *((url, hex(block)) for url in ARCHIVES)]:
        if url not in usable([url, *ARCHIVES]):
            continue
        try:
            code = bytes.fromhex(rpc("eth_getCode", address, tag, url=url)[2:])
        except (RuntimeError, ValueError, TypeError) as problem:
            end = problem
            continue
        if keccak(code).hex() == true:
            return code
        if code and not sure:
            raise Unsettled(f"{company(url)} gives another code for {address} than the only node that told its hash")
        if code:  # none at all can mean that it is gone, or that the node does not have that block
            say(f"{company(url)} gives a false code for {address}, the other Ethereum nodes agree on another. It is left out for a day")
            put_aside(company(url))
    raise Unsettled(f"no Ethereum node gives the code of {address}: {end}")
