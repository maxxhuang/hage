"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
// The page scripts share one global scope, so a name one script drops can still be called by
// another. These tests load fleet.html's scripts together, as the browser does, and open the dialogs.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "../../src/hage/web/static");

// Any property, call or construction gives another stub, so load-time DOM work does not throw.
const stub = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in t ? t[k] : (t[k] = stub())),
  apply: () => stub(), construct: () => stub(), set: (t, k, v) => ((t[k] = v), true)});

const layer = () => ({hidden: true, kids: null, replaceChildren(...kids) { this.kids = kids.length ? kids : null; }});

function page() {
  const layers = {closer: layer(), namer: layer(), stopper: layer()};
  const listeners = {};
  const listen = (type, fn) => { (listeners[type] ||= []).push(fn); };
  const document = stub();
  document.getElementById = (id) => layers[id] || stub();
  document.addEventListener = listen;
  const Fn = function () { return stub(); };
  const ctx = {document, console, URLSearchParams, URL, innerWidth: 1200, innerHeight: 800, scrollTo() {},
    setTimeout: () => 0, setInterval: () => 0, clearTimeout() {}, clearInterval() {}, requestAnimationFrame: () => 0,
    fetch: () => new Promise(() => {}), localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    location: stub(), navigator: stub(), matchMedia: () => stub(), getComputedStyle: () => stub(),
    addEventListener: listen,
    EventSource: Fn, ResizeObserver: Fn, MutationObserver: Fn, IntersectionObserver: Fn};
  ctx.window = ctx.self = ctx;
  vm.createContext(ctx);
  const html = fs.readFileSync(path.join(STATIC, "fleet.html"), "utf8");
  for (const [, src] of html.matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, src), "utf8"), ctx, {filename: src});
  }
  return {layers, ctx, listeners, run: (code) => vm.runInContext(code, ctx)};
}

const session = {sessionId: "s_abcdef1234", agent: "claude", drives: true, runsIn: "hage", cwd: "/tmp/w",
  liveness: "alive", description: "fix the ledger sort"};

function withSession() {
  const p = page();
  p.run(`fleet = {list: {sessions: [${JSON.stringify(session)}], tasks: []}, asks: {asks: []}};`);
  return p;
}

test("the Close session dialog draws its box, not only the scrim", () => {
  const p = withSession();
  p.run(`openClose(lin().byId.get("${session.sessionId}"))`);
  assert.equal(p.layers.closer.hidden, false);
  assert.equal(p.layers.closer.kids?.length, 1);
});

test("the Stop dialog draws its box, not only the scrim", () => {
  const p = withSession();
  p.run(`openStop(rowOf("${session.sessionId}"))`);
  assert.equal(p.layers.stopper.hidden, false);
  assert.equal(p.layers.stopper.kids?.length, 1);
});

test("the Name dialog draws its box, not only the scrim", () => {
  const p = withSession();
  p.run(`openNaming(lin().byId.get("${session.sessionId}"))`);
  assert.equal(p.layers.namer.hidden, false);
  assert.equal(p.layers.namer.kids?.length, 1);
});

// The DOM that the page's builders and Keep.place use: child nodes, moves, attributes and equality.
function domNode(node) {
  const detach = () => {
    if (!node.parentNode) return;
    node.parentNode.childNodes.splice(node.parentNode.childNodes.indexOf(node), 1);
    node.parentNode = null;
  };
  return Object.assign(node, {parentNode: null, remove: detach,
    insertBefore(kid, ref) {
      kid.remove();
      kid.parentNode = node;
      const at = ref ? node.childNodes.indexOf(ref) : -1;
      node.childNodes.splice(at < 0 ? node.childNodes.length : at, 0, kid);
    }});
}

