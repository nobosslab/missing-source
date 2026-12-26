"""Read an answer or request new work. No real network, credentials, compiler or purchases."""
import json
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Record

import httpx
import pytest

from missing import audit, cli, orders, wire
from missing.board import Task
from missing.ledger import points

ADDRESS = "0x" + "ab" * 20
OTHER = "0x" + "cd" * 20
PROXY = "0x" + "12" * 20
BASE = "https://miner.example.invalid"
MIRROR = "https://mirror.example.invalid"
BLOCK = 12_345


def time_now(**offset):
    return (datetime.now(timezone.utc) + timedelta(**offset)).isoformat()


def verdict(answer=None, score=1.0, **extra):
    digest = wire.digest(wire.pack(answer or {"address": ADDRESS}))
    return dict(block=BLOCK, hotkey="worker", digest=digest, score=score,
                exact=None if score is None else score == 1, contract=ADDRESS, why="waits" if score is None else "judged") | extra


@pytest.fixture
def shop(monkeypatch, tmp_path, capsys):
    state = Record(book=dict(last_round=time_now(), verdicts=[]), wallets=[], sent=[], codes=[], files={}, requested=[],
                   commitments=[], head=BLOCK + 25, result=True, ratio=1000, reports=0, lookups=[], note=None, read=None)

    def publication(*_, **kwargs):
        state.reports += 1
        if isinstance(state.book, Exception):
            raise state.book
        if isinstance(state.book, dict):
            return json.dumps(state.book).encode()
        return state.book

    def fetch(base, name, **_):
        state.requested.append((base, name))
        raw = state.files.get((base, name))
        if raw is None or wire.digest(raw) != name:
            raise wire.Unreachable("no file matching that digest here")
        return raw

    class TestChain:
        prices = identity = property(lambda self: self)

        def __init__(self, network):
            self.network = network

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def query(self, what, params):
            return 1_300_000_000

        async def quote_stake(self, netuid, tao):
            return Record(alpha=Record(rao=round(tao * state.ratio * 1e9)))

        async def finalized_block(self):
            return state.head

        async def channel_commitment(self, **kwargs):
            state.commitments.append(kwargs)
            return state.note

    async def place(chain, netuid, wallet, contract, tao):
        state.sent.append((contract, tao))
        return Record(success=state.result, message="test refusal")

    def lookup(address, moment):
        state.lookups.append(address)
        return Task(ADDRESS, address, 0, 100, 100, "0.8.25", 0), None

    def read(given, code, names, name, patience):
        state.read = (given["address"], name)
        return "reader"

    monkeypatch.setattr(orders.bt, "Subtensor", TestChain)
    monkeypatch.setattr(orders.bt, "Wallet", lambda **_: state.wallets.append(True))
    monkeypatch.setattr(orders, "place", place)
    monkeypatch.setattr(orders, "look_up", lookup)
    monkeypatch.setattr(audit, "get", publication)
    monkeypatch.setattr(cli.httpx, "get", lambda *a, **k: httpx.Response(200, content=publication(), request=httpx.Request("GET", MIRROR)))
    monkeypatch.setattr(wire, "fetch", fetch)
    monkeypatch.setattr(cli, "code_at", lambda address: state.codes.append(address) or b"\x00")
    monkeypatch.setattr(cli.reading, "read", read)
    monkeypatch.setattr(cli.reading, "text", lambda *_: "opened the reader")

    def buy(*words, wallet=True, amount="0.01", subnet=763):
        args = ["missing.orders", PROXY, *([amount] if amount is not None else []), "--netuid", str(subnet)]
        monkeypatch.setattr(sys, "argv", [*args, *(["--wallet", "test"] if wallet else []), *words])
        orders.main()
        return capsys.readouterr().out

    def show(*words):
        monkeypatch.setattr(sys, "argv", ["missing", "--data", str(tmp_path), "read", ADDRESS, *words])
        cli.main()
        return capsys.readouterr().out

    def supply(*, answer=None, signer="worker", listed=ADDRESS, block=BLOCK):
        row = verdict(answer)
        state.book["verdicts"] = [row]
        file = wire.pack(answer or {"address": ADDRESS})
        listing = wire.pack({"hotkey": signer, "answers": [{"address": listed, "sha256": row["digest"]}]})
        note = wire.Note(wire.digest(listing), BASE)
        state.note = Record(block=block, data=note.text())
        state.files = {(BASE, note.digest): listing, (BASE, row["digest"]): file}
        return row

    state.buy, state.show, state.supply = buy, show, supply
    return state


