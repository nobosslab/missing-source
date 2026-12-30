import { mountRace } from "./race.mjs";
import races from "./race.json" with {type:"json"};
import { archive, replay, scenario } from "./replay.mjs";
import { compare as compareReports, contractAddress, recount, returns, standing } from "./compare.mjs";
import { locate, readSubmission } from "./submission.mjs";
import trace from "./miners.json" with {type:"json"};
// Everything that comes from the chain or from a miner is put on the page as text, never as HTML.
import { AGREES, DIFFERS, LEFT_OUT, FROM_CHAIN, Problem, build, codeAt, compare, compiler, sourceOf } from "./check.js";

const $ = (id) => document.getElementById(id);
mountRace(races);
// The board is added above these sections after the first HTML layout. A direct
// link can land inside that new board. Let a reader who already moved keep their place.
const targetAtOpen = location.hash;
const targetBelowBoard = ["#build-race", "#replay", "#pay", "#pilot", "#status", "#check", "#join"].includes(targetAtOpen);
const readerMoved = new AbortController();
if (targetBelowBoard) {
  for (const event of ["pointerdown", "wheel", "keydown", "touchstart", "hashchange"]) {
    window.addEventListener(event, () => readerMoved.abort(), { passive: true, signal: readerMoved.signal });
  }
}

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
    const got = await fetch(`found/${entry.name}`, { signal: AbortSignal.timeout(20000) });
    if (!got.ok) throw new Problem("The answer could not be loaded. Please try again.");
    const data = await got.json();
    const address = entry.address.toLowerCase(), answer = data?.answer;
    if (data?.address?.toLowerCase() !== address || answer?.address?.toLowerCase() !== address)
      throw new Problem("This file names a different contract. It was not opened.");
    const sources = answer.sources;
    if (!sources || !Object.keys(sources).length || Object.values(sources).some((text) => typeof text !== "string")
      || typeof answer.contract !== "string" || !Object.hasOwn(sources, answer.contract.slice(0, answer.contract.lastIndexOf(":")))
      || typeof answer.compiler !== "string" || answer.settings?.optimizer === null
      || (data.mark && !Object.hasOwn(sources, data.mark.file)) || (data.try && !data.mark))
      throw new Problem("The answer file is incomplete.");
    answers.set(entry.name, data);
  }
  return answers.get(entry.name);
}

let posterRequest = 0;
async function show(entry) {
  const request = ++posterRequest;
  let got;
  try { got = await load(entry); }
  catch (problem) {
    if (request === posterRequest) {
      loadFailed(problem, () => show(entry));
      $("check").scrollIntoView();
    }
    return;
  }
  if (request !== posterRequest) return;
  const { answer, mark } = got, dialog = $("opened");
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
  if (now.entry?.submission) $("edited").hidden = !changed;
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
  now.stop = null;
  $("run").textContent = "Compile and compare";
  $("run").classList.remove("busy");
  grid.cells = null;
  $("steps").replaceChildren(); $("verdict").replaceChildren(); $("agreed").hidden = true;
  canvas.setAttribute("aria-label", "One square for each byte of the program. Nothing is checked yet.");
  draw();
}
text.addEventListener("input", () => {
  now.sources[$("file").value] = text.value;
  measure();
  if (grid.cells || now.stop || $("steps").childElementCount) restart();
  $("verdict").textContent = "Source changed. Compile again to check it.";
});
$("file").addEventListener("change", (e) => open(e.target.value));
$("undo").addEventListener("click", () => {
  now.sources = { ...now.answer.sources };
  restart();
  open(answers.get(now.entry.name).mark?.file ?? $("file").value);
  $("run").click();
  $("run").focus({ preventScroll: true });
  (now.entry.submission ? $("submission") : $("run")).scrollIntoView({ block: "start" });
});
$("change").addEventListener("click", () => {
  const { mark, try: change } = answers.get(now.entry.name);
  const before = now.sources[mark.file], at = before.slice(0, before.indexOf(change.from)).split("\n").length - 1;
  now.sources[mark.file] = before.replace(change.from, () => change.to);
  restart(); open(mark.file, at); $("run").click();
});

