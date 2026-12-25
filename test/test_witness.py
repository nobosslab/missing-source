"""Ethereum nodes that lie, hang, are down or are behind, offline."""
import json
import threading
from types import SimpleNamespace as Thing

import httpx
import pytest
from test_board import CLONE, DAY, FIRST, MIDNIGHT, OPEN, PROXY, SETUP, address, program, run
from test_board import world as chain_world  # noqa: F401 (a fixture)
from test_round import FLOOR, answer, variant, world  # noqa: F401 (two are fixtures)

from missing import board as B
from missing import chain, fees, witness
from missing.validator import WAITS, Validator

FIVE = ["https://a.publicnode.com", "https://b.tenderly.co", "https://c.drpc.org", "https://mevblocker.io", "https://d.blastapi.io"]
NAMES = [witness.company(url) for url in FIVE]


@pytest.fixture
def clock(monkeypatch):
    now = Thing(seconds=0.0)
    for name in ("_aside", "_heard", "_alone", "_silent"):
        monkeypatch.setattr(witness, name, {})
    monkeypatch.setattr(witness, "time", Thing(monotonic=lambda: now.seconds))
    monkeypatch.setattr(witness, "_alone_until", [0.0])
    return now


def nodes(**said):
    """publicnode=1 and so on; a node that is not named says 0, and None is silence."""
    asked = []

    def ask(url):
        asked.append(name := witness.company(url).split(".")[0])
        if (value := said.get(name, 0)) is None:
            raise httpx.ConnectError("down")
        return value

    ask.asked = asked
    return ask


def test_a_lie_is_said_and_pays_nobody_and_the_next_try_goes_without_the_liar(clock):
    lying = nodes(publicnode=1)
    value, names = witness.agree("x", FIVE, nodes())
    assert value == 0 and set(names) == set(NAMES)
    with pytest.raises(witness.Differ, match="against publicnode.com. Nobody is paid on it now. The next try goes without publicnode.com"):
        witness.agree("x", FIVE, lying)
    value, names = witness.agree("x", FIVE, lying)
    assert value == 0 and set(names) == set(NAMES[1:])
    clock.seconds += witness.ASIDE + 1
    with pytest.raises(witness.Differ):  # a day later it is asked again, and lies again
        witness.agree("x", FIVE, lying)


def test_one_word_against_another_is_never_settled_by_waiting(clock):
    ask = nodes(publicnode=1, drpc=None, mevblocker=None, blastapi=None)
    for _ in range(50):
        with pytest.raises(witness.Differ, match="nobody can say who is right"):
            witness.agree("x", FIVE, ask)
        clock.seconds += 600
    assert witness.agree("x", FIVE, nodes(publicnode=1, drpc=None, mevblocker=None, blastapi=None, tenderly=1))[0] == 1


def test_two_that_lie_together(clock):
    """The others contradict them as long as more than two of these answer. Otherwise the two are believed: this is what stays open."""
    with pytest.raises(witness.Differ, match="goes without"):
        witness.agree("x", FIVE, nodes(publicnode=1, tenderly=1))
    assert witness.agree("x", FIVE, nodes(publicnode=1, tenderly=1))[0] == 0
    witness._aside.clear()
    with pytest.raises(witness.Differ, match="nobody can say"):
        witness.agree("x", FIVE, nodes(publicnode=1, tenderly=1, drpc=None))
    with pytest.raises(witness.Differ, match="without drpc.org"):  # the only honest one is thrown out
        witness.agree("x", FIVE, nodes(publicnode=1, tenderly=1, mevblocker=None, blastapi=None))
    assert witness.agree("x", FIVE, nodes(publicnode=1, tenderly=1, mevblocker=None, blastapi=None))[0] == 1
    assert witness.agree("y", FIVE, nodes(publicnode=1, tenderly=1, drpc=None, mevblocker=None, blastapi=None))[0] == 1


