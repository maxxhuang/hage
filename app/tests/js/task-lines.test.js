"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const TaskLines = require("../../src/hage/web/static/task-lines.js");

const {colour, curve, TRUNK_BEND, TETHER_BEND} = TaskLines;

test("a task keeps one colour, from a hub key or its own id", () => {
  assert.equal(colour("t_alpha"), colour("t_alpha"));
  assert.equal(colour("hub:t_alpha"), colour("t_alpha"));
  assert.match(colour("t_alpha"), /^var\(--task-\d+\)$/);
});

test("Unassigned and a missing key are grey", () => {
  for (const key of ["unassigned", "hub:unassigned", "", null, undefined]) {
    assert.equal(colour(key), "var(--task-none)", String(key));
  }
});

test("tasks spread over the whole palette", () => {
  const seen = new Set(Array.from({length: 200}, (_, i) => colour(`t_${i}`)));
  assert.equal(seen.size, TaskLines.HUES);
});

test("a curve runs from its start to its end", () => {
  assert.match(curve(10, 20, 110, 20, 0.1), /^M10 20 Q[-\d.]+ [-\d.]+ 110 20$/);
});

test("a curve bends to the left of its way, by its share of the length", () => {
  const [, mx, my] = curve(0, 0, 100, 0, 0.1).match(/Q(\S+) (\S+)/).map(Number);
  assert.equal(mx, 50);
  assert.equal(my, 10);
  const [, nx, ny] = curve(0, 0, 0, 100, 0.1).match(/Q(\S+) (\S+)/).map(Number);
  assert.equal(nx, -10);
  assert.equal(ny, 50);
});

test("a line to the fleet bends less than a line to a session", () => {
  assert.ok(TRUNK_BEND > 0 && TRUNK_BEND < TETHER_BEND);
});
