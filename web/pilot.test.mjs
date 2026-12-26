import test from "node:test";
import assert from "node:assert/strict";
import { availability, issueURL, outcome } from "./pilot.mjs";
import { readFileSync } from "node:fs";

const address = "0x" + "12".repeat(20);
const job = { address, issue: 31, state: "working", accepted: "2026-12-29T10:00:00Z", deadline: "2026-12-31T12:00:00Z" };
const delivered = { ...job, state: "delivered", delivered: job.deadline,
  answer: { address, compiler: "0.8.28", contract: "Letter.sol:Letter", sources: { "Letter.sol": "contract Letter {}" } } };
const match = { cells: new Uint8Array(105), exact: true, agree: 80 };
const january = Date.parse("2027-01-10T23:59:59Z");
const next = january + 1000;

test("the published list has at most three valid agreements", () => {
  const jobs = JSON.parse(readFileSync(new URL("./pilots.json", import.meta.url), "utf8"));
  assert.equal(availability(jobs, january).left, 3 - jobs.length);
});
test("last second for requests and first second after intake", () => {
  assert.deepEqual(availability([], january), { left: 3, open: true, ended: false });
  assert.deepEqual(availability([job], next), { left: 2, open: false, ended: true });
  assert.throws(() => availability([{ ...job, accepted: "2027-01-11T00:00:00Z", deadline: "2027-01-12T00:00:00Z" }]));
  assert.throws(() => availability([{ ...job, accepted: "2026-12-32T00:00:00Z" }]));
});
test("failed, open and paid agreements all count, no fourth slot", () => {
  const full = [job, { ...job, issue: 32, state: "unmatched" }, { ...delivered, issue: 33, state: "paid" }];
  assert.deepEqual(availability(full, january), { left: 0, open: false, ended: false });
  assert.throws(() => availability([...full, { ...job, issue: 34 }]));
  assert.throws(() => availability([job, job]));
  assert.throws(() => availability([{ ...job, issue: "31" }]));
  assert.equal(issueURL(job), "https://github.com/nobosslab/missing-source/issues/31");
});
test("a delivery must identify the agreed contract", () => {
  availability([delivered]);
  assert.throws(() => availability([{ ...delivered, address: "0x" + "34".repeat(20) }]));
  assert.throws(() => availability([{ ...job, state: "paid" }]));
  assert.throws(() => availability([{ ...delivered, state: "working" }]));
});
test("a late report belongs in the list as closed and free", () => {
  const late = { ...delivered, delivered: "2026-12-31T12:00:01Z" };
  for (const state of ["delivered", "paid"]) assert.throws(() => availability([{ ...late, state }]));
  late.state = "closed";
  assert.equal(availability([late, { ...job, issue: 44 }], january).left, 1);
  assert.match(outcome(late, match, 80), /No payment due/);
});
test("no exact result on an empty or incomplete comparison", () => {
  for (const result of [{ ...match, exact: false }, { ...match, agree: 79 }, { ...match, agree: 0 }]) {
    const message = outcome(delivered, result, result.agree ? 80 : 0);
    assert.match(message, /^No exact match.*No payment/);
  }
  assert.throws(() => outcome(delivered, match, 79));
  assert.throws(() => outcome(delivered, match, 106));
});
test("a verified result asks for confirmation only, no second fee", () => {
  assert.match(outcome(delivered, match, 80), /^Exact match.*80 of 80.*25 bytes left out.*confirm.*@nobosslab.*Never pay twice/);
  assert.match(outcome({ ...delivered, state: "paid" }, match, 80), /Already paid. Do not send more/);
});