/** Until a source is loaded there is nothing to press: a click would be lost, so the buttons are grey. */
function ready(is) {
  $("go").textContent = is ? "Compile and compare it now" : "One moment …";
  for (const id of ["run", "go", "file", "text", "change", "undo"]) $(id).disabled = !is;
}
function loadFailed(problem, retry) {
  const message = problem instanceof Problem ? problem.message : "The answer could not be loaded.";
  $("verdict").replaceChildren(el("p", {}, message), el("button", {
    className: "button light", type: "button", textContent: "Try again", onclick: retry,
  }));
}
function selectExample(entry) {
  for (const radio of $("pick").querySelectorAll("input")) radio.checked = radio.value === entry?.name;
}
const blockURL = block => "https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/" + block;
const minerKey = key => el("code", {}, key.slice(0, 24), el("wbr"), key.slice(24));
function identify(submission) {
  const info = $("submission");
  info.hidden = !submission;
  info.replaceChildren();
  if (!submission) return;
  const { order, ours, address, block, hotkey, url, labOrder } = submission;
  const title = order ? `Order ${order} · Outside miner` : labOrder ? "Lab order · Our miner" : "Our miner · Lab";
  info.append(
    el("p", {}, el("strong", {}, title), " · Testnet 763 · Promise block ",
      el("a", {href:blockURL(block)}, number(block))),
    el("p", {}, "Miner key ", minerKey(hotkey)),
    el("p", {}, "Ethereum ", el("code", {}, address)),
    el("p", {}, el("a", {href:url}, ours ? "Our file" : "Miner’s file"), " · SHA-256 matches both Lab reports. ",
      el("a", {href:"#score-result"}, "Back to scores")),
    el("strong", {id:"edited", hidden:true}, "You’re checking your edits to this submission.")
  );
}
let selection = 0;
async function choose(entry) {
  const request = ++selection;
  posterRequest++;
  selectExample(entry);
  ready(false);
  restart();
  $("verdict").replaceChildren(el("p", {}, `Loading ${entry.title} …`));
  let got;
  try { got = await load(entry); }
  catch (problem) {
    if (request !== selection) return false;
    selectExample(now.entry);
    ready(!!now.entry);
    if (!now.entry) {
      $("go").disabled = false;
      $("go").textContent = "Try loading again";
    }
    loadFailed(problem, () => choose(entry));
    return false;
  }
  if (request !== selection) return false;
  Object.assign(now, { entry, answer: got.answer, sources: { ...got.answer.sources } });
  identify(entry.submission);
  const { optimizer = {}, evmVersion, viaIR } = got.answer.settings ?? {};
  $("settings").textContent = [`solc ${got.answer.compiler}`, optimizer.enabled ? `optimizer on, ${optimizer.runs ?? 200} runs` : "optimizer off", viaIR && "via IR", evmVersion].filter(Boolean).join(", ");
  $("file").replaceChildren(...Object.keys(now.sources).map((f) => el("option", {}, f)));
  $("change").textContent = got.try?.say ?? "";
  grid.size = entry.size ?? 0;
  restart();
  open(got.mark?.file ?? got.answer.contract.slice(0, got.answer.contract.lastIndexOf(":")));
  ready(true);
  return true;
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
  verdict.textContent = "Checking against Ethereum …";
  const mb = (n) => (n / 1e6).toFixed(1);
  $("run").textContent = "Stop";
  $("run").classList.add("busy");
  try {
    const say = step("Reading the program from Ethereum …");
    const loading = codeAt(entry.address, signal).then((chain) => { signal.throwIfAborted(); grid.size = chain.length; draw(); say(`The program on Ethereum: ${number(chain.length)} bytes.`); return chain; });
    loading.catch(() => {});
    const load = step(`Loading the compiler ${answer.compiler} …`);
    const bench = await compiler(answer.compiler, signal, (size) => load(`Loading the compiler ${answer.compiler} … ${mb(size)} MB unpacked`));
    signal.throwIfAborted();
    load(`The compiler ${answer.compiler}, ${mb(bench.size)} MB unpacked. Its SHA-256 is the published one.`);
    const make = step("Compiling …"), begun = performance.now();
    const built = await build(bench, { ...answer, sources }, signal);
    signal.throwIfAborted();
    make(`Compiled in ${((performance.now() - begun) / 1000).toFixed(2)} seconds.`);
    const chain = await loading;
    signal.throwIfAborted();
    const result = compare(built, chain);
    const count = step("Comparing …");
    let seen = 0, good = 0;
    await fill(result.cells, signal, (upTo) => { for (; seen < upTo; seen++) good += result.cells[seen] === AGREES; count(`Comparing … ${number(good)} bytes agree`); });
    signal.throwIfAborted();
    const skipped = result.cells.reduce((n, cell) => n + (cell === LEFT_OUT || cell === FROM_CHAIN), 0);
    const compared = result.cells.length - skipped;
    count(`Compared ${number(compared)} bytes. Left out ${number(skipped)} bytes of compiler notes, source hashes and deployment values.`);
    if (result.values.length) step(`Read from the chain: ${result.values.length === 1 ? "one value" : `${result.values.length} values`} that only the deployment knows.`);
    canvas.setAttribute("aria-label", `One square for each byte. ${number(result.agree)} of ${number(compared)} checked bytes agree. ${number(skipped)} left out.`);
    const same = Object.keys(sources).every((f) => sources[f] === answer.sources[f]);
    if (!compared) {
      verdict.replaceChildren(el("p", { className: "says" }, "No bytes to compare."));
    } else if (result.exact) {
      const source = !same ? "Your edit" : entry.submission ? "The submitted file" : "Our example";
      $("agreed").hidden = false;
      verdict.replaceChildren(el("p", { className: "says" }, "Every compared byte agrees."),
        el("p", {}, `${source} matched all ${number(compared)} bytes we checked on Ethereum. We left out ${number(skipped)} of ${number(chain.length)} bytes.`));
    } else verdict.replaceChildren(...difference(result, built, sources, compared, same));
  } catch (problem) {
    if (signal.aborted) {
      if (now.stop === stop) {
        $("steps").replaceChildren();
        verdict.textContent = "Stopped. Compile again to check this source.";
      }
    } else {
      if (!(problem instanceof Problem)) console.error(problem);
      verdict.replaceChildren(el("p", { className: "says" }, problem instanceof Problem ? problem.message : "Something went wrong here. Please try again."), ...(problem.more ? [el("pre", { tabIndex: 0 }, problem.more)] : []));
    }
  }
  if (now.stop === stop) now.stop = null;
  if (!now.stop) { $("run").textContent = "Compile and compare"; $("run").classList.remove("busy"); }
});

