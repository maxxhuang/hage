"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const Layouts = require("../../src/hage/web/static/layouts.js");

test("Three panes always docks the panel; Inset glass places it as the Panel setting says", () => {
  for (const placement of ["anchored", "docked", "floating"]) {
    assert.equal(Layouts.placement({layout: "glass", placement}), placement);
    assert.equal(Layouts.placement({layout: "panes", placement}), "docked");
  }
});

test("Focus + sheet always puts the panel in the sheet", () => {
  for (const placement of ["anchored", "docked", "floating"]) {
    assert.equal(Layouts.placement({layout: "focus", placement}), "sheet");
  }
});

test("a Conversation drag leaves the list 320 px beside the sidebar in Three panes, and 16 px above and below the panel", () => {
  assert.deepEqual(Layouts.convDragMax("panes", {w: 1440, h: 900}, 276), {w: 844, h: 868});
  assert.deepEqual(Layouts.convDragMax("glass", {w: 1440, h: 900}, 0), {w: 1408, h: 868});
});

test("a Conversation drag leaves the list 320 px beside the sidebar and the side column in Three panes", () => {
  assert.deepEqual(Layouts.convDragMax("panes", {w: 1440, h: 900}, 276, 490), {w: 354, h: 868});
  assert.deepEqual(Layouts.convDragMax("panes", {w: 1440, h: 900}, 276, 690), {w: 320, h: 868});
});

test("a Conversation drag in Three panes never goes below the panel's 320 px floor", () => {
  assert.deepEqual(Layouts.convDragMax("panes", {w: 1100, h: 900}, 276, 490), {w: 320, h: 868});
});

test("a Conversation drag keeps the panel left of the side column, except the sheet, which sits above it", () => {
  assert.deepEqual(Layouts.convDragMax("glass", {w: 1440, h: 900}, 0, 490), {w: 934, h: 868});
  assert.deepEqual(Layouts.convDragMax("focus", {w: 1440, h: 900}, 0, 490), {w: 1408, h: 868});
});

test("the field takes the height the window has left, and never less than 320 px", () => {
  assert.equal(Layouts.fieldHeight(900, 64, 40), 796);
  assert.equal(Layouts.fieldHeight(400, 64, 40), 320);
});
