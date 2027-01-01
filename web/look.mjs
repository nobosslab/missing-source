// Tests the built page with the real network and takes pictures of it: node web/look.mjs FOLDER
// PLAYWRIGHT is the path of playwright's index.mjs when it is not installed here, CHROMIUM the path of a browser. ONLY=pictures skips the checks. VIEW=desktop or VIEW=phone tests one of the two sizes.
import { reviewed } from "./submission.mjs";
import { createServer } from "node:http";
import { readFileSync, existsSync, statSync, mkdirSync } from "node:fs";
import { join, extname } from "node:path";
const { chromium } = await import(process.env.PLAYWRIGHT ?? "playwright");
const shots = process.argv[2] ?? "shots", dist = join(import.meta.dirname, "../dist");
mkdirSync(shots, { recursive: true });
const types = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".mp4": "video/mp4", ".vtt": "text/vtt" };
const server = createServer((q, a) => {
  const f = join(dist, decodeURIComponent(new URL(q.url, "http://x").pathname).replace(/\/$/, "/index.html"));
  if (!f.startsWith(dist) || !existsSync(f) || !statSync(f).isFile()) return a.writeHead(404).end();
  const all = readFileSync(f), type = { "content-type": types[extname(f)] ?? "text/plain", "accept-ranges": "bytes" }, part = /^bytes=(\d+)-(\d*)$/.exec(q.headers.range ?? "");
  if (!part) return a.writeHead(200, type).end(all);
  const from = +part[1], to = Math.min(part[2] ? +part[2] : all.length - 1, all.length - 1);
  a.writeHead(206, { ...type, "content-range": `bytes ${from}-${to}/${all.length}` }).end(all.subarray(from, to + 1));
}).listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const home = `http://127.0.0.1:${server.address().port}`, allowed = new Set([home, "https://ethereum-rpc.publicnode.com", "https://binaries.soliditylang.org", "https://nobosslab.github.io"]);
const browser = await chromium.launch({ headless: true, ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) });
const bad = [], want = (ok, what) => { console.log(ok ? "ok  " : "BAD ", what); if (!ok) bad.push(what); };
const board = JSON.parse(readFileSync(join(dist, "board.json"), "utf8"));

const entries = reviewed(JSON.parse(readFileSync(join(import.meta.dirname, "miners.json"))));
const kept = JSON.parse(readFileSync(join(dist, "submissions.json")));
want(entries.every(e => Object.hasOwn(kept.files, e.digest)), "release has all 16 reviewed submissions");

