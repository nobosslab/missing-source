// Reviewed public files only. A verdict cannot choose a host or introduce a new source.
// The six bounty winners and their promise blocks are already frozen in miners.json.
const repositories = new Map([
  ["5CZZNTRnpxZ22yVja5k4KnGfVro8B1y8tKRarpcX2924kf8Z", "yestolife709/missing-source-public/a76d9dd06987d021e7dc17c13eb7794fb4a257e5"],
  ["5EEwNd6VYcJeMStcZqqF6qH9Eo5eRi9ssbMcrCuSPqwT7VyC", "vireo2/missing-source-answers/b4e70fbf7e5487b2db0fa8562b0bc0ccd904f827"],
  ["5HKU84CxmLdhYXYuGxV2xRyUZUE9UZLmwsLGiVfZb2WGiA2b", "nobosslab/missing-source-answers/5bb17f90725ada0e12f286011b48bd04930ced9b"],
]);

// Our miner's ten full scores on the public board on December 28. No reserve answers.
const labFiles = [
  [8722554, "0x3bfd45d8b30948beea1610f8338a4076c88cba62", "2ec8f2e31fae64a35e7c6f78cd7216c7023d975c133c40a846d9d421e1ae7587"],
  [8722554, "0x7ecad265e9161fa2c534f53c75d378a8ba6b5731", "278c3c1a0ca6acc9c1bb3454cac35eb9865a26ac885ad727432e69896dd13238"],
  [8722554, "0x8d8210a0252a706cb5de0c6f8e46b6d3692afc19", "e1d506a73dd7423d923b55aa05278dff64bdaa484d73f09b357a9b06ffc754e1"],
  [8732367, "0xdfa8ead9129d2053f307e9370570a33118619ea0", "ae1ab3584201d7c18fdf3290797b1ed640c37d3dff2f8647eff48214c1859c34"],
  [8733469, "0x07adc6b34eb291aa4ca6418cdf21204a46363b79", "a64c6b45dfa23593a3d1263ce9b658397ec61aba75713e8a5007b90e1ca21733"],
  [8734402, "0x452e253eeb3bb16e40337d647c01b6c910aa84b3", "d90cdb595b7c315f1e0c0d80420af3ad177d339d0406050b13572b9812659dbe"],
  [8737486, "0x005ee5025dd27a99418bd33690c8def042310c82", "bbed63b79aa1b6c1222cb6d86ec5b1338273876cd59c6569bea3e783498330c9"],
  [8746757, "0x5366103add2bb251ebdf21c51f2cba27f15eb807", "04f0270bcac14c9b5497e3b30e32e7f60eceb386bf47eba552ab742016061d80"],
  [8753923, "0x80d9d685a89c70f9a7afa798e99a4e085ba40ef9", "747eeaa72dcf5e67c0a71f12f40bb473c1c8a5c467ba15124bbea19b97b616fa"],
  [8761135, "0xb31556ea1a74b9e3669281c0dae822091da8107e", "ae07ee02c727b167f58acefb4e40bd47d344e708511420c2c682165253bbe3f0"],
];

export function reviewed(trace) {
  const files = [];
  function add(hotkey, block, address, digest) {
    const repo = repositories.get(hotkey);
    if (!repo || !/^[0-9a-f]{64}$/.test(digest)) throw Error("Unknown submission");
    const ours = Object.hasOwn(trace.labKeys, hotkey), order = trace.orders.indexOf(address) + 1;
    if (ours ? order !== 0 : order === 0) throw Error("Unexpected order or Lab key");
    files.push({ address, order, ours, hotkey, block, digest, url:`https://raw.githubusercontent.com/${repo}/${digest}.json` });
  }
  for (const {hotkey, block, submissions} of trace.commitments) {
    for (const s of submissions) if (s.outcome === "full") add(hotkey, block, s.address, s.digest);
  }
  const ben = Object.keys(trace.labKeys).find(k => trace.labKeys[k] === "Ben");
  for (const [block, address, digest] of labFiles) add(ben, block, address, digest);
  return files;
}

/** Use only the unique full score selected by standing() from two fresh, agreeing reports. */
export function locate({address, state, best, rows}, trace) {
  if (state !== "solved" || best?.score !== 1 || !best.exact || best.contract.toLowerCase() !== address ||
      rows.filter(r => r.score === 1).length !== 1) return null;
  return reviewed(trace).find(f => f.address === address && f.hotkey === best.hotkey &&
    f.block === best.block && f.digest === best.digest) ?? null;
}

/** Hash the original UTF-8 bytes. Reformatting the JSON would change the promised file. */
export async function checkFile(entry, text) {
  if (typeof text !== "string") throw Error("File unavailable");
  const sum = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  if (Array.from(sum, b => b.toString(16).padStart(2, "0")).join("") !== entry.digest) throw Error("Wrong file");
  const answer = JSON.parse(text);
  const {address, compiler, sources, contract, settings} = answer;
  if (typeof address !== "string" || address.toLowerCase() !== entry.address ||
      typeof compiler !== "string" || !/^0\.\d+\.\d+$/.test(compiler) ||
      !sources || Array.isArray(sources) || typeof sources !== "object" || Object.values(sources).some(s => typeof s !== "string") ||
      typeof contract !== "string" || !/^.+:[^:]+$/.test(contract) || !Object.hasOwn(sources,contract.slice(0,contract.lastIndexOf(":"))) ||
      !settings || typeof settings !== "object" || Array.isArray(settings) || settings.optimizer === null) throw Error("Wrong answer");
  return answer;
}

// One same-origin file for every order. A score lookup never sends the address or file name.
export async function readSubmission(entry, get = fetch) {
  const response = await get("submissions.json", { signal: AbortSignal.timeout(12000) });
  if (!response.ok) throw Error("File unavailable");
  const { files } = await response.json();
  if (!Object.hasOwn(files, entry.digest)) return null;
  return checkFile(entry, files[entry.digest]);
}