function difference({ first, ours, theirs, agree }, built, sources, compared, same) {
  if (first === null) return [el("p", { className: "says" }, "Not the same program."), el("p", {}, "The values set at deployment do not fit together.")];
  const from = Math.max(0, first - 5), hex = (code) => Array.from({ length: 11 }, (_, i) => from + i).map((at) => {
    const byte = at < code.length ? code[at].toString(16).padStart(2, "0") : "--";
    return at === first ? el("mark", {}, byte) : byte;
  }).flatMap((b) => [b, " "]);
  const longer = ours.length - theirs.length, place = longer ? null : sourceOf(built, sources, first);
  return [
    el("p", { className: "says" }, `First difference: byte ${number(first)}.`),
    el("dl", { className: "bytes" }, row("Chain", ""), row(same ? "File" : "Yours", "")),
    el("p", {}, `${number(agree)} of ${number(compared)} checked bytes agree at their place. `
      + (longer ? `The compiled program is ${number(Math.abs(longer))} ${Math.abs(longer) === 1 ? "byte" : "bytes"} ${longer > 0 ? "longer" : "shorter"}, so what comes behind the change has moved.` : "Both programs have the same length.")),
    ...(place ? [el("p", {}, `That byte comes from ${place.file}, line ${place.line}:`), el("pre", { tabIndex: 0 }, place.text)] : []),
  ].map((part) => { if (part.className === "bytes") part.querySelectorAll("dd").forEach((dd, i) => dd.replaceChildren(...hex(i ? ours : theirs))); return part; });
}

// Start

async function loadReports() {
  return Promise.all(["one","two"].map(async name => {
    const file = await fetch($(name).href, { signal: AbortSignal.timeout(10000), cache: "no-store" });
    if (!file.ok) throw new Error("Report unavailable");
    return file.json();
  }));
}

const contractInput = $("contract-address"), result = $("score-result");
let revision = 0;
function pointAt(value) {
  for (const button of $("sample-orders").children)
    button.setAttribute("aria-pressed", String(button.dataset.address === value));
}
function lookupError(message) {
  result.replaceChildren(el("h3", {}, "Score unknown"), el("p", {}, message));
}

