"""For a miner's first hour: an answer file to fill in, what is wrong with its shape, and what is still missing before a hand-in."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path

from . import kit, wire
from .build import SETTINGS
from .bytecode import solc_version

SHAPE = """an answer looks like this (examples/truebit.json is a whole one):
  {"address": "0x…", "compiler": "0.8.24", "contract": "Main.sol:Name",
   "sources": {"Main.sol": "the text of that file"},
   "settings": {"optimizer": {"enabled": true, "runs": 200}}}"""
# One test TAO is a billion rao. The call fee for the 14 registrations we checked
# was 1,084,617 to 1,089,641 rao. Leave room for it on top of the live burn quote.
PROMISE_RAO, SEAT_FEE_ALLOWANCE_RAO = 14_400_000, 1_200_000
GRANT_RAO = 30_000_000


def coins(network: str, coldkey: str, held: int, seated: bool, burn: int | None):
    balance = f"{coldkey} holds {held / 1e9:.9f}"
    if network != "test":
        return "coins", None, f"{balance}. This estimate covers only the test network. Check the costs separately."
    if not seated and (type(burn) is not int or burn < 0):
        return "coins", None, f"{balance}. No registration quote. Check the network again before taking a seat."
    cost = PROMISE_RAO
    estimate = "one promise, about 0.0144 test TAO"
    if not seated:
        cost += burn + SEAT_FEE_ALLOWANCE_RAO
        estimate += f", registration burn {burn / 1e9:.9f}, fee allowance 0.0012"
    note = f"{balance}. Budget about {cost / 1e9:.9f} test TAO ({estimate}). Costs can change."
    if held < cost:
        note += " See README, Mine, step 2."
        if held + GRANT_RAO < cost:
            note += " A single grant would still leave you short."
    return "coins", held >= cost, note


def wrong_shape(answer) -> list[str]:
    """Everything at once, so nobody has to start over for each. The validator's own check is build.check_shape."""
    if not isinstance(answer, dict):
        return ["the file must hold one JSON object"]
    found, sources, target, settings = [], answer.get("sources"), answer.get("contract"), answer.get("settings", {})
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(answer.get("address"))):
        found.append('"address" must be the contract\'s address, 0x and 40 characters')
    if not re.fullmatch(r"0\.\d{1,2}\.\d{1,2}", str(answer.get("compiler"))):
        found.append('"compiler" must be a version of solc like "0.8.24", without v and without commit')
    if not isinstance(sources, dict) or not sources:
        found.append('"sources" must be an object that maps each file name to its text')
        sources = {}
    elif bad := [name for name, text in sources.items() if not isinstance(text, str)]:
        found.append(f'"sources" must map each file name to plain text. Not so: {", ".join(bad[:3])}'
                     + (' (solc\'s own input format has {"content": …} there, take the text out of it)' if any(isinstance(sources[n], dict) and "content" in sources[n] for n in bad) else ""))
    if not isinstance(target, str) or ":" not in target:
        found.append('"contract" is needed: FILE:NAME, for example "Main.sol:Name"')
    elif sources and target.rpartition(":")[0] not in sources:
        found.append(f'"contract" names the file {target.rpartition(":")[0]!r}, but "sources" holds {", ".join(map(repr, list(sources)[:3]))}')
    if not isinstance(settings, dict) or set(settings) - SETTINGS:
        found.append(f'"settings" may only hold {", ".join(sorted(SETTINGS))}')
    return found


def load(file: str | Path) -> dict:
    """An answer whose shape is right, or one message that says all that is not."""
    try:
        answer = json.loads(Path(file).read_text())
    except OSError as problem:
        raise SystemExit(f"cannot read {file}: {problem.strerror}") from None
    except ValueError as problem:
        raise SystemExit(f"{file} is not JSON: {problem}") from None
    if found := wrong_shape(answer):
        raise SystemExit("\n".join([f"{file} is not in the shape of an answer:", *(f"- {each}" for each in found), SHAPE]))
    return answer


