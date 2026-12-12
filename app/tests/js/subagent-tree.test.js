"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const SubagentTree = require("../../src/hage/web/static/subagent-tree.js");

const {shown, counts, beads, rail, tray, room, mark} = SubagentTree;

const sub = (id, state, extra = {}) => ({id, state, startedAt: 100, ...extra});

test("Off shows no subagent; Running only the running ones", () => {
  const row = {subagents: [sub("a", "running"), sub("b", "done", {endedAt: 200})], turnStartedAt: 50};
  assert.deepEqual(shown(row, "off"), []);
  assert.deepEqual(shown(row, "running").map((s) => s.id), ["a"]);
});

test("Recent keeps an ended subagent until the session's next turn", () => {
  const subs = [sub("old", "done", {startedAt: 10, endedAt: 40}), sub("now", "failed", {startedAt: 60, endedAt: 70}),
    sub("bg", "running", {startedAt: 5})];
  assert.deepEqual(shown({subagents: subs, turnStartedAt: 50}, "recent").map((s) => s.id), ["now", "bg"]);
  assert.deepEqual(shown({subagents: subs, turnStartedAt: null}, "recent").map((s) => s.id), ["old", "now", "bg"]);
  // An ended one with no end time is judged by its last write, then its start.
  assert.deepEqual(shown({subagents: [sub("e", "ended", {startedAt: 10, lastAt: 55})], turnStartedAt: 50}, "recent").length, 1);
  assert.deepEqual(shown({subagents: [sub("e", "ended", {startedAt: 10})], turnStartedAt: 50}, "recent").length, 0);
});

test("All keeps every subagent, ended before the session's next turn too", () => {
  const subs = [sub("old", "done", {startedAt: 10, endedAt: 40}), sub("now", "failed", {startedAt: 60, endedAt: 70}),
    sub("bg", "running", {startedAt: 5})];
  assert.deepEqual(shown({subagents: subs, turnStartedAt: 50}, "all").map((s) => s.id), ["old", "now", "bg"]);
});

test("a row with no subagents field shows none", () => {
  assert.deepEqual(shown({}, "all"), []);
});

test("an unknown state counts as running, so nothing that may run is hidden", () => {
  assert.deepEqual(shown({subagents: [{id: "x", state: "pending"}]}, "running").map((s) => s.id), ["x"]);
});

test("counts are per state, running first, then failed, stopped, done, ended", () => {
  const subs = [sub("a", "done"), sub("b", "running"), sub("c", "done"), sub("d", "ended"), sub("e", "failed")];
  assert.deepEqual(counts(subs), [["running", 1], ["failed", 1], ["done", 2], ["ended", 1]]);
});

test("each state has its own mark, and none of them is crimson", () => {
  assert.deepEqual(["running", "done", "stopped", "failed", "ended"].map(mark),
    ["dot", "dot", "square", "cut", "ring"]);
});

test("beads go in start order up to the cap, then +N; the running ones always stay", () => {
  const subs = Array.from({length: 10}, (_, i) => sub(`s${i}`, i === 8 ? "running" : "done", {startedAt: i, endedAt: i + 0.5}));
  const {shown: seen, more} = beads(subs, 4);
  assert.equal(seen.length, 3);
  assert.ok(seen.some((s) => s.id === "s8"));
  assert.deepEqual(seen.map((s) => s.startedAt), [...seen.map((s) => s.startedAt)].sort((a, b) => a - b));
  assert.equal(more.length, 7);
  assert.deepEqual(beads(subs.slice(0, 4), 4), {shown: subs.slice(0, 4), more: []});
});

test("the rail shows four, running first, then +N more; five fit with no fold", () => {
  const subs = Array.from({length: 7}, (_, i) => sub(`s${i}`, i === 6 ? "running" : "done", {endedAt: 100 + i}));
  const r = rail(subs);
  assert.deepEqual(r.rows.map((s) => s.id), ["s6", "s5", "s4", "s3"]);
  assert.deepEqual(r.more.map((s) => s.id), ["s2", "s1", "s0"]);
  assert.deepEqual(rail(subs.slice(0, 5)).more, []);
});

test("a tray row shows up to five marks, running first, and how many more", () => {
  const subs = Array.from({length: 8}, (_, i) => sub(`s${i}`, i === 7 ? "running" : "done", {endedAt: i}));
  const t = tray(subs);
  assert.equal(t.shown.length, 5);
  assert.equal(t.shown[0].id, "s7");
  assert.equal(t.more, 3);
});

test("the room under a plate: none with no subagent, else as the style needs", () => {
  assert.equal(room("tab", []), 0);
  assert.equal(room("tab", [sub("a", "running")]), room("tab", Array(12).fill(sub("a", "done"))));
  assert.ok(room("beads", [sub("a", "done")]) > 0);
  const one = room("rail", [sub("a", "done")]), four = room("rail", Array(4).fill(sub("a", "done")));
  assert.ok(four > one);
  assert.ok(room("rail", Array(9).fill(sub("a", "done"))) > four, "the +N more row takes room");
  assert.equal(room("rail", Array(9).fill(sub("a", "done"))), room("rail", Array(30).fill(sub("a", "done"))));
});

// #253: a subagent's own subagents.
const kid = (id, parentId, start, state = "done") => sub(id, state, {parentId, startedAt: start, endedAt: start + 5});

test("a subagent's own subagents follow it, in start order, one level deeper", () => {
  const subs = [kid("b", "a", 30), sub("c", "done", {startedAt: 20}), sub("a", "done", {startedAt: 10}),
    kid("a2", "a", 25), kid("deep", "a2", 40)];
  assert.deepEqual(SubagentTree.nested(subs).map(({sub: s, level}) => [s.id, level]),
    [["a", 0], ["a2", 1], ["deep", 2], ["b", 1], ["c", 0]]);
});

test("a subagent whose parent is not in the list stands at the top", () => {
  assert.deepEqual(SubagentTree.top([kid("x", "gone", 10)]).map((s) => s.id), ["x"]);
  assert.deepEqual(SubagentTree.nested([kid("x", "gone", 10)]).map(({level}) => level), [0]);
});

test("the plate's marks count only the top subagents; each says how many are under it", () => {
  const subs = [sub("a", "done", {startedAt: 10}), kid("a1", "a", 11), kid("a2", "a", 12), kid("a3", "a1", 13)];
  assert.deepEqual(counts(SubagentTree.top(subs)), [["done", 1]]);
  assert.equal(SubagentTree.under(subs[0], subs), 3);
  assert.equal(SubagentTree.under(subs[1], subs), 1);
  assert.equal(room("tab", subs), room("tab", [subs[0]]));
  assert.deepEqual(rail(subs).rows.map((s) => s.id), ["a"]);
  assert.deepEqual(beads(subs, 6).shown.map((s) => s.id), ["a"]);
  assert.deepEqual(tray(subs).shown.map((s) => s.id), ["a"]);
});

