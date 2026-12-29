// Static release data. Do not fetch a URL from a live verdict or include a miner's whole repository.
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { checkFile } from "./submission.mjs";

const gplFile = "ae07ee02c727b167f58acefb4e40bd47d344e708511420c2c682165253bbe3f0";
const gplText = "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986";

async function original(get, url, digest) {
  const file = await get(url, { signal: AbortSignal.timeout(12000), redirect: "error" });
  if (!file.ok) throw Error("File unavailable");
  const raw = await file.arrayBuffer();
  if (createHash("sha256").update(new Uint8Array(raw)).digest("hex") !== digest) throw Error("File changed");
  return new TextDecoder("utf-8", {fatal:true}).decode(raw);
}

export async function keep(reviewed, mit, get = fetch, warn = console.warn) {
  const files = {};
  let notices = `Missing Source — public testnet submissions

These are the files the miners published. Their notices and licence tags are
unchanged. The site licence does not relicense these sources. The six outside
answers identify their sources as MIT, including OpenZeppelin Contracts.
Copyright remains with their respective authors and contributors.

The following notices cover the OpenZeppelin Contracts versions named in
the published source files. The MIT permission and warranty terms below
are identical across these releases and the site licence.
https://github.com/OpenZeppelin/openzeppelin-contracts

OpenZeppelin Contracts 4.5.0
Copyright (c) 2016-2020 zOS Global Limited

OpenZeppelin Contracts 4.6.0, 4.7.0, 4.8.0, 4.8.1
Copyright (c) 2016-2022 zOS Global Limited and contributors

OpenZeppelin Contracts 4.9.0, 5.0.0, 5.0.1
Copyright (c) 2016-2023 zOS Global Limited and contributors

OpenZeppelin Contracts 5.1.0
Copyright (c) 2016-2024 Zeppelin Group Ltd

OpenZeppelin Contracts 5.3.0, 5.4.0, 5.5.0
Copyright (c) 2016-2025 Zeppelin Group Ltd

${mit}`;
  for (const entry of reviewed) {
    try {
      const text = await original(get, entry.url, entry.digest);
      await checkFile(entry, text);
      if (entry.digest === gplFile) {
        // Pinned copy of https://www.gnu.org/licenses/gpl-3.0.txt for reproducible attribution.
        const gpl = readFileSync(new URL("./gpl-3.0.txt", import.meta.url), "utf8");
        if (createHash("sha256").update(gpl).digest("hex") !== gplText) throw Error("GPL text changed");
        notices += "\n\nFor the GPL-3.0 source in our December 28 submission\n\n" + gpl;
      }
      files[entry.digest] = text;
    } catch (e) {
      // A missing file must not disable the scores, another submission, or the practice checker.
      warn(`No copy for ${entry.digest}: ${e.message}`);
    }
  }
  return {files, notices};
}
