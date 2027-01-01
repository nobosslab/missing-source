export const number = (n, digits = 0) => n.toLocaleString("en-US", { maximumFractionDigits: digits });
export const short = (a) => `${a.slice(0, 6)}…${a.slice(-4)}`;
export function el(tag, props = {}, ...inside) {
  const { data, ...rest } = props, made = Object.assign(document.createElement(tag), rest);
  Object.assign(made.dataset, data);
  made.append(...inside);
  return made;
}
// Tabs with the address, some already gone

export function tabs(button, address, seed, count) {
  const gone = new Set([seed % count, (seed * 3 + 1) % count, ...(seed % 2 ? [(seed * 5 + 4) % count] : [])]);
  const strips = Array.from({ length: count }, (_, i) => el("span", { className: gone.has(i) ? "tab gone" : "tab" }, el("b", {}, short(address))));
  const said = el("span", { className: "said" });
  button.classList.add("tabs");
  button.setAttribute("aria-label", `Copy the address ${address}`);
  button.replaceChildren(...strips, said);
  said.setAttribute("role", "status");
  let left = strips.filter((s) => !s.classList.contains("gone"));
  button.addEventListener("click", async (event) => {
    try { await navigator.clipboard.writeText(address); said.textContent = "Address copied"; } catch { said.textContent = address; }
    const strip = left.find((s) => s.contains(event.target)) ?? left.at(-1);
    if (strip && left.length > 1) { strip.classList.add("gone"); left = left.filter((s) => s !== strip); }
    clearTimeout(button.timer);
    button.timer = setTimeout(() => { said.textContent = ""; }, 4000);
  });
}
