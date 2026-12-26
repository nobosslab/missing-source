import { compare as compareReports } from "./compare.mjs";
// Everything that comes from the chain or from a miner is put on the page as text, never as HTML.
import { AGREES, DIFFERS, LEFT_OUT, FROM_CHAIN, Problem, build, codeAt, compare, compiler, sourceOf } from "./check.js";

const $ = (id) => document.getElementById(id);
const still = matchMedia("(prefers-reduced-motion: reduce)");
const number = (n, digits = 0) => n.toLocaleString("en-US", { maximumFractionDigits: digits });
const short = (a) => `${a.slice(0, 6)}…${a.slice(-4)}`;
function el(tag, props = {}, ...inside) {
  const { data, ...rest } = props, made = Object.assign(document.createElement(tag), rest);
  Object.assign(made.dataset, data);
  made.append(...inside);
  return made;
}
/** The same address always gives the same poster. */
const dice = (address, n) => parseInt(address.slice(2 + n * 2, 4 + n * 2), 16) / 256;

// Tabs with the address, some already gone

function tabs(button, address, seed, count) {
  const gone = new Set([seed % count, (seed * 3 + 1) % count, ...(seed % 2 ? [(seed * 5 + 4) % count] : [])]);
  const strips = Array.from({ length: count }, (_, i) => el("span", { className: gone.has(i) ? "tab gone" : "tab" }, el("b", {}, short(address))));
  const said = el("span", { className: "said" });
  button.classList.add("tabs");
  button.setAttribute("aria-label", `Copy the address ${address}`);
  button.replaceChildren(...strips, said);
  said.setAttribute("role", "status");
  let left = strips.filter((s) => !s.classList.contains("gone"));
  button.addEventListener("click", async (event) => {
    try { await navigator.clipboard.writeText(address); said.textContent = "Address copied"; } catch { said.textContent = address; }
    const strip = left.find((s) => s.contains(event.target)) ?? left.at(-1);
    if (strip && left.length > 1) { strip.classList.add("gone"); left = left.filter((s) => s !== strip); }
    clearTimeout(button.timer);
    button.timer = setTimeout(() => { said.textContent = ""; }, 4000);
  });
}
for (const button of document.querySelectorAll("button.tabs")) tabs(button, button.dataset.address, +button.dataset.seed, innerWidth < 700 ? 9 : 22);

// The board

function face(address, wide) {
  const img = el("img", { src: `faces/${address}.png`, alt: "", loading: "lazy", decoding: "async" });
  img.addEventListener("error", () => img.remove());
  return el("div", { className: wide ? "face full" : "face" }, img);
}
function row(name, value) { return el("div", {}, el("dt", {}, name), el("dd", {}, value)); }

function poster(task) {
  const known = "title" in task;
  const paper = el("div", { className: "paper" });
  const facts = el("dl", {}, row("Last seen", `solc ${task.solc}${task.size ? `, ${number(task.size)} bytes` : ""}`));
  if (task.users) facts.append(row("Used by", `${number(task.users)} people`));
  if (task.at !== task.address) facts.append(row("Behind", `proxy ${short(task.at)}`));
  if (known) {
    const picture = face(task.address, true);
    picture.append(el("p", { className: "stamp" }, "Found"));
    const open = el("button", { type: "button", className: "open", onclick: () => show(task) }, task.title);
    paper.append(el("p", { className: "word" }, "Missing"), el("h3", {}, open), picture,
      el("p", { className: "about" }, task.what), facts);
  } else {
    paper.append(el("h3", {}, el("span", { className: "word" }, "Missing"), el("span", { className: "sub" }, "source code")), face(task.address), facts,
      el("p", { className: "reward" }, "Reward ", el("b", {}, number(task.worth, task.worth < 10 ? 1 : 0)), " points"));
  }
  const strip = el("button", { type: "button" });
  tabs(strip, task.address, Math.floor(dice(task.address, 5) * 97), 9);
  const item = el("li", { className: `poster t${Math.floor(dice(task.address, 1) * 4)} c${Math.floor(dice(task.address, 2) * 4)}${known ? " known" : ""}` }, el("i", { className: "tape" }), paper, strip);
  item.style.setProperty("--tilt", `${(dice(task.address, 3) * 3 - 1.5).toFixed(2)}deg`);
  item.style.setProperty("--drop", `${Math.round(dice(task.address, 4) * 22)}px`);
  return item;
}

