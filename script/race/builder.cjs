"use strict";
// One isolated compiler process. The only input is the source and build choice for this attempt.
const { createInterface } = require("node:readline");
const { hrtime, cpuUsage } = require("node:process");
const assert = require("node:assert/strict");
const solc = require(process.argv[2]);
const run = solc.cwrap("solidity_compile", "string", ["string", "number", "number"]);
const version = solc.cwrap("solidity_version", "string", [])();
assert.ok(version.startsWith("0.8.24+commit.e11b9ed9"));
const send = result => process.stdout.write(JSON.stringify(result) + "\n");
send({ version, node: process.version });
const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", line => {
  const { source, optimize } = JSON.parse(line);
  const request = JSON.stringify({
    language: "Solidity",
    sources: { "Subtotal.sol": { content: source } },
    settings: {
      evmVersion: "shanghai",
      optimizer: { enabled: optimize, runs: 200 },
      metadata: { bytecodeHash: "none", appendCBOR: false },
      outputSelection: { "*": { "Subtotal": ["evm.deployedBytecode.object"] } }
    }
  });
  const start = hrtime.bigint();
  const cpu = cpuUsage();
  const out = JSON.parse(run(request, 0, 0));
  const usage = cpuUsage(cpu);
  const elapsed_ns = Number(hrtime.bigint() - start);
  const errors = (out.errors || []).filter(err => err.severity === "error");
  assert.deepEqual(errors, []);
  const runtime = out.contracts["Subtotal.sol"].Subtotal.evm.deployedBytecode.object;
  assert.match(runtime, /^(?:[0-9a-f]{2})+$/);
  send({ runtime, elapsed_ns, user_us: usage.user, system_us: usage.system });
});
