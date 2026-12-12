"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const Spots = require("../../src/hage/web/static/spots.js");

const sc = 1.1, sp = 1.2, PW = 270 * sc, PH = 40 * sc;
const geoAt = (sc, sp, sizes = new Map()) => {
  const PW = 270 * sc, PH = 40 * sc;
  return {sc, sp, PW, PH, inner: PW * 0.5 + PH, gapR: PH + 30 * sp,
    size: (x) => sizes.get(x.sessionId) || {w: PW, h: PH}, order: (a, b) => a.createdAt - b.createdAt};
};
const geo = geoAt(sc, sp);

let clock = 0;
const s = (id, more = {}) => ({sessionId: id, createdAt: ++clock, liveness: "alive", ...more});
const g = (key, rows) => ({key, rows});

// Every drawn node, absolute: {"hub:k": [x, y], id: [x, y]}.
function spots(hubs) {
  const out = {};
  for (const hb of hubs) {
    out["hub:" + hb.g.key] = [hb.at.x, hb.at.y];
    for (const p of hb.placed) out[p.it.sessionId] = [hb.at.x + p.x, hb.at.y + p.y];
  }
  return out;
}
const boxes = (hubs) => hubs.flatMap((hb) => [
  {k: "hub:" + hb.g.key, x: hb.at.x + hb.hub.x, y: hb.at.y + hb.hub.y, w: hb.hub.w, h: hb.hub.h},
  ...hb.placed.map((p) => ({k: p.it.sessionId, x: hb.at.x + p.x, y: hb.at.y + p.y, w: p.w, h: p.h}))]);
const overlaps = (hubs) => {
  const bs = boxes(hubs), out = [];
  for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
    const [a, b] = [bs[i], bs[j]];
    if (Math.abs(a.x - b.x) * 2 < a.w + b.w && Math.abs(a.y - b.y) * 2 < a.h + b.h) out.push([a.k, b.k]);
  }
  return out;
};
const sameFor = (before, after, keys) => keys.forEach((k) => assert.deepEqual(after[k], before[k], k));
const near = (a, b, k) => assert.ok(Math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-6, `${k}: ${a} vs ${b}`);

function fleet() {
  const a = [s("a1"), s("a2"), s("a3")], b = [s("b1"), s("b2")], u = [s("u1")];
  return {a, b, u, groups: () => [g("A", a), g("B", b), g("unassigned", u)]};
}

test("the first draw gives every node a spot, none overlapping, all saved", () => {
  const f = fleet(), store = Spots.load(null);
  const hubs = Spots.layout(store, f.groups(), geo);
  assert.deepEqual(Object.keys(spots(hubs)).sort(), ["a1", "a2", "a3", "b1", "b2", "hub:A", "hub:B", "hub:unassigned", "u1"]);
  assert.deepEqual(overlaps(hubs), []);
  assert.deepEqual(Object.keys(store.hubs).sort(), ["A", "B", "unassigned"]);
  assert.equal(Object.keys(store.plates).length, 6);
});

test("a reload draws the same field", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  const after = spots(Spots.layout(Spots.load(Spots.dump(store)), f.groups(), geo));
  assert.deepEqual(after, before);
});

test("a tier change moves nothing", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  f.a[0].liveness = "ended";
  f.b[1].attention = "blocked-on-you";
  f.a.reverse();
  assert.deepEqual(spots(Spots.layout(store, f.groups(), geo)), before);
});

test("a collapse or a Ledger task drag moves nothing", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  const [A, B, U] = f.groups();
  assert.deepEqual(spots(Spots.layout(store, [U, B, A], geo)), before);
});

test("a new session takes a free spot near its hub and moves no other node", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  f.b.push(s("b3"));
  const hubs = Spots.layout(store, f.groups(), geo);
  const after = spots(hubs);
  sameFor(before, after, Object.keys(before));
  assert.deepEqual(overlaps(hubs), []);
  const [hx, hy] = after["hub:B"], [x, y] = after.b3;
  assert.ok(Math.hypot(x - hx, y - hy) < geo.inner + 4 * geo.gapR, "near its own hub");
  assert.equal(store.plates.b3.hub, "B");
});

test("a session out of the window keeps its spot and comes back to it", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  const gone = f.a.splice(1, 1)[0];
  const during = spots(Spots.layout(store, f.groups(), geo));
  sameFor(before, during, Object.keys(during));
  Spots.prune(store, new Set(["a1", "a2", "a3", "b1", "b2", "u1"]), new Set(["A", "B"]));
  f.a.splice(1, 0, gone);
  assert.deepEqual(spots(Spots.layout(store, f.groups(), geo)), before);
});