@pytest.mark.parametrize("book", [
    None, b"{", {}, {"verdicts": []}, {"last_round": None, "verdicts": []},
    {"last_round": "bad date", "verdicts": []}, httpx.ReadTimeout("offline"),
    {"last_round": time_now(hours=-4), "verdicts": []},
    {"last_round": time_now(hours=1), "verdicts": []},
    {"last_round": time_now(), "verdicts": [None]},
    {"last_round": time_now(), "verdicts": [verdict(score=1, exact=False)]},
    {"last_round": time_now(), "verdicts": [verdict(score=float("nan"))]},
    {"last_round": time_now(), "verdicts": [verdict(score=0.2, digest="missing")]},
    {"last_round": time_now(), "verdicts": [], "netuid": 100},
])
def test_unknown_or_wrong_status_never_reaches_a_wallet(shop, book):
    shop.book = book
    with pytest.raises(SystemExit, match="(?i)status|verdict"):
        shop.buy()
    assert not shop.sent and not shop.wallets


def test_a_quote_still_works_during_an_outage_but_says_what_is_unknown(shop):
    shop.book = None
    said = shop.buy(wallet=False)
    assert "unknown" in said.lower() and "Nothing was bought" in said and "10.00 coins" in said
    assert "can be ordered" not in said and not shop.wallets and not shop.sent


@pytest.mark.parametrize("amount", ["0", "-1", "nan", "inf", "1e-12"])
def test_invalid_amount_is_refused_before_any_lookups(shop, amount):
    with pytest.raises(SystemExit, match="TAO"):
        shop.buy(amount=amount)
    assert not shop.sent and not shop.wallets and not shop.lookups and not shop.reports


def test_a_solved_proxy_points_to_the_existing_program_before_any_purchase(shop):
    shop.book["verdicts"] = [verdict(contract=ADDRESS.upper().replace("0X", "0x"))]
    with pytest.raises(SystemExit, match=f"missing read {ADDRESS} --from-miner"):
        shop.buy()
    assert not shop.sent and not shop.wallets


def test_a_pending_answer_is_not_a_clear_signal_to_spend(shop):
    shop.book["verdicts"] = [verdict(score=None)]
    with pytest.raises(SystemExit, match="(?i)pending|waiting"):
        shop.buy()
    assert not shop.sent and not shop.wallets


def test_a_subnet_must_use_its_own_status(shop):
    with pytest.raises(SystemExit, match="(?i)subnet|verdict"):
        shop.buy(subnet=2)
    with pytest.raises(SystemExit, match="(?i)network|verdict"):
        shop.buy("--network", "other")
    assert not shop.sent and not shop.wallets
    shop.book.update(network="other", netuid=2)
    assert "ordered" in shop.buy("--network", "other", "--published", MIRROR, subnet=2)
    assert shop.sent == [(PROXY, 0.01)]


def test_an_existing_partial_only_has_the_rest_of_the_reward_left(shop):
    shop.book["verdicts"] = [verdict(score=0.4)]
    quote = shop.buy(wallet=False)
    assert f"{points(10) * 0.6:.2f} points" in quote
    assert "missing read" in quote and not shop.sent and not shop.wallets


@pytest.mark.parametrize("flag, ratio, amount", [([], 1000, "0.004999999"), (["--fit"], 100, "0.05")])
def test_the_five_coin_floor_is_checked_on_the_actual_quote_after_fitting(shop, flag, ratio, amount):
    shop.ratio = ratio
    with pytest.raises(SystemExit, match="--top-up"):
        shop.buy(*flag, amount=amount)
    assert not shop.sent and not shop.wallets