def scaffold(address: str, code: bytes, names) -> dict:
    """An answer that says all we can read off the code, and no more. The contract itself is still empty."""
    program, version = kit.Program(code), solc_version(code)
    program.learn(names)
    hints = " ".join(kit.settings_hints(program))
    listed = [f"    // {id}  {' or '.join(names.function(id)) or 'name unknown, see `missing words` and `missing name`'}" for id in program.functions]
    text = "\n".join(["// SPDX-License-Identifier: UNLICENSED", f"pragma solidity {version or '^0.8.0'};", "", "contract Main {",
                      "    // The program answers to these functions. Write them, then delete this list.", *listed, "}", ""])
    return {"address": address, "compiler": version or "", "contract": "Main.sol:Main", "sources": {"Main.sol": text},
            "settings": {"optimizer": {"enabled": "optimizer: off" not in hints, "runs": 200}, **({"viaIR": True} if "viaIR: yes" in hints else {})}}


# ---- doctor: each look says (ok, what it saw). ok is None when it could not find out.

def git(folder: Path, *words: str, wait: float = 25) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(folder), *words], capture_output=True, text=True, timeout=wait,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -oBatchMode=yes"})


def look_at_keys(folder: Path, name: str, hotkey: str) -> tuple[bool | None, str]:
    home = folder / name
    missing = [str(p) for p in (home / "coldkeypub.txt", home / "hotkeys" / hotkey) if not p.exists()]
    if missing:
        return False, f"no keys at {', '.join(missing)}. Make them: uv run python script/open_subnet.py {folder}"
    inside = git(home, "rev-parse", "--is-inside-work-tree")
    if inside.returncode == 0 and git(home, "check-ignore", "-q", str(home / "hotkeys")).returncode != 0:
        return False, f"keys lie in {home}, inside a git repository that does not ignore them. Move them out before you commit anything"
    return True, f"keys lie in {home}. Never commit or upload this folder"


def look_at_upload(checkout: Path) -> tuple[bool | None, str]:
    if git(checkout, "rev-parse", "--is-inside-work-tree").returncode:
        return False, f"{checkout} is no git checkout. Clone your public repository there"
    if git(checkout, "diff", "--cached", "--quiet").returncode:
        return False, f"{checkout} holds staged changes that are not answers. Commit or unstage them first"
    if git(checkout, "var", "GIT_AUTHOR_IDENT").returncode:
        return False, f"git does not know who commits in {checkout}. Set user.name and user.email there"
    branch = git(checkout, "symbolic-ref", "--short", "HEAD").stdout.strip()
    if git(checkout, "rev-parse", "-q", "--verify", "HEAD").returncode:  # new and empty: nothing to push yet, so only ask whether it answers
        asked = git(checkout, "ls-remote", "origin")
    else:
        asked = git(checkout, "push", "--dry-run", "-q", "origin", branch)
    behind = any(word in asked.stderr for word in ("fetch first", "non-fast-forward"))  # the upload pulls first, so that is no trouble
    if asked.returncode and not behind:
        return False, f"`git push` from {checkout} does not work without a question: {asked.stderr.strip().splitlines()[-1][:160] if asked.stderr.strip() else 'no reason given'}"
    return True, f"{checkout} can be pushed (branch {branch})"


def look_at_url(url: str, last: dict | None) -> tuple[bool | None, str]:
    if not re.fullmatch(r"https://[^\s]{4,200}", url):
        return False, "--url must be a public https address"
    if not last:
        return None, "nothing handed in yet, so there is no file to look for at --url"
    try:
        wire.fetch(url.rstrip("/"), last["digest"])
    except wire.Unreachable as problem:
        return False, f"your newest list is not at {url}/{last['digest'][:12]}….json ({problem}). Run the miner again with --after: it uploads again and promises nothing twice"
    return True, "your newest list is there for everybody"


