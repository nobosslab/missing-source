import random

from missing.ledger import FLOOR, WINDOW, Entry, Ledger


def pay(entries, scores, worth=10.0):
    ledger = Ledger()
    ledger.open_contract("c", worth)
    return ledger, [ledger.settle(e, s) for e, s in zip(entries, scores)]


def test_only_improvement_is_paid():
    entries = [Entry(i, "a", 0, "c", str(i)) for i in range(4)]
    _, paid = pay(entries, [0.3, 0.2, 0.3, 1.0])
    assert paid == [3.0, 0.0, 0.0, 7.0]


def test_a_copy_earns_nothing():
    ledger, paid = pay([Entry(5, "author", 0, "c", "x"), Entry(6, "copycat", 0, "c", "y")], [1.0, 1.0])
    assert paid == [10.0, 0.0]
    shares, rest = ledger.weights(6, {"author", "copycat"}, floor=0)
    assert shares == {"author": 1.0} and rest == 0


def test_many_identities_never_earn_more_than_one():
    dice = random.Random(1)
    for _ in range(300):
        scores = [dice.random() for _ in range(dice.randrange(1, 12))]
        many = [Entry(i, dice.choice("abcdef"), 0, "c", str(i)) for i in range(len(scores))]
        _, split = pay(many, scores)
        _, best_at_once = pay([Entry(0, "a", 0, "c", "0")], [max(scores)])
        assert abs(sum(split) - best_at_once[0]) < 1e-9


def test_little_work_leaves_most_of_the_pay_unearned():
    ledger, _ = pay([Entry(5, "a", 0, "c", "x")], [1.0], worth=FLOOR / 10)
    shares, rest = ledger.weights(5, {"a"})
    assert abs(shares["a"] - 0.1) < 1e-9 and abs(rest - 0.9) < 1e-9


def test_points_leave_after_a_week_and_with_the_miner():
    ledger, _ = pay([Entry(5, "a", 0, "c", "x")], [1.0], worth=FLOOR)
    assert ledger.weights(5 + WINDOW - 1, {"a"})[0] == {"a": 1.0}
    assert ledger.weights(5 + WINDOW, {"a"})[0] == {}
    assert ledger.weights(6, {"b"}) == ({}, 1.0)
