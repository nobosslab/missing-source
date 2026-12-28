"""Look up earlier work on testnet 763 before making a new promise. No key, chain calls or miner downloads."""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import timezone

from . import results
from .results import Unavailable


def _index(rows: list[dict]) -> dict:
    if not rows:
        raise Unavailable("empty report")
    by_address = defaultdict(dict)
    seen = set()
    for row in rows:
        key = row["block"], row["hotkey"], row["digest"]
        if key in seen:
            raise Unavailable("duplicate submission in a report")
        seen.add(key)
        if "share" not in row or "exact" not in row:
            raise Unavailable("missing grade in a report")
        share = row["share"]
        if row["score"] is None:
            if share is not None:
                raise Unavailable("unexpected share on an ungraded submission")
        elif type(share) not in (int, float) or not 0 <= share <= 1:
            raise Unavailable("invalid share in a report")
        points = row.get("points")
        if type(points) not in (int, float) or not 0 <= points < math.inf or (points and not row["score"]):
            raise Unavailable("invalid points in a report")
        by_address[row["contract"].lower()][key] = row
    return by_address


class Reports:
    """Compare one address at a time. An unrelated hand-in on one machine should not hide an agreed result."""
    def __init__(self, where: str | None = None):
        self.by_machine, self.times = [], []
        reports = [results.report(where, "test", 763, name, named=True) for name in ("one", "two")]
        for rows, when in reports:
            results.Status(None, False, when).check_time()
            self.times.append(when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"))
            self.by_machine.append(_index(rows))

    def status(self, address: str) -> dict:
        if not re.fullmatch("0x[0-9a-fA-F]{40}", address):
            raise Unavailable("use an Ethereum contract address, 0x and 40 hex digits")
        address = address.lower()
        a, b = [m.get(address, {}) for m in self.by_machine]
        if a.keys() != b.keys():
            raise Unavailable("the two reports have different submissions for this address")
        for key, row in a.items():
            other = b[key]
            if any(row[k] != other[k] for k in ("score", "exact", "points", "share")) or (
                    row["score"] is None and row["why"] != other["why"]):
                raise Unavailable("the two reports disagree about this address")
        rows = [a[k] for k in sorted(a)]
        status = results.score_for(address, rows, None)
        first = status.best
        full = first and first["score"] == 1
        state = "solved" if full else "waiting" if status.waiting else "partial" if first else "no_score"
        return dict(address=address, state=state, rounds=self.times, submissions=len(rows),
                    skipped_solved=sum(r.get("why") == "not judged, solved before" and r["score"] is None for r in rows),
                    best=None if not first else {k: first[k] for k in ("score", "exact", "block", "digest", "points")})


def description(record: dict) -> str:
    top = record["best"]
    if record["state"] == "solved":
        return f"Score 1 at promise block {top['block']:,}. Another submission cannot earn points here."
    if record["state"] == "waiting":
        return "At least one submission is waiting for a verdict. Check again before you commit."
    if record["state"] == "partial":
        return f"Best published score {top['score']:.6g} at promise block {top['block']:,}. Only an improvement can earn points."
    return "No positive score in these reports. Check the current board or order before starting."


def run(args) -> None:
    addresses = [a.strip().lower() for a in args.address]
    try:
        if any(not re.fullmatch("0x[0-9a-f]{40}", a) for a in addresses):
            raise Unavailable("use an Ethereum contract address, 0x and 40 hex digits")
        reports = Reports(args.published)
        records = [reports.status(a) for a in addresses]
    except Unavailable as e:
        if args.json:
            print(json.dumps({"state": "unknown", "why": str(e)}))
            raise SystemExit(2) from None
        raise SystemExit(f"Unknown. {e}. Check both reports again before committing.") from None
    if args.json:
        print(json.dumps(records))
        return
    print("Testnet 763. Latest rounds from two Lab machines:", " and ".join(reports.times))
    for record in records:
        print(record["address"], description(record))
        print(f"  {record['submissions']} submissions, {record['skipped_solved']} skipped as already solved.")
        if record["best"]:
            print("  Answer digest", record["best"]["digest"])
    print("Reports can lag. This checks prior scores only. It cannot confirm eligibility or reserve an order.")
    print("Subnet points are for test coins. Elgora 19 has no new places and is judged separately.")
