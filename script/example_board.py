"""A board with the four contracts in examples/, for the private chain and for the tests."""
import json
import math
import sys
from pathlib import Path

from missing.behaviour import live_code
from missing.board import Block, Board, Task
from missing.bytecode import solc_version
from missing.chain import code_at, rpc

AT = {"truebit": "0x764C64b2A09b09Acb100B80d8c505Aa6a0302EF2"}
USERS = {"truebit": 30, "klik-router": 130, "fake-usdc": 3, "sweep-helper": 4}

head = rpc("eth_getBlockByNumber", "finalized", False)
tasks = []
for name, users in USERS.items():
    address = json.loads(Path(f"examples/{name}.json").read_text())["address"].lower()
    code = code_at(address)
    live = len(live_code(code))
    tasks.append(Task(address, AT.get(name, address).lower(), users, live, len(code), solc_version(code),
                      round((1 + math.log2(users)) * live / 1000, 3)))
tasks.sort(key=lambda t: -t.worth)
block = Block(int(head["number"], 16), int(head["timestamp"], 16), head["hash"])
Board("examples", block, tasks).save(Path(sys.argv[1]))
print([(t.address[:10], t.worth) for t in tasks])
