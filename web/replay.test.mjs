import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { archive, replay, reports, scenario } from "./replay.mjs";
import { returns, originalOrders } from "./compare.mjs";

const read = f => readFileSync(new URL(f, import.meta.url), "utf8");
const text = read("lookup.json");
const history = await archive(text);
const trace = JSON.parse(read("miners.json"));

test("the two reports were committed at least five minutes before each simulated lookup", () => {
  for (const [minutes, warnings, unknown, complete, some] of [[0,36,6,22,1],[30,28,3,19,0],[60,28,0,19,0]]) {
    const t = replay(history,trace,minutes);
    assert.deepEqual([t.warnings,t.unknown,t.complete,t.some],[warnings,unknown,complete,some]);
    assert.deepEqual([t.skipped,t.winners,t.falseWarnings,t.commitments],[53,6,0,39]);
    for (const r of t.answers) {
      assert(r.published + 300_000 <= r.lookup);
      assert.equal(r.lookup + minutes * 60_000, r.at);
      assert(!history.editions.some(e=>Date.parse(e.at)>r.published && Date.parse(e.at)+300_000<=r.lookup));
    }
  }
});
test("an unknown stays separate from a positive warning or an early attempt", () => {
  const {answers} = replay(history, trace, 0);
  assert.deepEqual(answers.filter(x=>x.state==="unknown").map(x=>x.block),[8740775,8740775,8740808,8740818,8740845,8740877]);
  assert.equal(answers.filter(x=>x.outcome==="skipped" && x.state==="no_score").length,11);
  assert.deepEqual(trace.orders.map((_,i)=>answers.filter(x=>x.order===i+1 && x.state==="solved").length),[8,7,6,7,5,3]);
});
test("changed archive, altered dates and invalid windows do not give replay numbers", async () => {
  await assert.rejects(archive(text+" "));
  for (const minutes of [-1,.5,61,NaN]) assert.throws(()=>replay(history,trace,minutes));
  for (const alter of [h=>h.editions.pop(),h=>h.editions.reverse(),h=>h.times={},
    h=>h.editions.forEach(e=>e.one.last_round="2031-01-01T00:00:00Z"),
    h=>h.rows.forEach(v=>v.block=9999999)]) {
    const copy=structuredClone(history);
    alter(copy);
    assert.throws(()=>replay(copy,trace,0));
  }
});

const now = Date.parse("2026-12-29T11:00:00Z");
function current() {
  const rs = reports(history,history.editions.at(-1));
  // Complete the frozen sample with the last late row if this edition predates it.
  for (const f of rs) {
    f.last_round = new Date(now).toISOString();
    f.orders = originalOrders.map(([contract, block]) => ({contract, block}));
    f.since={};
    for (const c of trace.commitments) for (const s of c.submissions) {
      if (!f.verdicts.some(v=>v.digest===s.digest && v.hotkey===c.hotkey)) {
        assert.equal(s.outcome,"skipped");
        f.verdicts.push({digest:s.digest, hotkey:c.hotkey, contract:s.address, block:c.block,
          share:null, exact:null, score:null, points:0, why:"not judged, solved before"});
      }
    }
  }
  return structuredClone(rs);
}
function row(f, n, fields = {}) {
  const contract="0x"+"ab".repeat(20), day="2026-12-29";
  f.boards[day]={contracts:1,digest:"c".repeat(64)};
  f.since[contract]={day};
  f.verdicts.push({block:8762131+n,digest:String(n+100).padStart(64,"0"),hotkey:trace.commitments[0].hotkey,
    score:1,share:1,points:1,exact:true,contract,...fields});
}
test("a return means a later promise by a known key, a board grade needs both reports",()=>{
  const rs = current();
  assert.equal(returns(...rs,trace,now).returned,0);
  for(const f of rs) {
    row(f,-1);
    row(f,0,{contract:trace.orders[0]});
    row(f,1,{hotkey:Object.keys(trace.labKeys)[0]});
    row(f,2,{hotkey:"new"});
    row(f,3,{hotkey:"other",score:null,exact:null,share:null,points:0,why:"waits"});
  }
  assert.deepEqual(returns(...rs,trace,now),{cutoff:8762131,cohort:14,returned:1,regular:0,all:3,handIns:3,boardGrades:1});
  for(const f of rs) row(f,4,{exact:false,score:0,points:0});
  assert.equal(returns(...rs,trace,now).regular,1);
  assert.equal(returns(...rs,trace,now).boardGrades,2);
});
test("no return count from stale, incomplete or divergent reports",()=>{
  for (const alter of [f=>f.orders.pop(),f=>f.orders[0].block++,f=>f.since={},f=>f.verdicts.pop(),
    f=>f.verdicts.at(-1).points++,f=>f.last_round=new Date(now - 4*3600000).toISOString()]) {
    const rs = current();
    for(const f of rs) row(f,0);
    alter(rs[0]);
    assert.throws(()=>returns(...rs,trace,now));
  }
});

test("two reports silently dropping the same early order cannot count it as ordinary work",()=>{
  const rs = current();
  for(const f of rs) {
    f.orders[1] = {contract:"0x"+"cd".repeat(20), block:8762200};
    row(f,0);
  }
  assert.throws(()=>returns(...rs,trace,now));
});
test("an order at the same block disqualifies a board grade, a later order does not",()=>{
  for (const delay of [0,1]) {
    const rs = current();
    for(const f of rs) {
      row(f,0);
      f.orders.push({contract:f.verdicts.at(-1).contract,block:8762131+delay});
    }
    assert.equal(returns(...rs,trace,now).regular,delay);
  }
});

test("the price example counts unknowns and considers each order separately",()=>{
  for (const minutes of [0,30,60]) {
    const t = replay(history,trace,minutes);
    const plan = scenario(t);
    assert.deepEqual(plan.runs,minutes ? [8,7,5,3,6,2] : [6,5,3,2,5,2]);
    assert.equal(plan.runs.reduce((a,b)=>a+b),59-t.warnings);
    assert.equal(plan.over,minutes ? 4 : 3);
  }
});
