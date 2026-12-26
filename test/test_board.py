"""The board on a small invented chain, offline."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from types import SimpleNamespace

import cbor2
import httpx
import pyrevm
import pytest

from missing import board as B
from missing import fees, witness

DAY = date(2026, 3, 5)
MIDNIGHT = int(datetime(2026, 3, 5, tzinfo=timezone.utc).timestamp())
FIRST, START = 10_000, 10_000 - 7_150  # 50 slots of the day before stayed empty
SETUP = dict(blocks=20, days=1)


def address(n: int) -> str:
    return f"0x{n:040x}"


def note(solc=(0, 8, 24), source=b"") -> bytes:
    raw = cbor2.dumps({"ipfs": source, "solc": bytes(solc)})
    return raw + len(raw).to_bytes(2, "big")


def program(kind: int, length: int, immutable: int = 0, **more) -> bytes:
    """PUSH1 kind, PUSH32 immutable, then `length` times PUSH0 POP."""
    start = bytes([0x60, kind, 0x7F]) + immutable.to_bytes(32, "big")
    return start + bytes.fromhex("5f50") * length + b"\0" + note(**more)


def slot_reader(slot: str) -> bytes:
    return bytes.fromhex("7f" + slot[2:] + "545f5f365f845af4") + note()


CLONE_OF = B.CLONE[0] + bytes.fromhex(address(0x33)[2:]) + B.CLONE[1]
OLD = [address(0xA0 + i) for i in range(8)]  # wallets with a past
NEW = [address(0xF0 + i) for i in range(5)]  # wallets made for the purpose
OPEN, COPY, PROXY, CLONE, BEACON_PROXY = map(address, (0x11, 0x12, 0x20, 0x21, 0x22))


class World:
    """Answers like a node, like Sourcify and like the mirror."""

    def __init__(self):
        self.code = {
            OPEN: program(1, 500, immutable=7), COPY: program(1, 500, immutable=8, source=b"other text"),
            PROXY: slot_reader(B.IMPLEMENTATION), address(0x31): program(2, 400),
            CLONE: CLONE_OF, address(0x33): program(3, 300),
            BEACON_PROXY: bytes.fromhex("5f5f365f845af4") + note(), address(0x34): program(4, 200),
            address(0x41): program(5, 900), address(0x42): program(6, 900),
            address(0x43): program(7, 100),
            address(0x51): program(8, 900), address(0x52): program(9, 900), address(0x53): program(10, 900),
            address(0x54): program(11, 900), address(0x55): slot_reader(B.IMPLEMENTATION),
            address(0x56): slot_reader(B.BEACON), address(0x57): program(12, 900, solc=(0, 4, 21)),
        }
        self.young = {address(0x51)}
        self.slots = {(PROXY, B.IMPLEMENTATION): address(0x31), (BEACON_PROXY, B.BEACON): address(0x99),
                      (address(0x55), B.IMPLEMENTATION): address(0x54), (address(0x56), B.BEACON): address(0x98)}
        self.verified = {address(0x41): "2025-01-01T00:00:00Z", address(0x43): "2026-03-05T09:00:00Z",
                         address(0x55): "2025-01-01T00:00:00Z", address(0x56): "2025-01-01T00:00:00Z"}
        self.mirrored, self.broken = {address(0x42)}, set()
        self.traffic = {
            OPEN: OLD[:4], COPY: OLD[3:5], PROXY: OLD[:3], CLONE: OLD[:4], BEACON_PROXY: OLD[:3],
            address(0x41): OLD, address(0x42): OLD,  # published
            address(0x43): OLD[:3],  # published, but later that day
            address(0x51): OLD,  # younger than the sample
            address(0x52): NEW + OLD[:2],  # called by fresh wallets
            address(0x55): OLD,  # a proxy that was turned to another contract
            address(0x56): OLD,  # a proxy whose beacon is built to fail
            address(0x57): OLD,  # compiler too old
        }
        self.burst = B.choose(self.hash(FIRST), START + 1, FIRST, 20)[7]
        self.finalized, self.requests, self.moody = FIRST + 100, 0, False
        self.fixed = START, FIRST
        self.gas, self.base = {}, 50_000_000  # 50,000 gas a call where nothing else is said, at 0.05 gwei
        self.silent, self.lies = set(), {}  # companies whose node is down; company -> what its node makes of a true answer

    @staticmethod
    def hash(number: int) -> str:
        return f"0x{number * 7919:064x}"

    def block(self, tag: str, full: bool) -> dict | None:
        number = self.finalized if tag == "finalized" else int(tag, 16)
        moment = MIDNIGHT + 12 * (number - FIRST) + 5 - (600 if number < FIRST - 3000 else 0)
        sent = [(who, to) for to, people in self.traffic.items() for who in people] if full else []
        if number == self.burst and full:
            sent += [(who, address(0x53)) for who in OLD]
        txs = [{"from": who.upper().replace("X", "x"), "to": to, "value": "0x5", "nonce": "0x1",
                "input": f"0xaabbcc{i % 2:02x}" + f"{number:064x}"} for i, (who, to) in enumerate(sent)]
        txs += [{"from": OLD[0], "to": None, "value": "0x0", "input": "0x6000"},
                {"from": OLD[7], "to": OPEN, "value": "0x1", "input": "0x"}]
        return {"number": hex(number), "timestamp": hex(moment), "hash": self.hash(number), "mixHash": self.hash(number),
                "baseFeePerGas": hex(self.base), "transactions": txs}

    def answer(self, method: str, params: list) -> dict:
        if method == "eth_getBlockByNumber":
            block = self.block(*params)
            if not params[1]:
                block["transactions"] = ["hash"] * len(self.block(params[0], True)["transactions"])
            return {"result": block}
        if method == "eth_getBlockReceipts":
            sent = self.block(params[0], True)["transactions"]
            return {"result": [{"to": tx["to"], "gasUsed": hex(self.gas.get(tx["to"], 50_000))} for tx in sent]}
        if params[0] == fees.POOL:  # one TAO is a tenth of an ETH
            return {"result": hex((7 << 160) + int((1e8) ** 0.5 * 2**96))}
        if method == "eth_call" and "to" not in params[0]:  # the program of code_hashes, run by the EVM itself
            assert params[1] == "latest" or int(params[1], 16) in self.fixed
            return {"result": "0x" + run(params[0]["data"], self.code)}
        at = int(params[-1], 16)
        assert at in self.fixed, "state may only be read at the fixed blocks"
        if method == "eth_getCode":
            code = b"" if params[0] in self.young and at == START else self.code.get(params[0], b"")
            return {"result": "0x" + code.hex()}
        if method == "eth_getStorageAt":
            held = self.slots.get(tuple(params[:2]), "0x0")
            if params[0] == address(0x55) and at == START:
                held = address(0x41)
            return {"result": f"0x{int(held, 16):064x}"}
        if method == "eth_getTransactionCount":
            return {"result": "0x9" if params[0] in OLD else "0x4"}
        if method == "eth_call":
            if params[0]["to"] == address(0x98):
                return {"error": {"code": -32000, "message": "invalid opcode: INVALID"}}
            return {"result": f"0x{0x34:064x}"}
        raise AssertionError(method)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        url = str(request.url)
        who = "0x" + url[-40:]
        if request.method == "GET" and who in self.broken:
            return httpx.Response(500, text="sorry")
        if "sourcify" in url:
            if who in self.verified:
                return httpx.Response(200, json={"match": "match", "verifiedAt": self.verified[who]})
            return httpx.Response(404, json={"match": None})
        if "routescan" in url:
            return httpx.Response(200, json={"status": "1", "message": "OK", "result": [
                {"SourceCode": "contract X {}" if who in self.mirrored else ""}]})
        name = witness.company(url)
        if name in self.silent or self.moody and self.requests % 3 == 0:
            return httpx.Response(429, json={"id": 0, "error": {"message": "rate limit exceeded"}})
        calls, lie = json.loads(request.content), self.lies.get(name, lambda method, params, answer: answer)
        rows = [{"id": c["id"], **lie(c["method"], c["params"], self.answer(c["method"], c["params"]))} for c in calls]
        return httpx.Response(200, json=rows[::-1])  # a node may answer in any order


def run(program: str, code: dict[str, bytes]) -> str:
    """What the EVM returns for a program that is sent along with a call: it would become the code of a new contract."""
    evm = pyrevm.EVM()
    for a, text in code.items():
        evm.insert_account_info(a, pyrevm.AccountInfo(code=text))
    return evm.get_code(evm.deploy(address(0xD0), bytes.fromhex(program[2:]))).hex()[: 2 * int(program[-8:-4], 16)]  # this EVM pads code


@pytest.fixture
def world(monkeypatch):
    made, clock = World(), [0.0]
    for name in ("_aside", "_heard", "_alone", "_silent"):  # what witness.py remembers from other tests
        monkeypatch.setattr(witness, name, {})
    monkeypatch.setattr(B.Reader, "turn", 0)
    monkeypatch.setattr(witness, "_alone_until", [0.0])
    monkeypatch.setattr(B, "_http", httpx.Client(transport=httpx.MockTransport(made)))
    monkeypatch.setattr(B, "time", SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(B.solcx, "get_installable_solc_versions", lambda: ["0.8.24", "0.4.21"])
    return made


def test_only_the_right_contracts_are_open(world):
    board = B.build_board(DAY, **SETUP)
    assert board.block == B.Block(FIRST, MIDNIGHT + 5, world.hash(FIRST))
    assert {(t.address, t.at, t.users) for t in board.tasks} == {
        (OPEN, OPEN, 5),  # with its copy; the wallet that called both counts once
        (address(0x31), PROXY, 3), (address(0x33), CLONE, 4), (address(0x34), BEACON_PROXY, 3),
        (address(0x43), address(0x43), 3)}
    assert [t.worth for t in board.tasks] == sorted((t.worth for t in board.tasks), reverse=True)
    top = board.tasks[0]
    assert (top.address, top.live, top.size, top.solc) == (OPEN, 1003, len(world.code[OPEN]), "0.8.24")
    assert top.worth == 3.332  # (1 + log2(5)) * 1003 / 1000
    assert len(top.calls) == 20 and top.calls[0]["caller"] == OLD[0]
    assert [c["input"][:10] for c in top.calls[:2]] == ["0xaabbcc00", "0xaabbcc01"]


def test_boards_from_before_the_rule_stay_as_they_were(world):
    board = B.build_board(DAY, **SETUP)
    assert board.digest == "736558327b134534aa6ba157df1ed2857bf32de0695da3f978e9253f423d1d8a"  # made by the code of December 24
    assert board.prices is None and "burned" not in board._plain()["tasks"][0]


def test_a_contract_is_worth_half_of_what_its_callers_burned(world, monkeypatch, tmp_path):
    before, asked = {t.address: t.worth for t in B.build_board(DAY, **SETUP).tasks}, world.requests
    monkeypatch.setattr(fees, "SINCE", DAY)
    world.gas = {OPEN: 40_000, COPY: 10**7, CLONE: 10**7, address(0x43): 0}
    board = B.build_board(DAY, keep=tmp_path, **SETUP)
    after = {t.address: t for t in board.tasks}
    assert board.prices == {"tao_per_eth": 10.0, "tao_per_coin": fees.TEST_COIN}
    # Four callers and a plain transfer in every block. The copy of the code has another address, so its fees are its own.
    assert after[OPEN].burned == pytest.approx(5 * 7_150 * 40_000 * world.base / 1e18, rel=0.01)
    assert after[OPEN].worth == pytest.approx(fees.most(after[OPEN].burned * 1e18, board.prices), abs=1e-3)
    assert after[OPEN].worth < before[OPEN]
    assert after[address(0x31)].burned == pytest.approx(3 * 7_150 * 50_000 * world.base / 1e18, rel=0.01)  # through the proxy
    assert after[address(0x33)].worth == before[address(0x33)]  # its callers burned more than it is worth
    assert address(0x43) not in after  # nothing was burned
    assert len({task.program for task in after.values()}) == len(after) and all(len(task.program) == 16 for task in after.values())
    asked, first = world.requests, world.requests - asked
    assert B.build_board(DAY, keep=tmp_path, **SETUP).digest == board.digest
    assert world.requests - asked <= first - fees.PER_DAY  # what was burned is read once
    board.save(tmp_path / "board.json")
    assert B.Board.load(tmp_path / "board.json") == board
    board.tasks[0].burned += 1
    assert B.Board.load(tmp_path / "board.json").digest != board.digest


def test_a_buyer_may_name_any_contract_without_public_source(world):
    moment, world.fixed = MIDNIGHT + 12 * 40 + 4.5, [FIRST + 40]  # an order stands between two Ethereum blocks; the state is that of the next
    task, block = B.look_up(address(0x51), moment)  # younger than any board would take
    assert block.number == FIRST + 40 and (task.address, task.solc, task.worth, task.calls) == (address(0x51), "0.8.24", 0.0, [])
    task, _ = B.look_up(PROXY, moment)
    assert (task.address, task.at) == (address(0x31), PROXY)
    for named, why in ((address(0x41), "public already"), (address(0x57), "compiler"), (address(0x77), "no contract")):
        with pytest.raises(B.NothingToSolve, match=why):
            B.look_up(named, moment)
    with pytest.raises(RuntimeError, match="not final yet"):
        B.look_up(OPEN, MIDNIGHT + 12 * 101)
    world.broken = {OPEN}
    with pytest.raises(RuntimeError, match="no clear answer"):
        B.look_up(OPEN, moment)


def test_a_proxy_that_turns_back_and_forth_lends_its_fees_to_nobody():
    points = {("0xa", "0x1"): 7, ("0xa", "0x2"): 7, ("0xb", "0x1"): 7, ("0xb", "0x2"): 8}

    def state(calls):
        return [f"0x{points[a, block]:064x}" for _, (a, slot, block) in calls]

    reader = SimpleNamespace(state=state, ask_beacons=lambda beacons, block: [])
    turns = {a: [([B.IMPLEMENTATION], address(7))] for a in ("0xa", "0xb")}
    assert B.steady(reader, turns, ["0x1", "0x2"]) == {"0xa"} and B.steady(reader, turns, ["0x1"]) == {"0xa", "0xb"}


@pytest.mark.parametrize("since", [None, DAY])
def test_two_validators_get_the_same_board(world, monkeypatch, since):
    monkeypatch.setattr(fees, "SINCE", since or fees.SINCE)
    one = B.build_board(DAY, **SETUP)
    world.moody, world.finalized = True, FIRST + 5000
    other = B.build_board(DAY, rpc_url="https://my-own-node.example", **SETUP)
    assert one.digest == other.digest


def test_a_failed_lookup_is_not_unpublished(world, monkeypatch):
    world.broken = {address(0x33)}
    with pytest.raises(RuntimeError, match="lookups failed"):
        B.build_board(DAY, **SETUP)
    monkeypatch.setattr(B, "MAX_UNSURE", 0.5)
    board = B.build_board(DAY, **SETUP)
    assert board.unsure == [address(0x33)] and address(0x33) not in {t.address for t in board.tasks}


def test_the_day_must_be_final(world):
    world.finalized = FIRST - 1
    with pytest.raises(RuntimeError, match="not final yet"):
        B.build_board(DAY, **SETUP)


def test_limit_save_and_load(world, tmp_path):
    board = B.build_board(DAY, limit=2, **SETUP)
    assert len(board.tasks) == 2
    board.save(tmp_path / "board.json")
    assert B.Board.load(tmp_path / "board.json") == board
    text = (tmp_path / "board.json").read_text()
    (tmp_path / "board.json").write_text(text.replace('"users": 5', '"users": 6'))
    with pytest.raises(ValueError, match="digest"):
        B.Board.load(tmp_path / "board.json")


def test_choose_spreads_the_blocks():
    picked = B.choose("0xabc", 1000, 2000, 10)
    assert [n // 100 for n in picked] == list(range(10, 20))
    assert picked == B.choose("0xabc", 1000, 2000, 10) != B.choose("0xabd", 1000, 2000, 10)
    assert B.choose("0xabc", 5, 8, 10) == [5, 6, 7]


def test_calls_show_every_function_first():
    def call(data, caller="0x1"):
        return {"caller": caller, "value": 0, "input": data}
    calls = {"a": [call("0x11111111"), call("0x11111111", "0x2"), call("0x1111111122"), call("0x22222222")],
             "b": [call("0x33333333")]}
    assert [c["input"] for c in B.pick_calls(calls, "a", ["a", "b"])] == [
        "0x11111111", "0x22222222", "0x33333333", "0x1111111122"]


def test_planting_a_contract_takes_hundreds_of_calls_all_through_the_two_weeks():
    """The price of putting one's own contract on the board, for docs/MECHANISM.md. Fifty prepared wallets take turns
    calling it; it is listed when at least three of them are seen in three of the 300 blocks that are read."""
    span, read, wallets, draws = 14 * 7200, 300, 50, 400

    def chance(calls: int, within: int) -> float:
        made = {}
        for i in range(calls):
            made.setdefault(span - 1 - i * within // calls, set()).add(i % wallets)
        listed = 0
        for seed in range(draws):
            hits = [made[n] for n in B.choose(str(seed), 0, span, read) if n in made]
            listed += len(hits) >= B.MIN_BLOCKS and len(set().union(*hits)) >= B.MIN_USERS
        return listed / draws

    assert 0.4 < chance(900, span) < 0.6  # an even chance on a given day
    assert chance(300, span) < 0.12
    assert chance(900, 300) < 0.02  # the same calls in one hour


def test_a_single_node_that_fails_is_never_missing_for_the_other_threads(monkeypatch):
    """Whoever brings one node of their own has a list of one. Turning it must not leave it empty, not even for a moment."""
    before, turn = sys.getswitchinterval(), iter(range(10**9))

    def post(client, url, body, timeout):
        if next(turn) % 3:
            raise httpx.ConnectError("busy")
        return [dict(id=row["id"], result="0x1") for row in body]
    monkeypatch.setattr(B.chain, "post", post)
    monkeypatch.setattr(B.time, "sleep", lambda seconds: None)
    sys.setswitchinterval(1e-6)
    try:
        with ThreadPoolExecutor(16) as pool:
            reader = B.Reader("https://my-own-node.example", pool)
            nodes = ["https://my-own-node.example"]
            assert len(reader._all(nodes, [("eth_chainId", ["x"])] * 6000, 1)) == 6000
    finally:
        sys.setswitchinterval(before)
