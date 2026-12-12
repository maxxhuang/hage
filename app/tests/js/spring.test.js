"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");

globalThis.requestAnimationFrame = () => 1;
const Spring = require("../../src/hage/web/static/spring.js");

// Steps a spring by frames of 1/60 s until it rests; returns each value it took.
function run(sp, seconds = 3) {
  const seen = [];
  for (let t = 0; t < seconds && !Spring.resting(sp); t += 1 / 60) {
    Spring.step(sp, 1 / 60);
    seen.push(sp.value);
  }
  return seen;
}

const aimed = (from, to, opts) => {
  const sp = Spring.make(from, () => {});
  Object.assign(sp, {target: to, damping: 1, response: 0.4}, opts);
  return sp;
};

test("a critically damped spring reaches its target and does not pass it", () => {
  const sp = aimed(0, 1);
  const seen = run(sp);
  assert.ok(Spring.resting(sp));
  assert.ok(Math.max(...seen) <= 1.0005, `peaked at ${Math.max(...seen)}`);
  assert.ok(seen.length / 60 < 1, `took ${seen.length / 60} s`);
});

test("a damping ratio under 1 overshoots, then settles", () => {
  const sp = aimed(0, 1, {damping: 0.5});
  const seen = run(sp);
  assert.ok(Math.max(...seen) > 1.1);
  assert.ok(Spring.resting(sp));
});

test("a longer response settles later", () => {
  const quick = run(aimed(0, 100, {response: 0.25})).length;
  const slow = run(aimed(0, 100, {response: 0.6})).length;
  assert.ok(slow > quick, `${slow} frames against ${quick}`);
});

test("a new target keeps the value and the speed on screen", () => {
  const painted = [];
  const sp = Spring.make(0, (v) => painted.push(v));
  Spring.to(sp, 1);
  for (let i = 0; i < 6; i++) Spring.step(sp, 1 / 60);
  const {value, velocity} = sp;
  Spring.to(sp, 0, {damping: 0.8, response: 0.3});
  assert.equal(sp.value, value);
  assert.equal(sp.velocity, velocity);
  assert.ok(velocity > 0);
  Spring.step(sp, 1 / 60);
  assert.ok(sp.value > value, "it carries on the way it was going before it turns");
});

test("set jumps, stops the motion and paints the value", () => {
  const painted = [];
  const sp = Spring.make(0, (v) => painted.push(v));
  Spring.to(sp, 1);
  Spring.step(sp, 1 / 60);
  Spring.set(sp, 0.5);
  assert.deepEqual([sp.value, sp.target, sp.velocity], [0.5, 0.5, 0]);
  assert.equal(painted.at(-1), 0.5);
});

test("with reduced motion a spring lands at once and says it is done", () => {
  Spring.reduced.matches = true;
  try {
    const painted = [];
    let done = 0;
    const sp = Spring.make(0, (v) => painted.push(v));
    Spring.to(sp, 1, {onRest: () => done++});
    assert.deepEqual(painted, [1]);
    assert.equal(done, 1);
  } finally {
    Spring.reduced.matches = false;
  }
});

test("a release velocity carries into the motion", () => {
  const sp = Spring.make(0, () => {});
  Spring.to(sp, 0, {velocity: 500});
  assert.equal(sp.velocity, 500);
  Spring.step(sp, 1 / 60);
  assert.ok(sp.value > 0);
});

test("a slow frame moves the spring by the time it took; the first frame only paints", () => {
  let next = null;
  const raf = globalThis.requestAnimationFrame;
  globalThis.requestAnimationFrame = (cb) => { next = cb; return 1; };
  // A fresh copy: the earlier tests leave the shared loop marked as running.
  const path = require.resolve("../../src/hage/web/static/spring.js");
  delete require.cache[path];
  const Fresh = require(path);
  try {
    let done = false;
    const sp = Fresh.make(0, () => {});
    Fresh.to(sp, 1, {response: 0.3, onRest: () => { done = true; }});
    next(5000);
    assert.equal(sp.value, 0, "the work before the first frame does not count");
    next(5250);
    assert.ok(sp.value > 0.9, `one 250 ms frame reached only ${sp.value}`);
    for (let t = 5250; !done; ) next(t += 16);
  } finally {
    globalThis.requestAnimationFrame = raf;
  }
});
