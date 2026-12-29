import { test } from 'node:test';
import assert from 'node:assert/strict';
import { compare } from './compare.mjs';

const line = { block: 8722554, hotkey: 'A', digest: 'c'.repeat(64), contract: '0x'+'b'.repeat(40), exact:true, score:1, points: 2.5, share:1 };
function report(validator) {
  return { validator, last_round:'2026-12-26T04:21:09Z', boards:{ '2026-12-26':{digest:'a'.repeat(64),contracts:51} },
    verdicts:[ line, {...line, hotkey:'B', score:null, share:null, exact:null, points:0}, {...line, block:8722555, score:0, exact:false, share:0, points:0} ].map(x=>({...x})) };
}
const a = report('one');
test('ignores order and auxiliary prose and counts zero, skipped and exact separately', () => {
  const b = report('two'); b.verdicts.reverse(); b.verdicts[0].why = 'explained'; b.solved = 0;
  assert.deepEqual(compare(a,b), {boards:1, rows:3, judged:2, exact:1, skipped:1, reference:0, solvedBefore:0, offBoard:0, missing:0, conflicts:0});
});
test('separates different publication times from disagreements', () => {
  const b = report('two'); b.verdicts.pop(); b.boards = {};
  assert.equal(compare(a,b).missing, 2);
  assert.equal(compare(a,b).conflicts,0);
});
for (const [field, value] of Object.entries({contract:'0x'+'c'.repeat(40), score:0.5, exact:false, points:1, share:0.1})) {
  test('compares '+field, () => {
    const b = report('two'); b.verdicts[0][field] = value;
    assert.equal(compare(a,b).conflicts, 1);
  });
}
test('checks board size and digest', () => {
  for (const [field,value] of [['contracts',52],['digest','b'.repeat(64)]]) {
    const b = report('two'); b.boards['2026-12-26'][field] = value;
    assert.equal(compare(a,b).conflicts, 1);
  }
});
test('refuses partial, duplicate, empty and mislabelled files', () => {
  const none = report('two'); none.verdicts = [];
  for (const change of [b=>delete b.verdicts[1].score, b=>b.verdicts.push(b.verdicts[0]), b=>b.last_round='never', b=>b.validator='one', b=>b.boards=null, b=>b.verdicts[0].digest='xyz']) {
    const b = report('two'); change(b); assert.throws(()=>compare(a,b));
  }
  assert.throws(()=>compare({...a,verdicts:[]},none));
});
test("count the team's reference miner and explain why rows were skipped", () => {
  const x = report("one"), y = report("two");
  for (const r of [x,y]) {
    r.verdicts[0].hotkey = "5HKU84CxmLdhYXYuGxV2xRyUZUE9UZLmwsLGiVfZb2WGiA2b";
    r.verdicts[1].why = "not judged, solved before";
    r.verdicts.push({...r.verdicts[1], hotkey:"C", why:"not on a board"});
  }
  const counts = compare(x,y);
  assert.equal(counts.reference,1);
  assert.equal(counts.solvedBefore,1);
  assert.equal(counts.offBoard,1);
  assert.equal(counts.skipped,2);
  y.verdicts[1].why = "waits";
  assert.equal(compare(x,y).conflicts,1);
  x.verdicts[1].why = "waits";
  const pending = compare(x,y);
  assert.equal(pending.skipped - pending.solvedBefore - pending.offBoard, 1);
});