function domPage() {
  const p = withSession();
  const document = p.ctx.document;
  document.createElement = (tag) => domNode({tag, attrs: {}, childNodes: [], listeners: {}, style: {}, dataset: {},
    get children() { return this.childNodes; },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    removeAttribute(key) { delete this.attrs[key]; },
    addEventListener(name, fn) { this.listeners[name] = fn; },
    append(...kids) { for (const kid of kids) this.insertBefore(kid, null); },
    isEqualNode(o) {
      if (!o || o.tag !== this.tag || o.textContent !== this.textContent) return false;
      const keys = Object.keys(this.attrs);
      return keys.length === Object.keys(o.attrs).length && keys.every((k) => this.attrs[k] === o.attrs[k])
        && this.childNodes.length === o.childNodes.length && this.childNodes.every((k, i) => k.isEqualNode(o.childNodes[i]));
    }});
  document.createTextNode = (text) => domNode({textContent: text, isEqualNode: (o) => o?.tag === undefined && o?.textContent === text});
  return p;
}

// The Needs you and header tests: a × and a status press are read when pressed; a kept header keeps its buttons.
test("a kept × dismisses the item the list holds when it is pressed", () => {
  const p = domPage();
  const posted = [];
  p.ctx.fetch = (_url, options) => { posted.push(JSON.parse(options.body)); return new Promise(() => {}); };
  p.run(`shownNeeds = [{key: "k1", kind: "problem", dismissible: true, fingerprint: "drawn"}]`);
  const x = p.run(`closeX(shownNeeds[0])`);
  p.run(`shownNeeds = [{key: "k1", kind: "problem", dismissible: true, fingerprint: "now"}]`);
  x.listeners.click({stopPropagation() {}});
  assert.deepEqual(posted, [{dismiss: {k1: "now"}}]);
});

test("a kept × does nothing when its item has gone", () => {
  const p = domPage();
  const posted = [];
  p.ctx.fetch = (_url, options) => { posted.push(JSON.parse(options.body)); return new Promise(() => {}); };
  p.run(`shownNeeds = [{key: "k1", kind: "problem", dismissible: true, fingerprint: "drawn"}]`);
  const x = p.run(`closeX(shownNeeds[0])`);
  p.run(`shownNeeds = []`);
  x.listeners.click({stopPropagation() {}});
  assert.deepEqual(posted, []);
});

test("a kept extension status button calls the press its extension has now", () => {
  const p = domPage();
  p.run(`Ext.headerStatus = () => [{ext: "desk", key: "open", text: "Desk", press: () => calls.push("drawn")}]; var calls = [];`);
  const head = p.run("extHeader()");
  const button = head.childNodes[0];
  p.run(`Ext.headerStatus = () => [{ext: "desk", key: "open", text: "Desk", press: () => calls.push("now")}]`);
  button.listeners.click({stopPropagation() {}, currentTarget: button});
  assert.equal(p.run("calls").join(), "now");
});

test("a redraw of an unchanged header keeps its Settings button", () => {
  const p = domPage();
  const draw = () => p.run("chrome([], [], controls([], []), [])");
  const settingsOf = (top) => top.childNodes.find((n) => n.attrs.class === "ctl").childNodes[0];
  const first = settingsOf(draw());
  const again = draw();
  assert.equal(settingsOf(again), first);
  assert.equal(first.textContent, "Settings");
});

function settingsPage() {
  const p = domPage();
  p.requests = [];
  p.ctx.fetch = (_url, options) => new Promise((resolve, reject) => {
    const method = JSON.parse(options.body).method;
    // The board's own reads (opening Settings polls every row) stay pending: these tests count Settings reads.
    if (method === "session.list" || method === "ask.pending") return;
    p.requests.push({method, resolve: (value) => resolve({ok: true, json: async () => ({result: value})}), reject});
  });
  p.run(`agentsPending = null; settingsPending = null; render = () => { globalThis.drawn = {controls: controls([], []), panel: settingsStrip()}; }; render();`);
  p.nodes = () => {
    const walk = (node) => node ? [node, ...(node.children || []).flatMap(walk)] : [];
    return walk(p.ctx.drawn.controls).concat(walk(p.ctx.drawn.panel));
  };
  p.click = (text) => p.nodes().find((n) => n.textContent === text).listeners.click();
  p.button = () => p.nodes().find((n) => n.textContent === "Settings");
  p.flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
  return p;
}

