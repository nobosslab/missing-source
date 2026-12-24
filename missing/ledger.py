"""Who gets paid. No clock, no network: the same entries in the same order give the same weights."""
from __future__ import annotations

from dataclasses import dataclass, field

WINDOW = 7 * 7200  # blocks: points count for seven days
FLOOR = 500.0  # points per window that pay out everything; below it the rest is burned
MINERS_WEEK = 0.41 * 7200 * 7  # alpha paid to miners in a week at the default split
RETURN = 0.5  # what was burned for a contract comes back to miners at half at most, so doing it for yourself loses money


def points(alpha: float) -> float:
    """What burning this much of the subnet's coin is worth. The same for orders and for the fees of callers (fees.py)."""
    return RETURN * alpha * FLOOR / MINERS_WEEK


@dataclass(frozen=True, order=True)
class Entry:
    """One answer, dated by the block that held its digest."""
    block: int
    hotkey: str
    place: int  # position in the miner's own list
    contract: str
    digest: str


@dataclass(frozen=True)
class Payment:
    block: int
    hotkey: str
    contract: str
    digest: str
    score: float
    points: float


@dataclass
class Ledger:
    worth: dict[str, float] = field(default_factory=dict)  # contract -> points for a perfect answer
    best: dict[str, float] = field(default_factory=dict)
    payments: list[Payment] = field(default_factory=list)
    settled: set[str] = field(default_factory=set)  # digests that were judged

    def open_contract(self, contract: str, worth: float) -> None:
        """The first price stands. It may only rise, when a buyer adds to it."""
        self.worth[contract] = max(worth, self.worth.get(contract, 0.0))

    def settle(self, entry: Entry, score: float, worth: float | None = None) -> float:
        """Pay for the improvement over the best answer so far, and for nothing else.
        Payments for one contract add up to its worth at most, whoever hands in how often.
        `worth` is given when a buyer's order came too late for this answer."""
        if entry.digest in self.settled or entry.contract not in self.worth:
            return 0.0
        self.settled.add(entry.digest)
        before = self.best.get(entry.contract, 0.0)
        if score <= before:
            return 0.0
        self.best[entry.contract] = score
        points = (self.worth[entry.contract] if worth is None else worth) * (score - before)
        self.payments.append(Payment(entry.block, entry.hotkey, entry.contract, entry.digest, score, points))
        return points

    def weights(self, now: int, members: set[str], floor: float = FLOOR, ahead: list[Payment] = ()) -> tuple[dict[str, float], float]:
        """Shares of the miners' pay, and the share that nobody earned. `ahead` is what is paid before it is settled."""
        points: dict[str, float] = {}
        for payment in [*self.payments, *ahead]:
            if now - WINDOW < payment.block <= now:
                points[payment.hotkey] = points.get(payment.hotkey, 0.0) + payment.points
        whole = max(sum(points.values()), floor)
        shares = {hotkey: p / whole for hotkey, p in points.items() if hotkey in members}
        return shares, 1.0 - sum(shares.values())
