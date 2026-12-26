// Run with Node 22.7+ from the project root. No browser, package install or network.
// Exercise the same event handlers in the source and in the built page.
import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { compare, AGREES, FROM_CHAIN, LEFT_OUT, fromHex } from "../web/check.js";

const json = (file) => JSON.parse(readFileSync(file, "utf8"));
const board = json("dist/board.json");
const [first, second, third, fourth] = board.found;
const source = (entry) => json(`web/found/${entry.name}`);
const shown = (entry) => { const got = source(entry); return got.answer.sources[got.mark.file]; };
const network = new Map(), elements = new Map(), radios = new Map();

class Element {
  children = [];
  classList = { add() {}, remove() {}, contains: () => false };
  style = { setProperty() {} };
  dataset = {};
  value = "";
  clientWidth = 0;
  clientHeight = 100;
  events = {};
  addEventListener(name, fn) { this.events[name] = fn; }
  setAttribute(name, value) { this[name] = value; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  getContext() { return {}; }
  scrollIntoView() {}
  focus() {}
  click() { if (!this.disabled) return (this.onclick ?? this.events.click)?.(); }
  set checked(on) {
    if (on) for (const other of radios.values()) other.selected = false;
    this.selected = on;
  }
}
function get(id) {
  if (!elements.has(id)) elements.set(id, new Element());
  return elements.get(id);
}

globalThis.document = {
  querySelectorAll: () => [],
  getElementById: get,
  querySelector: (key) => {
    if (!key.startsWith("#pick input")) return get(key);
    for (const label of get("pick").children) {
      const radio = label.children[0];
      radios.set(radio.value, radio);
    }
    return radios.get(key.split('"')[1]);
  },
  createElement: () => new Element(),
};
globalThis.innerWidth = 1000;
globalThis.devicePixelRatio = 1;
globalThis.matchMedia = () => ({ matches: true });
globalThis.location = { hash: "" };
globalThis.CSS = { escape: (name) => name };
globalThis.ResizeObserver = class { observe() {} };

// Only this worker sees editor text. Its output is a fixture, not a real compilation.
const preset = "fixture", requests = [];
const saved = (entry) => readFileSync("test/data/" + entry.name.replace(".json", ".hex"), "utf8").trim();
globalThis.Worker = class {
  constructor() { queueMicrotask(() => this.onmessage?.({data:{ready:true}})); }
  terminate() {}
  postMessage(raw) {
    const input = JSON.parse(raw);
    const [file] = Object.keys(input.settings.outputSelection);
    const [name] = Object.keys(input.settings.outputSelection[file]);
    const entry = board.found.find(e => source(e).answer.contract === file + ":" + name);
    const code = Buffer.from(saved(entry), "hex");
    const immutableReferences = entry === fourth ? {BANK:[{start:78,length:32}, {start:193,length:32}]} : {};
    for (const {start,length} of immutableReferences.BANK ?? []) code.fill(0, start, start + length);
    const deployedBytecode = {object: code.toString("hex"), immutableReferences};
    const out = JSON.stringify({sources:{[file]:{id:0}},contracts:{[file]:{[name]:{evm:{deployedBytecode}}}}});
    queueMicrotask(() => this.onmessage?.({data:{out}}));
  }
};
let started;
globalThis.fetch = async (path, options={}) => {
  requests.push(JSON.stringify([path, options.body]));
  if (options.method === "POST") {
    const entry = board.found.find(e => e.address === JSON.parse(options.body).params[0]);
    return Response.json({result:"0x" + saved(entry)});
  }
  if (path.endsWith("list.json")) {
    const releases = Object.fromEntries(board.found.map(e => [e.solc, "soljson-v" + e.solc + ".js"]));
    const builds = Object.values(releases).map(path => ({path,sha256:"0x" + createHash("sha256").update(preset).digest("hex")}));
    return Response.json({releases, builds});
  }
  if (path.endsWith(".js")) return new Response(preset);
  if (path === "board.json") return Response.json(board);
  if (!path.startsWith("found/")) return Response.json({});
  const name = path.slice(6);
  started.resolve();
  return network.has(name) ? network.get(name)() : Response.json(json("web/" + path));
};

function choose(entry) {
  const radio = radios.get(entry.name);
  radio.checked = true;
  return radio.onchange();
}

let turn = 0;
async function setup(file, fail=false) {
  elements.clear(); radios.clear(); network.clear(); requests.length=0;
  const pending = Promise.withResolvers();
  started = Promise.withResolvers();
  network.set(first.name, () => pending.promise);
  const page = import("../" + file + "?test=" + ++turn);
  await Promise.race([started.promise, page]);
  assert.equal(get("go").disabled, true);
  assert.equal(get("run").disabled, true);
  pending.resolve(fail ? new Response(null, {status:503}) : Response.json(source(first)));
  await page;
  if (!fail) assert.ok(get("text").value === shown(first));
}

for (const file of ["web/app.js", "dist/app.js"]) {
  await test(file + " a failed first load can be retried from the first screen", async () => {
    await setup(file, true);
    assert.equal(get("run").disabled, true);
    assert.equal(get("go").disabled, false);
    network.delete(first.name);
    await get("go").click();
    assert.ok(get("text").value === shown(first));
    assert.equal(get("run").disabled, false);
    await new Promise(resolve => setImmediate(resolve));
  });
  await test(file + " the four example paths do not send edits, fixture builds count only checked bytes", async () => {
    await setup(file);
    for (const entry of board.found) {
      await choose(entry);
      const mark = "// just a local experiment 195937";
      get("text").value += "\n" + mark;
      get("text").events.input();
      await get("run").click();
      assert.equal(get("verdict").children[0].children[0], "Every compared byte agrees.");
      const size = entry.size - 53 - (entry === fourth ? 64 : 0);
      const counted = size.toLocaleString("en-US");
      assert.ok(get("cells")["aria-label"].includes(counted + " of " + counted + " checked bytes"));
      assert.equal(requests.some(r => r.includes(mark)), false);
    }
  });
  await test(file + " only the latest request may update the editor", async () => {
    await setup(file);
    const slow = Promise.withResolvers();
    network.set(second.name, () => slow.promise);
    const late = choose(second);
    await choose(third);
    slow.resolve(Response.json(source(second)));
    await late;
    assert.equal(radios.get(third.name).selected, true);
    assert.ok(get("text").value === shown(third), "the code in the editor must match the selected radio");
  });
  await test(file + " a failed request leaves the previous selection usable and offers retry", async () => {
    await setup(file);
    network.set(fourth.name, () => new Response(null, {status:503}));
    await choose(fourth);
    assert.equal(radios.get(first.name).selected, true, "restore the previous selection on failure");
    assert.ok(get("text").value === shown(first));
    assert.equal(get("run").disabled, false);
    const retry = get("verdict").children.find(e => e?.textContent === "Try again");
    assert.ok(retry);
    network.delete(fourth.name);
    await retry.click();
    assert.ok(get("text").value === shown(fourth));
    assert.equal(radios.get(fourth.name).selected, true);
  });
  await test(file + " cannot open or cache a source for the wrong contract", async () => {
    await setup(file);
    const got = source(second);
    got.answer.address = third.address;
    network.set(second.name, () => Response.json(got));
    await choose(second);
    assert.ok(get("text").value === shown(first), "wrong address was accepted");
    assert.equal(radios.get(first.name).selected, true);
    network.delete(second.name);
    await choose(second);
    assert.ok(get("text").value === shown(second));
  });
}

test("the spoken count excludes deployment values, just like the squares", () => {
  const chain = fromHex("7f" + "12".repeat(32) + "00");
  const code = fromHex("7f" + "00".repeat(32) + "00");
  const r = compare({code, holes:[[{start:1,length:32}]]}, chain);
  assert.equal(r.exact, true);
  assert.equal(r.cells.filter(c => c===FROM_CHAIN).length, 32);
  assert.equal(r.agree, r.cells.filter(c => c===AGREES).length);
  assert.equal(r.agree, 2);
});

test("a nested source hash does not count towards agreement", () => {
  const child = "a2646970667358221220";
  const made = fromHex(child + "11".repeat(32) + "64736f6c63430000000000");
  const chain = fromHex(child + "22".repeat(32) + "64736f6c63430000000000");
  const r = compare({code:made, holes:[]}, chain);
  assert.equal(r.exact, true);
  assert.equal(r.cells.filter(c => c===LEFT_OUT).length, 32);
  assert.equal(r.agree, r.cells.filter(c => c===AGREES).length);
});
