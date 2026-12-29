import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { standing } from "./compare.mjs";
import { keep } from "./keep.mjs";
import { locate, readSubmission, reviewed } from "./submission.mjs";

const trace = JSON.parse(readFileSync(new URL("miners.json", import.meta.url)));
const now = Date.parse(trace.rounds[0]);
const winners = trace.commitments.flatMap(c => c.submissions.filter(s => s.outcome === "full").map(s => ({
  block:c.block, hotkey:c.hotkey, digest:s.digest, contract:s.address, score:1, exact:true, points:.1, share:1
})));
function scores(...verdicts) {
  const files = ["one","two"].map(validator => ({validator, boards:{}, last_round:trace.rounds[0], verdicts}));
  return standing(...files, verdicts[0].contract, now);
}
const first = winners.find(w => w.contract === trace.orders[0]);

test("the six outside winners keep their order numbers even when two share a promise block", () => {
  assert.equal(winners.length, 6);
  for (const [i, address] of trace.orders.entries()) {
    const row = winners.find(w => w.contract === address);
    const entry = locate(scores(row), trace);
    assert.deepEqual([entry.address, entry.order, entry.ours, entry.block, entry.hotkey, entry.digest],
      [address, i+1, false, row.block, row.hotkey, row.digest]);
    assert.match(entry.url, /^https:\/\/raw\.githubusercontent\.com\/[\w.-]+\/[\w.-]+\/[0-9a-f]{40}\/[0-9a-f]{64}\.json$/);
    assert.ok(entry.url.endsWith("/"+row.digest+".json"));
  }
});

test("a skipped copy, partial score, second full score or changed promise cannot name a winner", () => {
  const other = winners.find(w => w.contract === trace.orders[4]);
  const skipped = { ...first, block:first.block+10, score:null, share:null, exact:null, points:0, why:"not judged, solved before" };
  assert.deepEqual(locate(scores(first, skipped),trace), locate(scores(first),trace));
  for (const patch of [{block:first.block+1},{hotkey:"unknown"},{digest:other.digest},
    {contract:other.contract},{score:.5},{score:0,points:0},{score:null,exact:null,share:null,points:0,why:"waits"}])
    assert.equal(locate(scores({...first,...patch}),trace), null);
  assert.equal(locate(scores(first, {...first, block:first.block+1}),trace),null);
  const changed = structuredClone(trace);
  changed.commitments[0].submissions[0].outcome = "skipped";
  assert.equal(locate(scores(first),changed),null);
});

test("Lab’s public miner is identified as ours and cannot be substituted for an outside winner", () => {
  const hotkey = Object.keys(trace.labKeys).find(k => trace.labKeys[k] === "Ben");
  const row = {...first, hotkey, block:8733469, contract:"0x07adc6b34eb291aa4ca6418cdf21204a46363b79",
    digest:"a64c6b45dfa23593a3d1263ce9b658397ec61aba75713e8a5007b90e1ca21733"};
  const entry = locate(scores(row), trace);
  assert.equal(entry.ours, true);
  assert.equal(entry.order, 0);
  assert.match(entry.url,/\/nobosslab\/missing-source-answers\//);
  assert.equal(locate(scores({...first,hotkey}),trace), null);
  assert.equal(locate(scores({...row,hotkey:"other"}),trace),null);
});

const answer = { address:first.contract, compiler:"0.8.25", settings:{optimizer:{enabled:false,runs:200}},
  contract:"Main.sol:Example", sources:{"Lib.sol":"// library", "Main.sol":"contract Example {}"} };
const hash = body => createHash("sha256").update(body).digest("hex");
const bytes = JSON.stringify(answer);
const entry = { ...locate(scores(first), trace), digest:hash(bytes) };
const read = (body, digest=entry.digest) => readSubmission({...entry,digest}, async path => {
  assert.equal(path, "submissions.json");
  return Response.json({files:{[digest]:body}});
});
test("only the unmodified file for this address opens, on the target source with all dependencies", async () => {
  assert.deepEqual(await read(bytes),answer);
  await assert.rejects(read(bytes+"\n"));
  for (const patch of [{address:trace.orders[2]},{sources:{}},{sources:{"Main.sol":42}},{contract:"Missing:Other"},
    {compiler:"unknown"},{compiler:["0.8.25"]},{settings:null},{settings:{optimizer:null}}]) {
    const bad=JSON.stringify({...answer,...patch});
    await assert.rejects(read(bad,hash(bad)));
  }
  await assert.rejects(read("broken",hash("broken")));
});
test("no success on a missing or unreachable file", async () => {
  await assert.rejects(readSubmission(entry, async () => new Response(bytes,{status:404})));
  await assert.rejects(readSubmission(entry, async () => { throw Error("offline"); }));
});

test("an absent or different kept file never falls back to another source", async () => {
  for (const files of [{}, {[winners[1].digest]:bytes}])
    assert.equal(await readSubmission(entry,async () => Response.json({files})), null);
  await assert.rejects(readSubmission(entry,async () => Response.json({files:{[entry.digest]:bytes+" "}})));
});

test("only the reviewed files go into the release, with no silent substitutions", async () => {
  const all = reviewed(trace);
  assert.equal(all.length,16);
  assert.equal(new Set(all.map(f=>f.address)).size,16);
  assert.equal(all.filter(f=>f.ours).length,10);
  const logs = [];
  const keepers = [entry, {...entry,digest:"c".repeat(64),url:"unavailable"}, {...entry,digest:"a".repeat(64),url:"changed"}];
  const copy = await keep(keepers, "MIT test notice", async url => new Response(bytes,{status:url==="unavailable"?404:200}), m=>logs.push(m));
  assert.deepEqual(copy.files,{[entry.digest]:bytes});
  assert.match(copy.notices,/MIT test notice/);
  assert.match(copy.notices,/2016-2020 zOS Global Limited/);
  assert.match(copy.notices,/2016-2022 zOS Global Limited and contributors/);
  assert.match(copy.notices,/2016-2023 zOS Global Limited and contributors/);
  assert.match(copy.notices,/2016-2024 Zeppelin Group Ltd/);
  assert.match(copy.notices,/2016-2025 Zeppelin Group Ltd/);
  assert.equal(logs.length,2);
  assert.deepEqual(await readSubmission(entry, async () => Response.json(copy)),answer);
});
