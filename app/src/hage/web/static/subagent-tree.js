"use strict";
// Which subagents the fleet tree draws under a session, and in what shape (#225).
// Pure: rows in, choices and sizes out. subagent-nodes.js draws them.

const SubagentTree = (() => {
  const STATES = ["running", "failed", "stopped", "done", "ended"];
  // Shape says how it ended; an outline says nothing recorded it. No mark is crimson: a subagent
  // never needs a human, its session does, and says so itself.
  const MARKS = {running: "dot", done: "dot", stopped: "square", failed: "cut", ended: "ring"};
  const RAIL_FOLD = 4, TRAY_MARKS = 5;
  // Unscaled heights: the tab, the beads' half below the rim, a rail pill and its gap, the "+N more" line.
  const TAB_H = 20, BEAD_H = 7, RAIL_TOP = 6, PILL = 21, MORE_H = 16;

  const stateOf = (s) => (STATES.includes(s.state) ? s.state : "running");
  const mark = (state) => MARKS[state] || "dot";
  const endOf = (s) => s.endedAt || s.lastAt || s.startedAt || 0;

  // Recent keeps an ended subagent until the session's next turn starts; All keeps every one.
  function shown(row, mode) {
    const all = row.subagents || [];
    if (mode === "running") return all.filter((s) => stateOf(s) === "running");
    if (mode === "all") return all;
    if (mode !== "recent") return [];
    const turn = row.turnStartedAt;
    return all.filter((s) => stateOf(s) === "running" || !turn || endOf(s) >= turn);
  }

  const chrono = (subs) => [...subs].sort((a, b) => (a.startedAt || 0) - (b.startedAt || 0));
  // Running first, newest first; then the ended ones, the latest end first.
  const byNow = (subs) => [...subs].sort((a, b) =>
    ((stateOf(b) === "running") - (stateOf(a) === "running")) || (endOf(b) - endOf(a)));

  // #253: a subagent whose parent is not in the list stands at the top.
  function top(subs) {
    const ids = new Set(subs.map((s) => s.id));
    return subs.filter((s) => !s.parentId || !ids.has(s.parentId));
  }
  const kids = (sub, subs) => subs.filter((s) => s.parentId && s.parentId === sub.id && s !== sub);

  // Each of `roots` in `order`, then its own subagents under it, one level deeper.
  function nested(subs, order = chrono, roots = top(subs)) {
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
  const under = (sub, subs) => nested(subs, chrono, [sub]).length - 1;

  function counts(subs) {
    const n = {};
    for (const s of subs) n[stateOf(s)] = (n[stateOf(s)] || 0) + 1;
    return STATES.filter((k) => n[k]).map((k) => [k, n[k]]);
  }
  const words = (subs) => counts(subs).map(([k, n]) => `${n} ${k}`).join(" · ");

  // Up to `cap` beads, the "+N" taking the last seat when they do not all fit.
  function beads(all, cap) {
    const subs = top(all);
    if (subs.length <= cap) return {shown: chrono(subs), more: []};
    const keep = new Set(byNow(subs).slice(0, Math.max(1, cap - 1)));
    return {shown: chrono(subs).filter((s) => keep.has(s)), more: chrono(subs).filter((s) => !keep.has(s))};
  }

  // A fold that would hide only one pill shows it instead.
  function rail(subs) {
    const all = byNow(top(subs));
    if (all.length <= RAIL_FOLD + 1) return {rows: all, more: []};
    return {rows: all.slice(0, RAIL_FOLD), more: all.slice(RAIL_FOLD)};
  }

  function tray(subs) {
    const all = byNow(top(subs));
    return {shown: all.slice(0, TRAY_MARKS), more: Math.max(0, all.length - TRAY_MARKS)};
  }

  function room(style, subs) {
    if (!subs.length) return 0;
    if (style === "beads") return BEAD_H;
    if (style === "rail") {
      const {rows, more} = rail(subs);
      return RAIL_TOP + rows.length * PILL + (more.length ? MORE_H : 0);
    }
    return TAB_H;
  }

  return {STATES, RAIL_FOLD, TAB_H, PILL, RAIL_TOP, stateOf, mark, shown, chrono, byNow, counts, words,
    top, nested, under, beads, rail, tray, room};
})();

if (typeof module !== "undefined") module.exports = SubagentTree;
