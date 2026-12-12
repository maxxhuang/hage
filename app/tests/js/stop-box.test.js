"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const StopBox = require("../../src/hage/web/static/stop-box.js");

const row = (id, over) => ({sessionId: id, agent: "claude", drives: false, pid: null, resumable: true,
  notResumableReason: null, interrupted: {at: 1, turnCut: false}, ...over});

test("a session that cannot be resumed is not part of Resume all, and its row says the daemon's reason", () => {
  const never = row("s_never", {resumable: false,
    notResumableReason: "has nothing to resume: claude saved no conversation"});
  const homeless = row("s_home", {resumable: false, notResumableReason: "has no directory on record"});
  assert.deepEqual(StopBox.toResume([row("s_a"), never, homeless]).map((x) => x.sessionId), ["s_a"]);
  assert.equal(StopBox.rowState(never, null), "has nothing to resume: claude saved no conversation");
  assert.equal(StopBox.rowState(homeless, null), "has no directory on record");
  assert.equal(StopBox.rowState(row("s_a"), null), null);
});

test("while Resume all runs, each row says where the run is", () => {
  const run = {rows: new Map([["s_a", "waiting"], ["s_b", "busy"], ["s_c", "done"], ["s_d", "failed"]])};
  assert.equal(StopBox.rowState(row("s_a"), run), "waits to resume");
  assert.equal(StopBox.rowState(row("s_b"), run), "resuming…");
  assert.equal(StopBox.rowState(row("s_c"), run), "resumed");
  assert.equal(StopBox.rowState(row("s_d"), run), "not resumed");
});

test("a failed resume's reason comes with the row, so it outlives the run and a reload", () => {
  const failed = row("s_a", {interrupted: {at: 1, turnCut: false,
    notResumed: "agent could not resume session x: Resource not found"}});
  assert.equal(StopBox.rowState(failed, null),
    "not resumed: agent could not resume session x: Resource not found");
});

test("a new run shows the run's state, not the old failure", () => {
  const failed = row("s_a", {interrupted: {at: 1, turnCut: false, notResumed: "boom"}});
  assert.equal(StopBox.rowState(failed, {rows: new Map([["s_a", "busy"]])}), "resuming…");
});
