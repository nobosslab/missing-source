// Tests the built page with the real network and takes pictures of it: node web/look.mjs FOLDER
// PLAYWRIGHT is the path of playwright's index.mjs when it is not installed here, CHROMIUM the path of a browser. ONLY=pictures skips the checks.
import { createServer } from "node:http";
import { readFileSync, existsSync, statSync, mkdirSync } from "node:fs";
import { join, extname } from "node:path";
const { chromium } = await import(process.env.PLAYWRIGHT ?? "playwright");
const shots = process.argv[2] ?? "shots", dist = join(import.meta.dirname, "../dist");
mkdirSync(shots, { recursive: true });
const types = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".json": "application/json", ".png": "image/png" };
const server = createServer((q, a) => {
  const f = join(dist, decodeURIComponent(new URL(q.url, "http://x").pathname).replace(/\/$/, "/index.html"));
  if (!f.startsWith(dist) || !existsSync(f) || !statSync(f).isFile()) return a.writeHead(404).end();
  a.writeHead(200, { "content-type": types[extname(f)] ?? "text/plain" }).end(readFileSync(f));
}).listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const home = `http://127.0.0.1:${server.address().port}`, allowed = new Set([home, "https://ethereum-rpc.publicnode.com", "https://binaries.soliditylang.org"]);
const browser = await chromium.launch({ headless: true, ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) });
const bad = [], want = (ok, what) => { console.log(ok ? "ok  " : "BAD ", what); if (!ok) bad.push(what); };
const board = JSON.parse(readFileSync(join(dist, "board.json"), "utf8"));

for (const [kind, options] of [["desktop", { viewport: { width: 1440, height: 900 } }], ["phone", { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }]]) {
  const context = await browser.newContext(options), page = await context.newPage(), hosts = new Set();
  page.setDefaultTimeout(180000); // the machine may be busy
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  page.on("console", (m) => { if (["error", "warning"].includes(m.type())) want(false, `${kind}: console: ${m.text()}`); });
  page.on("pageerror", (e) => want(false, `${kind}: ${e}`));
  page.on("request", (r) => { if (!r.url().startsWith("blob:")) hosts.add(new URL(r.url()).origin); });
  const picture = (name, target = page, more = {}) => target.screenshot({ path: join(shots, `${kind}-${name}.png`), ...more });
  const wide = async (when) => want(await page.evaluate((width) => innerWidth === width && document.documentElement.scrollWidth <= width && [...document.querySelectorAll("body *")].every((e) => { let p = e; while ((p = p.parentElement)) if (["auto", "hidden", "scroll"].includes(getComputedStyle(p).overflowX) && p !== document.body) return true; const r = e.getBoundingClientRect(); return !r.width || r.right <= width + 1 || !!e.closest(".tape, .poster, svg"); }), options.viewport.width), `${kind}: no sideways scrolling ${when}`);

  await page.goto(home + "/");
  await page.locator("#settings").filter({ hasText: "solc" }).waitFor();
  await page.evaluate(() => document.fonts.ready);
  await picture("1-first");
  await page.locator(".first").screenshot({ path: join(shots, `${kind}-1b-sheet.png`) });
  await wide("at first");
  want(await page.locator(".poster").count() === (kind === "phone" ? 8 : 12) && await page.locator(".poster.known").count() === board.found.length, `${kind}: the first posters hang, all ${board.found.length} found ones among them`);
  await page.locator("#check").screenshot({ path: join(shots, `${kind}-2-check-before.png`) });

  const run = async () => {
    await page.locator("#run").click();
    await page.locator("#verdict .says").waitFor({ timeout: 180000 });
    return page.locator("#verdict .says").textContent();
  };
  if (process.env.ONLY !== "pictures") for (const entry of kind === "desktop" ? board.found : board.found.slice(0, 1)) {
    await page.getByRole("radio", { name: entry.title }).check({ force: true });
    await page.locator("#settings").filter({ hasText: entry.solc }).waitFor();
    const began = Date.now(), says = await run();
    want(says === "Every byte agrees.", `${kind}: ${entry.title}: ${says} (${((Date.now() - began) / 1000).toFixed(1)} s)`);
    if (entry.name === "truebit.json") await page.locator("#check").screenshot({ path: join(shots, `${kind}-3-check-agrees.png`) });
    await page.locator("#change").click();
    await page.locator("#verdict .says").filter({ hasText: "First difference" }).waitFor({ timeout: 180000 }).catch(() => {});
    want(/^First difference: byte [\d,]+\.$/.test(await page.locator("#verdict .says").textContent().catch(() => "")), `${kind}: ${entry.title}, changed: ${(await page.locator("#verdict").innerText()).replace(/\s+/g, " ").slice(0, 330)}`);
    await page.locator("#check").screenshot({ path: join(shots, `${kind}-4-differs-${entry.name.replace(".json", "")}.png`) });
    await page.locator("#undo").click();
  }
  if (process.env.ONLY !== "pictures") {
    const box = page.locator("#text"), source = await box.inputValue();
    await box.fill(source.replace(/^contract /m, "// only a comment\ncontract "));
    want((await run()) === "Every byte agrees.", `${kind}: a comment changes nothing`);
    await box.fill(source.replace(/^contract /m, "contrakt <img src=x onerror=alert(1)> "));
    want((await run()) === "This does not compile." && (await page.locator("#verdict img").count()) === 0, `${kind}: a broken source shows the compiler's words as text`);
    await page.locator("#undo").click();
  }
  await wide("after the checks");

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
  want([...hosts].every((h) => allowed.has(h)), `${kind}: asks only ${[...hosts].join(", ")}`);
  await context.close();
}
const calm = await (await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 900 } })).newPage();
await calm.goto(home + "/");
want(await calm.evaluate(() => getComputedStyle(document.querySelector(".tab b")).transitionDuration === "0s" && getComputedStyle(document.documentElement).scrollBehavior === "auto"), "reduced motion: nothing moves");
await browser.close(); server.close();
console.log(bad.length ? `${bad.length} bad` : "all good");
process.exit(bad.length ? 1 : 0);
