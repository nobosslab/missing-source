/** One saved answer, one cold compiler. No wallet, provider connection or contract execution. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build, compare, FROM_CHAIN, LEFT_OUT, fromHex } from "../../web/check.js";
import { checkFile } from "../../web/submission.mjs";
import { outcome } from "../../web/pilot.mjs";

const data = fileURLToPath(new URL("./cases.json", import.meta.url));
const { builds, compilers } = JSON.parse(readFileSync(data, "utf8"));
const [folder, digest] = process.argv.slice(2);
const entry = builds.find(b => b.digest === digest);
assert(entry && /^[a-f0-9]{64}$/.test(digest));
const cached = name => resolve(folder, name);
const sum = bytes => createHash("sha256").update(bytes).digest("hex");
const answer = await checkFile(entry, readFileSync(cached(digest + ".json"), "utf8"));
assert.equal(answer.compiler, entry.version);
const bytes = readFileSync(cached(entry.address + ".hex"), "utf8").trim();
assert(/^(?:[0-9a-f]{2})+$/.test(bytes));
const runtime = fromHex(bytes);
assert.equal(sum(runtime), entry.codeHash);
const file = cached(entry.version + ".cjs");
assert.equal(sum(readFileSync(file)), compilers[entry.version].sha256);
const solc = createRequire(import.meta.url)(file);
const invoke = solc.cwrap("solidity_compile", "string", ["string", "number", "number"]);

// Forward the same JSON as the browser's worker to the same pinned compiler.
const worker = { postMessage(input) { this.onmessage({data: {out: invoke(input, 0, 0)}}); } };
const built = await build({version: entry.version, worker}, answer, new AbortController().signal);
const result = compare(built, runtime);
const compared = result.cells.reduce((n, cell) => n + (cell !== LEFT_OUT && cell !== FROM_CHAIN ? 1 : 0), 0);
const decision = outcome({state: "closed"}, result, compared);
const exact = result.exact && compared > 0 && result.agree === compared;
assert(decision.startsWith(exact ? "Exact match on compared bytes." : "No exact match."));
assert.equal(exact, entry.exact, "Pilot comparison differs from recorded grade");
console.log(JSON.stringify({digest, exact, compared, matched: result.agree, excluded: runtime.length - compared}));