def test_a_silent_second_node_costs_an_hour_and_then_it_is_said_each_time(clock):
    ask, said = nodes(tenderly=None, drpc=None, mevblocker=None, blastapi=None), []
    for _ in range(12):
        with pytest.raises(witness.Alone, match="only publicnode.com answers about x"):
            witness.agree("x", FIVE, ask, say=said.append)
        clock.seconds += 300
    assert not said
    assert witness.agree("x", FIVE, ask, say=said.append) == (0, ["publicnode.com"])
    assert witness.agree("x", FIVE, ask, say=said.append) == (0, ["publicnode.com"]) and len(said) == 2 and "CHECK MISSING" in said[0]
    assert len(witness.agree("y", FIVE, ask, say=said.append)[1]) == 1  # the hour is over for the other questions too
    clock.seconds += 5 * 3600
    with pytest.raises(witness.Alone):  # a silence of this morning says nothing about now
        witness.agree("y", FIVE, ask)
    assert len(witness.agree("y", FIVE, nodes())[1]) == 5
    with pytest.raises(witness.Unsettled, match="says anything"):
        witness.agree("z", FIVE, nodes(publicnode=None, tenderly=None, drpc=None, mevblocker=None, blastapi=None))


def test_a_node_that_hangs_holds_up_nobody(clock, monkeypatch):
    monkeypatch.setattr(witness, "GRACE", 0.1)
    monkeypatch.setattr(witness, "SLOWEST", (0.3, 0.3))
    release, honest = threading.Event(), nodes()

    def ask(url):
        if "drpc" in url:
            release.wait(20)
            return 1
        return honest(url)

    value, names = witness.agree("x", FIVE, ask)
    assert value == 0 and "drpc.org" not in names and not release.is_set()
    others = nodes(tenderly=None, mevblocker=None, blastapi=None)
    with pytest.raises(witness.Alone):  # nor when it is the only other one that could have answered
        witness.agree("y", FIVE, lambda url: ask(url) if "drpc" in url else others(url))
    release.set()


def test_two_nodes_are_enough_for_a_large_question_and_what_one_said_is_kept(clock):
    ask = nodes()
    assert set(witness.agree("x", FIVE, ask, large=True)[1]) == set(NAMES[:2]) and len(ask.asked) == 2
    ask = nodes(tenderly=1)
    with pytest.raises(witness.Differ, match="without tenderly.co"):
        witness.agree("x", FIVE, ask, large=True)
    assert len(ask.asked) == 5
    alone = nodes(drpc=None, mevblocker=None, blastapi=None)
    with pytest.raises(witness.Alone):
        witness.agree("x", FIVE, alone, large=True)
    assert set(witness.agree("x", FIVE, back := nodes(), large=True)[1]) == {"publicnode.com", "drpc.org"} and back.asked == ["drpc"]
    witness.agree("y", FIVE, nodes(tenderly=None), large=True)
    witness.agree("z", FIVE, later := nodes(), large=True)  # who was silent a moment ago is not asked first
    assert set(later.asked) == {"publicnode", "drpc"}


def test_two_addresses_of_one_company_are_one_witness(clock):
    with pytest.raises(witness.Alone):
        witness.agree("x", ["https://eth.drpc.org", "https://lb.drpc.org/secret"], nodes())
    assert witness.company("http://127.0.0.1:8545") == "127.0.0.1" and "secret" not in witness.company("https://lb.drpc.org/secret")


def makes(what, when=lambda method, params: True):
    """A node that answers `what` where it lies."""
    return lambda method, params, true: {"result": what(true["result"])} if when(method, params) else true


def first_time(lie):
    """Two tongues: it lies only when it is asked something for the first time, and is honest when others are asked too."""
    asked = set()

    def answers(method, params, true):
        new = (question := json.dumps([method, params])) not in asked
        asked.add(question)
        return lie(method, params, true) if new else true
    return answers


