// Makes the data of the page. Run by build.sh:
//   web/board.json   the newest ../data/board-DATE.json, reduced (kept as it is when ../data is not there)
//   web/faces/*.png  one picture per contract: its bytecode, one dot per byte. Asked from the chain once, then kept
//   web/paper/*.png  toner specks and the dark edge of a photocopy
//   ../dist          index.html with the numbers filled in, board.json, found/
import { reviewed } from "./submission.mjs";
import { keep } from "./keep.mjs";
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { deflateSync, crc32 } from "node:zlib";

const web = import.meta.dirname, data = join(web, "../data"), dist = join(web, "../dist");
const json = (file) => JSON.parse(readFileSync(file, "utf8"));
const address = (text) => { if (!/^0x[0-9a-fA-F]{40}$/.test(text)) throw new Error(`not an address: ${text}`); return text.toLowerCase(); };
const facts = ({ address: a, at, users, live, size, solc, worth }) => ({ address: address(a), at: address(at), users, live, size, solc, worth });

// The board
const kept = join(web, "board.json");
const days = existsSync(data) ? readdirSync(data).filter((f) => /^board-\d{4}-\d\d-\d\d\.json$/.test(f)).sort() : [];
if (days.length) {
  const { day, counts, tasks } = json(join(data, days.at(-1)));
  const examples = join(data, "board-examples.json");
  const lines = (rows) => rows.map((row) => "  " + JSON.stringify(facts(row))).join(",\n");
  writeFileSync(kept, `{"day": ${JSON.stringify(day)}, "calls": ${counts.calls}, "programs": ${counts.programs},\n`
    + ` "tasks": [\n${lines(tasks)}\n ],\n "examples": [\n${lines(existsSync(examples) ? json(examples).tasks : [])}\n ]}\n`);
}
const board = json(kept);

// The found ones
const found = readdirSync(join(web, "found")).filter((f) => f.endsWith(".json")).map((name) => {
  const { address: a, at, title, what, know, mark, answer, try: change, case: place } = json(join(web, "found", name));
  if (address(a) !== address(answer.address)) throw new Error(`${name}: two different addresses`);
  if (mark && answer.sources[mark.file]?.split(mark.text).length !== 2) throw new Error(`${name}: the marked text must be in the source once`);
  if (change && answer.sources[mark.file].split(change.from).length !== 2) throw new Error(`${name}: the text to change must be in the source once`);
  const known = [...board.tasks, ...board.examples].find((t) => t.address === address(a)) ?? {};
  return { users: 0, solc: answer.compiler, ...known, name, address: address(a), at: address(at ?? known.at ?? a), title, what, know, place };
}).sort((a, b) => (b.worth ?? 0) - (a.worth ?? 0));
// Cases stand in their own section, in this order. They were never on the sample board.
const cases = found.filter((f) => f.place).sort((a, b) => a.place - b.place), examples = found.filter((f) => !f.place);
const open = board.tasks.filter((t) => !found.some((f) => f.address === t.address)).sort((a, b) => b.worth - a.worth);

// Pictures
function png(width, rows, bits, colour, palette) {
  const part = (type, body) => {
    const size = Buffer.alloc(4), sum = Buffer.alloc(4), all = Buffer.concat([Buffer.from(type), body]);
    size.writeUInt32BE(body.length); sum.writeUInt32BE(crc32(all));
    return Buffer.concat([size, all, sum]);
  };
  const head = Buffer.alloc(13);
  head.writeUInt32BE(width); head.writeUInt32BE(rows.length, 4); head[8] = bits; head[9] = colour;
  const raw = Buffer.concat(rows.map((row) => {
    const line = Buffer.alloc(1 + Math.ceil(width * bits / 8));
    row.forEach((v, x) => { const at = x * bits; line[1 + (at >> 3)] |= v << (8 - bits - (at & 7)); });
    return line;
  }));
  return Buffer.concat([Buffer.from("\x89PNG\r\n\x1a\n", "latin1"), part("IHDR", head), ...palette.map(([t, b]) => part(t, Buffer.from(b))),
    part("IDAT", deflateSync(raw, { level: 9 })), part("IEND", Buffer.alloc(0))]);
}
const INK = [["PLTE", [255, 255, 255, 17, 17, 17]], ["tRNS", [0, 255]]]; // 0 is see-through, 1 is black

