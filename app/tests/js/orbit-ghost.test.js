"use strict";
// The Constellation in Orbit, drawn by the page scripts as the browser loads them: no orbiting
// child covers a ghost (#718).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "../../src/hage/web/static");

const stub = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in t ? t[k] : (t[k] = stub())),
  apply: () => stub(), construct: () => stub(), set: (t, k, v) => ((t[k] = v), true)});

// Draws `sessions` in one task, Orbit style, in a page that can draw again. Plates are 44 px high
// at scale 1 and 7 px a character wide: the drawing of a node is not under test. `read` returns
// every drawn node and ghost, by id, as its centre and size.
function page(sessions) {
  const ctx = {document: stub(), console, URLSearchParams, URL, innerWidth: 1200, innerHeight: 800, scrollX: 0, scrollY: 0,
    setTimeout: () => 0, setInterval: () => 0, clearTimeout() {}, clearInterval() {},
    requestAnimationFrame: () => 0, fetch: async () => ({ok: true, json: async () => ({result: {}})}),
    localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    location: stub(), navigator: stub(), matchMedia: () => stub(), getComputedStyle: () => stub(), addEventListener() {},
    EventSource: stub(), ResizeObserver: stub(), MutationObserver: stub(), IntersectionObserver: stub()};
  ctx.window = ctx.self = ctx;
  vm.createContext(ctx);
  const html = fs.readFileSync(path.join(STATIC, "fleet.html"), "utf8");
  for (const [, src] of html.matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, src), "utf8"), ctx, {filename: src});
  }
  const run = (code) => vm.runInContext(code, ctx);
  run(`Ext.measureNode = (f, c) => ({w: c.width, h: 44 * c.sc, room: 0, side: 0});`);
  run(`Ext.drawNode = () => document.createElement("g");`);
  run(`Ext.wires = () => [];`);
  run(`ruler.measureText = (t) => ({width: String(t).length * 7});`);
  run(`fleet = {list: ${JSON.stringify({sessions, tasks: [{taskId: "t1", name: "T1", roots: [], launchCwd: null}], herdr: true})}, asks: {asks: []}};`);
  run(`ui.agents = ${JSON.stringify({defaultAgent: "claude", agents: [{agent: "claude", create: true, models: true, setConfig: true}]})};`);
  // The page halves' boot is not under test; the first render waits for it (#799).
  run(`halvesReady = true; settings.lineage = "orbit"; render();`);
  const read = () => JSON.parse(run("JSON.stringify({nodes: [...nodeBoxes], ghosts: [...ghostBoxes]})"));
  return {read, run};
}

const overlaps = (a, b) => Math.abs(a.x - b.x) * 2 < a.w + b.w && Math.abs(a.y - b.y) * 2 < a.h + b.h;

const GONE = (id) => ({sessionId: id, name: id, description: null, agent: "claude", cwd: "/src"});
const plate = (sessionId, more = {}) => ({sessionId, taskId: "t1", liveness: "alive", agent: "claude", cwd: "/x", ...more});
const root = (id, gone) => plate(id, gone ? {parentId: gone, missingParent: GONE(gone)} : {});
const kid = (id, parentId) => plate(id, {parentId});

// Ten roots and children in one hub. Orbit puts r0k1 and r4k0 round their parents, and r4k0 lands
// on the ghost of r5, a forgotten parent that belongs to another root.
const SCENE = [root("r0", "gone0"), kid("r0k1", "r0"), root("r1"), root("r2", "gone2"), kid("r2k2", "r2"),
  root("r3", "gone3"), root("r4", "gone4"), kid("r4k0", "r4"), root("r5", "gone5"), kid("r5k1", "r5")]
  .map((x, i) => ({...x, createdAt: i + 1}));

const coveredGhosts = ({nodes, ghosts}) =>
  ghosts.flatMap(([ghost, gb]) => nodes.filter(([, nb]) => overlaps(gb, nb)).map(([id]) => `${id} on ${ghost}`));

test("no orbiting child covers a ghost, its own or another root's, in the Constellation (#718)", () => {
  const {nodes, ghosts} = page(SCENE).read();
  assert.ok(ghosts.length >= 3, "the scene draws its ghosts");
  assert.deepEqual(coveredGhosts({nodes, ghosts}), []);
});

test("a saved child spot over its root's ghost moves when the page draws again (#718)", () => {
  const p = page(SCENE);
  p.run("render();");
  // A child's spot and its root's ghost both move with the root: the offset between them holds.
  const {ghosts, nodes} = p.read();
  const [, ghost] = ghosts.find(([id]) => id === "gone4");
  const [, root] = nodes.find(([id]) => id === "r4");
  p.run(`ui.kidSpots.at.r4k0 = [${ghost.x - root.x}, ${ghost.y - root.y}]; render();`);
  assert.deepEqual(coveredGhosts(p.read()), []);
});
