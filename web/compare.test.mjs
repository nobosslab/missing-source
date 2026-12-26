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
