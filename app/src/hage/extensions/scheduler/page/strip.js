// The run strip: a schedule's last runs as dots, oldest first (the Agenda and the Cards).

import {h} from "./dom.js";
import {runTone} from "./detail.js";

export function dotsOf(runs) {
  return runs.map((r) => ({tone: runTone(r), title: r.waitingOnYou ? "waiting on you" : r.state}));
}

export function runStrip(runs = []) {
  if (!runs.length) return null;
  return h("span", {class: "sc-strip", role: "img", "aria-label": `${runs.length} recent runs`},
    dotsOf(runs).map((d) => h("span", {class: `sc-dot st-${d.tone}`, title: d.title})));
}
