// Compare what both machines published. This is separate from checking a
// compilation and does not establish that the reports are true or independent.
const hash = (value) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
function requireField(condition) {
  if (!condition) throw new Error("Unusable verdict file");
}

function index(report, validator) {
  requireField(report?.validator === validator && Number.isFinite(Date.parse(report.last_round)));
  requireField(report.boards && typeof report.boards === "object" && !Array.isArray(report.boards));
  const boards = new Map(), rows = new Map();
  for (const [day, board] of Object.entries(report.boards)) {
    requireField(/^\d{4}-\d\d-\d\d$/.test(day) && hash(board.digest) && Number.isSafeInteger(board.contracts) && board.contracts >= 0);
    boards.set(day, board);
  }
  requireField(Array.isArray(report.verdicts));
  for (const row of report.verdicts) {
    requireField(Number.isSafeInteger(row.block) && row.block > 0 && hash(row.digest) &&
      typeof row.hotkey === "string" && row.hotkey.length && /^0x[0-9a-f]{40}$/i.test(row.contract));
    requireField(Number.isFinite(row.points) && (row.score === null ?
      row.share === null && row.exact === null :
      Number.isFinite(row.score) && Number.isFinite(row.share) && typeof row.exact === "boolean"));
    const key = JSON.stringify([row.block, row.hotkey, row.digest]);
    requireField(!rows.has(key));
    rows.set(key, row);
  }
  return { boards, rows };
}

// Ben's public testnet seat. Other miners in our team also have keys.
const reference = "5HKU84CxmLdhYXYuGxV2xRyUZUE9UZLmwsLGiVfZb2WGiA2b";

export function compare(first, second) {
  const a = index(first, "one"), b = index(second, "two");
  const count = { boards: 0, rows: 0, judged: 0, exact: 0, skipped: 0, reference: 0, solvedBefore: 0, offBoard: 0, missing: 0, conflicts: 0 };
  for (const [kind, fields] of [["boards", ["digest", "contracts"]], ["rows", ["contract", "score", "exact", "points", "share"]]]) {
    for (const key of new Set([...a[kind].keys(), ...b[kind].keys()])) {
      const left = a[kind].get(key), right = b[kind].get(key);
      if (!left || !right) count.missing++;
      else if (fields.some((name) => left[name] !== right[name]) ||
               (kind === "rows" && left.score === null && left.why !== right.why)) count.conflicts++;
      else {
        count[kind]++;
        if (kind === "rows") {
          if (left.score === null) {
            count.skipped++;
            if (left.why === "not judged, solved before") count.solvedBefore++;
            if (left.why === "not on a board") count.offBoard++;
          } else count.judged++;
          if (left.exact && left.hotkey === reference) count.reference++;
          if (left.exact) count.exact++;
        }
      }
    }
  }
  requireField(a.rows.size + b.rows.size > 0);
  return count;
}

// Both queries run in the browser over the same two public files. No address is sent to a server.
const solved = "not judged, solved before";
export function contractAddress(value) {
  if (typeof value !== "string" || !/^0x[0-9a-f]{40}$/i.test(value.trim())) throw Error("Enter 0x and 40 hex digits.");
  return value.trim().toLowerCase();
}

function recent(report, name, now) {
  const { rows } = index(report, name);
  requireField((report.network === undefined || report.network === "test") &&
    (report.netuid === undefined || report.netuid === 763));
  const age = now - Date.parse(report.last_round);
  if (!/(Z|[+-]\d\d:\d\d)$/.test(report.last_round) || !(age >= -300000 && age <= 10800000))
    throw Error("The reports are dated more than three hours ago or have an uncertain time.");
  requireField(rows.size > 0);
  for (const row of rows.values()) {
    requireField(row.hotkey.trim().length && row.points >= 0 && (row.score || row.points === 0) &&
      (row.score === null ? ["waits", "not on a board", solved].includes(row.why) :
        row.share >= 0 && row.share <= 1 && row.score >= 0 && row.score <= (row.exact ? 1 : .5)));
  }
  return rows;
}

