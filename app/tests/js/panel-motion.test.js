"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const PanelMotion = require("../../src/hage/web/static/panel-motion.js");

const {pose} = PanelMotion;

test("shown in full, a panel has no transform of its own", () => {
  for (const placement of ["anchored", "floating", "docked", "inline"]) {
    assert.deepEqual(pose(placement, 1, {}), {transform: "", opacity: "", transformOrigin: ""}, placement);
  }
});

test("an anchored panel grows out of the side its pointer is on", () => {
  const at = {arrowX: "120px", arrowY: "40px"};
  assert.equal(pose("anchored", 0.5, {...at, side: "right"}).transformOrigin, "0 40px");
  assert.equal(pose("anchored", 0.5, {...at, side: "left"}).transformOrigin, "100% 40px");
  assert.equal(pose("anchored", 0.5, {...at, side: "below"}).transformOrigin, "120px 0");
  const half = pose("anchored", 0.5, {...at, side: "right"});
  assert.equal(half.transform, "scale(0.95)");
  assert.equal(half.opacity, "0.5");
});

test("a floating panel grows from its top edge", () => {
  assert.deepEqual(pose("floating", 0, {}), {transform: "scale(0.94)", opacity: "0", transformOrigin: "50% 0"});
});

test("a docked panel slides in from the right and stays opaque", () => {
  assert.deepEqual(pose("docked", 0.25, {}), {transform: "translateX(75%)", opacity: "", transformOrigin: ""});
});

test("the panel under a Ledger row eases down into place", () => {
  assert.deepEqual(pose("inline", 0, {}), {transform: "translateY(-8px)", opacity: "0", transformOrigin: ""});
});

test("a spring's overshoot never makes the panel more than opaque or less than clear", () => {
  assert.equal(pose("anchored", 1.04, {side: "right"}).opacity, "1");
  assert.equal(pose("anchored", -0.02, {side: "right"}).opacity, "0");
});

test("a panel opens with its spring; an anchored one springs again for each new session", () => {
  const {opens} = PanelMotion;
  assert.equal(opens({before: null, now: "a", placement: "docked"}), true);
  assert.equal(opens({before: "a", now: "b", placement: "anchored"}), true);
  assert.equal(opens({before: "a", now: "a", placement: "anchored"}), false);
  assert.equal(opens({before: "a", now: "b", placement: "floating"}), false);
  assert.equal(opens({before: "a", now: null, placement: "anchored"}), false);
});

test("an open Conversation stays in place for a new session: no second opening", () => {
  const {opens} = PanelMotion;
  for (const placement of ["anchored", "floating", "docked"]) {
    assert.equal(opens({before: "a", now: "b", placement, conversation: true}), false, placement);
  }
  assert.equal(opens({before: null, now: "b", placement: "anchored", conversation: true}), true);
});