// Keep the checked bytes in this tab. The click uses that file, even if the host later changes.
async function offerCheck(submission, box) {
  if (!submission) {
    box.textContent = "We have no public copy of this submission to check here.";
    return;
  }
  box.textContent = "Checking the miner’s file against both reports …";
  let answer;
  try { answer = await readSubmission(submission); }
  catch {
    box.textContent = "This submission is unavailable or doesn’t match the reports. Check scores again to retry.";
    return;
  }
  if (!box.isConnected) return;
  if (!answer) {
    box.textContent = "The file for this submission is unavailable. We can only show its reported score.";
    return;
  }
  const button = el("button", {id:"verify", type:"button", className:"button"}, "Verify this submission");
  button.addEventListener("click", async () => {
    const { address, digest:name, order } = submission;
    answers.set(name, { answer });
    if (!await choose({ address, name, submission, title:order ? "Order " + order : "our miner’s answer" })) return;
    $("run").click();
    $("run").focus({preventScroll:true});
    $("submission").scrollIntoView();
  });
  box.replaceChildren(button, el("small", {}, "Compile this file in your browser and compare it with Ethereum."));
}
function renderScore(info, reports) {
  const { address, state, best, skipped, waiting, rows } = info;
  const titles = {solved:"Already solved", waiting:"Waiting for a verdict", partial:"A partial score stands", no_score:"No positive score on file"};
  const detail = state === "solved" ? "Another submission for this address cannot improve the score." :
    state === "waiting" ? "Check back after the waiting submissions are graded." :
    state === "partial" ? "Only an improvement can earn points." : "These files show no positive score for this address.";
  const prior = best ? `The best score is ${best.score} at promise block ${number(best.block)}. ` : "";
  const latest = reports.map(f => new Date(f.last_round).toISOString().slice(0,16).replace("T"," ")).join(" and ");
  const order = trace.orders.indexOf(address) + 1;
  const submission = locate(info, trace);
  if (submission?.ours) submission.labOrder = reports.every(f => Array.isArray(f.orders) && f.orders.some(o => o?.contract === address));
  const title = order ? `Order ${order} · ` : submission?.labOrder ? "Lab order · " : "";
  const parts = [el("h3", {}, title + titles[state]),
    el("p",{},el("code",{},address)), el("p", {}, prior + detail)];
  const offer = el("p", {className:"offer"});
  if (state === "solved") {
    const owner = Object.hasOwn(trace.labKeys, best.hotkey) ? "Our miner" : "Outside miner";
    parts.push(el("p", {}, el("b", {}, owner), " · Testnet 763 key ", minerKey(best.hotkey)), offer);
  }
  parts.push(el("p", {}, `${number(rows.length)} submission${rows.length === 1 ? "" : "s"}. ${number(skipped)} skipped as already solved. ${number(waiting)} waiting.`));
  if (state !== "solved") parts.push(el("p", {}, "Check the ", el("a",{href:"https://github.com/nobosslab/missing-source#mine"},"current board"), " or an order. This lookup cannot confirm eligibility."));
  if (rows.length) {
    const list = el("ol", {tabIndex:0});
    list.setAttribute("aria-label","Promise blocks and results");
    for (const r of rows) {
      const text = r.score === null ? (r.why === "not judged, solved before" ? "already solved" : r.why) :
        `score ${r.score}${r.exact ? ", exact" : ""}`;
      list.append(el("li",{},el("a",{href:blockURL(r.block)},number(r.block)), " · ",text," · ",r.hotkey.slice(0,8)+"…",
        Object.hasOwn(trace.labKeys, r.hotkey) ? " (ours)" : ""));
    }
    parts.push(el("details", {}, el("summary", {}, "Promise blocks and scores"), list,
      ...(best ? [el("p", {}, "Best answer digest ",el("code",{},best.digest))] : [])));
  }
  parts.push(el("small", {}, `Both Lab reports agree for this address. Rounds at ${latest} UTC. Reports can lag.`));
  result.replaceChildren(...parts);
  if (state === "solved") offerCheck(submission, offer);
}

