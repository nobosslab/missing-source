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
