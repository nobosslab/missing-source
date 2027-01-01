import { mountRace } from "./race.mjs";
import races from "./race.json" with {type:"json"};
import { archive, replay, scenario } from "./replay.mjs";
import trace from "./miners.json" with {type:"json"};
import { el, number, short } from "./elements.mjs";
const $ = (id) => document.getElementById(id);
mountRace(races);
/** The replay uses the earlier pages, never the latest reports shown above. */
let timeline, replayResult;
const utcMinute = n => new Date(n).toISOString().slice(5, 16).replace("T", " ");
const explorer = "https://polkadot.js.org/apps/?rpc=wss%3A%2F%2Ftest.finney.opentensor.ai%3A443#/explorer/query/";
function showOrder() {
  const order = Number($("order-history").value);
  const rows = replayResult.answers.filter(a => a.order === order).sort((a,b) => a.block - b.block);
  const cell = v => el("td", {}, v);
  const table = el("table", {}, el("caption", {}, "Order " + order + " · " + rows.length + " submissions"),
    el("thead", {}, el("tr", {}, ...["Commit", "Report", "Lookup", "Result"].map(k => el("th", {scope:"col"}, k)))),
    el("tbody", {}, ...rows.map(a => el("tr", {},
      cell(el("a", {href:explorer+a.block, title:"Block " + number(a.block)}, utcMinute(a.at))),
      cell(el("a", {href:"https://github.com/nobosslab/missing-source-answers/tree/" + a.revision + "/verdicts",
        title:a.revision}, utcMinute(a.published))),
      cell(a.state === "solved" ? "Full" : a.state === "unknown" ? "Unknown" : "No full score"),
      cell(a.outcome === "skipped" ? "Skipped" : "Won points")))));
  $("order-table").replaceChildren(table);
}
function displayReplay() {
  const r = replayResult = replay(timeline, trace, Number($("lead").value));
  const other = r.skipped - r.warnings - r.unknown;
  const stat = (n, label, cls) => el("span", {className:cls}, el("b", {}, n.toString()), " " + label);
  const blocks = [r.warnings, r.unknown, other].map((n,i) => {
    const bar = el("i", {className:["warned","unclear","early"][i]});
    bar.style.flex = n + " 1 0%";
    return bar;
  });
  const result = el("div", {},
    el("p", {className:"lead"}, r.warnings + " of " + r.skipped + " skips could have drawn a warning."),
    el("div", {className:"replay-bar", ariaHidden:"true"}, ...blocks),
    el("p", {className:"replay-key"}, stat(r.warnings,"full score","warned"),stat(r.unknown,"unknown","unclear"),stat(other,"no full score","early")),
    el("p", {}, r.falseWarnings + " of " + r.winners + " winning submissions flagged. " +
      "Every new answer in " + r.complete + " of " + r.commitments + " commitments would have been flagged."));
  if (r.unknown) result.append(el("p", {className:"lookup-hint"}, "Unknown means the reports disagreed for that order."));
  const {runs, over} = scenario(r);
  result.append(el("details", {id:"replay-cost"},
    el("summary", {}, "Would the proposed price cover the work?"),
    el("p", {}, "Suppose each warning prevents a whole run and each remaining submission costs 1.90 USD. A 15 USD order could pay miners at most 7.50 USD, enough for three runs."),
    el("p", {}, "Runs left on orders 1 through 6 would be " + runs.join(", ") + ". ",
      el("b", {}, over + " of 6 orders would still exceed the budget.")),
    el("p", {className:"lookup-hint"}, "These are assumptions. We can’t see actual miner expenses. ",
      el("a", {href:"https://github.com/nobosslab/missing-source/blob/main/docs/PITCH.md#how-many-runs-could-the-order-cover"}, "Compare three price ranges"))));
  $("replay-result").replaceChildren(result);
  $("replay-detail").hidden = false;
  showOrder();
}
$("order-history").replaceChildren(...trace.orders.map((_,i) => el("option", {value:String(i+1)}, "Order " + (i+1))));
$("order-history").addEventListener("change", showOrder);
async function runReplay() {
  const button = $("run-replay");
  button.disabled = true;
  try {
    if (!timeline) {
      $("replay-result").textContent = "Reading 42 saved pairs of reports…";
      const r = await fetch("lookup.json", {signal:AbortSignal.timeout(12000)});
      if (!r.ok) throw Error();
      timeline = await archive(await r.text());
    }
    displayReplay();
    button.hidden = true;
  } catch {
    timeline = null;
    $("replay-result").textContent = "Cannot check this archive. Retry or use the offline replay.";
    $("replay-detail").hidden = true;
    button.hidden = false;
  } finally { button.disabled = false; }
}
$("run-replay").addEventListener("click", runReplay);
$("lead").addEventListener("change", () => { if (!$("run-replay").disabled) runReplay(); });
