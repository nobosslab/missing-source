/** Replay a lookup over saved reports. No report from the future can inform an earlier decision. */
import { standing } from "./compare.mjs";

export const archiveHash = "1776034d8c9a056f0089151b647c2495da2fbbeb7329f95b56fcb0f0dc9d4465";
const minute = 60_000;
const publishingDelay = 5 * minute;
function check(ok) {
  if (!ok) throw Error("Incomplete history for this replay.");
}

export async function archive(text) {
  const sha = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  check(Array.from(sha, v => v.toString(16).padStart(2, "0")).join("") === archiveHash);
  return JSON.parse(text);
}

/** Restore the exact fields used by standing(). The two reports may have different rows. */
export function reports(history, edition) {
  return ["one", "two"].map(validator => {
    const { boards, rows, last_round } = edition[validator];
    return { validator, last_round, boards: Object.fromEntries(boards.map(i => history.boards[i])),
      verdicts: rows.map(i => history.rows[i]) };
  });
}

export function replay(history, trace, minutes) {
  check(Number.isSafeInteger(minutes) && minutes >= 0 && minutes <= 60);
  check(trace.network === "test" && trace.netuid === 763 && trace.throughBlock === 8761395);
  const versions = history.editions.map(e => ({...e, t: Date.parse(e.at)}));
  check(versions.length === 42 && versions.every((e, i) => Number.isSafeInteger(e.t) &&
    /^[a-f0-9]{40}$/.test(e.revision) && (!i || e.t > versions[i - 1].t)));
  check(trace.commitments.length === 39 && trace.orders.length === 6);
  const answers = [];
  let complete = 0, some = 0;
  for (const c of trace.commitments) {
    const at = Date.parse(history.times[c.block]), lookup = at - minutes * minute;
    const edition = versions.findLast(e => e.t + publishingDelay <= lookup);
    check(edition && c.submissions.length && c.block <= trace.throughBlock);
    const pair = reports(history, edition);
    check(pair.every(r => Date.parse(r.last_round) <= edition.t &&
      r.verdicts.every(v => v.block < c.block)));
    let warned = 0;
    for (const sub of c.submissions) {
      const order = trace.orders.indexOf(sub.address) + 1;
      check(order > 0 && ["full", "skipped"].includes(sub.outcome));
      let state;
      try {
        state = standing(...pair, sub.address, lookup).state;
      } catch {
        state = "unknown";
      }
      if (state === "solved") warned++;
      answers.push({order, block: c.block, at, lookup, published: edition.t, revision: edition.revision,
        state, outcome: sub.outcome});
    }
    if (warned === c.submissions.length) complete++;
    else if (warned > 0) some++;
  }
  const skipped = answers.filter(a => a.outcome === "skipped");
  const winners = answers.filter(a => a.outcome === "full");
  check(skipped.length === 53 && winners.length === 6);
  const solved = list => list.filter(a => a.state === "solved").length;
  return { answers, minutes, skipped: skipped.length, warnings: solved(skipped),
    unknown: skipped.filter(a => a.state === "unknown").length, winners: winners.length,
    falseWarnings: solved(winners), commitments: trace.commitments.length, complete, some };
}

/** What if every unflagged submission took one full model run, and warnings prevented all work?
 *  Same illustrative medium order for all six. 1.90 USD per run, at most half a 15 USD order to miners. */
export function scenario({answers}) {
  const runs = Array(6).fill(0);
  for (const a of answers) {
    check(Number.isInteger(a.order) && a.order >= 1 && a.order <= runs.length);
    if (a.state !== "solved") runs[a.order - 1]++;
  }
  return {runs, over: runs.filter(n => n * 190 > 750).length};
}
