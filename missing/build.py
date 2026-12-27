"""Compile an answer. The source is a stranger's, so the compiler runs boxed in."""
from __future__ import annotations

import json
import os
import re
import resource
import signal
import subprocess
import sys
import tempfile
from contextvars import ContextVar
from dataclasses import dataclass, field

import solcx

offline = ContextVar("offline", default=False)

MAX_SOURCE = 400_000
MAX_SECONDS = 90
SETTINGS = {"optimizer", "evmVersion", "viaIR", "libraries"}


class Rejected(Exception):
    """The answer breaks a rule. The message says which."""


class Trouble(Exception):
    """This machine could not check. That says nothing about the answer, so it is tried again later."""


class Killed(Trouble):
    """The system stopped the compiler: too little memory here, or a file that asks for more than there is."""


@dataclass
class Built:
    code: bytes
    holes: dict[str, list[tuple[int, int]]]  # immutable name -> [(start, length)]
    abi: list
    selectors: dict[str, str]  # "0x…" -> signature
    ast: dict
    assembly: float  # share of the compiled instructions that come from inline assembly
    inside: set[int] = field(default_factory=set)  # which instructions those are
    made: int = 0  # how many instructions the compiler made from the source; what lies behind them is data
    warnings: list[str] = field(default_factory=list)
    maps: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)  # (file, contract) -> its source map and runtime code
    files: dict[int, str] = field(default_factory=dict)  # the number of a file in those maps -> its name


def compiler(version: str) -> str:
    if not re.fullmatch(r"0\.\d{1,2}\.\d{1,2}", version):
        raise Rejected("compiler must look like 0.8.24")
    try:
        if os.environ.get("SOLCX_BINARY_PATH"):  # solcx expects the folder to exist already
            os.makedirs(os.environ["SOLCX_BINARY_PATH"], exist_ok=True)
        if version not in {str(v) for v in solcx.get_installed_solc_versions()}:
            if offline.get():
                raise Trouble(f"offline. Install solc {version} first")
            if version not in {str(v) for v in solcx.get_installable_solc_versions()}:
                raise Rejected(f"there is no solc {version} for this machine")
            solcx.install_solc(version)
        return str(solcx.install.get_executable(version))
    except (Rejected, Trouble):
        raise
    except Exception as problem:
        raise Trouble(f"solc {version} could not be fetched: {problem}") from problem


def _box():
    resource.setrlimit(resource.RLIMIT_CPU, (MAX_SECONDS, MAX_SECONDS))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))


def check_shape(answer: dict) -> None:
    sources, target, settings = answer.get("sources"), answer.get("contract"), answer.get("settings", {})
    if not isinstance(sources, dict) or not sources or not all(isinstance(v, str) for v in sources.values()):
        raise Rejected("sources must map file names to text")
    if sum(len(name) + len(text) for name, text in sources.items()) > MAX_SOURCE:
        raise Rejected(f"sources are longer than {MAX_SOURCE} characters")
    if not isinstance(target, str) or target.rpartition(":")[0] not in sources:
        raise Rejected("contract must be FILE:NAME with a file from sources")
    if not isinstance(settings, dict) or set(settings) - SETTINGS:
        raise Rejected(f"settings may only hold {', '.join(sorted(SETTINGS))}")


def build(answer: dict) -> Built:
    check_shape(answer)
    path = compiler(str(answer.get("compiler")))
    file, _, name = answer["contract"].rpartition(":")
    request = {
        "language": "Solidity",
        "sources": {n: {"content": t} for n, t in answer["sources"].items()},
        "settings": {
            **answer.get("settings", {}),
            "outputSelection": {"*": {"": ["ast"], "*": ["abi", "evm.deployedBytecode", "evm.methodIdentifiers"]}},
        },
    }
    with tempfile.TemporaryDirectory() as empty:  # solc may read imports below its own folder, so that folder is empty
        try:
            run = subprocess.run(
                [path, "--standard-json"], input=json.dumps(request), capture_output=True, text=True,
                timeout=MAX_SECONDS, preexec_fn=_box, env={}, cwd=empty,
            )
        except subprocess.TimeoutExpired:
            raise Rejected(f"the compiler needed more than {MAX_SECONDS} seconds") from None
        except subprocess.SubprocessError as problem:  # `_box` failed, for example where the limits are lower already
            raise Trouble(f"the compiler could not be started: {problem}") from problem
    try:
        out = json.loads(run.stdout)
    except ValueError:
        if run.returncode == -signal.SIGKILL:
            raise Killed("the system stopped the compiler") from None
        raise Rejected("the compiler crashed") from None
    wrong = [e.get("formattedMessage", e.get("message", "")) for e in out.get("errors", []) if e["severity"] == "error"]
    if wrong:
        raise Rejected("does not compile:\n" + "\n".join(wrong)[:4000])
    made = out.get("contracts", {}).get(file, {}).get(name)
    if not made:
        raise Rejected(f"there is no contract {name} in {file}")
    raw = made["evm"]["deployedBytecode"]
    if not raw["object"]:
        raise Rejected(f"{name} is abstract or an interface")
    if raw.get("linkReferences"):
        raise Rejected("a library address is missing in settings.libraries")
    asts = {f: s["ast"] for f, s in out["sources"].items()}
    names = {n["id"]: n["name"] for tree in asts.values() for n in walk(tree) if n.get("nodeType") == "VariableDeclaration"}
    holes = {
        names.get(int(key), key): [(r["start"], r["length"]) for r in places]
        for key, places in raw.get("immutableReferences", {}).items()
    }
    share, inside = _assembly_share(raw.get("sourceMap", ""), {s["id"]: s["ast"] for s in out["sources"].values()})
    return Built(
        made=len(raw.get("sourceMap", "").split(";")), code=bytes.fromhex(raw["object"]), holes=holes, abi=made["abi"], ast=asts,
        selectors={"0x" + s: signature for signature, s in made["evm"]["methodIdentifiers"].items()},
        assembly=share, inside=inside, files={s["id"]: f for f, s in out["sources"].items()},
        maps={(f, n): (c["evm"]["deployedBytecode"].get("sourceMap", ""), c["evm"]["deployedBytecode"]["object"])
              for f, some in out["contracts"].items() for n, c in some.items()},
    )


def _assembly_share(source_map: str, trees: dict[int, dict]) -> tuple[float, set[int]]:
    """Counted in compiled instructions, so unused text cannot dilute it."""
    blocks = {
        file: [tuple(int(x) for x in n["src"].split(":")[:2]) for n in walk(tree) if n["nodeType"] == "InlineAssembly"]
        for file, tree in trees.items()
    }
    here, total, inside = ["0", "0", "-1"], 0, set()
    for step in source_map.split(";"):
        for i, part in enumerate(step.split(":")[:3]):
            if part:
                here[i] = part
        start, length, file = (int(x) for x in here)
        if any(a <= start and start + length <= a + size for a, size in blocks.get(file, ())):
            inside.add(total)
        total += 1
    return (len(inside) / total if total else 0.0), inside


def walk(node):
    if isinstance(node, dict):
        if "nodeType" in node:
            yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)