const FIRST = innerWidth < 700 ? 8 : 12;
function hang({ open, found }) {
  // The found ones hang among the others.
  const all = [], step = Math.max(2, Math.floor(FIRST / Math.max(1, Math.min(found.length, FIRST / 2))));
  const [a, b] = [[...found], [...open]];
  while (a.length || b.length) { if (a.length) all.push(a.shift()); all.push(...b.splice(0, a.length || b.length < step ? step - 1 : b.length)); }
  $("posters").append(...all.slice(0, FIRST).map(poster));
  const rest = all.slice(FIRST), more = $("more");
  if (!rest.length) return;
  more.hidden = false;
  more.textContent = `Show the other ${rest.length} posters`;
  more.onclick = () => {
    const made = rest.map(poster);
    $("posters").append(...made);
    more.hidden = true;
    made[0].querySelector("button").focus({ preventScroll: true });
  };
}

// A found one, opened

const answers = new Map();
async function load(entry) {
  if (!answers.has(entry.name)) {
    const got = await fetch(`found/${entry.name}`);
    if (!got.ok) throw new Problem("The answer could not be loaded. Please try again.");
    answers.set(entry.name, await got.json());
  }
  return answers.get(entry.name);
}

async function show(entry) {
  const { answer, mark } = await load(entry), dialog = $("opened");
  $("opened-title").textContent = entry.title;
  $("opened-what").textContent = entry.what;
  $("opened-know").textContent = entry.know;
  $("opened-facts").textContent = entry.address;
  $("opened-why").textContent = mark?.why ?? "";
  const file = mark?.file ?? answer.contract.slice(0, answer.contract.lastIndexOf(":"));
  const lines = answer.sources[file].trimEnd().split("\n").map((line) => {
    const row = el("span", { className: "ln" }, line + "\n");
    return mark && line.includes(mark.text) ? el("mark", {}, row) : row;
  });
  $("opened-code").replaceChildren(...lines);
  $("opened-check").onclick = () => { dialog.close(); choose(entry); $("check").scrollIntoView(); $("run").focus({ preventScroll: true }); };
  dialog.showModal();
  dialog.scrollTop = 0;
  const code = $("opened-code"), line = code.querySelector("mark");
  code.scrollTop = line ? line.offsetTop - code.clientHeight / 3 : 0;
  history.replaceState(null, "", `#${entry.address}`);
}
$("opened").addEventListener("close", () => history.replaceState(null, "", location.pathname + location.search));
$("opened").addEventListener("click", (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });

// The squares: one for each byte

const canvas = $("cells"), pen = canvas.getContext("2d");
const INK = { [AGREES]: "#111", [DIFFERS]: "#d6210f", [LEFT_OUT]: "#c9c9c6", [FROM_CHAIN]: "#c9c9c6" };
const grid = { size: 0, cells: null, drawn: 0 };
function draw(upTo = grid.drawn) {
  const ratio = devicePixelRatio || 1, wide = Math.floor(canvas.clientWidth * ratio);
  if (!wide || !grid.size) return;
  const cell = Math.max(2, Math.floor(wide / Math.ceil(Math.sqrt(grid.size)))), gap = cell > 6 ? Math.round(cell / 7) : cell > 3 ? 1 : 0;
  const across = Math.floor(wide / cell), high = Math.ceil(grid.size / across) * cell;
  if (canvas.width !== wide || canvas.height !== high) { canvas.width = wide; canvas.height = high; canvas.style.setProperty("height", `${high / ratio}px`); }
  pen.fillStyle = "#c9c9c6";
  pen.fillRect(0, 0, wide, high);
  pen.clearRect(across * cell, 0, wide, high);
  const last = grid.size % across;
  if (last) pen.clearRect(last * cell, high - cell, wide, cell);
  const drawn = grid.cells ? upTo : 0;
  for (let i = 0; i < grid.size; i++) {
    if (i < drawn && grid.cells[i] === AGREES) { pen.fillStyle = "#3d3d3d"; pen.fillRect((i % across) * cell, Math.floor(i / across) * cell, cell, cell); }
    pen.fillStyle = i < drawn ? INK[grid.cells[i]] : "#fff";
    pen.fillRect((i % across) * cell, Math.floor(i / across) * cell, cell - gap, cell - gap);
  }
  grid.drawn = drawn;
}
new ResizeObserver(() => draw()).observe(canvas);

