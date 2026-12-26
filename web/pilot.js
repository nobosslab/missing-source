import { availability, issueURL, outcome } from "./pilot.mjs";
import { FROM_CHAIN, LEFT_OUT, Problem, build, codeAt, compare, compiler } from "./check.js";
import jobs from "./pilots.json";

const byId = (id) => document.getElementById(id);
const make = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
const utc = (s) => s.slice(0, 19).replace("T", " ") + " UTC";
const buttons = [];
const labels = {
  working: "In progress", unmatched: "Closed without a match", delivered: "Ready to check",
  closed: "Closed without payment", paid: "Paid"
};

async function verify(job, status, button) {
  for (const b of buttons) b.disabled = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 120_000);
  const { signal } = controller;
  button.textContent = "Checking…";
  try {
    status.textContent = "Reading this address on Ethereum…";
    const chain = await codeAt(job.address, signal);
    status.textContent = "Loading the published Solidity compiler…";
    const bench = await compiler(job.answer.compiler, signal, () => {});
    signal.throwIfAborted();
    status.textContent = "Compiling in this browser…";
    const built = await build(bench, job.answer, signal);
    signal.throwIfAborted();
    const result = compare(built, chain);
    const n = result.cells.reduce((sum, cell) => sum + (cell !== LEFT_OUT && cell !== FROM_CHAIN ? 1 : 0), 0);
    status.textContent = outcome(job, result, n);
  } catch (error) {
    const reason = signal.aborted ? "Check timed out." : error instanceof Problem ? error.message : "The check could not finish.";
    status.textContent = reason + " No payment for this check. Try again or reply in your issue.";
  } finally {
    clearTimeout(timeout);
    button.textContent = "Check again";
    for (const b of buttons) b.disabled = false;
  }
}

function show(job) {
  const box = document.createElement("article");
  box.className = "job";
  box.id = "issue-" + job.issue;
  const title = document.createElement("h3");
  const link = make("a", "Issue #" + job.issue);
  link.href = issueURL(job);
  title.append(link, " · ", labels[job.state]);
  const address = make("p", "Ethereum mainnet ");
  address.append(make("code", job.address));
  box.append(title, address, make("p", "Agreed " + utc(job.accepted) + ". Due " + utc(job.deadline) + "."));
  if (job.answer) {
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    const button = make("button", "Check this build");
    button.type = "button";
    button.className = "button";
    buttons.push(button);
    button.addEventListener("click", () => verify(job, status, button));
    const file = make("a", "Source and settings");
    file.href = "https://github.com/nobosslab/missing-source/blob/main/web/pilots.json";
    const info = make("p", "Delivered " + utc(job.delivered) + ". Solidity " + job.answer.compiler + ". ");
    info.append(file);
    box.append(info, button, status);
  }
  return box;
}

function refresh() {
  const { left, ended, open } = availability(jobs);
  byId("request").hidden = !open;
  byId("slots").textContent = ended ? "Intake ended" : !left ? "All places taken" :
    left + " of 3 open at last update";
  if (!open) byId("deadline").textContent = "Requests are closed. Existing customers can still check deliveries below.";
  return open;
}

try {
  const rows = jobs.map(show);
  refresh();
  byId("jobs").replaceChildren(...(rows.length ? rows : [make("p", "No customer orders accepted yet. Testnet orders do not count here.")]));
  if (/^#issue-\d+$/.test(location.hash)) byId(location.hash.slice(1))?.scrollIntoView();
  addEventListener("pageshow", refresh);
  byId("request").addEventListener("click", (e) => { if (!refresh()) e.preventDefault(); });
} catch {
  byId("slots").textContent = "List unavailable";
  byId("request").hidden = true;
  byId("jobs").textContent = "We cannot confirm this list. Check the repository before proceeding. No payment due.";
}
