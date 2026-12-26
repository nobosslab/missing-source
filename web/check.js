// The whole check, in the visitor's browser: read the chain, compile the answer, compare. The rules are those of missing/compare.py.
const NODE = "https://ethereum-rpc.publicnode.com";
const COMPILERS = "https://binaries.soliditylang.org/bin/";

export class Problem extends Error {}

export const fromHex = (text) => Uint8Array.from({ length: text.length >> 1 }, (_, i) => parseInt(text.substr(i * 2, 2), 16));
export const toHex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");

async function ask(url, what, options) {
  let answer;
  for (let left = 2; !answer; left--) {
    try { answer = await fetch(url, options); } catch (problem) {
      if (options.signal.aborted) throw problem;
      if (!left) throw new Problem(`${what} did not answer. Please try again.`);
      await new Promise((r) => setTimeout(r, 800));
    }
  }
  if (!answer.ok) throw new Problem(`${what} answered with an error (${answer.status}). Please try again.`);
  return answer;
}

export async function codeAt(address, signal) {
  const body = JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_getCode", params: [address, "latest"] });
  const { result } = await (await ask(NODE, "The Ethereum node", { method: "POST", headers: { "content-type": "application/json" }, body, signal })).json();
  if (!/^0x([0-9a-f]{2})+$/i.test(result ?? "")) throw new Problem("The Ethereum node sent no code for this address. Please try again.");
  return fromHex(result.slice(2));
}

// Compilers

const BENCH = `var Module = { print() {}, printErr() {}, onRuntimeInitialized() { postMessage({ ready: true }); } };
onmessage = ({ data }) => {
  try { postMessage({ out: Module.cwrap("solidity_compile", "string", ["string", "number", "number"])(data, 0, 0) }); }
  catch (problem) { postMessage({ crash: String(problem) }); }
};
`;
const benches = new Map(); // version -> a worker that holds this compiler; kept, so that a second check is quick

/** One answer from a worker. When it is stopped or crashes, the worker is thrown away. */
function next(worker, version, signal, message) {
  return new Promise((done, fail) => {
    const end = (settle, value, broken) => {
      worker.onmessage = worker.onerror = null;
      signal.removeEventListener("abort", stop);
      if (broken) { worker.terminate(); benches.delete(version); }
      settle(value);
    };
    const stop = () => end(fail, signal.reason, true);
    signal.addEventListener("abort", stop);
    worker.onmessage = ({ data }) => (data.crash ? end(fail, new Problem("The compiler crashed on this source."), true) : end(done, data));
    worker.onerror = (e) => { e.preventDefault(); end(fail, new Problem("The compiler does not run in this browser."), true); };
    if (message !== undefined) worker.postMessage(message);
  });
}

export async function compiler(version, signal, progress) {
  if (benches.has(version)) return benches.get(version);
  const { releases, builds } = await (await ask(COMPILERS + "list.json", "The compiler’s server", { signal })).json();
  const build = builds.find((b) => b.path === releases[version]);
  if (!build || !/^soljson-v[\w.+-]+\.js$/.test(build.path)) throw new Problem(`There is no compiler ${version}.`);
  const answer = await ask(COMPILERS + build.path, "The compiler’s server", { signal });
  const parts = [];
  let size = 0;
  for (let reader = answer.body.getReader(), piece; !(piece = await reader.read()).done;) {
    parts.push(piece.value);
    progress(size += piece.value.length);
  }
  const whole = new Uint8Array(await new Blob(parts).arrayBuffer());
  const sum = toHex(new Uint8Array(await crypto.subtle.digest("SHA-256", whole)));
  if ("0x" + sum !== build.sha256) throw new Problem("The compiler arrived damaged. Please try again.");
  signal.throwIfAborted();
  const url = URL.createObjectURL(new Blob([BENCH, whole], { type: "text/javascript" }));
  const worker = new Worker(url);
  try { await next(worker, version, signal); } finally { URL.revokeObjectURL(url); }
  const bench = { worker, version, size };
  benches.set(version, bench);
  return bench;
}

export async function build(bench, answer, signal) {
  const cut = answer.contract.lastIndexOf(":"), file = answer.contract.slice(0, cut), name = answer.contract.slice(cut + 1);
  const { out } = await next(bench.worker, bench.version, signal, JSON.stringify({
    language: "Solidity",
    sources: Object.fromEntries(Object.entries(answer.sources).map(([n, content]) => [n, { content }])),
    settings: { ...answer.settings, outputSelection: { [file]: { [name]: ["evm.deployedBytecode"] } } },
  }));
  const said = JSON.parse(out);
  const wrong = (said.errors ?? []).filter((e) => e.severity === "error").map((e) => e.formattedMessage ?? e.message);
  if (wrong.length) throw Object.assign(new Problem("This does not compile."), { more: wrong.join("\n").slice(0, 4000) });
  const made = said.contracts?.[file]?.[name]?.evm.deployedBytecode;
  if (!made?.object) throw new Problem(`There is no contract ${name} with code in ${file}.`);
  if (!/^[0-9a-f]+$/i.test(made.object)) throw new Problem("A library address is missing.");
  return {
    code: fromHex(made.object), holes: Object.values(made.immutableReferences ?? {}), map: made.sourceMap ?? "",
    files: Object.fromEntries(Object.entries(said.sources).map(([n, s]) => [s.id, n])),
  };
}