test("Settings opens and closes while reads are pending, and shares them on reopen", async () => {
  const p = settingsPage();
  p.click("Settings");
  assert.equal(p.button().attrs["aria-expanded"], "true");
  assert.ok(p.ctx.drawn.panel);
  assert.deepEqual(p.requests.map((r) => r.method), ["settings.get", "agent.list"]);
  p.click("Settings");
  assert.equal(p.button().attrs["aria-expanded"], "false");
  assert.equal(p.ctx.drawn.panel, null);
  p.click("Settings");
  assert.equal(p.requests.length, 2);
  p.click("Settings");
  p.requests[0].resolve({extensions: {}});
  p.requests[1].resolve({agents: [], defaultAgent: ""});
  await p.flush();
  assert.equal(p.button().attrs["aria-expanded"], "false");
  assert.equal(p.ctx.drawn.panel, null);
});

// On a scrolled page the browser's scroll anchoring puts the panel above the window (a long
// Lanes, Ledger or Artifacts view); only a real browser shows that, so this checks the scroll.
test("opening Settings goes to the top of the page, where its panel draws", () => {
  const p = settingsPage();
  const moves = [];
  p.ctx.scrollTo = (x, y) => moves.push([x, y]);
  p.click("Settings");
  assert.deepEqual(moves, [[0, 0]]);
  p.click("Settings");
  assert.deepEqual(moves, [[0, 0]], "closing leaves the page where it is");
});

test("Settings retries failed reads and hides unknown extension values", async () => {
  const p = settingsPage();
  p.run(`Ext.rows().push({id: "demo", settings: [{key: "enabled", kind: "switch", default: false}]}); Ext.settingTabs = () => [{id: "ext:demo", name: "Demo", says: "", agentRows: [], rows: [{ext: "demo", decl: {key: "enabled", label: "Demo switch", kind: "switch", says: ""}, value: Ext.setting("demo", "enabled")}]}]; ui.settingsTab = "ext:demo";`);
  p.click("Settings");
  assert.equal(p.nodes().some((n) => n.textContent === "Off"), false);
  p.requests.forEach((r) => r.reject(new Error("offline")));
  await p.flush();
  assert.ok(p.nodes().some((n) => /unavailable/i.test(n.textContent || "")));
  p.click("Settings");
  p.click("Settings");
  assert.equal(p.requests.length, 4);
  p.requests[2].resolve({extensions: {demo: {enabled: true}}});
  p.requests[3].resolve({agents: [], defaultAgent: ""});
  await p.flush();
  const assertEnabled = () => {
    assert.equal(p.nodes().find((n) => n.textContent === "On").attrs["aria-pressed"], "true");
    assert.equal(p.nodes().find((n) => n.textContent === "Off").attrs["aria-pressed"], "false");
  };
  assertEnabled();
  p.click("Settings");
  p.click("Settings");
  assertEnabled();
  p.requests[4].reject(new Error("offline"));
  p.requests[5].resolve({agents: [], defaultAgent: ""});
  await p.flush();
  assertEnabled();
});

test("Settings shares a startup settings read", async () => {
  const p = settingsPage();
  p.run("refreshAskTools(); refreshAgents()");
  p.click("Settings");
  assert.deepEqual(p.requests.map((r) => r.method), ["settings.get", "agent.list"]);
});

// Fires a DOM event at every page listener of that type, as a press would reach them.
const fire = (p, type, e = {}) => { for (const fn of p.listeners[type] || []) fn({target: {}, pointerId: 1, ...e}); };
const countRenders = (p) => p.run("__renders = 0; const __render = render; render = () => { __renders++; __render(); }; __renders");
const flush = (queued) => { while (queued.length) queued.shift()(); };

function pressPage() {
  const p = page();
  const queued = [];
  p.ctx.setTimeout = (fn) => { queued.push(fn); return 1; };
  p.ctx.document.documentElement = {dataset: {}, style: {setProperty() {}}};
  p.ctx.document.activeElement = null;
  return {p, queued};
}

