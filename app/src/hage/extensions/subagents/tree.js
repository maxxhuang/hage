// Which subagents the node edge shows, and in what shape: a copy of core's subagent-tree.js
// (#341). Core keeps its copy for the Tray marks and the legend until #343. Pure: rows in,
// choices and sizes out. Beads (a corner anchor) and the Tab sit on the node's border and take no height.

export const STATES = ["running", "failed", "stopped", "done", "ended"];
// Shape says how it ended; an outline says nothing recorded it. No mark is crimson: a subagent
// never needs a human, its session does, and says so itself.
const MARKS = {running: "dot", done: "dot", stopped: "square", failed: "cut", ended: "ring"};
export const RAIL_FOLD = 4;
// Unscaled heights: the rail's top gap, a rail pill and its gap, the "+N more" line.
export const RAIL_TOP = 6, PILL = 21, MORE_H = 16;

export const stateOf = (s) => (STATES.includes(s.state) ? s.state : "running");
export const mark = (state) => MARKS[state] || "dot";
const endOf = (s) => s.endedAt || s.lastAt || s.startedAt || 0;

// Recent keeps an ended subagent until the session's next turn starts; All keeps every one.
export function shown(row, mode) {
  const all = row.subagents || [];
  if (mode === "running") return all.filter((s) => stateOf(s) === "running");
  if (mode === "all") return all;
  if (mode !== "recent") return [];
  const turn = row.turnStartedAt;
  return all.filter((s) => stateOf(s) === "running" || !turn || endOf(s) >= turn);
}

export const chrono = (subs) => [...subs].sort((a, b) => (a.startedAt || 0) - (b.startedAt || 0));
// Running first, newest first; then the ended ones, the latest end first.
export const byNow = (subs) => [...subs].sort((a, b) =>
  ((stateOf(b) === "running") - (stateOf(a) === "running")) || (endOf(b) - endOf(a)));

// The seats of the corner beads: running ones in start order, then the ended ones, the latest end first.
// A running subagent never changes seat while it runs, so a press lands on the mark that was in view.
export const beadOrder = (subs) => {
  const running = subs.filter((s) => stateOf(s) === "running");
  return [...chrono(running), ...byNow(subs.filter((s) => stateOf(s) !== "running"))];
};

// #253: a subagent whose parent is not in the list stands at the top.
export function top(subs) {
  const ids = new Set(subs.map((s) => s.id));
  return subs.filter((s) => !s.parentId || !ids.has(s.parentId));
}
const kids = (sub, subs) => subs.filter((s) => s.parentId && s.parentId === sub.id && s !== sub);

// Each of `roots` in `order`, then its own subagents under it, one level deeper.
export function nested(subs, order = chrono, roots = top(subs)) {
  const out = [], seen = new Set();
  const walk = (list, level) => order(list).forEach((s) => {
    if (seen.has(s)) return;
    seen.add(s);
    out.push({sub: s, level});
    walk(kids(s, subs), level + 1);
  });
  walk(roots, 0);
  return out;
}
export const under = (sub, subs) => nested(subs, chrono, [sub]).length - 1;

export function counts(subs) {
  const n = {};
  for (const s of subs) n[stateOf(s)] = (n[stateOf(s)] || 0) + 1;
  return STATES.filter((k) => n[k]).map((k) => [k, n[k]]);
}
export const words = (subs) => counts(subs).map(([k, n]) => `${n} ${k}`).join(" · ");

// A fold that would hide only one pill shows it instead.
export function rail(subs) {
  const all = byNow(top(subs));
  if (all.length <= RAIL_FOLD + 1) return {rows: all, more: []};
  return {rows: all.slice(0, RAIL_FOLD), more: all.slice(RAIL_FOLD)};
}

// The space under the face, unscaled: only the Rail takes one.
export function room(style, subs) {
  if (!subs.length || style !== "rail") return 0;
  const {rows, more} = rail(subs);
  return RAIL_TOP + rows.length * PILL + (more.length ? MORE_H : 0);
}

