"""Planting a contract of one's own loses money."""
import random
from datetime import date
from types import SimpleNamespace as Thing

import pytest

from missing import fees
from missing.board import MIN_BLOCKS, MIN_USERS
from missing.ledger import FLOOR, MINERS_WEEK

DAY, DAYS, READ = 7200, 14, 300


def planted(calls: int, luck: int, wallets: int = 50) -> tuple[float, float]:
    """Somebody calls his contract `calls` times in one day, each call burns 1, and it stays on the first board that
    lists it. What does half of the estimate bring, from that board's own sample, and drawn once and apart?"""
    made = {i * DAY // calls: i % wallets for i in range(calls)}
    apart = sum(n in made for n in fees.choose(f"{luck}:fees", 0, DAY, fees.PER_DAY)) * DAY / fees.PER_DAY
    for day in range(1, DAYS + 1):
        hits = [made[n] for n in fees.choose(f"{luck}:{day}", (day - DAYS) * DAY, day * DAY, READ) if n in made]
        if len(hits) >= MIN_BLOCKS and len(set(hits)) >= MIN_USERS:
            return len(hits) * DAYS * DAY / READ / 2, apart / 2
    return 0, 0


@pytest.mark.parametrize("calls", [200, 400, 1500])
def test_a_planter_gets_back_half_at_most_whichever_board_lists_him(calls):
    simple, ours = zip(*(planted(calls, luck) for luck in range(700)))
    assert sum(ours) / 700 / calls < 0.55
    if calls == 400:
        assert sum(simple) / 700 / calls > 1.05  # the simple estimate would have paid him


def test_half_of_what_was_burned_is_half():
    price = {"tao_per_eth": 9.2, "tao_per_coin": 0.0039}
    coins = fees.most(10**18, price) / FLOOR * MINERS_WEEK  # the most these points can bring, when nobody else earns
    assert coins * price["tao_per_coin"] == pytest.approx(9.2 / 2)


def day(tao=(9.2, 9.2, 9.2), coin=None):
    return fees.Day("", 0, {}, list(tao), coin)


def test_a_pool_pushed_for_six_days_of_fourteen_changes_nothing():
    assert fees.prices([day()] * 8 + [day((900, 900, 900))] * 6)["tao_per_eth"] == 9.2


def test_pressing_the_coins_price_brings_nothing():
    def coin(*last):
        return fees.prices([day(coin=c) for c in [0.0, 0.0, *[0.01] * 9, *last]])["tao_per_coin"]  # younger than two weeks
    assert coin(0.01, 0.01, 0.01) == coin(0.0001, 0.0001, 0.0001) == 0.01
    assert coin(0.01, 0.01, 0.03) == 0.03
    assert fees.prices([day()] * 14)["tao_per_coin"] == fees.TEST_COIN
    with pytest.raises(RuntimeError, match="no price"):
        fees.prices([day(coin=0.0)] * 14)


def test_fees_count_for_the_address_a_transaction_was_sent_to(tmp_path):
    asked = []

    def with_receipts(number):
        asked.append(number)
        return {"baseFeePerGas": "0x2"}, [{"to": "0xAA", "gasUsed": "0x5"}, {"to": "0xaa", "gasUsed": "0x5"},
                                          {"to": "0xbb", "gasUsed": "0x1"}, {"to": None, "gasUsed": "0xffff"}]

    found = lambda moment: (Thing(number=moment // 12, timestamp=moment), "0x1")
    reader = Thing(first=found, first_block=lambda moment: found(moment)[0], pool=Thing(map=map), with_receipts=with_receipts,
                   agreed=lambda about, ask, **_: ask(reader),
                   state=lambda calls: [hex(3 << 160 | 10**4 << 96)] * len(calls))
    today = date(2026, 12, 26)
    first = fees.midnight(today) // 12
    made = fees.read_day(reader, today, tmp_path, lambda seed, start, end: end - start)
    assert made.burned == {"0xaa": 20 * DAY, "0xbb": 2 * DAY} and made.tao_per_eth == [10.0] * 3 and made.coin == 86400
    assert len(asked) == fees.PER_DAY and first - DAY - fees.REST <= min(asked) and max(asked) < first - fees.REST
    assert fees.read_day(reader, today, tmp_path) == made and len(asked) == fees.PER_DAY
