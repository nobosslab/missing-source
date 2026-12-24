"""A small local node that remembers. It passes state reads to a public archive node once and
writes the answers to a file, so that a check can be repeated later, offline, with the same result.

It runs as its own process, because the EVM blocks Python while it waits for state."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from .chain import ARCHIVES

READS = {"eth_getStorageAt", "eth_getBalance", "eth_getCode", "eth_getTransactionCount", "eth_getBlockByNumber",
         "eth_chainId", "eth_blockNumber", "eth_getBlockByHash", "eth_getProof", "eth_getAccountInfo"}


class Memory:
    def __init__(self, file: Path, offline: bool):
        self.file, self.offline = file, offline
        self.known = json.loads(file.read_text()) if file.exists() else {}
        self.http = httpx.Client(timeout=20)
        self.saved = len(self.known)

    def ask(self, call: dict) -> dict:
        method, params = call.get("method"), call.get("params", [])
        if method not in READS:
            return {"error": {"code": -32601, "message": f"{method} is not a state read"}}
        key = json.dumps([method, params])
        if key in self.known:
            return {"result": self.known[key]}
        if self.offline:
            return {"error": {"code": -32000, "message": f"not in the saved state: {key}"}}
        why = ""
        for turn in range(3):
            for url in ARCHIVES:
                try:
                    got = self.http.post(url, json=dict(jsonrpc="2.0", id=1, method=method, params=params)).json()
                    if "result" in got:
                        self.known[key] = got["result"]
                        return {"result": got["result"]}
                    why = str(got.get("error"))
                except (httpx.HTTPError, ValueError) as problem:
                    why = str(problem)
            time.sleep(1 + turn)
        return {"error": {"code": -32000, "message": why[:300]}}

    def save(self) -> None:
        if len(self.known) != self.saved:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            part = self.file.with_suffix(".part")
            part.write_text(json.dumps(self.known))
            part.replace(self.file)
            self.saved = len(self.known)


def serve(file: Path, offline: bool) -> None:
    memory = Memory(file, offline)

    class Door(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        wbufsize = -1  # head and body leave together; two small packets would wait 40 ms for each other
        disable_nagle_algorithm = True

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            many = body if isinstance(body, list) else [body]
            answers = [{"jsonrpc": "2.0", "id": call.get("id"), **memory.ask(call)} for call in many]
            raw = json.dumps(answers if isinstance(body, list) else answers[0]).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            memory.save()
            self.send_response(200)
            self.send_header("content-length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_):
            pass

    door = ThreadingHTTPServer(("127.0.0.1", 0), Door)
    print(door.server_port, flush=True)
    threading.Thread(target=door.serve_forever, daemon=True).start()
    parent = os.getppid()
    while os.getppid() == parent:  # when the check is stopped or dies, this ends too, and keeps what it has read
        time.sleep(2)
    memory.save()


class Node:
    """`with Node(file) as url:` The process ends with the block, and new answers are saved."""

    def __init__(self, file: Path, offline: bool = False):
        self.file, self.offline = Path(file), offline

    def __enter__(self) -> str:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "missing.state", str(self.file), "offline" if self.offline else "online"],
            stdout=subprocess.PIPE, text=True,
        )
        self.url = f"http://127.0.0.1:{int(self.process.stdout.readline())}"
        return self.url

    def __exit__(self, *_):
        try:
            httpx.get(self.url, timeout=20)
        finally:
            self.process.kill()
            self.process.wait()


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.argv[2] == "offline")
