"use strict";
// A task's colour and the curved lines of the Constellation. Pure: keys and points in, strings out.

const TaskLines = (() => {
  // The palette is --task-0 … --task-7 in style.css, with a light and a dark value each.
  const HUES = 8;
  const TRUNK_BEND = 0.08, TETHER_BEND = 0.16;

  function colour(key) {
    key = (key || "").replace(/^hub:/, "");
    if (!key || key === "unassigned") return "var(--task-none)";
    let n = 0;
    for (const c of key) n = (n * 31 + c.charCodeAt(0)) >>> 0;
    return `var(--task-${n % HUES})`;
  }

  const r = (v) => Math.round(v * 10) / 10;
  // The control point sits off the midpoint, to the left of the way, by bend × the length.
  function curve(x1, y1, x2, y2, bend) {
    const mx = (x1 + x2) / 2 - (y2 - y1) * bend, my = (y1 + y2) / 2 + (x2 - x1) * bend;
    return `M${r(x1)} ${r(y1)} Q${r(mx)} ${r(my)} ${r(x2)} ${r(y2)}`;
  }

  return {HUES, TRUNK_BEND, TETHER_BEND, colour, curve};
})();

if (typeof module !== "undefined") module.exports = TaskLines;
