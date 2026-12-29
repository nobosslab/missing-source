// Fixed local December 29 round. No miner accounts, compilation or network requests on this page.
export const labels = ["A · One worker", "B · One worker", "Mixed · One worker", "Mixed · Two workers"];
export function summarize(cases) {
  return labels.map((label, index) => {
    const rows = cases.map(c => c[index]);
    const sum = field => rows.reduce((total,row) => total + row[field],0);
    return { label, hits: sum(0), builds: sum(1), elapsed: sum(2), cpu: sum(3), marks: rows.map(r => r[0]) };
  });
}
export function explain(c, num) {
  const [a,b,one,pair] = c;
  const speed = pair[2] < one[2] ? "sooner" : pair[2] > one[2] ? "later" : "at the same time";
  const result = one[0] ? "Both found a match." : "Both missed.";
  const fixed = a[0] && b[0] ? "A and B both matched." : a[0] ? "Only A matched among the fixed orders." :
    b[0] ? "Only B matched among the fixed orders." : "A and B both missed.";
  const span = r => (r[2] / 1e6).toFixed(1) + " ms for " + r[1] + (r[1]===1?" build":" builds");
  return "Order " + num + ". On the mixed queue, one worker took " + span(one) + ". The pair finished " + speed + " at " + span(pair) + ". " + result + " " + fixed;
}
export function mountRace(cases) {
  const get = id=>document.getElementById(id);
  const el = (tag,text="",className="")=>{
    const e=document.createElement(tag);e.className=className;e.textContent=text;return e;
  };
  const n=cases.length;
  const cells=summarize(cases).map(r=>{
    const line=el("div","","race-line"), stats=el("div","","race-stats"), dots=el("div","","race-dots");
    dots.setAttribute("aria-hidden","true");
    const squares=r.marks.map(hit=>el("i","",hit?"hit":""));
    dots.append(...squares);
    stats.append(el("b",r.hits+"/"+n),el("span",r.builds+" builds"),el("span",(r.elapsed/1e9).toFixed(2)+" s"));
    line.append(el("h4",r.label),dots,stats);
    get("race-lines").append(line);
    return squares;
  });
  const select=get("race-select");
  cases.forEach((_,i)=>select.add(new Option("Order "+(i+1)+" of "+n,String(i))));
  const show=i=>{
    const idx=(i+n)%n;
    select.selectedIndex=idx;
    for(const row of cells)row.forEach((sq,col)=>sq.classList.toggle("active",col===idx));
    get("race-copy").replaceChildren(el("p",explain(cases[idx],idx+1)));
  };
  select.onchange=()=>show(select.selectedIndex);
  get("race-prev").onclick=()=>show(select.selectedIndex-1);
  get("race-next").onclick=()=>show(select.selectedIndex+1);
  show(0);
  get("race-figure").hidden=false;
}
