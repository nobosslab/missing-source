"""Look up a published decision. A report is a lead, not proof of the miner's work."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bittensor as bt
import httpx

from . import wire

# The public page is normally updated within two hours. Allow one extra hour for publication.
MAX_AGE = timedelta(hours=3)
SKEW = timedelta(minutes=5)


class Unavailable(ValueError):
    """We cannot tell the buyer that it is worth ordering."""


@dataclass(frozen=True)
class Status:
    best: dict | None
    waiting: bool
    when: datetime | None

    def check_time(self) -> None:
        if self.when is None or self.when.utcoffset() is None:
            raise Unavailable("the verdicts have no time with a time zone")
        age = datetime.now(timezone.utc) - self.when
        if age > MAX_AGE or age < -SKEW:
            raise Unavailable("the last round is over three hours old or in the future")


def _valid(row: dict) -> bool:
    if not (isinstance(row, dict) and re.fullmatch("0x[0-9A-Fa-f]{40}", str(row.get("contract")))
            and isinstance(row.get("digest"), str) and re.fullmatch("[0-9a-f]{64}", row["digest"])
            and isinstance(row.get("hotkey"), str) and row["hotkey"].strip()
            and type(row.get("block")) is int and row["block"] > 0 and "score" in row):
        return False
    score, exact = row["score"], row.get("exact")
    if score is None:
        return exact is None and row.get("why") in ("waits", "not on a board", "not judged, solved before")
    # An exact answer can lose points for assembly. A non-exact one never earns over half.
    return type(score) in (float, int) and type(exact) is bool and 0 <= score <= (1 if exact else 0.5)


def report(where: str | None, network: str, netuid: int, machine: str = "one", *, named: bool = False) -> tuple[list[dict], datetime | None]:
    """The miner checks both reports. Previously published copies used by read and orders need no machine name."""
    from .audit import PUBLISHED, get  # audit itself reads orders

    where = (where or PUBLISHED).rstrip("/")
    default = (network, netuid) == ("test", 763)
    if not default and where == PUBLISHED:
        raise Unavailable("give --published with verdicts for this network and subnet")
    try:
        book = json.loads(get(where, f"verdicts/{machine}.json") or b"null")
        if not isinstance(book, dict) or not isinstance(book.get("verdicts"), list):
            raise Unavailable("no list of verdicts")
        if named and book.get("validator") != machine:
            raise Unavailable("wrong machine name on the report")
        # Early testnet 763 publications predate explicit network metadata.
        if (type(book.get("netuid", 763)) is not int or book.get("network", "test") != network or book.get("netuid", 763) != netuid
                or not default and not {"network", "netuid"} <= book.keys()):
            raise Unavailable("verdicts for a different network or subnet")
        when = datetime.fromisoformat(book["last_round"]) if book.get("last_round") is not None else None
        rows = book["verdicts"]
        if not all(map(_valid, rows)):
            raise Unavailable("invalid row in the verdicts")
        return rows, when
    except Unavailable:
        raise
    except (httpx.HTTPError, OSError, TypeError, ValueError, RecursionError, OverflowError) as problem:
        raise Unavailable("could not read the verdicts") from problem


def score_for(contract: str, rows: list[dict], when: datetime | None) -> Status:
    matching = [v for v in rows if v["contract"].lower() == contract.lower()]
    best = max((v for v in matching if v["score"]), default=None,
               key=lambda v: (v["score"], v["exact"], -v["block"]))
    pending = {v["why"] for v in matching if v["score"] is None}
    if "not judged, solved before" in pending and not (best and best["score"] == 1):
        raise Unavailable("the verdicts refer to a missing solution")
    return Status(best, "waits" in pending, when)


def find(contract: str, where: str | None, network: str, netuid: int, *, fresh: bool = False) -> Status:
    status = score_for(contract, *report(where, network, netuid))
    if fresh:
        status.check_time()
    return status


async def _promise(row: dict, network: str, netuid: int) -> wire.Note:
    """Read the actual channel at the block named in the verdict, even if the miner has moved on."""
    async with bt.Subtensor(network) as chain:
        if row["block"] > await chain.finalized_block():
            raise Unavailable("the promise block is not final")
        commit = await chain.identity.channel_commitment(hotkey_ss58=row["hotkey"], netuid=netuid,
                                                         block=row["block"], **wire.CHANNEL)
        if not commit or commit.block != row["block"] or not (note := wire.Note.parse(commit.data)):
            raise Unavailable("no matching miner promise at this block")
        return note


def answer(contract: str, row: dict, mirror: str | None, network: str, netuid: int) -> dict:
    """A mirror is checked by digest. Direct reads also check the historical promise and the list."""
    name = row["digest"]
    try:
        if mirror is None:
            note = asyncio.run(_promise(row, network, netuid))
            rows, _ = wire.read_list(wire.fetch(note.base, note.digest), row["hotkey"])
            if (contract.lower(), name) not in rows:
                raise Unavailable("the answer is absent from the miner's promised list")
            raw = wire.fetch(note.base, name)
        else:
            raw = wire.fetch(mirror.rstrip("/"), name)
        got = json.loads(raw)
    except Unavailable:
        raise
    except (wire.Unreachable, bt.ChainError, httpx.HTTPError, OSError, ValueError, TypeError, RecursionError) as problem:
        if mirror is not None:
            raise Unavailable("no usable answer at this mirror. To contact the miner's server directly use --from-miner") from problem
        raise Unavailable("could not read the miner's promise, list or answer") from problem
    if not isinstance(got, dict) or str(got.get("address")).lower() != contract.lower():
        raise Unavailable("the answer names a different contract address")
    return got