for (const [kind, options] of [["desktop", { viewport: { width: 1440, height: 900 } }], ["phone", { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }]].filter(([kind]) => !process.env.VIEW || process.env.VIEW === kind)) {
  const context = await browser.newContext(options), page = await context.newPage(), hosts = new Set();
  page.setDefaultTimeout(180000); // the machine may be busy
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  page.on("console", (m) => { if (["error", "warning"].includes(m.type())) want(false, `${kind}: console: ${m.text()}`); });
  page.on("pageerror", (e) => want(false, `${kind}: ${e}`));
  page.on("request", (r) => { if (!r.url().startsWith("blob:")) hosts.add(new URL(r.url()).origin); });
  const picture = (name, target = page, more = {}) => target.screenshot({ path: join(shots, `${kind}-${name}.png`), ...more });
  const wide = async (when) => want(await page.evaluate((width) => innerWidth === width && document.documentElement.scrollWidth <= width && [...document.querySelectorAll("body *")].every((e) => { let p = e; while ((p = p.parentElement)) if (["auto", "hidden", "scroll"].includes(getComputedStyle(p).overflowX) && p !== document.body) return true; const r = e.getBoundingClientRect(); return !r.width || r.right <= width + 1 || !!e.closest(".tape, .poster, svg"); }), options.viewport.width), `${kind}: no sideways scrolling ${when}`);

  // A slow line: until everything is there the buttons are grey, so no click is lost.
  let come; const slow = new Promise((r) => { come = r; });
  await page.route("**/found/truebit.json", async (route) => { await slow; await route.continue(); });
  await page.goto(home + "/");
  want(await page.locator("#go").isDisabled() && await page.locator("#run").isDisabled(), `${kind}: the buttons are grey until the source is loaded`);
  await picture("0-waiting");
  come();
  await page.locator("#settings").filter({ hasText: "solc" }).waitFor();
  want(await page.locator("#go").isEnabled() && await page.locator("#check-score").evaluate(b => b.getBoundingClientRect().bottom <= innerHeight), `${kind}: check scores on the first screen`);
  await page.evaluate(() => document.fonts.ready);
  await picture("1-first");
  await picture("lookup",page.locator("#status"));
  await wide("at first");
  await page.goto(home + "/cases.html#cases");
  await page.locator(".first").screenshot({ path: join(shots, `${kind}-1b-sheet.png`) });
  const caseButtons = page.locator(".case-do a");
  want(await caseButtons.count() === board.cases.length * 2 && await caseButtons.evaluateAll(all => all.every(a => a.href.endsWith("#check"))), `${kind}: two direct links for each case`);
  await page.locator("#cases").scrollIntoViewIfNeeded();
  await picture("cases", page.locator("#cases"));
  for (const entry of board.cases) {
    await page.goto(home + "/cases.html#cases");
    await page.locator(`.case-do a.plain[href*="${entry.name.replace(".json","")}"]`).click();
    await page.locator("#opened-title").filter({ hasText: entry.title }).waitFor();
    want(await page.locator("#opened").evaluate((d) => d.open) && await page.locator("#opened mark").count() === 1, `${kind}: ${entry.title}: the source opens with its line marked`);
    await page.keyboard.press("Escape");
  }
  await page.goto(home + "/#replay");
  await page.waitForURL(home + "/evidence.html#replay");
  await page.locator("#run-replay").click();
  await page.locator("#replay-detail").waitFor();
  want(/36 of 53 skips/.test(await page.locator("#replay-result").innerText()), kind + ": 36 skipped submissions could have drawn warnings");
  await page.locator("#replay-detail summary").click();
  let total = 0;
  for (let order=1;order<=6;order++) {
    await page.locator("#order-history").selectOption(String(order));
    total += await page.locator("#order-table tbody tr").count();
  }
  want(total === 59, kind + ": all 59 submissions available across six orders");
  await wide("with the replay");
  await picture("replay",page.locator("#replay"));
  want(await page.locator("#race-select option").count() === 32,kind + ": 32 worker test orders");
  const original = await page.locator("#race-copy").innerText();
  await page.locator("#race-next").click();
  want(await page.locator("#race-copy").innerText() !== original,kind + ": a second worker result");
  await picture("race",page.locator("#build-race"));
  await page.goto(home + "/pilot.html");
  want(/5 USDC\s+on Base/.test(await page.locator(".price").innerText()) && /Never pay in advance/.test(await page.locator("main").innerText()), kind + ": buyer terms");
  await wide("with the pilot");
  await page.goto(home + "/#reports");
  await page.locator("#settings").filter({hasText:"solc"}).waitFor();
  await page.locator("#compare").click();
  await page.locator("#compare:enabled").waitFor();
  const report = await page.locator("#agreement").innerText();
  want(report.includes("matching submissions"), kind + " compared reports " + report);
  const orders = await page.locator("#agreement tbody tr").evaluateAll(rows => rows.map(row =>
    [...row.cells].map(cell => cell.textContent).join(" ")));
  want(orders.length === 6 && orders[0] === "Order 1 5CZZNTRn… 14 13" && orders[5] === "Order 6 5EEwNd6V… 5 4",
    kind + ": the six outside scores and skips can be compared together");
  await wide("with the two reports");
  await picture("reports", page.locator("#reports"));
  await page.route("**/verdicts/two.json", (r) => r.fulfill({ json: {} }));
  await page.locator("#compare").click();
  await page.locator("#compare:enabled").waitFor();
  want((await page.locator("#agreement").innerText()).includes("Could not compare"), kind + ": no success on partial data");
  want(await page.locator("#agreement table").count() === 0, kind + ": no stale order table on a failed recount");
  await page.unroute("**/verdicts/two.json");
  want(await page.locator(".poster").count() === (kind === "phone" ? 8 : 12) && await page.locator(".poster.known").count() === board.found.length, `${kind}: the first posters hang, all ${board.found.length} found ones among them`);
  await page.locator("#check").screenshot({ path: join(shots, `${kind}-2-check-before.png`) });

  if (process.env.ONLY !== "pictures") {
    const began = Date.now();
    await page.locator("#go").click();
    await page.locator("#verdict .says").waitFor({ timeout: 180000 });
    want((await page.locator("#verdict .says").textContent()) === "Every compared byte agrees.", `${kind}: pressed Check Truebit: every compared byte agrees (${((Date.now() - began) / 1000).toFixed(1)} s)`);
    await page.waitForTimeout(900); // the page glides there
    want(await page.locator("#cells").evaluate((c) => { const r = c.getBoundingClientRect(); return r.top < innerHeight * .8 && r.bottom > 0; }), `${kind}: and the squares are in sight`);
    await picture("1c-pressed");
  }
  if (existsSync(join(dist, "film/missing-source.mp4"))) {
    await page.locator("#film").scrollIntoViewIfNeeded();
    await page.locator("#film").screenshot({ path: join(shots, `${kind}-9-film.png`) });
    const played = await page.locator("#film video").evaluate(async (v) => { const track = v.textTracks[0], off = track?.mode === "disabled"; if (track) track.mode = "hidden"; v.muted = true; await v.play(); await new Promise((r) => setTimeout(r, 1500)); v.pause(); return { at: v.currentTime, wide: v.videoWidth, off, words: track?.cues?.length ?? 0 }; }).catch((e) => ({ at: 0, why: String(e).slice(0, 200) }));
    want(played.at > .5 && played.wide > 0 && played.words > 0 && played.off, `${kind}: the film plays, its captions can be switched on: ${JSON.stringify(played)}`);
    await page.locator("#film").screenshot({ path: join(shots, `${kind}-9-film-plays.png`) });
  } else want(await page.locator("#film").count() === 0, `${kind}: no film, no section for it`);

  const run = async () => {
    await page.locator("#run").click();
    await page.locator("#verdict .says").waitFor({ timeout: 180000 });
    return page.locator("#verdict .says").textContent();
  };
  if (process.env.ONLY !== "pictures") for (const entry of [...(kind === "desktop" ? board.found : board.found.slice(0, 1)), ...board.cases]) {
    const began = Date.now(), radio = page.getByRole("radio", { name: entry.title });
    let says;
    if (board.cases.includes(entry)) { // case links preselect a reviewed source for the local check
      await page.goto(home + "/cases.html#cases");
      await page.locator(`.case-do a.button[href*="${entry.name.replace(".json","")}"]`).click();
      await page.locator(`#pick input[value="${entry.name}"]:checked`).waitFor({ state: "attached" });
      await page.locator("#run:enabled").click();
      await page.locator("#run.busy, #agreed:visible").first().waitFor();
      await page.locator("#run:not(.busy)").waitFor();
      says = await page.locator("#verdict .says").textContent();
      await page.waitForTimeout(900); // the page glides there
      want(await page.locator("#cells").evaluate((c) => { const r = c.getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0; }), `${kind}: ${entry.title}: the squares are in sight`);
    } else { await radio.check({ force: true }); await page.locator("#settings").filter({ hasText: entry.solc }).waitFor(); says = await run(); }
    want(await radio.isChecked() && (await page.locator("#settings").innerText()).includes(entry.solc), `${kind}: ${entry.title} is the one compiled`);
    want(says === "Every compared byte agrees.", `${kind}: ${entry.title}: ${says} (${((Date.now() - began) / 1000).toFixed(1)} s)`);
    if (entry.name === "truebit.json") await page.locator("#check").screenshot({ path: join(shots, `${kind}-3-check-agrees.png`) });
    await page.locator("#change").click();
    await page.locator("#verdict .says").filter({ hasText: "First difference" }).waitFor({ timeout: 180000 }).catch(() => {});
    want(/^First difference: byte [\d,]+\.$/.test(await page.locator("#verdict .says").textContent().catch(() => "")), `${kind}: ${entry.title}, changed: ${(await page.locator("#verdict").innerText()).replace(/\s+/g, " ").slice(0, 330)}`);
    await page.locator("#check").screenshot({ path: join(shots, `${kind}-4-differs-${entry.name.replace(".json", "")}.png`) });
    await page.locator("#undo").click();
    want(!!(await page.locator("#verdict").innerText()), `${kind}: undo leaves a visible verdict or progress`);
    await page.locator("#run:not(.busy)").waitFor();
    want(await page.locator("#agreed").isVisible() && (await page.locator("#verdict .says").textContent()) === "Every compared byte agrees.",
      `${kind}: undo rechecks the restored source`);
    if (entry.name === "truebit.json") await picture("undo", page.locator("#check"));
  }
  if (process.env.ONLY !== "pictures") {
    const box = page.locator("#text"), source = await box.inputValue();
    await box.fill(source.replace(/^contract /m, "// only a comment\ncontract "));
    want((await run()) === "Every compared byte agrees.", `${kind}: a comment changes nothing`);
    await box.fill(source.replace(/^contract /m, "contrakt <img src=x onerror=alert(1)> "));
    want((await run()) === "This does not compile." && (await page.locator("#verdict img").count()) === 0, `${kind}: a broken source shows the compiler's words as text`);
    await page.locator("#undo").click();
    await page.locator("#run:not(.busy)").waitFor();
    want(await page.locator("#agreed").isVisible(), `${kind}: undo also works after a compiler error`);
  }
  await wide("after the checks");

  // Follow the judge's path with the actual deployment files, compiler and Ethereum node.
  if (process.env.ONLY !== "pictures") {
    const verify = page.getByRole("button", { name: "Verify this submission", exact: true });
    const score = page.locator("#score-result"), identity = page.locator("#submission");
    const header = page.locator(".top nav a");
    want(await header.first().getAttribute("href") === "#judges" && await header.nth(1).innerText() === "GitHub",
      kind + ": the short path is here, GitHub is second");
    await page.getByRole("link", { name: "For judges" }).click();
    const rubric = page.locator("#judges");
    const weights = await rubric.locator("tbody th b").allTextContents();
    want(weights.join() === "30%,25%,15%,10%,10%,10%" && await rubric.locator("tbody tr a").count() === 6,
      kind + ": each weighted criterion has a check, largest first");
    await wide("at the criteria");
    await picture("judges", rubric);
    // A prior case link can carry ?example= through both in-page jumps.
    const expectedOrder = new URL("#first-order", page.url());
    await page.locator("#judge-order").click();
    await page.waitForURL(expectedOrder.href, { timeout: 10000 });
    const outside = entries.filter(e => !e.ours).sort((a,b) => a.order - b.order);
    const ours = entries.find(e => e.block === 8733469);
    const cases = [...outside, ours];
    for (const entry of cases) {
      const { order, address, block, hotkey, digest } = entry, label = order ? "Order " + order : "Our miner";
      if (order > 1) await page.getByRole("button", { name: label, exact: true }).click();
      if (!order) {
        await page.locator("#contract-address").fill(address);
        await page.locator("#check-score").click();
      }
      await verify.waitFor({ timeout: 30000 });
      const words = await score.textContent(), promise = block.toLocaleString("en-US");
      want(words.includes(label) && words.includes(promise) && words.includes(hotkey) && words.includes(digest) &&
        words.includes(order ? "Outside miner" : "Our miner"), kind + ": full score for " + label);
      await wide("at " + label);
      if (order === 1) await picture("order-1-score", page.locator("#first-order"));

      const request = page.waitForRequest(r => r.method() === "POST" && r.url().startsWith("https://ethereum-rpc.publicnode.com/"));
      await verify.click();
      const rpc = (await request).postDataJSON();
      want(rpc.method === "eth_getCode" && rpc.params[0] === address, kind + ": Ethereum address for " + label);
      const submitted = JSON.parse(kept.files[digest]), target = submitted.contract.slice(0, submitted.contract.lastIndexOf(":"));
      const shown = await identity.textContent();
      want(shown.includes(label) && shown.includes(promise) && shown.includes(hotkey) && shown.includes(address) &&
        await page.locator("#file").inputValue() === target && await page.locator("#text").inputValue() === submitted.sources[target].replace(/\r\n?/g,"\n") &&
        (await page.locator("#settings").innerText()).includes("solc " + submitted.compiler) &&
        await page.locator("#file option").count() === Object.keys(submitted.sources).length &&
        await page.locator("#pick input:checked").count() === 0, kind + ": opened the submitted sources for " + label);
      await page.locator("#run:not(.busy)").waitFor();
      const verdict = await page.locator("#verdict").innerText(), cells = await page.locator("#cells").getAttribute("aria-label");
      want(verdict.startsWith("Every compared byte agrees.") && await page.locator("#agreed").isVisible() &&
        /([1-9][\d,]*) of \1 checked bytes agree/.test(cells), `${kind}: ${label} · ${verdict} · ${cells}`);
      await wide("after verifying " + label);
      await picture(order ? "order-" + order + "-match" : "our-miner-match");
      if (order === 1) {
        want(await page.evaluate(() => document.getElementById("submission").getBoundingClientRect().top >= -1 &&
          document.querySelector("#verdict .says")?.getBoundingClientRect().bottom <= innerHeight + 1),
          kind + ": the order, key, block and verdict are in sight together");
        await picture("order-1-checker", page.locator("#check"));
        await page.locator("#text").fill(submitted.sources[target] + "\n// my edit");
        want(await page.locator("#edited").isVisible() && await page.locator("#agreed").isHidden(), kind + ": edits are labelled and clear the match");
        await page.locator("#undo").click();
        await page.locator("#run:not(.busy)").waitFor();
        want(await page.locator("#text").inputValue() === submitted.sources[target].replace(/\r\n?/g,"\n") && await page.locator("#edited").isHidden() &&
          await page.locator("#agreed").isVisible(), kind + ": undo rechecked the miner's original file");
      }
    }
    await page.getByRole("radio", { name: board.found[0].title }).check({force:true});
    await identity.waitFor({state:"hidden"});
    want(await page.locator("#agreed").isHidden(), kind + ": an example cannot inherit a submission's match");
    // Score stays visible but there is no action for missing or changed bytes.
    for (const files of [{}, {[outside[0].digest]:kept.files[outside[0].digest] + " "}]) {
      await page.route("**/submissions.json", route => route.fulfill({ json:{files} }));
      await page.locator("#sample-score").click();
      await score.getByText(/unavailable/).waitFor({timeout:30000});
      want(await verify.count() === 0 && (await score.innerText()).includes("Already solved"),
        kind + ": no button for an absent or altered file");
      await page.unroute("**/submissions.json");
    }
    await picture("missing", page.locator("#first-order"));
  }

  await page.locator("#board").scrollIntoViewIfNeeded();
  await page.locator(".poster").last().scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);
  await page.locator("#board").screenshot({ path: join(shots, `${kind}-5-board.png`) });
  const strip = page.locator(".poster button.tabs").first();
  await strip.click();
  want((await page.evaluate(() => navigator.clipboard.readText())).toLowerCase() === board.found[0].address, `${kind}: a tab copies the address`);
  await page.locator(".poster.known .open").first().press("Enter");
  want(await page.locator("#opened").evaluate((d) => d.open) && (await page.locator("#opened mark").count()) === 1, `${kind}: a found one opens with its line marked`);
  await picture("6-opened");
  await page.keyboard.press("Escape");
  want(!(await page.locator("#opened").evaluate((d) => d.open)), `${kind}: Escape closes it`);
  await page.locator("#more").evaluate((b) => b.scrollIntoView({ block: "center", behavior: "instant" }));
  await page.locator("#more").click();
  want(await page.locator(".poster").count() === board.open.length + board.found.length, `${kind}: all ${board.open.length + board.found.length} posters can be shown`);
  await page.locator("#pay").screenshot({ path: join(shots, `${kind}-7-pay.png`) });
  await page.locator("#join").screenshot({ path: join(shots, `${kind}-8-join.png`) });
  await wide("at the end");
  await page.goto("about:blank");
  await page.goto(`${home}/#${board.found[1].address}`);
  await page.locator("#opened-title").filter({ hasText: board.found[1].title }).waitFor({ timeout: 60000 }).then(() => want(true, `${kind}: a link to a found one opens it`), () => want(false, `${kind}: a link to a found one opens it`));
  if (kind === "desktop") for (const link of new Set(await page.locator("a[href]").evaluateAll((all) => all.map((a) => a.href)))) {
    if (link.startsWith(home)) {
      const target = new URL(link), id = target.hash.slice(1);
      const path = target.pathname === "/" ? "index.html" : target.pathname.slice(1);
      const local = join(dist, path);
      want(existsSync(local) && (!id || readFileSync(local,"utf8").includes(`id="${id}"`)), `local link: ${path}#${id}`);
      continue;
    }
    if (process.env.LOCAL_LINKS_ONLY === "1") continue;
    const answer = await fetch(link, { signal: AbortSignal.timeout(30000) }).then((a) => a.status, (e) => String(e));
    want(answer === 200, `link: ${answer} ${link.split("#")[0]}`);
  }
  want([...hosts].every((h) => allowed.has(h)), `${kind}: asks only ${[...hosts].join(", ")}`);
  await context.close();
}
const calm = await (await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 900 } })).newPage();
await calm.goto(home + "/");
await calm.locator(".tab b").first().waitFor({ state: "attached" });
want(await calm.evaluate(() => getComputedStyle(document.querySelector(".tab b")).transitionDuration === "0s" && getComputedStyle(document.documentElement).scrollBehavior === "auto"), "reduced motion: nothing moves");
await browser.close(); server.close();
console.log(bad.length ? `${bad.length} bad` : "all good");
process.exit(bad.length ? 1 : 0);