test("a redraw during a press does not run until after the click, so Settings stays under the pointer", () => {
  const {p, queued} = pressPage();
  fire(p, "pointerdown");
  p.run("render()");
  assert.equal(Object.keys(p.ctx.document.documentElement.dataset).length, 0, "a poll during the press rebuilds nothing");
  assert.equal(p.run("ui.renderWaiting"), true);
  fire(p, "pointerup");
  assert.equal(Object.keys(p.ctx.document.documentElement.dataset).length, 0, "the redraw waits until the click, which follows pointerup");
  assert.equal(queued.length, 1);
  flush(queued);
  assert.ok(Object.keys(p.ctx.document.documentElement.dataset).length > 0, "the held redraw runs once the press is over");
});

test("the redraws that came during a press run once after the release", () => {
  const {p, queued} = pressPage();
  countRenders(p);
  fire(p, "pointerdown");
  p.run("render(); render(); render()");
  assert.equal(p.run("__renders"), 3, "each poll asks, and each is held");
  fire(p, "pointerup");
  flush(queued);
  assert.equal(p.run("__renders"), 4, "one redraw after the release, not one per held poll");
});

test("a press ends its hold when it is cancelled", () => {
  const {p, queued} = pressPage();
  fire(p, "pointerdown");
  p.run("render()");
  fire(p, "pointercancel");
  flush(queued);
  assert.equal(p.run("ui.renderWaiting"), false, "the held redraw ran");
});

test("a press ends its hold when the window loses focus", () => {
  const {p} = pressPage();
  fire(p, "pointerdown");
  p.run("render()");
  assert.equal(p.run("ui.renderWaiting"), true);
  fire(p, "blur");
  assert.equal(p.run("ui.renderWaiting"), false);
});

test("a press ends its hold when the page becomes hidden, and not when it becomes shown", () => {
  const {p} = pressPage();
  fire(p, "pointerdown");
  p.run("render()");
  p.ctx.document.hidden = false;
  fire(p, "visibilitychange");
  assert.equal(p.run("ui.renderWaiting"), true, "a visible page keeps the press");
  p.ctx.document.hidden = true;
  fire(p, "visibilitychange");
  assert.equal(p.run("ui.renderWaiting"), false);
});

test("two presses hold the redraw until both have ended", () => {
  const {p, queued} = pressPage();
  fire(p, "pointerdown", {pointerId: 1});
  fire(p, "pointerdown", {pointerId: 2});
  p.run("render()");
  fire(p, "pointerup", {pointerId: 1});
  flush(queued);
  assert.equal(p.run("ui.renderWaiting"), true, "the second press still holds");
  fire(p, "pointerup", {pointerId: 2});
  flush(queued);
  assert.equal(p.run("ui.renderWaiting"), false);
});

test("a press in a drive box is not held here, as the box keeps its own", () => {
  const {p, queued} = pressPage();
  fire(p, "pointerdown", {target: {closest: (sel) => (sel === ".drive" ? {} : null)}});
  p.run("render()");
  assert.equal(p.run("ui.renderWaiting"), false);
  assert.equal(queued.length, 0);
});

test("a press on a range input is not held here: its change renders on release", () => {
  const {p} = pressPage();
  fire(p, "pointerdown", {target: {closest: () => null, matches: (sel) => sel === "input[type=range]"}});
  p.run("render()");
  assert.equal(p.run("ui.renderWaiting"), false);
});

// A Constellation drag: one press on a node's group, then the pointer's events on the field.
function dragPage(captures = [], prevented = []) {
  const {p} = pressPage();
  const handlers = {};
  const field = {addEventListener: (type, fn) => { handlers[type] = fn; }, setPointerCapture: (id) => captures.push(id),
    getBoundingClientRect: () => ({left: 0, top: 0, width: 100, height: 100}),
    viewBox: {baseVal: {width: 100, height: 100}}, querySelector: () => null, querySelectorAll: () => []};
  const parent = {setAttribute() {}, closest: () => null, parentNode: {children: [], insertBefore() {}}};
  const g = {classList: {contains: () => false, add() {}}, dataset: {key: "s_a"}, closest: () => null, parentNode: parent};
  const target = {closest: (sel) => (sel === "g.drag" ? g : null)};
  p.run("Ext.edgePart = () => null; fleet = {list: {sessions: [], tasks: []}, asks: {asks: []}}");
  p.ctx.__field = field;
  p.ctx.CSS = {escape: (value) => value};
  p.run("wireField(__field)");
  handlers.pointerdown({target, pointerId: 1, clientX: 10, clientY: 10, preventDefault: () => prevented.push("pointerdown")});
  return {p, handlers, field};
}

