"""The season must hold its promises, and it must notice when one is broken."""
import asyncio

import pytest

from missing import season, validator, wire


def played(rounds=200, seed=2026):
    return asyncio.run(season.simulate(rounds, seed))


def failed(it):
    return [text for held, text in season.promises(it) if not held]


@pytest.mark.parametrize("seed", [2026, 7])
def test_every_promise_holds(seed):
    fetch, it = wire.fetch, played(seed=seed)
    assert not failed(it)
    assert sum(it.season.sent[m] for m in season.COPIER) > 50 and {v.score for v in it.season.verdicts.values()} >= {0.0, 1.0}
    assert sum(p.points for p in it.first.books.ledger.payments) == pytest.approx(sum(it.points[m] for m in season.HONEST))
    assert wire.fetch is fetch and validator.time.time() > 1e9  # nothing pretended is left behind


def test_it_notices_when_a_check_is_kept_by_the_file_alone(monkeypatch):
    """So it was until December 27, 2026: a copier named a waiting file under a dearer contract and was paid for it."""
    monkeypatch.setattr(validator.Books, "about", staticmethod(lambda entry: entry.digest))
    it = played()
    assert sum(it.points[m] for m in season.COPIER) > 0 and "A copier earns nothing" in failed(it)[0]


def test_it_notices_when_five_useless_answers_cost_a_miner_his_place(monkeypatch):
    """The other rule of before December 27: an honest miner blundered once, and a copier was paid for what he did next."""
    lines = validator.Validator.lines

    def without_the_last(self, now, **more):
        found = {contract: [e for e in line if not self.last_in_turn(e.hotkey, now)] for contract, line in lines(self, now, **more).items()}
        return {contract: line for contract, line in found.items() if line}

    monkeypatch.setattr(season.Judge, "lines", without_the_last)
    it = played(130, seed=11)
    assert sum(it.points[m] for m in season.COPIER) > 0 and "A copier earns nothing" in failed(it)[0]


def test_it_notices_a_rule_that_pays_junk(monkeypatch):
    monkeypatch.setattr(season, "judge", lambda *_, **__: season.validator.Verdict(1.0, exact=True, why="anything goes"))
    assert "Junk earns nothing." in failed(played(60))


def test_half_of_the_stake_decides():
    honest, lie = {0: 0.5, 1: 0.5}, {2: 1.0}
    assert season.consensus([60, 40], [honest, lie]) == {0: 0.5, 1: 0.5, 2: 0.0}
    assert season.consensus([40, 60], [honest, lie]) == {0: 0.0, 1: 0.0, 2: 1.0}
    assert season.consensus([1], [honest]) == honest
