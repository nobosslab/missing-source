"""Reading Ethereum over plain JSON-RPC."""
import os
import time

import httpx

RPC = os.environ.get("ETH_RPC", "https://ethereum-rpc.publicnode.com")
# These serve old state without a key. The first one is used, the others stand in.
ARCHIVES = [
    "https://gateway.tenderly.co/public/mainnet",
    "https://eth.drpc.org",
    "https://rpc.mevblocker.io",
    "https://eth-mainnet.public.blastapi.io",
]
_http = httpx.Client(timeout=40, limits=httpx.Limits(max_connections=8))


def rpc_many(calls: list[tuple[str, list]], url: str | None = None) -> list:
    """Send one batch and return the results in the order asked."""
    body = [dict(jsonrpc="2.0", id=i, method=m, params=p) for i, (m, p) in enumerate(calls)]
    error: object = None
    for attempt in range(5):
        try:
            answer = _http.post(url or RPC, json=body)
            answer.raise_for_status()
            rows = {row["id"]: row for row in answer.json()}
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
    for url in ARCHIVES:
        try:
            return rpc(method, *params, url=url)
        except RuntimeError as problem:
            error = problem
    raise error


def code_at(address: str, block: int | str = "latest", *, archive: bool = False) -> bytes:
    tag = hex(block) if isinstance(block, int) else block
    return bytes.fromhex((old if archive else rpc)("eth_getCode", address, tag)[2:])
