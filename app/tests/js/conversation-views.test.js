"use strict";
// The views a browser tab reports (#744): the report goes out with no Toad font, and it never
// loads that font to measure the Toad screen.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "../../src/hage/web/static");

const stub = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in t ? t[k] : (t[k] = stub())),
  apply: () => stub(), construct: () => stub(), set: (t, k, v) => ((t[k] = v), true)});

// The page as the browser loads it, with the report timer (every 5 s) kept for the test to run.
function page({fontFace = undefined} = {}) {
  const posts = [], fonts = [], timers = [];
  const fetch = async (url, init) => {
    if (url === "/api/conversation/views") posts.push(JSON.parse(init.body));
    return {ok: true, status: 200, json: async () => ({result: {}})};
  };
  const ctx = {document: stub(), console, URLSearchParams, URL, innerWidth: 1200, innerHeight: 800, scrollX: 0, scrollY: 0,
    setTimeout: () => 0, setInterval: (fn, ms) => (ms === 5e3 && timers.push(fn), 0), clearTimeout() {}, clearInterval() {},
    requestAnimationFrame: () => 0, fetch, localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    location: stub(), navigator: stub(), matchMedia: () => stub(), getComputedStyle: () => stub(), addEventListener() {},
    EventSource: stub(), ResizeObserver: stub(), MutationObserver: stub(), IntersectionObserver: stub()};
  if (fontFace) ctx.FontFace = class { constructor(family, source) { fonts.push([family, source]); } load() { return Promise.resolve(); } };
  ctx.window = ctx.self = ctx;
  vm.createContext(ctx);
  const html = fs.readFileSync(path.join(STATIC, "fleet.html"), "utf8");
  for (const [, src] of html.matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, src), "utf8"), ctx, {filename: src});
  }
  const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };
  return {posts, fonts, timers, settle};
}

test("a browser without FontFace still sends its views report", async () => {
  const p = page();
  assert.equal(p.timers.length, 1);
  p.timers[0]();
  await p.settle();
  assert.equal(p.posts.length, 1);
  assert.deepEqual(p.posts[0].views, []);
});

test("the views report does not load the Toad font", async () => {
  const p = page({fontFace: true});
  p.timers[0]();
  await p.settle();
  assert.equal(p.posts.length, 1);
  assert.deepEqual(p.fonts, []);
});
