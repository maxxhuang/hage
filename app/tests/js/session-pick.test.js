"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const SessionPick = require("../../src/hage/web/static/session-pick.js");

const form = (over) => ({id: "s", drives: false, resumable: false, notResumableReason: null, ...over});

test("promptState: driven, can resume, live in a terminal (not now), and cannot be prompted with the reason", () => {
  assert.deepEqual(SessionPick.promptState(form({drives: true})),
    {state: "driven", can: true, now: true, label: "Driven", reason: null});
  assert.deepEqual(SessionPick.promptState(form({resumable: true})),
    {state: "resumable", can: true, now: true, label: "Can resume", reason: null});
  const terminal = SessionPick.promptState(form({notResumableReason: "runs in a terminal"}));
  assert.deepEqual([terminal.state, terminal.can, terminal.now], ["terminal", true, false]);
  assert.match(terminal.label, /terminal/);
  assert.deepEqual(SessionPick.promptState(form({notResumableReason: "has nothing to resume: claude saved no conversation"})),
    {state: "never", can: false, now: false, label: "Cannot be prompted", reason: "transcript gone"});
  assert.equal(SessionPick.promptState(form({notResumableReason: "has a missing directory: /x"})).reason, "has a missing directory: /x");
});

test("a driven session is promptable even when it has no saved conversation yet", () => {
  assert.equal(SessionPick.promptState(form({drives: true, resumable: false, notResumableReason: "has nothing to resume"})).state, "driven");
});