// Comparison

/** The length of the program without the note that solc appends: a CBOR map with the compiler's version and a hash of the source text. */
export function programLength(code) {
  if (code.length < 4) return code.length;
  const size = code.at(-2) * 256 + code.at(-1), start = code.length - 2 - size;
  if (!size || start < 0) return code.length;
  let at = start;
  const item = () => {
    const kind = code[at] >> 5, small = code[at++] & 31;
    let n = small;
    if (small >= 24) {
      if (small > 27) throw 0;
      n = 0;
      for (let i = 1 << (small - 24); i; i--) n = n * 256 + code[at++];
    }
    if (kind === 2 || kind === 3) { at += n; return kind === 3 ? "text" : "bytes"; }
    if (kind === 4) { while (n--) item(); return "list"; }
    if (kind === 5) { if (!n) throw 0; while (n--) { if (item() !== "text") throw 0; item(); } return "map"; }
    if (kind === 6) { item(); return "tag"; }
    return "plain";
  };
  try { return item() === "map" && at === code.length - 2 ? start : code.length; } catch { return code.length; }
}

const latin = new TextDecoder("latin1"); // only used to search; one letter for each byte
const INNER = /(\xa2dipfsX"\x12 |\xa2ebzzr1X |\xa1ebzzr0X |\xa2ebzzr0X )([^]{32})(?=dsolcC|\x00\x29)/g;
/** A contract that creates others carries their code, each with a hash of its own source text. */
function withoutHashes(code) {
  const copy = code.slice(), places = [];
  // windows-1252, which "latin1" means here, differs from plain bytes in 0x80..0x9f; none of these are in the pattern
  for (const found of latin.decode(code).matchAll(INNER)) {
    const start = found.index + found[1].length;
    copy.fill(0, start, start + 32);
    places.push([start, 32]);
  }
  return [copy, places];
}

export const AGREES = 1, DIFFERS = 2, LEFT_OUT = 3, FROM_CHAIN = 4;

export function compare(built, chain) {
  const [ours] = withoutHashes(built.code.slice(0, programLength(built.code)));
  const [theirs, hashes] = withoutHashes(chain.slice(0, programLength(chain)));
  const masked = theirs.slice(), cells = new Uint8Array(chain.length).fill(LEFT_OUT);
  let honest = true;
  const values = [];
  for (const places of built.holes) {
    const seen = new Set(places.map(({ start, length }) => toHex(theirs.subarray(start, start + length))));
    for (const { start, length } of places) masked.fill(0, start, start + length);
    honest &&= seen.size === 1 && [...seen][0].length === 64;
    values.push([...seen][0]);
  }
  let first = null;
  for (let i = 0; i < theirs.length; i++) {
    const same = i < ours.length && ours[i] === masked[i];
    cells[i] = same ? AGREES : DIFFERS;
    if (!same) first ??= i;
  }
  if (first === null && ours.length > theirs.length) first = theirs.length;
  for (const [start, length] of hashes) for (let i = start; i < start + length; i++) if (cells[i] === AGREES) cells[i] = LEFT_OUT;
  for (const places of built.holes) for (const { start, length } of places) for (let i = start; i < start + length; i++) if (cells[i] === AGREES) cells[i] = FROM_CHAIN;
  const agree = cells.reduce((n, cell) => n + (cell === AGREES), 0);
  return { exact: first === null && honest, first, agree, cells, ours, theirs, values, note: chain.length - theirs.length };
}

/** The place in the source that made the byte at `at`, or null when it is no single statement. */
export function sourceOf(built, sources, at) {
  let step = 0;
  for (let i = 0; i <= at && i < built.code.length; step++) { const op = built.code[i]; i += 1 + (op >= 0x60 && op <= 0x7f ? op - 0x5f : 0); }
  const here = ["0", "0", "-1"], steps = built.map.split(";");
  if (step > steps.length) return null;
  for (const text of steps.slice(0, step)) text.split(":").slice(0, 3).forEach((part, i) => { if (part) here[i] = part; });
  const file = built.files[here[2]];
  if (file === undefined || !(file in sources)) return null;
  const bytes = new TextEncoder().encode(sources[file]), start = +here[0], text = new TextDecoder();
  const piece = text.decode(bytes.subarray(start, start + +here[1]));
  if (!piece || piece.split("\n").length > 4) return null;
  const line = text.decode(bytes.subarray(0, start)).split("\n").length;
  return { file, line, text: sources[file].split("\n")[line - 1].trim() };
}
