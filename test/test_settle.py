"""In which order answers are settled when several contracts wait at once. The chain and the verdicts are pretended: each file says
what the check finds. Everything else is the validator."""
import asyncio
import time

from missing import season, validator, wire
from missing.board import Block, Board, Task
from missing.build import Killed, Trouble
from missing.score import PARTS_SINCE, Verdict
from missing.validator import DAY, LOOKS, NEWCOMERS, Books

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


def renamed(rows):
    return [(address, answer | {"note": "renamed " + answer["note"]}) for address, answer in rows]


def names(rows):
    return {wire.digest(wire.pack(answer)) for _, answer in rows}


def test_one_file_whose_server_is_silent_does_not_cost_its_miner_the_next_answer():
    """Until the evening of December 27, 2026 every round asked for it again and counted the wait. Twenty rounds later the miner had used up LOOKS,
    his next right answer held no place, and whoever copied it was paid."""
    world = World(X=10**9, Y=10**9)
    with season.pretended(world):
        judge, lost, right = world.judge(), [file(X, 1, "its server is silent")], [file(Y, 1, "right")]
        world.never = names(lost)
        world.promise("anna", 100, lost)
        world.points(judge, *range(200, 200 + DAY // 2, 25))
        assert judge.used("anna")[0] == wire.MAX_SECONDS  # for the first question. The others are nobody's turn
        world.promise("anna", 5000, right)
        world.promise("boris", 5005, renamed(right))
        assert world.points(judge, 5050) == {"anna": 10.0}


def test_after_an_outage_the_original_is_found_before_its_copies_are_looked_at():
    """Twelve files, two hours without an answer. When the server is back everybody can read them, and Boris promises all under new names."""
    world = World(X=10**9)
    with season.pretended(world):
        judge, late = world.judge(), [file(X, 1 - n / 100, f"late {n}") for n in range(12)]
        world.never = names(late)
        world.promise("anna", 100, late)
        world.points(judge, *range(125, 725, 10))
        world.never = set()
        world.promise("boris", 726, renamed(late))
        assert world.points(judge, 751) == {"anna": 10.0}


def test_a_server_that_is_up_for_some_minutes_is_enough():
    world = World(X=10**9)
    with season.pretended(world):
        judge, late = world.judge(), [file(X, 1, "late")]
        world.never = names(late)
        world.promise("anna", 100, late)
        world.points(judge, *range(125, 1400, 25))
        world.never = set()
        world.promise("boris", 1405, renamed(late))
        assert world.points(judge, 1410) == {"anna": 10.0}


def test_missing_files_in_front_hold_nobody_up():
    world = World(X=10**9)
    with season.pretended(world):
        judge, absent = world.judge(), [file(X, 0, f"never there {n}") for n in range(40)]
        world.never = names(absent)
        world.promise("clara", 100, absent)
        world.points(judge, *range(200, 700, 25))
        world.promise("anna", 700, [file(X, 1, "right")])
        assert world.points(judge, 725) == {"anna": 10.0} and not judge.hurry


def test_a_round_does_not_wait_for_silent_servers_to_the_end(monkeypatch):
    """With real threads and a real clock: four files that take a second each to say nothing, and a round that waits a fifth."""
    world, seconds = World(X=10**9), [0.0]
    quick = world.fetch
    world.fetch = lambda base, name, **more: time.sleep(seconds[0] * (name in world.never)) or quick(base, name)
    with season.pretended(world):
        judge, absent = world.judge(), [file(X, 0, f"never there {n}") for n in range(4)]
        world.never = names(absent)
        world.promise("clara", 100, absent)
        world.points(judge, 200)
        seconds[0] = 1.0
        monkeypatch.setattr(validator, "WALK", 0.2)
        world.promise("anna", 210, [file(X, 1, "right")])
        began = time.monotonic()
        assert world.points(judge, 250) == {"anna": 10.0}
        assert time.monotonic() - began < 0.9 and judge.asks["clara"].cancelled()  # it was still waiting when this world ended


def test_a_restart_does_not_charge_for_missing_files_again(tmp_path):
    world = World(X=10**9)
    with season.pretended(world):
        judge, absent = world.judge(), [file(X, 0, f"never there {n}") for n in range(3)]
        judge.books = Books(tmp_path)
        world.never = names(absent)
        world.promise("anna", 100, absent)
        for block in (200, 300, 400):
            world.points(judge, block)
            judge.books = Books(tmp_path)
        assert judge.used("anna")[0] == 3 * wire.MAX_SECONDS


def test_waiting_for_the_chain_is_not_charged_to_a_miner(monkeypatch):
    """A validator that starts late asks for the time of every promise, and the public node lets it wait."""
    world = World(X=10**9, Y=10**9)

    async def slow(chain, number):
        world.seconds += 60
        return PARTS_SINCE + 12 * number
    with season.pretended(world), monkeypatch.context() as patch:  # taken back before the pretended world ends
        patch.setattr(wire, "time_of", slow)
        judge, right = world.judge(), [file(Y, 1, "right")]
        for n in range(11):
            world.promise("anna", 100 + n, [file(X, n / 100, f"better {n}")])
        world.promise("anna", 200, right)
        world.promise("boris", 205, renamed(right))
        points = world.points(judge, *range(5000, 5010))
        assert "boris" not in points and points["anna"] > 10


def test_a_file_that_breaks_the_check_twice_in_the_same_place_is_done():
    """Until the evening of December 27, 2026 it was tried six times in four hours, and what stood behind it waited. A new seat could do that five times."""
    world = World(X=10**9)
    with season.pretended(world):
        judge = world.judge()
        world.promise("dora", 100, [file(X, None, "breaks")])
        world.promise("anna", 150, [file(X, 1, "right")])
        assert world.points(judge, 200) == {}
        assert world.points(judge, 225) == {"anna": 10.0} and "twice" in judge.books.verdicts[0]["why"]


def test_half_a_character_is_no_answer():
    """JSON lets it pass, and whoever prints it fails. Until the evening of December 27, 2026 one such file ended a round before the weights were sent."""
    world = World(X=10**9)
    with season.pretended(world):
        judge = world.judge()
        judge.say = lambda text: text.encode()
        world.promise("dora", 100, [file(X, 0, "a name")])
        world.promise("anna", 150, [file(X, 1, "right")])
        name = next(name for name, raw in world.files.items() if b"a name" in raw)
        world.files[name] = world.files[name].replace(b"a name", b"\\ud800")
        assert world.points(judge, 200) == {"anna": 10.0} and judged(judge, "dora") == 0


def test_a_compiler_that_is_stopped_twice_is_enough_and_other_trouble_is_not():
    """A file can ask for more memory than there is, so the first counts for the file the second time. The other never does."""
    assert season.Judge.where(Killed("x")) and not season.Judge.where(Trouble("x")) and not season.Judge.where(OSError("no space left"))