async function code(addresses) {
  const answer = await fetch("https://ethereum-rpc.publicnode.com", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify(addresses.map((a, id) => ({ jsonrpc: "2.0", id, method: "eth_getCode", params: [a, "latest"] }))) });
  return new Map((await answer.json()).map((r) => [addresses[r.id], Buffer.from((r.result ?? "0x").slice(2), "hex")]));
}
const WIDTH = 157; // 157 x 157 dots hold the largest contract Ethereum allows, 24,576 bytes
mkdirSync(join(web, "faces"), { recursive: true });
const faceless = [...examples, ...open].map((t) => t.address).filter((a) => !existsSync(join(web, "faces", `${a}.png`)));
for (let i = 0; i < faceless.length; i += 10) {
  for (const [a, bytes] of await code(faceless.slice(i, i + 10))) {
    if (!bytes.length) { console.warn(`no code at ${a}`); continue; }
    const width = found.some((f) => f.address === a) ? Math.ceil(Math.sqrt(bytes.length)) : WIDTH;
    const rows = [];
    for (let y = 0; y < bytes.length; y += width) rows.push([...bytes.subarray(y, y + width)].map((b) => +(b === 0 || b >= 0x60)));
    writeFileSync(join(web, "faces", `${a}.png`), png(width, rows, 1, 3, INK));
  }
}
if (!existsSync(join(web, "paper"))) {
  mkdirSync(join(web, "paper"));
  let seed = 7;
  const dice = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 2 ** 32; };
  const empty = (w, h) => Array.from({ length: h }, () => new Array(w).fill(0));
  const specks = empty(512, 512);
  for (let i = 0; i < 95; i++) specks[dice() * 512 | 0][dice() * 512 | 0] = 1;
  for (let i = 0; i < 7; i++) { const x = dice() * 508 | 0, y = dice() * 508 | 0; for (let k = 0; k < 7; k++) specks[y + (dice() * 3 | 0)][x + (dice() * 3 | 0)] = 1; }
  writeFileSync(join(web, "paper/specks.png"), png(512, specks, 1, 3, [["PLTE", [255, 255, 255, 17, 17, 17]], ["tRNS", [0, 150]]]));
  const edge = empty(40, 700);
  let depth = 8;
  for (const row of edge) { depth = Math.max(3, Math.min(17, depth + (dice() - 0.5) * 1.6)); for (let x = 0; x < 40; x++) row[x] = +(dice() < 1.15 - (x / depth) ** 1.6 || dice() < 0.012 * (1 - x / 40)); }
  writeFileSync(join(web, "paper/edge.png"), png(40, edge, 1, 3, INK));
  const dots = [0b10110100, 0b01101011, 0b11010110, 0b01011101, 0b10110010, 0b11001101, 0b01110110, 0b10011011];
  writeFileSync(join(web, "paper/icon.png"), png(32, Array.from({ length: 32 }, (_, y) => Array.from({ length: 32 }, (_, x) => (x >> 2 === 5 && y >> 2 === 3 ? 2 : (dots[y >> 2] >> (7 - (x >> 2))) & 1))), 2, 3, [["PLTE", [255, 255, 255, 17, 17, 17, 214, 33, 15]]]));
  const worn = empty(256, 256).map((row) => row.map(() => 1)); // a stamp never prints evenly
  for (let i = 0; i < 90; i++) { let x = dice() * 256, y = dice() * 256; for (let k = 0, n = dice() ** 3 * 160; k < n; k++) { x += dice() * 3 - 1.5; y += dice() * 3 - 1.5; worn[(y & 255)][(x & 255)] = 0; } }
  writeFileSync(join(web, "paper/worn.png"), png(256, worn, 1, 3, INK));
}

// The page
const number = (n) => n.toLocaleString("en-US");
const date = new Date(`${board.day}T00:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", year: "numeric", month: "long", day: "numeric" });
const truebit = found.find((f) => f.name === "truebit.json");
const film = process.env.FILM || join(web, "../film/cut/out"), reels = ["missing-source.mp4", "poster.jpg", "missing-source.vtt"]; // build.sh copies them
const filmed = reels.every((f) => existsSync(join(film, f)));
const words = { film: filmed ? "#film" : "https://github.com/nobosslab/missing-source/releases/tag/checkpoint-2", day: date, calls: number(board.calls), programs: number(board.programs), unpublished: number(board.tasks.length), size: number(truebit.size) };
const render = (file) => readFileSync(join(web, file), "utf8").replace(filmed ? /<!-- \/?film.*?-->\n/g : /<!-- film.*?<!-- \/film -->\n\n/gs, "").replace(/\{\{(\w+)\}\}/g, (_, word) => { if (!(word in words)) throw new Error(`no value for ${word}`); return words[word]; });
const page = render("index.html"), studies = render("cases.html"), evidence = render("evidence.html");
const line = "+ reserve.mul(amount).mul(totalSupply).mul(200)";
if (!studies.replace(/<[^>]+>/g, "").includes(line) || !json(join(web, "found/truebit.json")).answer.sources["Purchase.sol"].includes(line)) throw new Error("the case study does not show the recovered line");
const shown = studies.replace(/<[^>]+>/g, "").replaceAll("&lt;", "<").replaceAll("&gt;", ">");
for (const { name } of cases) if (!shown.includes(json(join(web, "found", name)).mark.text)) throw new Error(`the page does not show the line of ${name}`);
writeFileSync(join(dist, "index.html"), page);
writeFileSync(join(dist, "cases.html"), studies);
writeFileSync(join(dist, "evidence.html"), evidence);
writeFileSync(join(dist, "board.json"), JSON.stringify({ day: board.day, open, found: examples, cases }));
console.log(`${open.length} open, ${examples.length} found, ${cases.length} cases, board of ${board.day}, ${filmed ? "with" : "without"} the film`);

// Keep only the reviewed, digest-matched public files. One download keeps the lookup private.
const submissions = reviewed(json(join(web, "miners.json")));
const { files, notices } = await keep(submissions, readFileSync(join(web, "../LICENSE"), "utf8"));
writeFileSync(join(dist, "submissions.json"), JSON.stringify({ files, notices }));
writeFileSync(join(dist, "submission-licences.txt"), notices);
console.log(`${Object.keys(files).length} of ${submissions.length} public submissions kept`);
