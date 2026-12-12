"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const {panTo, aim} = require("../../src/hage/web/static/node-flight.js");

const seen = {left: 0, top: 100, right: 800, bottom: 600};
const max = {left: 2000, top: 2000};

test("the field pans the plate's centre to the centre of what you can see", () => {
  const plate = {left: 1000, top: 900, width: 200, height: 40};
  assert.deepEqual(panTo({left: 300, top: 50}, plate, seen, max), {left: 300 + 1100 - 400, top: 50 + 920 - 350});
});

test("a pan never scrolls the field past its edges", () => {
  assert.deepEqual(panTo({left: 0, top: 0}, {left: 10, top: 110, width: 20, height: 20}, seen, max), {left: 0, top: 0});
  assert.deepEqual(panTo({left: 1990, top: 1990}, {left: 1500, top: 1500, width: 20, height: 20}, seen, max), {left: 2000, top: 2000});
});

test("a plate already in the centre does not move", () => {
  assert.deepEqual(panTo({left: 500, top: 500}, {left: 390, top: 340, width: 20, height: 20}, seen, max), {left: 500, top: 500});
});

// #628: a scroller as the page has them, and a plate whose place on screen follows every scroller
// that holds it. A scroller clamps its own scroll as a browser does.
function scroller(range, at = {left: 0, top: 0}) {
  const el = {clientWidth: 100, clientHeight: 100, scrollWidth: 100 + range.left, scrollHeight: 100 + range.top, _l: at.left, _t: at.top};
  Object.defineProperty(el, "scrollLeft", {get: () => el._l, set: (v) => { el._l = Math.max(0, Math.min(range.left, v)); }});
  Object.defineProperty(el, "scrollTop", {get: () => el._t, set: (v) => { el._t = Math.max(0, Math.min(range.top, v)); }});
  return el;
}
const plateIn = (scrollers, at, size = {width: 20, height: 20}) => ({getBoundingClientRect: () => ({
  left: at.left - scrollers.reduce((s, el) => s + el.scrollLeft, 0), top: at.top - scrollers.reduce((s, el) => s + el.scrollTop, 0), ...size})});

test("each scroller that holds the node centres it as far as it can, the inner one first", () => {
  const lanes = scroller({left: 1000, top: 0}), page = scroller({left: 0, top: 1000});
  const moves = aim(plateIn([lanes, page], {left: 900, top: 800}), [lanes, page], seen);
  assert.deepEqual(moves.map((m) => [m.from, m.to]), [[{left: 0, top: 0}, {left: 510, top: 0}], [{left: 0, top: 0}, {left: 0, top: 460}]]);
  assert.deepEqual([lanes.scrollLeft, lanes.scrollTop, page.scrollLeft, page.scrollTop], [0, 0, 0, 0], "aim moves nothing itself");
});

test("a scroller that cannot reach the centre clamps at its edge, and the next one takes the rest", () => {
  const lanes = scroller({left: 100, top: 0}), page = scroller({left: 0, top: 1000});
  const moves = aim(plateIn([lanes, page], {left: 900, top: 150}), [lanes, page], seen);
  assert.deepEqual(moves.map((m) => m.to), [{left: 100, top: 0}, {left: 0, top: 0}]);
});

test("a node already in the centre leaves every scroller where it is", () => {
  const field = scroller({left: 500, top: 500}, {left: 200, top: 200});
  const moves = aim(plateIn([field], {left: 590, top: 540}), [field], seen);
  assert.deepEqual(moves, [{el: field, from: {left: 200, top: 200}, to: {left: 200, top: 200}}]);
});
