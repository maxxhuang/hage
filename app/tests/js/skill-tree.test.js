"use strict";
// Which skill uses the node edge shows, and as what: rows in, groups and sizes out.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const TREE = path.join(__dirname, "../../src/hage/extensions/skills/tree.js");
const load = () => import(TREE);

const use = (short, at, more = {}) => ({name: short, short, origin: "model", at, turn: null, subagentId: null, subagentLabel: null, ...more});

test("Off shows no use; All shows every one", async () => {
  const T = await load();
  const row = {skills: [use("tdd", 10), use("loop", 20)], turnStartedAt: 15};
  assert.deepEqual(T.shown(row, "off"), []);
  assert.deepEqual(T.shown(row, "all").map((u) => u.short), ["tdd", "loop"]);
  assert.deepEqual(T.shown({}, "all"), []);
});

test("Recent keeps the uses at or after the newest turn's start", async () => {
  const T = await load();
  const skills = [use("old", 10), use("now", 60), use("later", 70), use("unknown", null)];
  assert.deepEqual(T.shown({skills, turnStartedAt: 50}, "recent").map((u) => u.short), ["now", "later"]);
});

test("Recent with no turn start keeps the uses of the turn of the last use", async () => {
  const T = await load();
  const skills = [use("a", 10, {turn: "t1"}), use("b", 20, {turn: "t2"}), use("c", 30, {turn: "t2"})];
  assert.deepEqual(T.shown({skills, turnStartedAt: null}, "recent").map((u) => u.short), ["b", "c"]);
  const bare = [use("a", 10), use("b", 20)];
  assert.deepEqual(T.shown({skills: bare, turnStartedAt: null}, "recent").map((u) => u.short), ["a", "b"]);
});

test("a skill is one group at its first use, with a count, its origins and the best name", async () => {
  const T = await load();
  const uses = [use("tdd", 30, {origin: "human"}), use("grilling", 10, {name: "mattpocock-skills:grilling"}),
    use("tdd", 40, {name: "mattpocock-skills:tdd", subagentId: "a1", subagentLabel: "Reviewer"}), use("loop", 20, {origin: "scheduled"})];
  const groups = T.group(uses);
  assert.deepEqual(groups.map((g) => [g.short, g.name, g.count, g.origins, g.inSub, g.first.at]), [
    ["grilling", "mattpocock-skills:grilling", 1, ["model"], false, 10],
    ["loop", "loop", 1, ["scheduled"], false, 20],
    ["tdd", "mattpocock-skills:tdd", 2, ["human", "model"], true, 30]]);
  assert.deepEqual(groups[2].uses.map((u) => u.at), [30, 40]);
});

test("a use with no time goes last; groups with the same name in another case are one", async () => {
  const T = await load();
  const groups = T.group([use("Old", null), use("tdd", 5), use("old", 9)]);
  assert.deepEqual(groups.map((g) => [g.short, g.count]), [["tdd", 1], ["old", 2]]);
});

test("the rail shows four groups, then a fold; a fold that hides one shows it", async () => {
  const T = await load();
  const some = (n) => T.group(Array.from({length: n}, (_, i) => use(`s${i}`, i)));
  assert.deepEqual(T.rail(some(5)).more, []);
  const six = T.rail(some(6));
  assert.deepEqual([six.rows.length, six.more.map((g) => g.short)], [4, ["s4", "s5"]]);
});

test("the card folds at six rows", async () => {
  const T = await load();
  const some = T.group(Array.from({length: 8}, (_, i) => use(`s${i}`, i)));
  assert.deepEqual([T.card(some).rows.length, T.card(some).more.length], [6, 2]);
  assert.deepEqual([T.card(some.slice(0, 7)).rows.length, T.card(some.slice(0, 7)).more.length], [7, 0]);
  assert.deepEqual(T.card(some, true), {rows: some, more: []});
});

test("the rail's room: width from its widest pill, height from its rows and fold", async () => {
  const T = await load();
  const groups = T.group(Array.from({length: 6}, (_, i) => use(`s${i}`, i)));
  assert.equal(T.railHeight(groups), T.RAIL_TOP + 4 * T.PILL + T.MORE_H);
  assert.equal(T.railHeight(groups.slice(0, 2)), T.RAIL_TOP + 2 * T.PILL);
  assert.equal(T.railHeight([]), 0);
  assert.equal(T.railWidth(0), T.PILL_MIN);
  assert.equal(T.railWidth(1000), T.PILL_MAX);
});

test("the words for a time: the clock today, with the day before today", async () => {
  const T = await load();
  const now = new Date(2026, 10, 5, 12, 0).getTime() / 1000;
  assert.equal(T.clock(new Date(2026, 10, 5, 9, 7).getTime() / 1000, now), "09:07");
  assert.equal(T.clock(new Date(2026, 10, 3, 18, 30).getTime() / 1000, now), "Nov 3 18:30");
  assert.equal(T.clock(null, now), "–");
});