PLANTED = address(0x54)  # old enough, and somebody has kept its source
LIES = {
    "another code, but the true hash when several are asked": ("tenderly.co", makes(lambda _: "0x" + program(8, 900).hex(), lambda m, p: m == "eth_getCode" and p[0] == OPEN)),
    "a busy proxy points to a program of its own": ("tenderly.co", makes(lambda _: "0x" + PLANTED[2:].rjust(64, "0"), lambda m, p: m == "eth_getStorageAt" and p[0] == PROXY)),
    "a clone of a program of its own": ("tenderly.co", makes(lambda _: "0x" + (B.CLONE[0] + bytes.fromhex(PLANTED[2:]) + B.CLONE[1]).hex(), lambda m, p: m == "eth_getCode" and p[0] == CLONE)),
    "a random number that draws other blocks": ("publicnode.com", makes(lambda block: {**block, "mixHash": "0x07"}, lambda m, p: m == "eth_getBlockByNumber" and p[0] == hex(FIRST))),
    "a day that begins later": ("publicnode.com", makes(lambda block: {**block, "timestamp": hex(MIDNIGHT - 1)}, lambda m, p: m == "eth_getBlockByNumber" and FIRST <= int(p[0], 16) < FIRST + 9 if p[0] != "finalized" else False)),
    "fees that nobody burned": ("publicnode.com", makes(lambda rows: [{**row, "gasUsed": hex(10**9)} for row in rows], lambda m, p: m == "eth_getBlockReceipts")),
    "a price that lifts the limit": ("tenderly.co", makes(lambda word: hex(int(word, 16) // 2), lambda m, p: p[0] == fees.POOL)),
}


@pytest.mark.parametrize("tongues", [1, 2])
@pytest.mark.parametrize("lie", LIES)
def test_a_lying_node_changes_no_board(chain_world, monkeypatch, lie, tongues):  # noqa: F811
    monkeypatch.setattr(fees, "SINCE", DAY)
    honest, (name, what) = B.build_board(DAY, **SETUP).digest, LIES[lie]
    chain_world.lies[name] = what if tongues == 1 else first_time(what)
    try:
        made = B.build_board(DAY, **SETUP)
        assert tongues == 2  # where the first answer is not the one that counts
    except witness.Differ:
        assert set(witness._aside) == {name}
        made = B.build_board(DAY, **SETUP)
    assert made.digest == honest


def test_what_stays_open_a_node_can_hide_a_contract_or_its_calls(chain_world):  # noqa: F811
    """What is on the board is asked twice, what is missing from it is not. That pays nobody, but it refuses a right answer."""
    chain_world.lies["tenderly.co"] = makes(lambda _: "0x", lambda m, p: m == "eth_getCode" and p[0] == OPEN)
    chain_world.lies["publicnode.com"] = makes(lambda b: {**b, "transactions": [t for t in b["transactions"] if t["to"] != PROXY]}, lambda m, p: p[-1] is True)
    assert not {OPEN, PROXY} & {t.at for t in B.build_board(DAY, **SETUP).tasks} and not witness._aside


@pytest.mark.parametrize("nonsense", [
    makes(lambda _: {"number": "0x1", "timestamp": "0x1"}, lambda m, p: p[0] == "finalized"),  # nothing is ever final
    makes(lambda b: {**b, "number": hex(10**9)}, lambda m, p: p[0] == "finalized"),
    makes(lambda b: {**b, "transactions": 7}, lambda m, p: p[-1] is True),
    makes(lambda b: {**b, "timestamp": "soon"}, lambda m, p: p[0] == hex(FIRST))])
def test_nonsense_from_the_usual_node_does_not_hold_up_the_board_for_ever(chain_world, nonsense):  # noqa: F811
    honest = B.build_board(DAY, **SETUP).digest
    chain_world.lies["publicnode.com"] = nonsense
    for _ in range(2):
        try:
            assert B.build_board(DAY, **SETUP).digest == honest
            break
        except (RuntimeError, ValueError, TypeError):
            pass
    else:
        raise AssertionError("no board after two tries")


def test_a_node_that_is_behind_or_down_is_no_liar(chain_world):  # noqa: F811
    honest = B.build_board(DAY, **SETUP).digest
    chain_world.lies["drpc.org"] = makes(lambda _: None, lambda m, p: m == "eth_getBlockByNumber" and p[0] != "finalized")
    chain_world.lies["publicnode.com"] = makes(lambda words: "0x" + "0" * 64 + words[66:], lambda m, p: m == "eth_call" and p[1] == "latest")
    chain_world.silent = {"mevblocker.io"}
    assert B.build_board(DAY, **SETUP).digest == honest and not witness._aside


def test_an_order_for_a_proxy_opens_the_program_that_several_nodes_name(chain_world):  # noqa: F811
    """Whoever could turn it would be paid for a source he had all along, with the coins of the buyer."""
    chain_world.fixed = [FIRST + 40]
    chain_world.lies["tenderly.co"] = LIES["a busy proxy points to a program of its own"][1]
    with pytest.raises(witness.Differ, match="tenderly.co"):
        B.look_up(PROXY, MIDNIGHT + 12 * 40)
    assert B.look_up(PROXY, MIDNIGHT + 12 * 40)[0].address == address(0x31)


@pytest.fixture
def ring(world, clock, monkeypatch):  # noqa: F811
    """The round of test_round.py, with five nodes behind it. `shows` is company -> address -> the code that it shows."""
    true = {path.stem: bytes.fromhex(path.read_text()) for path in (world.books / "code").iterdir()}
    said, shows, silent = [], {}, set()

    def reply(request):
        name = witness.company(str(request.url))
        if name in silent:
            return httpx.Response(429, json={"error": "too many requests"})
        code, rows = {**true, **shows.get(name, {})}, []
        for ask in json.loads(request.content):
            method, params = ask["method"], ask["params"]
            if method == "eth_getBlockByNumber":
                result = {"number": params[0], "timestamp": params[0], "hash": "0x"}
            elif method == "eth_call":
                result = "0x" + run(params[0]["data"], code)
            else:
                result = "0x" + shows.get(f"{name} getCode", code)[params[0]].hex()
            rows.append({"id": ask["id"], "result": result})
        return httpx.Response(200, json=rows)

    for module in (B, chain):
        monkeypatch.setattr(module, "_http", httpx.Client(transport=httpx.MockTransport(reply)))
        monkeypatch.setattr(module, "time", Thing(monotonic=lambda: clock.seconds, sleep=lambda s: setattr(clock, "seconds", clock.seconds + s)))
    monkeypatch.setattr("missing.validator.confirmed", B.confirmed)

    def look(blocks=26):
        import asyncio
        world.chain.now += blocks
        clock.seconds += 12 * blocks
        it = Validator(2, "", None, world.books, local=True, board=world.board, say=said.append)
        return asyncio.run(it.round(world.chain)), it.books

    return Thing(true=true, shows=shows, silent=silent, said=said, look=look)


TRUEBIT = answer("truebit")["address"].lower()


def paid_once(world):  # noqa: F811
    world.publish(world.chain.promise("clara", world.files, world.url, [answer("fake-usdc")]))


def test_a_false_code_pays_nobody_and_refuses_nobody(world, ring):  # noqa: F811
    """The worst case: the node of a miner shows the program that this miner has the source of. The right answer comes later."""
    paid_once(world)
    assert ring.look()[0] == {0: 1 - 5 / FLOOR, 3: 5 / FLOOR}
    router = answer("klik-router")
    false = {TRUEBIT: ring.true[router["address"].lower()]}
    ring.shows["publicnode.com"] = false
    (world.books / "code" / f"{TRUEBIT}.hex").unlink()
    liar = {**router, "address": TRUEBIT}
    world.publish(world.chain.promise("boris", world.files, world.url, [liar]))
    world.chain.now += 1
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    weights, books = ring.look()
    assert weights == {0: 1 - 5 / FLOOR, 3: 5 / FLOOR} and len(books.verdicts) == 1  # what was paid before still counts
    assert "nothing new is judged: Ethereum nodes differ" in ring.said[-1] and "against publicnode.com" in ring.said[-1]
    weights, books = ring.look()
    assert weights == pytest.approx({0: 1 - 35 / FLOOR, 1: 30 / FLOOR, 3: 5 / FLOOR})
    assert [v["score"] for v in books.verdicts if v["hotkey"] == "boris"] == [0.0]


def test_a_node_with_two_tongues_is_found_too(world, ring):  # noqa: F811
    """It gives the true hash when it knows that others are asked, and the false code after that."""
    ring.shows["publicnode.com getCode"] = {TRUEBIT: b"\x60\x01"}
    (world.books / "code" / f"{TRUEBIT}.hex").unlink()
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    assert ring.look()[0][1] == 30 / FLOOR and any("publicnode.com gives a false code" in text for text in ring.said)


def test_a_false_code_from_before_the_check_is_thrown_out(world, ring):  # noqa: F811
    (world.books / "code" / f"{TRUEBIT}.hex").write_text("6001")
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    assert ring.look()[0][1] == 30 / FLOOR and any("IS NOT THE ONE ON THE CHAIN" in text for text in ring.said)


def test_while_nobody_confirms_nobody_is_paid_for_an_hour_and_then_it_shows(world, ring, monkeypatch):  # noqa: F811
    paid_once(world)
    ring.look()
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    ring.silent |= {"tenderly.co", "drpc.org", "mevblocker.io", "blastapi.io"}
    twin = B.Board("later", B.Block(2, 2, "0x"), world.board.tasks)  # two boards do not wait an hour each
    monkeypatch.setattr(Validator, "boards", lambda self: [world.board, twin])
    for _ in range(4):
        weights, _ = ring.look(75)
        assert weights == {0: 1 - 5 / FLOOR, 3: 5 / FLOOR} and "only publicnode.com answers" in ring.said[-1]
    weights, books = ring.look(75)
    assert weights[1] == 30 / FLOOR and books.verdicts[-1]["unchecked"] == "only publicnode.com confirmed the contract's code"
    assert any(text.startswith("CHECK MISSING") for text in ring.said) and "CHECK MISSING" in ring.said[-1]


def test_a_quarrel_between_nodes_never_turns_a_right_answer_into_nothing(world, ring, monkeypatch):  # noqa: F811
    """The code of a contract that only an order opened is asked for when its answer is looked at."""
    task = next(task for task in world.board.tasks if task.address == TRUEBIT)
    world.board.tasks.remove(task)
    world.wishes.append({"contract": TRUEBIT, "alpha": 100.0, "block": 1001, "time": 5.0})
    monkeypatch.setattr("missing.validator.look_up", lambda contract, moment: (task, B.Block(5, 5, "0x")))
    world.publish(world.chain.promise("anna", world.files, world.url, [answer("truebit")]))
    ring.silent |= {"drpc.org", "mevblocker.io", "blastapi.io"}
    world.board.tasks.clear()
    ring.shows["publicnode.com"] = {TRUEBIT: b"\x60\x01"}
    for _ in range(len(WAITS) + 5):
        weights, books = ring.look(max(WAITS))
        assert weights == {0: 1.0} and not books.verdicts and "nobody can say who is right" in ring.said[-1]
    ring.silent.clear()
    ring.look()
    assert ring.look()[1].verdicts[-1]["score"] == 1.0


def test_a_code_that_contradicts_a_single_node_accuses_nobody(clock, monkeypatch):
    monkeypatch.setattr(chain, "rpc", lambda method, address, tag, url: "0x6001")
    with pytest.raises(witness.Unsettled, match="another code"):
        chain.code_with(B.code_hash(b"\x60\x02"), OPEN, 5, sure=False)
    assert not witness._aside


def test_a_reply_that_never_ends_is_cut_off(monkeypatch):
    now = Thing(seconds=0.0)
    monkeypatch.setattr(chain, "time", Thing(monotonic=lambda: now.seconds))

    def drops():
        while True:
            now.seconds += 10
            yield b" "

    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=drops())))
    with pytest.raises(httpx.ReadTimeout):
        chain.post(http, "https://a.example", [], 20)
    assert now.seconds < chain.LONGEST + 20
