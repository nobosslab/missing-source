import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import trace from "./miners.json" with { type: "json" };
import { compare, returns } from "./compare.mjs";

// Archive of both public files at the same commit, before the next board refresh.
// https://github.com/nobosslab/missing-source-answers/tree/3b505138af7e28e2106d798c2f5b23e385815ddc/verdicts
const files = [
  ["one", "dc9f78a0ac11875830c40f0f7381127116843e25", "20:14:36"],
  ["two", "750eb550ed4606f0011dc42878fc335eec0172ee", "20:14:11"],
];
test("January 1, 2027 at 20:14 UTC · ten boards, 76 submissions, no outside returns", () => {
  const reports = files.map(([name, blob, time]) => {
    const bytes = readFileSync(new URL("./reports/2027-01-01/" + name + ".json", import.meta.url));
    const hash = createHash("sha1").update("blob " + bytes.length + "\0").update(bytes).digest("hex");
    assert.equal(hash, blob, "Git object for " + name);
    const report = JSON.parse(bytes);
    assert.equal(report.last_round, "2027-01-01T" + time + "Z");
    assert.equal(report.orders.length, 12);
    return report;
  });
  assert.deepEqual(compare(...reports), {
    boards: 10, rows: 76, judged: 18, exact: 16, skipped: 58, reference: 10,
    solvedBefore: 55, offBoard: 3, missing: 0, conflicts: 0,
  });
  // Apply the usual freshness requirement as of the original read, not the test run.
  assert.deepEqual(returns(...reports, trace, Date.parse("2027-01-01T20:26:11Z")), {
    cutoff: 8762131, cohort: 14, returned: 0, regular: 0, all: 0, handIns: 0, boardGrades: 0,
  });
});