/** Fill the squares in order; about a second and a half, or at once for people who want no motion. */
function fill(cells, signal, tell) {
  grid.cells = cells; grid.size = cells.length;
  if (still.matches) { draw(cells.length); return; }
  return new Promise((done, fail) => {
    const begin = performance.now();
    const tick = (now) => {
      if (signal.aborted) return fail(signal.reason);
      const part = Math.min(1, Math.max(0, now - begin) / 1600), upTo = Math.round(cells.length * part);
      draw(upTo); tell(upTo);
      part < 1 ? requestAnimationFrame(tick) : done();
    };
    requestAnimationFrame(tick);
  });
}

// The source, as a page one can write on

const text = $("text"), numbers = document.querySelector("#editor .numbers"), band = document.querySelector("#editor .band");
const LINE = 21; // px, as in style.css
const now = { entry: null, answer: null, sources: {}, stop: null };
function follow() { numbers.style.setProperty("transform", `translateY(${-text.scrollTop}px)`); band.style.setProperty("transform", `translateY(${-text.scrollTop}px)`); }
text.addEventListener("scroll", follow);
function measure() {
  const lines = text.value.split("\n"), mark = now.entry && answers.get(now.entry.name).mark;
  if (numbers.count !== lines.length) { numbers.textContent = lines.map((_, i) => i + 1).join("\n"); numbers.count = lines.length; }
  const at = mark && mark.file === $("file").value ? lines.findIndex((l) => l.includes(mark.text)) : -1;
  band.hidden = at < 0;
  band.style.setProperty("top", `calc(var(--pad) + ${at * LINE}px)`);
  $("why").textContent = at < 0 ? "" : `Line ${at + 1}. ${mark.why}`;
  const changed = now.answer && Object.keys(now.sources).some((f) => now.sources[f] !== now.answer.sources[f]);
  $("undo").hidden = !changed;
  const change = now.entry && answers.get(now.entry.name).try;
  $("change").hidden = !change || changed;
  return at;
}
function open(file, at) {
  $("file").value = file;
  text.value = now.sources[file];
  const marked = measure(), line = at ?? marked;
  text.scrollTop = line > 0 ? line * LINE - text.clientHeight / 3 : 0;
  text.scrollLeft = 0;
  follow();
}
function restart() {
  now.stop?.abort();
  grid.cells = null;
  $("steps").replaceChildren(); $("verdict").replaceChildren(); $("agreed").hidden = true;
  canvas.setAttribute("aria-label", "One square for each byte of the program. Nothing is checked yet.");
  draw();
}
text.addEventListener("input", () => { now.sources[$("file").value] = text.value; measure(); if (grid.cells || now.stop) restart(); });
$("file").addEventListener("change", (e) => open(e.target.value));
$("undo").addEventListener("click", () => { now.sources = { ...now.answer.sources }; restart(); open(answers.get(now.entry.name).mark?.file ?? $("file").value); $("run").focus({ preventScroll: true }); });
$("change").addEventListener("click", () => {
  const { mark, try: change } = answers.get(now.entry.name);
  const before = now.sources[mark.file], at = before.slice(0, before.indexOf(change.from)).split("\n").length - 1;
  now.sources[mark.file] = before.replace(change.from, () => change.to);
  restart(); open(mark.file, at); $("run").click();
});

/** Until a source is loaded there is nothing to press: a click would be lost, so the buttons are grey. */
function ready(is) { $("run").disabled = $("go").disabled = !is; }