import { readFileSync } from "node:fs";
import { standing, recount, contractAddress } from "./compare.mjs";
const now = Date.parse(a.last_round);
function books() {
  const first = report("one"), second = report("two");
  for (const f of [first,second]) {
    f.verdicts[1].why = "not judged, solved before";
    f.verdicts[2].contract = "0x" + "0".repeat(40);
  }
  return [first,second];
}
test("a full score closes the contract even with a later skipped submission", () => {
  const [a,b] = books(); b.verdicts.reverse();
  const v=standing(a,b," "+line.contract.toUpperCase()+" ",now);
  assert.equal(v.rows.length,2);
  assert.equal(v.best.block,8722554);
  assert.equal(v.skipped,1);
  assert.equal(v.state,"solved");
  assert.equal(standing(a,b,"0x"+"0".repeat(40),now).state,"no_score");
  assert.equal(standing(a,b,"0x"+"1".repeat(40),now).state,"no_score");
});
test("partial credit, pending rows and unrelated changes", () => {
  const [a,b]=books();
  for (const f of [a,b]) {
    f.verdicts[0].score=.6;
    f.verdicts[1].why="waits";
  }
  b.verdicts.pop();
  assert.equal(standing(a,b,line.contract,now).state,"waiting");
  for (const f of [a,b]) f.verdicts.splice(1,1);
  assert.equal(standing(a,b,line.contract,now).state,"partial");
});
test("a status is unknown on stale, ambiguous, conflicting, missing or malformed evidence", () => {
  for (const age of [10800001,-300001]) assert.throws(()=>standing(...books(),line.contract,now+age));
  for (const change of [r=>r.verdicts.shift(), r=>r.verdicts[0].score=.8, r=>r.verdicts[0].points=-1,
    r=>r.verdicts[0].share=.5, r=>r.verdicts[0].exact=false, r=>r.verdicts[1].why="mystery", r=>r.netuid=22, r=>r.last_round="2026-12-26"]) {
    const [a,b]=books(); change(b);
    assert.throws(()=>standing(a,b,line.contract,now));
  }
  assert.throws(()=>standing(...books().map(f=>({...f,verdicts:[]})),line.contract,now));
  const [a,b]=books(); a.verdicts.shift(); b.verdicts.shift();
  assert.throws(()=>standing(a,b,line.contract,now));
  for (const bad of [false,null,{},'0x0001','<script>',line.contract+'xyz']) assert.throws(()=>contractAddress(bad));
});
test("recount checks every submitted address, digest, key and promise block across both reports", () => {
  const trace = JSON.parse(readFileSync(new URL("miners.json",import.meta.url)));
  const seen = new Set();
  const rows = trace.commitments.flatMap(c=>c.submissions.map(s=>{
    const v={...line,contract:s.address,block:c.block,digest:s.digest,hotkey:c.hotkey};
    const first=!seen.has(s.address); seen.add(s.address);
    return first ? v : {...v,score:null,exact:null,share:null,points:0,why:"not judged, solved before"};
  }));
  const a={...report("one"),verdicts:rows};
  const b={...report("two"),verdicts:[...rows].reverse()};
  b.verdicts.push({...line,block:trace.throughBlock+1}, {...line,hotkey:Object.keys(trace.labKeys)[0]});
  const found=recount(a,b,trace);
  assert.deepEqual([found.keys,found.commitments,found.attempts,found.skipped,found.scoring,found.full],[14,39,59,53,2,6]);
  assert.deepEqual([...found.byOrder.values()],[14,12,9,9,10,5]);
  assert.deepEqual(found.scoresPerKey,[3,3]);
  assert.deepEqual(trace.orders.map(a=>found.winners.get(a).slice(0,8)),
    ["5CZZNTRn","5EEwNd6V","5CZZNTRn","5EEwNd6V","5CZZNTRn","5EEwNd6V"]);
  // One order cannot account for two full scores, even if both files agree.
  const dupe = rows.find(v=>v.score===null);
  const marked = trace.commitments.flatMap(c=>c.submissions).find(s=>s.digest===dupe.digest);
  const saved = {...dupe};
  Object.assign(dupe,{score:1,exact:true,share:line.share,points:line.points});
  marked.outcome="full";
  assert.throws(()=>recount(a,b,trace));
  Object.assign(dupe,saved);
  marked.outcome="skipped";
  assert.deepEqual(recount(a,b,trace).scoresPerKey,[3,3]);
  const key = trace.commitments[0].submissions[0];
  key.outcome="skipped";
  assert.throws(()=>recount(a,b,trace));
  key.outcome="full";
  b.verdicts[0]={...b.verdicts[0],digest:"0".repeat(64)};
  assert.throws(()=>recount(a,b,trace));
  a.verdicts.splice(1,1);
  assert.throws(()=>recount(a,b,trace));
});