async def look_at_chain(network: str, netuid: int, hotkey: str, coldkey: str, last: dict | None, wait: float = 40) -> list[tuple[str, bool | None, str]]:
    import bittensor as bt

    try:
        async with asyncio.timeout(wait), bt.Subtensor(network) as chain:
            now = await chain.finalized_block()
            held = (await chain.balances.get(coldkey, block=now)).rao
            seats = {n.hotkey: n.uid for n in (await chain.subnets.metagraph(netuid, block=now)).neurons}
            burn = None
            if hotkey not in seats and network == "test":
                try:
                    burn = await chain.query(bt.storage.SubtensorModule.Burn, [netuid], block=now)
                except Exception:
                    pass  # return an unknown price while still checking the seat and last promise
            commit = await chain.identity.channel_commitment(netuid=netuid, hotkey_ss58=hotkey, block=now, **wire.CHANNEL)
    except Exception as problem:
        return [("chain", None, f"the {network} network did not answer ({str(problem)[:120] or type(problem).__name__}). Nothing was sent. Try again")]
    seat = seats.get(hotkey)
    out = [("chain", True, f"the {network} network answers, block {now:,}"),
           coins(network, coldkey, held, seat is not None, burn),
           ("seat", seat is not None, f"seat {seat} on subnet {netuid}" if seat is not None else f"no seat on subnet {netuid} yet")]
    note = wire.Note.parse(commit.data) if commit else None
    if not note:
        out.append(("promise", None, "no promise on the chain yet"))
    elif not last:
        out.append(("promise", None, f"the newest promise stands in block {commit.block:,}. This folder knows no promise, so it came from another one"))
    elif last["digest"] == note.digest:
        out.append(("promise", True, f"the newest promise stands in block {commit.block:,} and is the one of this folder"))
    else:
        out.append(("promise", False, f"the chain holds a promise from block {commit.block:,} that this folder does not know. If a hand-in broke off here, run the same miner command again. Otherwise use the folder it came from"))
    return out


def next_step(rows: list[tuple[str, bool | None, str]], wallets: Path, name: str, netuid: int, answer: str | None) -> str:
    bad = {title for title, ok, _ in rows if ok is False}
    if "score" in bad:
        return "this address already has a full score. Choose another listing with uv run missing board"
    if any(title == "score" and ok is None for title, ok, _ in rows):
        return "check the score again before committing. This hand-in has no reserved place"
    if "keys" in bad:
        return f"uv run python script/open_subnet.py {wallets}"
    if "chain" in {title for title, ok, _ in rows if ok is None}:
        return "wait a minute, then run this check again"
    if any(title == "coins" and ok is None for title, ok, _ in rows):
        return "check the registration and promise costs before going on"
    if "coins" in bad:
        return "check the current estimate and test coins for the coldkey above (README, Mine, step 2)"
    if "seat" in bad:
        return f"uv run python script/open_subnet.py {wallets} --netuid {netuid} --join {name}"
    if bad:
        return "repair the lines marked NO"
    return f"uv run missing check {answer or 'answer.json'}, and when it says exact: YES, hand it in (README, Mine, step 4)"


def doctor(args) -> None:
    folder, last = args.wallet_path.expanduser().resolve(), None
    if (args.miner / "last.json").exists():
        last = json.loads((args.miner / "last.json").read_text())
    rows = [("keys", *look_at_keys(folder, args.wallet, args.hotkey))]
    if (folder / args.wallet / "coldkeypub.txt").exists() and (folder / args.wallet / "hotkeys" / args.hotkey).exists():
        import bittensor as bt

        keys = bt.Wallet(name=args.wallet, hotkey=args.hotkey, path=str(folder))
        rows += asyncio.run(look_at_chain(args.network, args.netuid, keys.hotkey.ss58_address, keys.coldkeypub.ss58_address, last))
    if args.answer:
        try:
            address = load(args.answer)["address"]
            rows.append(("answer", True, f"{args.answer} has the right shape for {address}"))
            if (args.network, args.netuid) == ("test", 763):
                from . import standings
                try:
                    reports = standings.Reports(getattr(args, "published", None))
                    record = reports.status(address)
                    clear = {"solved": False, "waiting": None}.get(record["state"], True)
                    rows.append(("score", clear, f"{standings.description(record)} Rounds {' and '.join(reports.times)}"))
                except standings.Unavailable as problem:
                    rows.append(("score", None, f"Unknown. {problem}"))
        except SystemExit as problem:
            rows.append(("answer", False, str(problem)))
    if args.url:
        rows.append(("files", *look_at_url(args.url, last)))
    if args.checkout:
        try:
            rows.append(("upload", *look_at_upload(args.checkout.expanduser())))
        except subprocess.TimeoutExpired:
            rows.append(("upload", None, "git did not answer in time"))
    for title, ok, text in rows:
        print(f"{'?  ' if ok is None else 'ok ' if ok else 'NO '} {title:8} {text}")
    print("next:", next_step(rows, args.wallet_path, args.wallet, args.netuid, args.answer))
    if any(ok is False or (title in {"chain", "coins", "score"} and ok is None) for title, ok, _ in rows):
        raise SystemExit(1)