test("a removed session or task loses its saved spot", () => {
  const f = fleet(), store = Spots.load(null);
  Spots.layout(store, f.groups(), geo);
  Spots.prune(store, new Set(["a1", "a2", "a3", "u1"]), new Set(["A"]));
  assert.deepEqual(Object.keys(store.plates).sort(), ["a1", "a2", "a3", "u1"]);
  assert.deepEqual(Object.keys(store.hubs).sort(), ["A", "unassigned"]);
});

test("a new task takes the free spot nearest the centre and moves no other node", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  const hubs = Spots.layout(store, [...f.groups(), g("C", [s("c1"), s("c2")])], geo);
  const after = spots(hubs);
  sameFor(before, after, Object.keys(before));
  assert.deepEqual(overlaps(hubs), []);
  assert.ok(store.hubs.C);
});

test("a session filed under another task takes a spot near its new hub", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  const moved = f.a.pop();
  f.b.push(moved);
  const after = spots(Spots.layout(store, f.groups(), geo));
  sameFor(before, after, Object.keys(before).filter((k) => k !== "a3"));
  assert.equal(store.plates.a3.hub, "B");
});

test("a drag moves only that node; a hub drag carries its plates", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  Spots.put(store, "a1", [Spots.get(store, "a1")[0] + 50, Spots.get(store, "a1")[1]]);
  const [hx, hy] = Spots.get(store, "hub:B");
  Spots.put(store, "hub:B", [hx + 500, hy - 300]);
  const after = spots(Spots.layout(store, f.groups(), geo));
  near(after.a1, [before.a1[0] + 50, before.a1[1]], "a1");
  for (const k of ["hub:B", "b1", "b2"]) near(after[k], [before[k][0] + 500, before[k][1] - 300], k);
  sameFor(before, after, ["hub:A", "a2", "a3", "hub:unassigned", "u1"]);
  assert.equal(store.plates.a1.hand, true);
});

test("a size or spacing change scales every spot from the centre", () => {
  const f = fleet(), store = Spots.load(null);
  Spots.rescale(store, sc, sp);
  const before = spots(Spots.layout(store, f.groups(), geo));
  Spots.rescale(store, 2 * sc, sp);
  Spots.rescale(store, 2 * sc, 1.5 * sp);
  const after = spots(Spots.layout(store, f.groups(), geoAt(2 * sc, 1.5 * sp)));
  for (const k of Object.keys(before)) near(after[k], [3 * before[k][0], 3 * before[k][1]], k);
});

test("reset this task re-places only that task", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  Spots.put(store, "hub:A", [2000, 2000]);
  Spots.resetTask(store, "A");
  const hubs = Spots.layout(store, f.groups(), geo);
  const after = spots(hubs);
  sameFor(before, after, ["hub:B", "b1", "b2", "hub:unassigned", "u1"]);
  assert.ok(Math.hypot(...after["hub:A"]) < 2000, "back near the centre");
  assert.deepEqual(overlaps(hubs), []);
});

test("reset positions packs the whole field afresh", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.layout(store, f.groups(), geo));
  Spots.put(store, "hub:A", [3000, 3000]);
  Spots.put(store, "b1", [900, 900]);
  Spots.resetAll(store);
  assert.deepEqual(spots(Spots.layout(store, f.groups(), geo)), before);
});

test("a plate that grows into another moves alone; one that grows into space stays", () => {
  const f = fleet(), store = Spots.load(null), sizes = new Map();
  const g0 = geoAt(sc, sp, sizes);
  const before = spots(Spots.settle(store, Spots.layout(store, f.groups(), g0), sc));
  sizes.set("a1", {w: PW, h: PH * 6});
  const after = spots(Spots.settle(store, Spots.layout(store, f.groups(), g0), sc));
  const movedKeys = Object.keys(before).filter((k) => String(before[k]) !== String(after[k]));
  assert.ok(movedKeys.every((k) => k === "a1"), `only a1 may move, moved: ${movedKeys}`);
  assert.deepEqual(spots(Spots.layout(store, f.groups(), g0)), after, "the nudge is saved");
});

test("an unreadable saved value starts an empty field", () => {
  for (const text of [null, "", "{", "[]", '{"hubs": 1}']) {
    const store = Spots.load(text);
    assert.deepEqual([store.hubs, store.plates], [{}, {}]);
  }
});

test("a restyle that grows every plate in a dense fleet re-places them until none overlaps", () => {
  const rows = Array.from({length: 40}, (_, i) => s(`d${i}`));
  const groups = () => [g("A", rows.slice(0, 25)), g("B", rows.slice(25))];
  const store = Spots.load(null), sizes = new Map();
  const g0 = geoAt(sc, 0.6, sizes);
  Spots.settle(store, Spots.layout(store, groups(), g0), sc);
  for (const x of rows) sizes.set(x.sessionId, {w: PW, h: PH * 3});
  assert.notDeepEqual(overlaps(Spots.layout(store, groups(), g0)), [], "the grown plates cover each other");
  const hubs = Spots.settle(store, Spots.layout(store, groups(), g0), sc, {all: true});
  assert.deepEqual(overlaps(hubs), []);
  assert.deepEqual(overlaps(Spots.layout(store, groups(), g0)), [], "the new spots are saved");
});