def test_exactly_five_coins_can_open_a_contract_and_a_smaller_top_up_is_explicit(shop):
    shop.buy(amount="0.005")
    shop.buy("--top-up", amount="0.004")
    assert shop.sent == [(PROXY, 0.005), (ADDRESS, 0.004)] and len(shop.wallets) == 2


def test_a_top_up_cannot_bypass_the_status_check(shop):
    shop.book = None
    with pytest.raises(SystemExit, match="(?i)status|verdict"):
        shop.buy("--top-up", amount="0.004")
    assert not shop.sent and not shop.wallets


def test_a_refused_batch_is_a_failed_command(shop):
    shop.result = False
    with pytest.raises(SystemExit, match="test refusal"):
        shop.buy()
    assert shop.sent == [(PROXY, 0.01)]


def test_outside_miner_is_read_from_the_original_final_promise_not_the_mirror(shop):
    row = shop.supply()
    assert "opened the reader" in shop.show("--from-miner")
    assert shop.commitments == [dict(hotkey_ss58="worker", netuid=763, block=BLOCK, **wire.CHANNEL)]
    assert shop.requested == [(BASE, wire.Note.parse(shop.note.data).digest), (BASE, row["digest"])]
    assert shop.read == (ADDRESS, row["digest"]) and not shop.wallets and not shop.sent


@pytest.mark.parametrize("option", ["wrong signer", "another address", "different block", "not final", "missing note", "different file", "wrong address in file"])
def test_no_source_is_opened_without_the_correct_promise_and_file(shop, option):
    row = shop.supply(signer="other" if option == "wrong signer" else "worker",
                      listed=OTHER if option == "another address" else ADDRESS,
                      block=BLOCK - 1 if option == "different block" else BLOCK,
                      answer={"address": OTHER} if option == "wrong address in file" else None)
    if option == "not final":
        shop.head -= 30
    if option == "missing note":
        shop.note = None
    if option == "different file":
        shop.files[BASE, row["digest"]] = wire.pack({"address": OTHER})
    with pytest.raises(SystemExit, match="(?i)answer|promise|address|block|list|miner"):
        shop.show("--from-miner")
    assert not shop.read and not shop.codes and not shop.wallets


def test_mirror_bytes_must_also_be_for_the_address_the_user_requested(shop):
    row = shop.supply(answer={"address": OTHER})
    shop.files[MIRROR, row["digest"]] = wire.pack({"address": OTHER})
    with pytest.raises(SystemExit, match="(?i)address|contract"):
        shop.show("--answers", MIRROR)
    assert not shop.codes and not shop.read and not shop.commitments


def test_explicit_mirror_is_preserved_and_only_positive_judged_answers_are_selected(shop):
    row = shop.supply()
    shop.book["verdicts"] = [verdict(score=None), row, verdict(score=0.25, block=BLOCK+1)]
    shop.files[MIRROR, row["digest"]] = wire.pack({"address": ADDRESS})
    assert "opened the reader" in shop.show("--answers", MIRROR)
    assert shop.read == (ADDRESS, row["digest"]) and not shop.commitments
    assert shop.requested == [(MIRROR, row["digest"])]


@pytest.mark.parametrize("score", [None, 0.0])
def test_an_unjudged_or_rejected_answer_is_never_downloaded(shop, score):
    shop.book["verdicts"] = [verdict(score=score)]
    with pytest.raises(SystemExit, match="(?i)no .*answer"):
        shop.show("--answers", MIRROR)
    assert not shop.requested and not shop.codes and not shop.read


def test_offline_by_address_never_contacts_the_public_page_or_a_miner(shop):
    with pytest.raises(SystemExit, match="(?i)offline"):
        shop.show("--offline")
    assert not shop.reports and not shop.codes and not shop.commitments and not shop.requested


