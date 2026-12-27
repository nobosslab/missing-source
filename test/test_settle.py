"""In which order answers are settled when several contracts wait at once. The chain and the verdicts are pretended: each file says
what the check finds. Everything else is the validator."""
import asyncio

from missing import season, wire
from missing.board import Block, Board, Task
from missing.score import Verdict
from missing.validator import DAY, LOOKS, NEWCOMERS

X, Y = ("0x" + letter * 40 for letter in "ab")
SEATS = ("owner", "anna", "boris", "clara", "dora")


class World(season.Season):
    def __init__(self, **closes):
        """Contracts by name, each with the block in which it closes. All are worth 10 points."""
        super().__init__()
        self.closes = {{"X": X, "Y": Y}[name]: block for name, block in closes.items()}
        self.program = dict.fromkeys(self.closes, "truebit")
        self.never = set()  # files whose server lets everybody wait and delivers nothing

    async def metagraph(self, netuid, block=None):
        return season.Thing(neurons=[season.Thing(hotkey=h, uid=uid) for uid, h in enumerate(SEATS)], owner_hotkey="owner", network_registered_at=1)

    def fetch(self, base, name, **_):
        if name in self.never:
            self.seconds += wire.MAX_SECONDS
            raise wire.Unreachable("too slow")
        return self.files[name]

    def check(self, answer, code, *, parts=True):
        self.seconds += answer["seconds"]
        if answer["score"] is None:
            raise RecursionError("the check itself fails on this file")
        return Verdict(answer["score"], exact=answer["score"] == 1, why="as the file says")

    def judge(self):
        it = season.Judge(self)
        it.boards = lambda: [Board("x", Block(1, 1, "0x"), [Task(a, a, 3, 100, 100, "0.8.24", 10.0, program=a) for a, end in self.closes.items() if self.now < end])]
        return it

    def points(self, judge, *blocks):
        """Points by miner after the last of these rounds."""
        async def go():
            for self.now in blocks:
                row = await judge.round(self)
            return {SEATS[uid]: round(share * 500, 6) for uid, share in row.items() if uid}
        return asyncio.run(go())


def file(address, score, note, seconds=2):
    return address, {"address": address, "score": score, "note": note, "seconds": seconds}


def junk(address, count, seconds=2):
    return [file(address, 0, f"junk {n}", seconds) for n in range(count)]


def judged(judge, miner):
    return sum(v["hotkey"] == miner for v in judge.books.verdicts)


def test_five_useless_answers_do_not_hand_the_sixth_to_a_copier():
    """Until December 27, 2026 a miner had no place in line for a day after them. The files are public by then, so whoever copied the
    next right one was paid for it. And the day began when a validator settled the fifth, so a late one paid somebody else."""
    world = World(X=10**9, Y=10**9)
    with season.pretended(world):
        running, right = world.judge(), file(Y, 1, "right")
        world.promise("anna", 100, junk(X, 5))
        world.points(running, 200)
        world.promise("anna", 5000, [right])
        world.promise("boris", 5005, [(Y, right[1] | {"note": "renamed"})])
        assert running.last_in_turn("anna", 5100)
        assert world.points(running, 5100) == world.points(world.judge(), 5100) == world.points(world.judge(), 3 * DAY) == {"anna": 10.0}


def test_what_waited_behind_junk_is_paid_by_the_age_of_the_promises():
    """Dora's slow junk stands in front of X and Y. What Anna and Boris did behind it does not depend on when it leaves."""
    world = World(X=10**9, Y=10**9)
    with season.pretended(world):
        world.promise("dora", 100, [*junk(X, 4, 90), file(Y, 0, "y", 90)])
        world.promise("anna", 101, junk(X, 6))
        world.promise("anna", 102, [file(Y, 1, "right a")])
        world.promise("boris", 110, [file(Y, 1, "right b"), file(X, 1, "right b")])
        assert world.points(world.judge(), *range(200, 1000, 100)) == world.points(world.judge(), 1000, 1100, 1200, 1300) == {"anna": 10.0, "boris": 10.0}


def test_a_flood_of_slow_junk_takes_ten_minutes_a_day_and_nobody_elses_turn():
    """After five useless files the others come first, whatever they used up before. And a day holds LOOKS seconds for such a miner."""
    world = World(X=10**9, Y=10**9)
    with season.pretended(world):
        judge = world.judge()
        world.promise("anna", 100, junk(X, 30, 90))
        world.promise("boris", 105, [file(Y, 0.05, "a start", 60)])
        assert world.points(judge, 200, 300) == {"boris": 0.5}
        world.points(judge, *range(400, 6000, 100))
        assert judged(judge, "anna") == 7 and 6 * 90 < LOOKS <= 7 * 90 and not judge.hurry
        world.points(judge, *range(DAY + 100, 2 * DAY, 100))
        assert judged(judge, "anna") == 14


def test_who_sent_junk_comes_last_even_if_it_was_quick():
    world = World(X=10**9, Y=10**9)
    with season.pretended(world):
        judge = world.judge()
        world.promise("anna", 100, junk(X, 5))
        world.promise("boris", 100, [file(Y, 0.05, "a start", 60)])
        world.points(judge, 200)
        world.promise("anna", 300, [file(X, 0, "slow", NEWCOMERS)])  # she has used less time than Boris, and this takes all of a round
        world.promise("boris", 310, [file(Y, 1, "right")])
        assert world.points(judge, 400) == {"boris": 10.0}


def test_missing_files_of_one_miner_do_not_keep_junk_of_another_in_front():
    """Whoever has used up LOOKS holds no place, so he comes after everybody who does. Otherwise Clara's twelve files that never
    arrive fill every round, Dora's turn never comes, and what she left in front of X and Y stays there for days."""
    world = World(X=10**9, Y=10**9)
    with season.pretended(world):
        judge = world.judge()
        world.promise("dora", 100, [*junk(X, 6), file(Y, 0, "in front")])
        absent = [file(X, 0, f"never there {n}") for n in range(12)]
        world.never = {wire.digest(wire.pack(answer)) for _, answer in absent}
        world.promise("clara", 101, absent)
        world.promise("anna", 200, [file(X, 1, "right x")])
        world.promise("boris", 210, [file(Y, 1, "right y")])
        assert world.points(judge, *range(300, 300 + 25 * 10, 25)) == {"anna": 10.0, "boris": 10.0}


def test_after_five_useless_answers_a_file_that_breaks_the_check_holds_no_place():
    """It is tried six times in four hours. One seat could put the next one there each time, and hold a contract for most of a day."""
    world = World(X=10**9)
    with season.pretended(world):
        judge = world.judge()
        world.promise("dora", 100, [*junk(X, 5), file(X, None, "breaks")])
        world.promise("anna", 150, [file(X, 1, "right")])
        assert world.points(judge, 200) == {"anna": 10.0}