async function lookup() {
  const turn = ++revision;
  let address;
  try { address = contractAddress(contractInput.value); }
  catch {
    lookupError("Enter 0x and 40 hex digits. You can also choose one of the six orders below.");
    contractInput.focus();
    return;
  }
  pointAt(address);
  $("check-score").disabled = true;
  result.textContent = "Reading both public reports…";
  try {
    const files = await loadReports();
    if (turn !== revision) return;
    renderScore(standing(...files, address), files);
  } catch (e) {
    if (turn !== revision) return;
    const hint = e.message?.startsWith("The reports are dated") || e.message?.startsWith("The two reports do not") ?
      e.message : "Could not check both reports.";
    lookupError(hint + " Try again before submitting. No score was assumed.");
  } finally { if (turn === revision) $("check-score").disabled = false; }
}

function lookupSample(address) {
  contractInput.value = address;
  lookup();
  $("judges").scrollIntoView();
}
for (const [i,address] of trace.orders.entries()) {
  const button = el("button",{type:"button",data:{address},onclick:()=>lookupSample(address)},"Order "+(i+1));
  button.setAttribute("aria-pressed","false");
  $("sample-orders").append(button);
}
$("score-form").addEventListener("submit", e => { e.preventDefault(); lookup(); });
$("sample-score").addEventListener("click", () => lookupSample(trace.orders[0]));
const initialJudgeVisit = location.hash === "#judges";
function forJudges() {
  if (location.hash === "#judges") lookupSample(trace.orders[0]);
}
// An already active fragment does not fire hashchange on a second click.
$("for-judges").addEventListener("click", forJudges);
addEventListener("hashchange", forJudges);
if (initialJudgeVisit) forJudges();
contractInput.addEventListener("input", () => {
  revision++;
  result.textContent = "Check the address to see earlier submissions.";
  $("check-score").disabled = false;
  pointAt("");
});

function orderTable({byOrder, winners}) {
  const head = ["Our order", "Scoring key", "Total", "Skipped"].map(t => el("th", {scope:"col"}, t));
  const rows = trace.orders.map((address, i) => {
    const key = winners.get(address), sent = byOrder.get(address);
    const link = el("a", {href:"#score-result", onclick:() => lookupSample(address)}, "Order " + (i+1));
    return el("tr", {}, el("th", {scope:"row"}, link),
      el("td", {title:key ?? ""}, key ? key.slice(0,8)+"…" : "None"),
      el("td", {}, sent), el("td", {}, sent - (key ? 1 : 0)));
  });
  return el("table", {ariaLabel:"Outside submissions on Lab’s six orders"},
    el("thead", {}, el("tr", {}, ...head)), el("tbody", {}, ...rows));
}

