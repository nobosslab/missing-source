// Three accepted jobs at most. Requests and testnet orders never fill a place.
// Only the reviewed public file bundled with this release supplies addresses and builds.
const closes = Date.parse("2027-01-11T00:00:00Z");
export const issueURL = (job) => "https://github.com/nobosslab/missing-source/issues/" + job.issue;
const timestamp = (s) => typeof s === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(s) &&
  Number.isFinite(Date.parse(s)) && new Date(s).toISOString() === s.slice(0, -1) + ".000Z";
const address = (s) => typeof s === "string" && /^0x[0-9a-f]{40}$/i.test(s) && !/^0x0+$/i.test(s);
const requireThat = (ok) => { if (!ok) throw new Error("Please check the public list of orders."); };

export function availability(jobs, now = Date.now()) {
  requireThat(Array.isArray(jobs) && jobs.length <= 3 && Number.isFinite(now));
  const seen = new Set();
  for (const j of jobs) {
    requireThat(Number.isSafeInteger(j.issue) && j.issue > 0 && !seen.has(j.issue));
    seen.add(j.issue);
    requireThat(address(j.address) && timestamp(j.accepted) && timestamp(j.deadline) &&
      Date.parse(j.accepted) < closes && j.accepted < j.deadline);
    requireThat(["working", "unmatched", "delivered", "closed", "paid"].includes(j.state));
    if (["delivered", "closed", "paid"].includes(j.state)) {
      requireThat(timestamp(j.delivered) && j.accepted <= j.delivered && (j.delivered <= j.deadline || j.state === "closed"));
      requireThat(address(j.answer?.address) && j.address.toLowerCase() === j.answer.address.toLowerCase());
      requireThat(/^\d+\.\d+\.\d+$/.test(j.answer.compiler) && /.+:.+/.test(j.answer.contract) &&
        Object.keys(j.answer.sources).length > 0 && Object.values(j.answer.sources).every((s) => typeof s === "string"));
    } else requireThat(!j.answer && !j.delivered);
  }
  const left = 3 - jobs.length;
  return { left, ended: now >= closes, open: left > 0 && now < closes };
}

// Same comparison as the public demonstration. Include the denominator, even on failure.
// A program with no comparable bytes can never give its customer a billable result.
export function outcome(job, result, compared) {
  requireThat(Number.isSafeInteger(compared) && compared >= 0 && compared <= result.cells.length &&
    Number.isSafeInteger(result.agree) && result.agree >= 0 && result.agree <= compared);
  const counts = result.agree + " of " + compared + " compared bytes agree. " +
    (result.cells.length - compared) + " bytes left out (compiler notes, hashes or deployment values).";
  const exact = result.exact === true && compared > 0 && result.agree === compared;
  if (!exact) return "No exact match. " + counts + " No payment for this check.";
  const next = job.state === "paid" ? "Already paid. Do not send more." :
    job.state === "delivered" ? "If this is your order, confirm in your issue. Wait for @nobosslab there. Never pay twice." :
    "This order is closed. No payment due.";
  return "Exact match on compared bytes. " + counts + " " + next;
}
