// The clock on a session that a schedule started: at the node's top-left corner.

import {svg} from "./dom.js";

// A fork carries a start badge at the corner (fleet.js `startBadge`), so the clock moves past it.
export function clockAt(session, at) {
  const sc = at.sc || 1;
  const dx = session.parentId ? 15 : 2;
  return {cx: at.l + dx * sc, cy: at.t + 2 * sc, r: 4.5 * sc};
}

export function draw(session, at) {
  const by = session.startedBy;
  if (!by || by.extension !== "scheduler") return null;
  const sc = at.sc || 1, {cx, cy, r} = clockAt(session, at);
  return svg("g", {class: "sc-mark-clock"},
    svg("title", {text: `started by schedule ${by.label || ""}`.trim()}),
    svg("circle", {cx, cy, r, fill: "var(--panel)", stroke: "var(--ink-soft)", "stroke-width": sc}),
    svg("path", {d: `M${cx} ${cy - 2.4 * sc}V${cy}H${cx + 1.6 * sc}`, fill: "none", stroke: "var(--ink-soft)",
      "stroke-width": sc, "stroke-linecap": "round"}));
}