test("a restyle leaves a plate that covers nothing where it is", () => {
  const f = fleet(), store = Spots.load(null);
  const before = spots(Spots.settle(store, Spots.layout(store, f.groups(), geo), sc));
  const after = spots(Spots.settle(store, Spots.layout(store, f.groups(), geo), sc, {all: true}));
  assert.deepEqual(after, before);
});

test("a plate that grew while the page was closed (a ghost moved onto it) moves off the plate it covers on the next load (#668)", () => {
  const f = fleet(), store = Spots.load(null), sizes = new Map();
  const g0 = geoAt(sc, sp, sizes);
  Spots.settle(store, Spots.layout(store, f.groups(), g0), sc);
  const page = Spots.load(Spots.dump(store));
  sizes.set("a1", {w: PW, h: PH * 6});
  assert.notDeepEqual(overlaps(Spots.layout(page, f.groups(), g0)), [], "the grown plate covers another");
  assert.deepEqual(overlaps(Spots.settle(page, Spots.layout(page, f.groups(), g0), sc)), []);
});

test("a reload leaves a plate a person dragged over another where it is (#668)", () => {
  const f = fleet(), store = Spots.load(null);
  Spots.settle(store, Spots.layout(store, f.groups(), geo), sc);
  Spots.put(store, "a1", [store.plates.a2.x + 10, store.plates.a2.y + 10]);
  const page = Spots.load(Spots.dump(store));
  const before = spots(Spots.layout(page, f.groups(), geo));
  assert.deepEqual(spots(Spots.settle(page, Spots.layout(page, f.groups(), geo), sc)), before);
});

test("a node-size change leaves a plate a person dragged over another where it is (#668)", () => {
  const f = fleet(), store = Spots.load(null);
  Spots.rescale(store, sc, sp);
  Spots.settle(store, Spots.layout(store, f.groups(), geo), sc);
  Spots.put(store, "a1", [store.plates.a2.x + 10, store.plates.a2.y + 10]);
  const sc2 = 1.3, g2 = geoAt(sc2, sp);
  Spots.rescale(store, sc2, sp);
  const before = spots(Spots.layout(store, f.groups(), g2));
  assert.deepEqual(spots(Spots.settle(store, Spots.layout(store, f.groups(), g2), sc2)), before);
});

test("a store saved before sizes were kept leaves a dragged plate where it is and settles the rest (#668)", () => {
  const f = fleet(), store = Spots.load(null);
  Spots.settle(store, Spots.layout(store, f.groups(), geo), sc);
  Spots.put(store, "a1", [store.plates.a2.x + 10, store.plates.a2.y + 10]);
  Object.assign(store.plates.b1, {x: store.plates.b2.x + 10, y: store.plates.b2.y + 10});
  for (const p of Object.values(store.plates)) { delete p.w; delete p.h; }
  const page = Spots.load(Spots.dump(store));
  const before = spots(Spots.layout(page, f.groups(), geo));
  const after = spots(Spots.settle(page, Spots.layout(page, f.groups(), geo), sc));
  assert.deepEqual(after.a1, before.a1, "the dragged plate stays");
  assert.notDeepEqual([after.b1, after.b2], [before.b1, before.b2], "a placed plate that covers another moves");
});

test("a plate that grows in a crowded hub moves as far as it must to cover nothing (#668)", () => {
  const rows = Array.from({length: 40}, (_, i) => s(`c${i}`));
  const groups = () => [g("C", rows)];
  const store = Spots.load(null), sizes = new Map(), g0 = geoAt(sc, 0.6, sizes);
  Spots.settle(store, Spots.layout(store, groups(), g0), sc);
  sizes.set("c0", {w: PW * 2, h: PH * 14});
  assert.notDeepEqual(overlaps(Spots.layout(store, groups(), g0)), [], "the grown plate covers others");
  assert.deepEqual(overlaps(Spots.settle(store, Spots.layout(store, groups(), g0), sc)), []);
});

test("a drawn plate with no saved spot stays where it is", () => {
  const f = fleet(), store = Spots.load(null);
  const hubs = Spots.layout(store, f.groups(), geo);
  delete store.plates.a1;
  const before = spots(hubs);
  assert.deepEqual(spots(Spots.settle(store, hubs, sc)), before);
});