/** The replay uses the earlier pages, never the latest reports shown above. */
let timeline, replayResult;
const utcMinute = n => new Date(n).toISOString().slice(5, 16).replace("T", " ");
const explorer = "https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/";
function showOrder() {
  const order = Number($("order-history").value);
  const rows = replayResult.answers.filter(a => a.order === order).sort((a,b) => a.block - b.block);
  const cell = v => el("td", {}, v);
  const table = el("table", {}, el("caption", {}, "Order " + order + " · " + rows.length + " submissions"),
    el("thead", {}, el("tr", {}, ...["Promise", "Report", "Lookup", "Result"].map(k => el("th", {scope:"col"}, k)))),
    el("tbody", {}, ...rows.map(a => el("tr", {},
      cell(el("a", {href:explorer+a.block, title:"Block " + number(a.block)}, utcMinute(a.at))),
      cell(el("a", {href:"https://github.com/nobosslab/missing-source-answers/tree/" + a.revision + "/verdicts",
        title:a.revision}, utcMinute(a.published))),
      cell(a.state === "solved" ? "Full" : a.state === "unknown" ? "Unknown" : "No full score"),
      cell(a.outcome === "skipped" ? "Skipped" : "Won points")))));
  $("order-table").replaceChildren(table);
}
function displayReplay() {
  const r = replayResult = replay(timeline, trace, Number($("lead").value));
  const other = r.skipped - r.warnings - r.unknown;
  const stat = (n, label, cls) => el("span", {className:cls}, el("b", {}, n.toString()), " " + label);
  const blocks = [r.warnings, r.unknown, other].map((n,i) => {
    const bar = el("i", {className:["warned","unclear","early"][i]});
    bar.style.flex = n + " 1 0%";
    return bar;
  });
  const result = el("div", {},
    el("p", {className:"lead"}, r.warnings + " of " + r.skipped + " skips could have drawn a warning."),
    el("div", {className:"replay-bar", ariaHidden:"true"}, ...blocks),
    el("p", {className:"replay-key"}, stat(r.warnings,"full score","warned"),stat(r.unknown,"unknown","unclear"),stat(other,"no full score","early")),
    el("p", {}, r.falseWarnings + " of " + r.winners + " winning submissions flagged. " +
      "Every new answer in " + r.complete + " of " + r.commitments + " commitments would have been flagged."));
  if (r.unknown) result.append(el("p", {className:"lookup-hint"}, "Unknown means the reports disagreed for that order."));
  const {runs, over} = scenario(r);
  result.append(el("details", {id:"replay-cost"},
    el("summary", {}, "Would the proposed price cover the work?"),
    el("p", {}, "Suppose each warning prevents a whole run and each remaining submission costs 1.90 USD. A 15 USD order could pay miners at most 7.50 USD, enough for three runs."),
    el("p", {}, "Runs left on orders 1 through 6 would be " + runs.join(", ") + ". ",
      el("b", {}, over + " of 6 orders would still exceed the budget.")),
    el("p", {className:"lookup-hint"}, "These are assumptions. We can’t see actual miner expenses. ",
      el("a", {href:"https://github.com/nobosslab/missing-source/blob/main/docs/PITCH.md#how-many-runs-could-the-order-cover"}, "Compare three price ranges"))));
  $("replay-result").replaceChildren(result);
  $("replay-detail").hidden = false;
  showOrder();
}
$("order-history").replaceChildren(...trace.orders.map((_,i) => el("option", {value:String(i+1)}, "Order " + (i+1))));
$("order-history").addEventListener("change", showOrder);
async function runReplay() {
  const button = $("run-replay");
  button.disabled = true;
  try {
    if (!timeline) {
      $("replay-result").textContent = "Reading 42 saved pairs of reports…";
      const r = await fetch("lookup.json", {signal:AbortSignal.timeout(12000)});
      if (!r.ok) throw Error();
      timeline = await archive(await r.text());
    }
    displayReplay();
    button.hidden = true;
  } catch {
    timeline = null;
    $("replay-result").textContent = "Cannot check this archive. Retry or use the offline replay.";
    $("replay-detail").hidden = true;
    button.hidden = false;
  } finally { button.disabled = false; }
}
$("run-replay").addEventListener("click", runReplay);
$("lead").addEventListener("change", () => { if (!$("run-replay").disabled) runReplay(); });

