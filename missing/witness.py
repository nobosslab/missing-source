"""Where money hangs on what an Ethereum node says, several nodes are asked and must say the same.

The public nodes are run by different companies, and any of them could show another code for a contract, so that a wrong
answer is paid as the exact one, or a right one is refused. So:

- Every question names its block. A node that is behind does not have that block and counts as silent, not as a liar.
- One node per company counts, and two at least must say the same. Small questions go to all of them at once, because then
  two that lie together are still contradicted by the others. Large ones go to two, and to the rest when these differ.
- When they differ, nobody is paid on it. If more of them say one thing than any other, the others are left out for a day,
  and the next try, minutes later, goes without them. Otherwise it waits until they agree, however long that takes.
- When only one answers, that is no lie yet: the others may be down or refuse us. It waits HOUR, once for all questions of that
  time, then goes on with the one and says so each time. An hour costs a miner nothing, because points count for a week from the block of the promise. And
  one company cannot silence the others, so an hour without any of them means that the free nodes are gone or that our own
  line is bad, and then no wait would help.

What it cannot do: if most of those who answer lie together, their lie is believed."""
from __future__ import annotations

import ipaddress
import queue
import sys
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

HOUR = 3600  # seconds to wait for a second node
ASIDE = 86400  # seconds a node is left out after the others contradicted it
REST = 900  # seconds a node that did not answer comes last where two are asked, and gets GRACE where all are
GRACE = 5  # seconds the slower ones get when two have answered; an honest answer takes less than one
SLOWEST = 90, 1200  # seconds for a small question and for a large one, also when a node sends a byte now and then


class Unsettled(RuntimeError):
    """The nodes are silent or differ. It is nobody's fault but theirs, so no answer may suffer for it."""


class Differ(Unsettled):
    pass


class Alone(Unsettled):
    pass


_lock = threading.Lock()
_aside: dict[str, float] = {}  # company -> until when it is left out
_heard: dict[str, dict] = {}  # large question -> company -> its answer, kept until a second one has come
_alone: dict[str, tuple[float, float]] = {}  # question -> when only one node answered it, first and last
_silent: dict[str, float] = {}  # company -> until when it is not waited for, because it did not answer
_alone_until: list[float] = [0.0]  # when the hour was over for one question, the next ones do not each wait another


def company(url: str) -> str:
    """Two addresses of one company are one witness. Only this name is ever printed: an address can hold a key."""
    host = urlsplit(url).hostname or url
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return ".".join(host.split(".")[-2:])


def put_aside(name: str | None) -> None:
    if name:
        with _lock:
            _aside[name] = time.monotonic() + ASIDE


def usable(urls: list[str]) -> list[str]:
    """Without those that were contradicted. If nobody is left, all of them: they still have to agree."""
    now = time.monotonic()
    return [url for url in urls if _aside.get(company(url), 0) <= now] or list(urls)


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def agree(about: str, urls: list[str], ask: Callable, *, large: bool = False, patience: float = HOUR, say=_say) -> tuple:
    """What the nodes answer, and which companies said it. `ask` gets an address and returns something that can be compared.
    `about` names the question for a reader and, for a large one, tells it from all others."""
    nodes: dict[str, str] = {}
    for url in usable(urls):
        nodes.setdefault(company(url), url)
    said = dict(_heard.get(about, {})) if large else {}
    todo, why = [name for name in nodes if name not in said], {}
    if large:
        todo.sort(key=lambda name: _silent.get(name, 0) > time.monotonic())
    while todo and not (large and len(said) > 1 and _one(said)):
        count = 2 - len(said) if large and _one(said) else len(todo)
        turn, todo = todo[:count], todo[count:]
        said |= _ask({name: nodes[name] for name in turn}, ask, SLOWEST[large], why)
    if not said:
        raise Unsettled(f"no Ethereum node says anything about {about}: {', '.join(f'{name} {what}' for name, what in why.items())}")
    sides: list[tuple[object, list[str]]] = []
    for name, value in said.items():
        side = next((names for other, names in sides if other == value), None)
        side.append(name) if side else sides.append((value, [name]))
    sides.sort(key=lambda side: -len(side[1]))
    value, names = sides[0]
    if len(sides) > 1:
        _heard.pop(about, None)
        text = f"Ethereum nodes differ about {about}: {' against '.join(' and '.join(side) for _, side in sides)}. Nobody is paid on it now"
        if len(names) == len(sides[1][1]):
            raise Differ(f"{text}, and nobody can say who is right")
        others = [name for _, side in sides[1:] for name in side]
        for name in others:
            put_aside(name)
        raise Differ(f"{text}. The next try goes without {' and '.join(others)}")
    if len(names) > 1:
        _heard.pop(about, None), _alone.pop(about, None)
        return value, names
    if large:
        _heard[about] = said
    now = time.monotonic()
    first, last = _alone.get(about, (now, now))
    _alone[about] = (first if now - last <= HOUR else now), now  # an old silence says nothing about this one
    if (waited := now - _alone[about][0]) < patience and now >= _alone_until[0]:
        raise Alone(f"only {names[0]} answers about {about}. Nobody is paid on it until a second node does, or for {(patience - waited) / 60:.0f} minutes")
    if waited >= patience:
        _alone_until[0] = now + HOUR
    say(f"CHECK MISSING: only {names[0]} answers about {about}. It is believed without a second node")
    return value, names


def _one(said: dict) -> bool:
    values = list(said.values())
    return all(value == values[0] for value in values)


def _ask(nodes: dict[str, str], ask: Callable, seconds: float, why: dict[str, str]) -> dict:
    """All at the same time. The threads are not waited for: one that hangs would hold up the end of the program too."""
    why |= dict.fromkeys(nodes, "is slow")
    box: queue.Queue = queue.Queue()

    def one(name: str, url: str) -> None:
        try:
            box.put((name, [ask(url)], ""))
        except Exception as problem:  # whatever a node sends that cannot be read is no answer
            box.put((name, [], str(problem).replace(url, "")[:100]))

    for name, url in nodes.items():
        threading.Thread(target=one, args=(name, url), daemon=True).start()
    said, began, left = {}, time.monotonic(), set(nodes)
    while left:
        enough = len(said) > 1 or said and all(_silent.get(name, 0) > began for name in left)
        try:
            name, answer, why[name] = box.get(timeout=max(0.0, began + (GRACE if enough else seconds) - time.monotonic()))
        except queue.Empty:
            break
        left.remove(name)
        if answer:
            said[name] = answer[0]
    if len(said) < 2:  # otherwise the others may only have been slower
        _silent.update(dict.fromkeys(nodes.keys() - said.keys(), time.monotonic() + REST))
    return said
