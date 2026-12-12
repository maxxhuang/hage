"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const TaskPanel = require("../../src/hage/web/static/task-panel.js");

test("a task panel's key names its task, or the new task, and never a session id", () => {
  assert.equal(TaskPanel.key({mode: "task", taskId: "t_1"}), "task:t_1");
  assert.equal(TaskPanel.key({mode: "new"}), "task:new");
  assert.equal(TaskPanel.key(null), null);
});

test("a task panel shows where the session panel does", () => {
  for (const place of ["anchored", "floating", "docked", "sheet"]) {
    assert.equal(TaskPanel.place(place, false), place);
  }
  assert.equal(TaskPanel.place("docked", true), "docked");
});

test("anchored, a task opens in the place a view gives for it (the Ledger: under its header)", () => {
  assert.equal(TaskPanel.place("anchored", true), "inline");
});

test("a task the view gives no place for (new, folded, the Constellation) is anchored", () => {
  assert.equal(TaskPanel.place("anchored", false), "anchored");
});

test("a poll keeps the form, so what you type stays", () => {
  const shown = {key: "task:t_1", place: "anchored"};
  assert.equal(TaskPanel.stale(shown, {key: "task:t_1", place: "anchored", dirty: false}), false);
});

test("the form is built again for another task, another place, or after its own writes", () => {
  const shown = {key: "task:t_1", place: "anchored"};
  assert.equal(TaskPanel.stale(shown, {key: "task:t_2", place: "anchored", dirty: false}), true);
  assert.equal(TaskPanel.stale(shown, {key: "task:t_1", place: "docked", dirty: false}), true);
  assert.equal(TaskPanel.stale(shown, {key: "task:t_1", place: "anchored", dirty: true}), true);
  assert.equal(TaskPanel.stale({}, {key: "task:t_1", place: "anchored", dirty: false}), true);
});

test("the task fact says who placed the session, when it was not you", () => {
  assert.equal(TaskPanel.fact({task: "ship", taskId: "t_1", taskAssignedBy: "human"}), "ship");
  assert.equal(TaskPanel.fact({task: "ship", taskId: "t_1", taskAssignedBy: "rule"}),
    "ship · placed by a rule, not by you");
  assert.equal(TaskPanel.fact({task: "ship", taskId: "t_1", taskAssignedBy: "extension"}),
    "ship · placed by the extension that created it");
  assert.equal(TaskPanel.fact({task: null, taskId: null, taskAssignedBy: "human"}),
    "unassigned · kept out by hand, so no rule files it");
  assert.equal(TaskPanel.fact({task: null, taskId: null, taskAssignedBy: null}), "unassigned");
});

test("the archive press takes the task the panel shows at the press, not the one its form was built from", () => {
  const view = {mode: "task", taskId: "t_1", task: {archived: false}};
  const press = () => TaskPanel.archive(view);
  assert.deepEqual(press(), {task: "t_1", undo: false});
  view.task = {archived: true};
  assert.deepEqual(press(), {task: "t_1", undo: true});
});
