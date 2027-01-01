import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import races from "./race.json" with {type:"json"};
import { summarize, explain } from "./race.mjs";

test("the saved local trial includes misses, the two full last attempts and the 27 from one worker",()=>{
  assert.equal(races.length,32);
  const a=summarize(races);
  assert.deepEqual(a.map(s=>s.hits),[23,27,21,21]);
  assert.deepEqual(a.map(s=>s.builds),[142,132,147,156]);
  assert.deepEqual(a[2].marks,a[3].marks);
  assert.equal(a.reduce((n,r)=>n+r.builds,0),577);
  assert.equal(Math.round((1-a[3].elapsed/a[2].elapsed)*100),31);
  assert.equal(Math.round((a[3].cpu/a[2].cpu-1)*100),8);
  assert.equal(races.filter(([,,s,p])=>s[0]&&p[2]<s[2]).length,18);
  const page=readFileSync(new URL("./evidence.html",import.meta.url),"utf8");
  for(const s of ["31% sooner","21 of 32","8% more compiler CPU time","27 matches","18 of the 21 shared matches","all 577 attempts"])assert(page.includes(s));
});

test("every order tells the outcomes of both searches and includes the extra attempts",()=>{
  for(const [i,row] of races.entries()){
    const [,,s,p]=row;
    assert.equal(p[1],s[1]+(s[1]%2));
    assert(s[1]>=1 && p[1]<=6);
    const msg=explain(row,i+1);
    assert(msg.includes("Order "+(i+1)+"."));
    assert(msg.includes(s[0]?"Both found a match.":"Both missed."));
    assert(msg.includes(p[2]<s[2]?"sooner":"later"));
    for(const trial of [s,p])assert(msg.includes((trial[2]/1e6).toFixed(1)+" ms for "+trial[1]+" build"));
  }
});