def test_offline_has_no_ethereum_or_compiler_download_fallback(shop, monkeypatch, tmp_path):
    import solcx

    tried = []
    monkeypatch.setattr(solcx, "get_installed_solc_versions", lambda: [])
    monkeypatch.setattr(solcx, "get_installable_solc_versions", lambda: tried.append(True) or [])
    monkeypatch.setattr(sys, "argv", ["missing", "--data", str(tmp_path), "show", ADDRESS, "--listing", "--offline"])
    with pytest.raises(SystemExit, match="(?i)offline"):
        cli.main()
    assert not shop.codes
    (tmp_path / f"{ADDRESS}.hex").write_text("00")
    example = tmp_path / "example.json"
    example.write_text(json.dumps({"address": ADDRESS, "compiler": "0.8.25", "contract": "main.sol:A", "sources": {"main.sol": "contract A {}"}}))
    monkeypatch.setattr(sys, "argv", ["missing", "--data", str(tmp_path), "check", str(example), "--offline"])
    with pytest.raises(SystemExit, match="(?i)offline"):
        cli.main()
    assert not tried


def test_unavailable_mirror_never_silently_contacts_the_miner(shop):
    shop.supply()
    with pytest.raises(SystemExit, match="--from-miner"):
        shop.show()
    assert len(shop.requested) == 1 and not shop.commitments and not shop.read


def test_a_report_can_be_old_for_reading_but_cannot_buy(shop):
    row = shop.supply()
    shop.book["last_round"] = time_now(days=-14)
    shop.files[MIRROR, row["digest"]] = wire.pack({"address": ADDRESS})
    assert "opened the reader" in shop.show("--answers", MIRROR)
    with pytest.raises(SystemExit, match="(?i)status|verdict"):
        shop.buy()
    assert not shop.sent and not shop.wallets


def test_bad_chain_or_list_is_a_short_error_and_never_uses_another_source(shop):
    shop.supply()
    shop.note.data = "bad"
    with pytest.raises(SystemExit, match="promise"):
        shop.show("--from-miner")
    assert not shop.requested and not shop.codes
    shop.supply()
    stale = wire.Note.parse(shop.note.data)
    shop.files[BASE, stale.digest] = b"{}"
    with pytest.raises(SystemExit, match="list"):
        shop.show("--from-miner")
    assert shop.requested == [(BASE, stale.digest)] and not shop.codes


def test_reward_quote_uses_a_penalised_exact_answer_and_does_not_add_old_scores(shop):
    shop.book["verdicts"] = [verdict(score=0.75, exact=True), verdict(score=0.4)]
    quote = shop.buy(wallet=False)
    assert f"{points(10) * 0.25:.2f} points" in quote
    assert "75.0%" in quote and not shop.sent


@pytest.mark.parametrize("extra", [
    {"score": True}, {"block": True}, {"hotkey": " "}, {"score": -0.02}, {"score": 0.7, "exact": False},
    {"score": None, "exact": None, "why": "unknown"}, {"score": None, "exact": None, "why": "not judged, solved before"},
    {"contract": "missing"}, {"digest": int("9" * 64)},
])
def test_bad_verdict_fields_do_not_mean_unsolved(shop, extra):
    shop.book["verdicts"] = [verdict(score=0.3) | extra]
    with pytest.raises(SystemExit, match="(?i)status|verdict"):
        shop.buy()
    assert not shop.sent and not shop.wallets


def test_a_stale_quote_cannot_turn_into_an_order_while_waiting_for_a_price(shop, monkeypatch):
    from missing import results

    class Clock(datetime):
        steps = iter((0, 4))

        @classmethod
        def now(cls, tz):
            return datetime.now(tz) + timedelta(hours=next(cls.steps))

    monkeypatch.setattr(results, "datetime", Clock)
    with pytest.raises(SystemExit, match="(?i)status|verdict"):
        shop.buy()
    assert not shop.sent and not shop.wallets


def test_command_does_not_abbreviate_an_opt_in_to_a_small_order(shop):
    with pytest.raises(SystemExit):
        shop.buy("--top", amount="0.004")
    assert not shop.sent and not shop.wallets


def test_a_zero_quote_and_a_contract_lookup_failure_never_activate_a_wallet(shop, monkeypatch):
    shop.ratio = 0
    with pytest.raises(SystemExit, match="quote"):
        shop.buy("--top-up")
    def unavailable(*_):
        raise RuntimeError("no quorum")
    monkeypatch.setattr(orders, "look_up", unavailable)
    with pytest.raises(SystemExit, match="(?i)contract|status"):
        shop.buy()
    assert not shop.sent and not shop.wallets