test("a cancelled Constellation drag no longer holds later redraws", () => {
  const d = dragPage();
  d.p.run("render()");
  assert.equal(d.p.run("ui.renderWaiting"), true, "the drag holds the redraw");
  d.handlers.pointercancel({pointerId: 1});
  assert.equal(d.p.run("ui.dragging"), false);
  d.p.run("render()");
  assert.equal(d.p.run("ui.renderWaiting"), false, "the redraw after the cancel runs");
});

test("a Constellation drag whose pointer capture is lost no longer holds later redraws", () => {
  const d = dragPage();
  d.handlers.lostpointercapture({pointerId: 1});
  assert.equal(d.p.run("ui.dragging"), false);
  d.p.run("render()");
  assert.equal(d.p.run("ui.renderWaiting"), false);
});

test("a press on a Constellation plate takes no pointer capture until the drag moves, so its click lands on the plate", () => {
  const captures = [], prevented = [];
  const {p, handlers} = dragPage(captures, prevented);
  assert.deepEqual(captures, [], "no capture on the press");
  assert.deepEqual(prevented, [], "the press is not cancelled, so no click is lost");
  handlers.pointermove({clientX: 40, clientY: 10, pointerId: 1});
  assert.deepEqual(captures, [1], "a move takes the pointer");
  assert.equal(p.run("ui.dragging"), true);
});

test("a press on a Constellation plate does not select text while it is held", () => {
  const {handlers} = dragPage();
  const prevented = [];
  handlers.mousedown({preventDefault: () => prevented.push("mousedown")});
  assert.deepEqual(prevented, ["mousedown"]);
});

test("a Constellation drag released off the field ends, so later redraws run", () => {
  const d = dragPage();
  d.handlers.pointermove({clientX: 40, clientY: 10, pointerId: 1});
  fire(d.p, "pointerup", {pointerId: 1});
  assert.equal(d.p.run("ui.dragging"), false);
  d.p.run("render()");
  assert.equal(d.p.run("ui.renderWaiting"), false);
});

test("a Constellation hover reads the session's row at the time of the event, not the one from the draw that made the field", () => {
  const p = pressPage().p;
  const handlers = {};
  const field = {addEventListener: (type, fn) => { handlers[type] = fn; }, setPointerCapture() {}};
  p.ctx.__field = field;
  p.run(`fleet = {list: {sessions: [{sessionId: "s_a", liveness: "alive", description: "one"}], tasks: []}, asks: {asks: []}}`);
  p.run("wireField(__field)");
  p.run(`fleet = {list: {sessions: [{sessionId: "s_b", liveness: "alive", description: "two"}], tasks: []}, asks: {asks: []}}`);
  const g = {classList: {contains: () => false}, dataset: {key: "s_a"}, closest: () => null};
  handlers.pointermove({target: {closest: (sel) => (sel === "g.leafg" ? g : null)}, pointerId: 1, clientX: 10, clientY: 10});
  assert.notEqual(p.run("ui.preview"), "s_a", "s_a is gone from the fleet, so it is not previewed");
});