function agreed(left, right) {
  return !!left && !!right && ["contract","block","hotkey","digest","score","exact","points","share"].every(k => left[k] === right[k])
    && (left.score !== null || left.why === right.why);
}

/** A score of one closes scoring. An exact build with a score under one leaves room. */
export function standing(first, second, input, now = Date.now()) {
  const address = contractAddress(input);
  const own = (file, name) => new Map([...recent(file, name, now)].filter(([,r]) => r.contract.toLowerCase() === address));
  const a = own(first,"one"), b = own(second,"two");
  if (a.size !== b.size || [...a].some(([key,row]) => !agreed(row,b.get(key))))
    throw Error("The two reports do not yet agree for this address.");
  const rows = [...a.values()].sort((x,y) => x.block-y.block || x.hotkey.localeCompare(y.hotkey) || x.digest.localeCompare(y.digest));
  const best = rows.filter(v => v.score > 0).sort((x,y) => y.score-x.score || Number(y.exact)-Number(x.exact))[0];
  const skipped = rows.filter(r => r.score === null && r.why === solved).length;
  requireField(!skipped || best?.score === 1);
  const waiting = rows.filter(r => r.score === null && r.why === "waits").length;
  const state = best?.score === 1 ? "solved" : waiting ? "waiting" : best ? "partial" : "no_score";
  return {address,state,best,skipped,waiting,rows};
}

/** Freeze the cutoff and our roster. New rows after this date have no effect on the December count. */
export function recount(first, second, trace) {
  requireField(trace.network === "test" && trace.netuid === 763 && trace.throughBlock === 8761395);
  const ours = new Set(Object.keys(trace.labKeys)), orders = new Set(trace.orders);
  requireField(ours.size === 6 && orders.size === 6);
  const sample = (file, name) => {
    requireField((file.network === undefined || file.network === "test") && (file.netuid === undefined || file.netuid === 763));
    return new Map([...index(file,name).rows].filter(([,row]) => row.block <= trace.throughBlock && !ours.has(row.hotkey)));
  };
  const a = sample(first,"one"), b = sample(second,"two");
  const groups = new Set(), keys = new Set(), scoring = new Map(), winners = new Map();
  const byOrder = new Map(trace.orders.map(address => [address,0]));
  let attempts = 0, skipped = 0;
  for (const c of trace.commitments) {
    const group = JSON.stringify([c.block,c.hotkey]);
    requireField(!groups.has(group) && c.submissions.length > 0 && hash(c.listDigest) && /^0x[0-9a-f]{64}$/.test(c.blockHash));
    keys.add(c.hotkey);
    groups.add(group);
    for (const sub of c.submissions) {
      const key = JSON.stringify([c.block,c.hotkey,sub.digest]), row = a.get(key);
      requireField(agreed(row,b.get(key)) && row.contract === sub.address && orders.has(row.contract));
      requireField((sub.outcome === "full" && row.score === 1 && row.exact) ||
        (sub.outcome === "skipped" && row.score === null && row.why === solved));
      byOrder.set(row.contract,byOrder.get(row.contract)+1);
      if (row.exact && row.score === 1) {
        requireField(!winners.has(row.contract));
        winners.set(row.contract, row.hotkey);
        scoring.set(row.hotkey,(scoring.get(row.hotkey) || 0)+1);
      }
      if (row.score === null && row.why === solved) skipped++;
      attempts++;
      a.delete(key);
      b.delete(key);
    }
  }
  requireField(!a.size && !b.size);
  const scoresPerKey = [...scoring.values()].sort((x,y)=>y-x);
  return {keys:keys.size,commitments:groups.size,attempts,skipped,scoring:scoring.size,full:winners.size,byOrder,winners,scoresPerKey};
}
