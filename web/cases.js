import { tabs } from "./elements.mjs";
for (const button of document.querySelectorAll("button.tabs")) tabs(button, button.dataset.address, +button.dataset.seed, innerWidth < 700 ? 9 : 22);