test("a redraw keeps a kid already in the page, so a kept view never leaves it", () => {
  const p = page();
  const Keep = p.run("Keep");
  const left = [];
  const node = (name) => ({name, parentNode: null, isEqualNode(o) { return o.name === this.name; }, remove() {
    left.push(name);
    this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1);
    this.parentNode = null;
  }});
  const parent = {childNodes: [], insertBefore(kid, ref) {
    if (kid.parentNode) kid.remove();
    kid.parentNode = this;
    this.childNodes.splice(ref ? this.childNodes.indexOf(ref) : this.childNodes.length, 0, kid);
  }};
  const view = node("view");
  Keep.place(parent, [node("trouble"), node("strip"), view]);
  left.length = 0;
  Keep.place(parent, [node("trouble2"), null, node("strip2"), node("settings"), view]);
  assert.deepEqual(parent.childNodes.map((n) => n.name), ["trouble2", "strip2", "settings", "view"]);
  assert.deepEqual(left, ["trouble", "strip"], "only the old kids leave; the kept view stays");
});

test("a panel button reads its session as the page holds it when pressed, not as the draw saw it", () => {
  const p = withSession();
  p.run(`const drawn = fleet.list.sessions[0]; fleet.list.sessions[0] = {...drawn, name: "renamed"}`);
  assert.equal(p.run(`rowNow(${JSON.stringify(session)}).name`), "renamed");
});

// A page whose timers run on a fake clock and whose reads answer after a delay per method.
function clockedPage(delays) {
  const p = page();
  p.ctx.document.hidden = false;
  let at = 0, seq = 0;
  const timers = new Map();
  p.ctx.setTimeout = (fn, ms = 0) => { timers.set(++seq, {fn, due: at + ms}); return seq; };
  p.ctx.clearTimeout = (id) => { timers.delete(id); };
  p.asks = [];
  p.reads = [];
  p.ctx.fetch = (_url, options) => new Promise((resolve) => {
    const {method} = JSON.parse(options.body);
    p.reads.push(method);
    const result = () => (method === "ask.pending" ? {asks: [...p.asks]} : {sessions: [], tasks: [], agents: []});
    // Each read answers with what the daemon holds when it starts, as the daemon reads it at once.
    const held = result();
    p.ctx.setTimeout(() => resolve({ok: true, json: async () => ({result: held})}), delays[method] ?? 0);
  });
  p.run("render = () => {};");
  const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
  p.advance = async (ms) => {
    const end = at + ms;
    for (;;) {
      const next = [...timers].filter(([, t]) => t.due <= end).sort((a, b) => a[1].due - b[1].due || a[0] - b[0])[0];
      if (!next) break;
      timers.delete(next[0]);
      at = next[1].due;
      next[1].fn();
      await flush();
    }
    at = end;
  };
  p.shownAsks = () => p.run("(fleet?.asks?.asks || []).map((a) => a.askId)");
  return p;
}

const ask = {askId: "a_1", sessionId: session.sessionId};

for (const [board, setup, open] of [["a board that reads every row", "ui.window = 'all';", ""],
  ["a windowed board that picks a session", "ui.window = 'week';", "ui.picked = 's_abcdef1234';"]]) {
  test(`${board} drops an answered ask within two polls while its full read is slow`, async () => {
    const p = clockedPage({"session.list": 8000, "ask.pending": 50});
    p.run(setup);
    p.asks = [ask];
    p.run("poll()");
    await p.advance(20000);
    p.run(open);
    await p.advance(1000);
    assert.deepEqual(p.shownAsks(), ["a_1"]);
    p.asks = [];
    await p.advance(4100);
    assert.deepEqual(p.shownAsks(), [], "the ask list must not wait for the slow full read");
  });
}

test("an ask list read before a newer one does not bring an answered ask back", async () => {
  const p = clockedPage({"session.list": 8000, "ask.pending": 50});
  p.run("ui.window = 'all';");
  p.asks = [ask];
  p.run("poll()");
  await p.advance(21000);
  p.asks = [];
  const seen = [];
  for (let t = 0; t < 12000; t += 100) {
    await p.advance(100);
    seen.push(p.shownAsks().length);
  }
  const gone = seen.indexOf(0);
  assert.ok(gone >= 0 && gone < 25, "the answered ask leaves within one ask poll");
  assert.deepEqual(seen.slice(gone).filter((n) => n), [], "the full read's older ask list must not replace a newer one");
});
