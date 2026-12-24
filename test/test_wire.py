import asyncio
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from missing import wire


@pytest.fixture
def host(tmp_path):
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_note_survives_the_chain():
    note = wire.Note("ab" * 32, "https://files.example.org/miner")
    assert wire.Note.parse(note.text()) == note
    for bad in ("", None, "hello", "ms1:abc:https://x.org", note.text() + " x", "ms1:" + "ab" * 32 + ":ftp://x.org"):
        assert wire.Note.parse(bad) is None


def test_a_file_changed_after_the_promise_does_not_exist(host):
    folder, url = host
    raw = wire.pack({"address": "0x1"})
    name = wire.digest(raw)
    (folder / f"{name}.json").write_bytes(raw)
    assert wire.fetch(url, name, local=True) == raw
    (folder / f"{name}.json").write_bytes(raw + b" ")
    with pytest.raises(wire.Unreachable, match="promised"):
        wire.fetch(url, name, local=True)
    with pytest.raises(wire.Unreachable, match="404"):
        wire.fetch(url, "00" * 32, local=True)


def test_a_huge_file_is_cut_off(host):
    folder, url = host
    (folder / f"{'11' * 32}.json").write_bytes(b"x" * (wire.MAX_FILE + 1))
    with pytest.raises(wire.Unreachable, match="large"):
        wire.fetch(url, "11" * 32, local=True)


def test_a_server_that_sends_a_byte_now_and_then_is_cut_off(host, monkeypatch):
    class Dripping(SimpleHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            for _ in range(100):
                self.wfile.write(b" ")
                time.sleep(0.05)

        def log_message(self, *_):
            pass

    monkeypatch.setattr(wire, "MAX_SECONDS", 0.2)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Dripping)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    began = time.monotonic()
    with pytest.raises(wire.Unreachable, match="slow"):
        wire.fetch(f"http://127.0.0.1:{server.server_port}", "11" * 32, local=True)
    assert time.monotonic() - began < 2
    server.shutdown()


@pytest.mark.parametrize("base", ["http://example.org", "https://127.0.0.1", "https://localhost", "https://10.0.0.1",
                                  "https://169.254.169.254", "https://[::1]", "https://[::ffff:127.0.0.1]"])
def test_a_miner_cannot_send_validators_into_their_own_network(base):
    with pytest.raises(wire.Unreachable, match="https|public"):
        wire.fetch(base, "ab" * 32)


def test_a_list_belongs_to_its_miner():
    answers = [{"address": "0x" + "Ab" * 20, "sources": {}}]
    raw = wire.make_list("me", answers)
    assert wire.read_list(raw, "me") == ([("0x" + "ab" * 20, wire.digest(wire.pack(answers[0])))], None)
    assert wire.read_list(wire.make_list("me", [], (7, "cd" * 32)), "me") == ([], (7, "cd" * 32))
    with pytest.raises(ValueError):
        wire.read_list(raw, "you")


def test_a_node_that_wants_us_to_go_slower_is_waited_for(monkeypatch):
    waited, refusals = [], [2]

    class Node:
        async def rpc_request(self, method, params):
            if method == "chain_getBlockHash":
                return "0xhash"
            if refusals[0]:
                refusals[0] -= 1
                raise RuntimeError("Historical work rate limit exceeded")
            return {"block": {"extrinsics": ["0x01"]}}

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(wire.asyncio, "sleep", sleep)
    chain = SimpleNamespace(_substrate=SimpleNamespace(raw=Node()))
    assert asyncio.run(wire.raw_block(chain, 5)) == ("0xhash", [b"\x01"]) and waited == [10, 10]
    refusals[0] = 1000
    with pytest.raises(RuntimeError, match="rate limit"):
        asyncio.run(wire.raw_block(chain, 5))
    assert sum(waited) == 20 + 300