/** A deliberate click reads two timestamped reports. The compiler stays usable if either machine is down. */
$("compare").addEventListener("click", async () => {
  const button = $("compare"), status = $("agreement");
  button.disabled = true;
  status.textContent = "Reading both reports…";
  try {
    const reports = await loadReports();
    const counts = compareReports(...reports);
    const { boards, rows, judged, skipped, exact, reference, solvedBefore, offBoard, conflicts, missing } = counts;
    const other = skipped - solvedBefore - offBoard;
    const when = reports.map((file) => new Date(file.last_round).toISOString().slice(0, 16).replace("T", " "));
    const title = conflicts ? `Disagreement in ${conflicts} records.` :
      missing || !boards || !rows ? "Incomplete comparison." : "Both Lab reports agree.";
    let sample, orders, chain;
    try {
      const t = recount(...reports, trace);
      const split = t.scoring === 2 && t.scoresPerKey.every(n => n === 3) ?
        "Two keys solved three orders each." : `${t.scoring} keys reached full scores on ${t.full} orders.`;
      sample = el("p", {}, el("b", {}, `Excluding Lab’s six declared keys · through block ${number(trace.throughBlock)}`),
        el("br"), `${t.keys} outside miner keys sent ${t.attempts} submissions in ${t.commitments} commitments. ` +
        `${split} ${t.skipped} submissions were skipped as already solved. `,
        el("a", {href:"#status"}, "Try any of the six orders"));
      orders = orderTable(t);
      chain = el("p", {}, el("b", {}, "Separate chain check · Dec 28, 2026"), el("br"),
        "We confirmed 39 commitments and retrieved lists for 58 of 59 outside submissions. ",
        el("a", {href:"https://github.com/nobosslab/missing-source/blob/main/docs/MINERS.md"}, "Check the records"));
    } catch {
      sample = el("p", {}, "Could not repeat the December 28 count. Check the two reports and the frozen list before relying on it.");
    }
    const all = el("p", {}, el("b", {}, "Whole subnet, including Lab · latest reports"), el("br"),
      `${boards} matching boards and ${rows} matching submissions. ${judged} graded, ${exact} exact, ${reference} of those by our miner Ben.`);
    if (solvedBefore || offBoard) all.append(` ${solvedBefore + offBoard} skipped. ${solvedBefore} already solved, ${offBoard} off the board.`);
    if (other) all.append(` ${other} more are waiting or were skipped for another reason.`);
    let after;
    try {
      const t = returns(...reports, trace);
      after = el("p", {}, el("b", {}, "After the score lookup went live"), el("br"),
        "Since Dec 28 at 20:30 UTC (block " + number(t.cutoff) + "), " +
        t.returned + " of the " + t.cohort + " outside keys submitted again. " +
        t.regular + " of those " + t.cohort + " received a grade on a daily listing with no prior order. " +
        "Across all outside keys, including new ones, we count " + t.handIns +
        " submissions and " + t.boardGrades + " such grades. " +
        "The reports can’t tell us about private payments.");
    } catch {
      after = el("p", {}, "Return count unavailable. The two reports must be recent, complete and in agreement.");
    }
    status.replaceChildren(el("strong", {}, title), sample, ...(orders ? [orders] : []), after, all,
      ...(missing ? [el("p", {}, `${missing} records appear on only one machine. Try again after the next round.`)] : []),
      ...(chain ? [chain] : []),
      el("small", {}, `Reported at ${when.join(" and ")} UTC. Submissions can repeat. They don’t count customers.`));
  } catch {
    status.textContent = "Could not compare both files. Open their links below or try again. You can still check a source here.";
  } finally { button.disabled = false; }
});

const answer = await fetch("board.json?v=cases30", { signal: AbortSignal.timeout(20000) }).catch(() => null);
if (!answer?.ok) { $("go").textContent = "Not loaded"; $("go-note").textContent = "The page did not load completely. Please load it again."; throw new Error("board.json did not load"); }
const board = await answer.json();
const examples = [...board.found.slice(0, 1), ...board.cases, ...board.found.slice(1)];
$("pick").append(...examples.map((entry) => el("label", {}, el("input", { type: "radio", name: "pick", value: entry.name, onchange: () => choose(entry) }), el("span", {}, entry.title))));
hang(board);
const first = board.found.find((f) => f.name === "truebit.json") ?? board.found[0];
$("go").addEventListener("click", () => checkCase(first));
async function checkCase(entry) {
  $("pick").scrollIntoView();
  if (now.entry !== entry && !(await choose(entry))) return;
  if (!now.stop) $("run").click();
  $("run").focus({ preventScroll: true });
}
for (const entry of board.cases) {
  const check = document.querySelector(`[data-check="${entry.name}"]`), read = document.querySelector(`[data-read="${entry.name}"]`);
  check.addEventListener("click", () => checkCase(entry));
  read.addEventListener("click", () => show(entry));
  check.disabled = read.disabled = false;
}
if (!selection) await choose(first);
if (initialJudgeVisit && location.hash === "#judges" && revision === 1 && !now.entry?.submission) {
  // The example buttons above the score card have only just acquired their height.
  await document.fonts.ready;
  $("judges").scrollIntoView({behavior:"instant"});
}
if (targetBelowBoard) {
  // A pending smooth fragment scroll and the board's first font layout can both move
  // the viewport. Wait for loaded assets, then let the new layout paint first.
  if (document.readyState !== "complete") {
    await new Promise(resolve => window.addEventListener("load", resolve, {once:true}));
  }
  await document.fonts.ready;
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  if (!readerMoved.signal.aborted && location.hash === targetAtOpen &&
      performance.getEntriesByType("navigation")[0]?.type !== "back_forward") {
    $(targetAtOpen.slice(1))?.scrollIntoView({behavior: "instant"});
  }
  readerMoved.abort();
}
const asked = examples.find((f) => `#${f.address}` === location.hash.toLowerCase());
if (asked) await show(asked);