async function choose(entry) {
  document.querySelector(`#pick input[value="${CSS.escape(entry.name)}"]`).checked = true;
  now.stop?.abort();
  now.entry = null;
  ready(false);
  let got;
  try { got = await load(entry); } catch (problem) { $("verdict").replaceChildren(el("p", {}, problem instanceof Problem ? problem.message : "The answer could not be loaded. Please try again.")); ready(answers.size > 0); return; }
  Object.assign(now, { entry, answer: got.answer, sources: { ...got.answer.sources } });
  const { optimizer = {}, evmVersion, viaIR } = got.answer.settings ?? {};
  $("settings").textContent = [`solc ${got.answer.compiler}`, optimizer.enabled ? `optimizer on, ${optimizer.runs ?? 200} runs` : "optimizer off", viaIR && "via IR", evmVersion].filter(Boolean).join(", ");
  $("file").replaceChildren(...Object.keys(now.sources).map((f) => el("option", {}, f)));
  $("change").textContent = got.try?.say ?? "";
  grid.size = entry.size ?? 0;
  restart();
  open(got.mark?.file ?? Object.keys(now.sources)[0]);
  ready(true);
}

// The run

function step(words) {
  const line = el("li", {}, words);
  $("steps").append(line);
  return (more) => { line.textContent = more; };
}
$("run").addEventListener("click", async () => {
  if (now.stop) { now.stop.abort(); return; }
  if (!now.entry) return;
  restart();
  const { entry, answer, sources } = { ...now, sources: { ...now.sources } };
  const stop = now.stop = new AbortController(), { signal } = stop, verdict = $("verdict");
  const mb = (n) => (n / 1e6).toFixed(1);
  $("run").textContent = "Stop";
  $("run").classList.add("busy");
  try {
    const say = step("Reading the program from Ethereum …");
    const loading = codeAt(entry.address, signal).then((chain) => { signal.throwIfAborted(); grid.size = chain.length; draw(); say(`The program on Ethereum: ${number(chain.length)} bytes.`); return chain; });
    loading.catch(() => {});
    const load = step(`Loading the compiler ${answer.compiler} …`);
    const bench = await compiler(answer.compiler, signal, (size) => load(`Loading the compiler ${answer.compiler} … ${mb(size)} MB unpacked`));
    load(`The compiler ${answer.compiler}, ${mb(bench.size)} MB unpacked. Its SHA-256 is the published one.`);
    const make = step("Compiling …"), begun = performance.now();
    const built = await build(bench, { ...answer, sources }, signal);
    make(`Compiled in ${((performance.now() - begun) / 1000).toFixed(2)} seconds.`);
    const chain = await loading, result = compare(built, chain), whole = result.theirs.length;
    const count = step("Comparing …");
    let seen = 0, good = 0;
    await fill(result.cells, signal, (upTo) => { for (; seen < upTo; seen++) good += result.cells[seen] === AGREES; count(`Comparing … ${number(good)} bytes agree`); });
    count(`Compared ${number(whole)} bytes. Left out: ${number(result.note)} bytes at the end, where the compiler notes its version and a hash of the source text.`);
    if (result.values.length) step(`Read from the chain: ${result.values.length === 1 ? "one value" : `${result.values.length} values`} that only the deployment knows.`);
    canvas.setAttribute("aria-label", `One square for each byte. ${number(result.agree)} of ${number(whole)} agree.`);
    const same = Object.keys(sources).every((f) => sources[f] === answer.sources[f]);
    if (result.exact) {
      $("agreed").hidden = false;
      verdict.replaceChildren(el("p", { className: "says" }, "Every byte agrees."),
        el("p", {}, same ? "This source gives the very program that runs on Ethereum." : "Your changes did not touch the program. Comments and names of variables leave no trace in it."));
    } else verdict.replaceChildren(...difference(result, built, sources));
  } catch (problem) {
    if (signal.aborted) { if (now.stop === stop) $("steps").replaceChildren(el("li", {}, "Stopped.")); } else {
      if (!(problem instanceof Problem)) console.error(problem);
      verdict.replaceChildren(el("p", { className: "says" }, problem instanceof Problem ? problem.message : "Something went wrong here. Please try again."), ...(problem.more ? [el("pre", { tabIndex: 0 }, problem.more)] : []));
    }
  }
  if (now.stop === stop) now.stop = null;
  if (!now.stop) { $("run").textContent = "Compile and compare"; $("run").classList.remove("busy"); }
});

