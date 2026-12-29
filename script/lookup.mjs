/** node script/lookup.mjs [--check 7ef... | --all]   Default is offline. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { archive, replay, reports, scenario } from "../web/replay.mjs";

const hash = data => createHash("sha256").update(data).digest("hex");
const read = file => readFileSync(new URL("../web/" + file, import.meta.url), "utf8");
const history = await archive(read("lookup.json"));
assert.equal(hash(read("miners.json")), history.trace);
const trace = JSON.parse(read("miners.json"));

const [option, prefix] = process.argv.slice(2);
if (option !== undefined) {
  if (option !== "--all" && !(option === "--check" && /^[a-f0-9]{7,40}$/.test(prefix)))
    throw Error("Use --check COMMIT or --all to request the original reports from GitHub.");
  const selected = history.editions.filter(e => option === "--all" || e.revision.startsWith(prefix));
  assert.equal(selected.length, option === "--all" ? history.editions.length : 1);
  // Raw links may disappear because the live board replaces its last commit.
  for (const edition of selected) {
    for (const expected of reports(history, edition)) {
      const path = "nobosslab/missing-source-answers/" + edition.revision + "/verdicts/" + expected.validator + ".json";
      const r = await fetch("https://raw.githubusercontent.com/" + path, {signal: AbortSignal.timeout(20000), redirect: "error"});
      if (!r.ok) throw Error(path + " unavailable, status " + r.status);
      const data = await r.text();
      assert.equal(hash(data), edition[expected.validator].sha256);
      const {validator, last_round, boards, verdicts, network, netuid} = JSON.parse(data);
      assert.equal(network ?? "test", "test");
      assert.equal(netuid ?? 763, 763);
      assert.deepEqual({validator, last_round, boards, verdicts}, expected);
    }
    console.log("Both reports matched", edition.revision);
  }
}
for (const minutes of [0, 30, 60]) {
  const {answers, ...summary} = replay(history, trace, minutes);
  console.log(summary, scenario({answers}));
  if (!minutes) {
    console.log("Promise block, order, UTC block time, UTC commit time, commit, prior result, eventual result");
    for (const a of answers) console.log(a.block, a.order, new Date(a.at).toISOString(),
      new Date(a.published).toISOString(), a.revision.slice(0, 12), a.state, a.outcome);
  }
}
