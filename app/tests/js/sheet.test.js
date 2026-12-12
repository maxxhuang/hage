"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Sheet = require("../../src/hage/web/static/sheet.js");

const H = 800;

test("a stop is an offset down from full height", () => {
  assert.equal(Sheet.offsetOf("full", H), 0);
  assert.equal(Sheet.offsetOf("half", H), 360);
  assert.equal(Sheet.offsetOf("closed", H), H);
});

test("a slow release settles on the nearest stop", () => {
  assert.equal(Sheet.stopAfter(100, 0, H), "full");
  assert.equal(Sheet.stopAfter(300, 0, H), "half");
  assert.equal(Sheet.stopAfter(650, 0, H), "closed");
});

test("a flick is projected, so it can carry the sheet past the nearest stop", () => {
  assert.equal(Sheet.stopAfter(320, -1500, H), "full");
  assert.equal(Sheet.stopAfter(380, 1500, H), "closed");
  assert.equal(Sheet.stopAfter(50, 800, H), "half");
});

test("a flick's projection follows Apple's deceleration rate", () => {
  assert.equal(Sheet.project(0), 0);
  assert.ok(Math.abs(Sheet.project(1000) - 499) < 1e-9);
  assert.ok(Math.abs(Sheet.project(-1000) + 499) < 1e-9);
});

test("dragged below full height, the sheet follows the pointer 1:1", () => {
  assert.equal(Sheet.follow(360, 40, H), 400);
  assert.equal(Sheet.follow(360, -360, H), 0);
});

test("dragged above full height, the sheet gives less and less", () => {
  const a = Sheet.follow(0, -100, H), b = Sheet.follow(0, -400, H);
  assert.ok(a < 0 && a > -100);
  assert.ok(b < a && b - a > -300);
  assert.ok(Sheet.follow(0, -1e6, H) > -H);
});

test("the scrim is clear at half height and darkest at full height", () => {
  assert.equal(Sheet.shade(Sheet.offsetOf("half", H), H), 0);
  assert.equal(Sheet.shade(H, H), 0);
  assert.equal(Sheet.shade(0, H), 1);
  assert.equal(Sheet.shade(-30, H), 1);
  assert.equal(Sheet.shade(180, H), 0.5);
});

test("the release velocity is measured over the last 80 ms only", () => {
  const t = Sheet.tracker();
  assert.equal(t.velocity(0), 0);
  t.add(0, 500);
  t.add(400, 500);
  t.add(450, 480);
  t.add(500, 460);
  assert.equal(t.velocity(500), -400);
  assert.equal(t.velocity(700), 0);
});

test("a pointer that only rested gives no velocity", () => {
  const t = Sheet.tracker();
  t.add(0, 300);
  assert.equal(t.velocity(10), 0);
});