function difference({ first, ours, theirs, agree }, built, sources) {
  if (first === null) return [el("p", { className: "says" }, "Not the same program."), el("p", {}, "The values set at deployment do not fit together.")];
  const from = Math.max(0, first - 5), hex = (code) => Array.from({ length: 11 }, (_, i) => from + i).map((at) => {
    const byte = at < code.length ? code[at].toString(16).padStart(2, "0") : "--";
    return at === first ? el("mark", {}, byte) : byte;
  }).flatMap((b) => [b, " "]);
  const longer = ours.length - theirs.length, place = longer ? null : sourceOf(built, sources, first);
  return [
    el("p", { className: "says" }, `First difference: byte ${number(first)}.`),
    el("dl", { className: "bytes" }, row("Chain", ""), row("Yours", "")),
    el("p", {}, `${number(agree)} of ${number(theirs.length)} bytes still agree at their place. `
      + (longer ? `Your program is ${number(Math.abs(longer))} ${Math.abs(longer) === 1 ? "byte" : "bytes"} ${longer > 0 ? "longer" : "shorter"}, so what comes behind the change has moved.` : "Both programs have the same length.")),
    ...(place ? [el("p", {}, `That byte comes from ${place.file}, line ${place.line}:`), el("pre", { tabIndex: 0 }, place.text)] : []),
  ].map((part) => { if (part.className === "bytes") part.querySelectorAll("dd").forEach((dd, i) => dd.replaceChildren(...hex(i ? ours : theirs))); return part; });
}

// Start

/** A deliberate click reads two timestamped reports. The compiler stays usable if either machine is down. */
$("compare").addEventListener("click", async () => {
  const button = $("compare"), status = $("agreement");
  button.disabled = true;
  status.textContent = "Reading both reports…";
  try {
    const reports = await Promise.all(["one", "two"].map(async (name) => {
      const file = await fetch($(name).href, { signal: AbortSignal.timeout(10000), cache: "no-store" });
      if (!file.ok) throw new Error("Report unavailable");
      return file.json();
    }));
    const counts = compareReports(...reports);
    const { boards, rows, judged, skipped, exact, conflicts, missing } = counts;
    const when = reports.map((file) => new Date(file.last_round).toISOString().slice(0, 16).replace("T", " "));
    const title = conflicts ? `Disagreement in ${conflicts} records.` :
      missing || !boards || !rows ? "Incomplete comparison." : "The two reports agree.";
    status.replaceChildren(el("strong", {}, title),
      el("p", {}, `${boards} matching boards and ${rows} matching submissions. Of those, ${judged} were graded, ${exact} were exact matches and ${skipped} went ungraded.`),
      ...(missing ? [el("p", {}, `${missing} records appear on only one machine. Try again after the next round.`)] : []),
      el("small", {}, `Reported at ${when.join(" and ")} UTC. These are submissions, not distinct contracts or customers.`));
  } catch {
    status.textContent = "Could not compare both files. Open their links below or try again. You can still check a source here.";
  } finally { button.disabled = false; }
});

const answer = await fetch("board.json").catch(() => null);
if (!answer?.ok) { $("go").textContent = "Not loaded"; $("go-note").textContent = "The page did not load completely. Please load it again."; throw new Error("board.json did not load"); }
const board = await answer.json();
$("pick").append(...board.found.map((entry) => el("label", {}, el("input", { type: "radio", name: "pick", value: entry.name, onchange: () => choose(entry) }), el("span", {}, entry.title))));
hang(board);
const first = board.found.find((f) => f.name === "truebit.json") ?? board.found[0];
$("go").addEventListener("click", async () => {
  $("pick").scrollIntoView();
  if (now.entry !== first) await choose(first);
  if (!now.stop) $("run").click();
  $("run").focus({ preventScroll: true });
});
await choose(first);
$("go").textContent = "Compile and compare it now";
const asked = board.found.find((f) => `#${f.address}` === location.hash.toLowerCase());
if (asked) await show(asked);
