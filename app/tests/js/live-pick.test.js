"use strict";
// The live model popover on a session panel's header (#597), through the page scripts loaded as
// the browser loads them: what `session.setConfig` gets, and what the popover reads.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "../../src/hage/web/static");

const stub = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in t ? t[k] : (t[k] = stub())),
  apply: () => stub(), construct: () => stub(), set: (t, k, v) => ((t[k] = v), true)});

const NOW = Date.now() / 1000;
const CODEX = {agent: "codex", source: "codex model/list", refreshedAt: NOW - 600, refreshing: false, lastError: null,
  lastAttemptAt: NOW - 600, efforts: ["low", "medium", "high", "max"],
  models: [{id: "gpt-6", label: "GPT-6", default: true, efforts: ["low", "medium", "high"], defaultEffort: "medium"},
    {id: "gpt-6-astra", label: "GPT-6 Astra", default: false, efforts: ["medium", "high", "max"], defaultEffort: "high"}]};
const CLAUDE = {agent: "claude", source: null, refreshedAt: null, refreshing: false, lastError: null, lastAttemptAt: null,
  efforts: [], models: []};

const row = (over = {}) => ({sessionId: "s_live0001", agent: "codex", cwd: "/w", runsIn: "hage", drives: true,
  config: {model: "gpt-6", effort: "low"}, heldConfig: {}, ...over});

// The page over a daemon that answers `session.setConfig` with `status` and records every call.
function page({sessions = [row()], status = "applied", refuse = null, live = true} = {}) {
  const calls = [];
  const agents = {defaultAgent: "codex", agents: [
    {agent: "codex", create: true, models: true, setConfig: true},
    {agent: "claude", create: true, models: true, setConfig: true},
    {agent: "agy", create: true, models: true, setConfig: false}]};
  const answer = (method, params) => {
    if (method === "agent.list") return agents;
    if (method === "agent.models") return {codex: CODEX, claude: CLAUDE}[params.agent] || CLAUDE;
    if (method === "session.setConfig") {
      if (refuse) throw new Error(refuse);
      const was = sessions.find((s) => s.sessionId === params.sessionId).config;
      const config = {...was};
      for (const [k, v] of Object.entries(params.config)) if (v === null) delete config[k]; else config[k] = v;
      return {sessionId: params.sessionId, config, configAt: 100, status, held: status === "held" && live ? params.config : {}};
    }
    if (method === "session.list") return {sessions, tasks: [], herdr: true};
    if (method === "ask.pending") return {asks: []};
    return {};
  };
  const fetch = async (url, init) => {
    const {method, params} = JSON.parse(init.body || "{}");
    calls.push([method, params]);
    try {
      const result = answer(method, params);
      return {ok: true, json: async () => ({result})};
    } catch (e) {
      return {ok: false, status: 409, json: async () => ({error: "refused", message: e.message})};
    }
  };
  const ctx = {document: stub(), console, URLSearchParams, URL, innerWidth: 1200, innerHeight: 800, scrollX: 0, scrollY: 0,
    setTimeout: () => 0, setInterval: () => 0, clearTimeout() {}, clearInterval() {},
    requestAnimationFrame: () => 0, fetch, localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    location: stub(), navigator: stub(), matchMedia: () => stub(), getComputedStyle: () => stub(), addEventListener() {},
    EventSource: stub(), ResizeObserver: stub(), MutationObserver: stub(), IntersectionObserver: stub()};
  ctx.window = ctx.self = ctx;
  vm.createContext(ctx);
  const html = fs.readFileSync(path.join(STATIC, "fleet.html"), "utf8");
  for (const [, src] of html.matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, src), "utf8"), ctx, {filename: src});
  }
  const run = (code) => vm.runInContext(code, ctx);
  run(`fleet = {list: ${JSON.stringify({sessions, tasks: [], herdr: true})}, asks: {asks: []}}; ui.agents = ${JSON.stringify(agents)};`);
  const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };
  return {run, calls, settle, setRefuse: (message) => { refuse = message; }, json: (code) => JSON.parse(run(`JSON.stringify(${code})`))};
}

async function opened(p, id = "s_live0001") {
  p.run(`openLivePick(fleet.list.sessions.find((s) => s.sessionId === "${id}"), {clientX: 100, clientY: 100})`);
  await p.settle();
}

const sent = (p) => p.calls.filter(([m]) => m === "session.setConfig").map(([, params]) => params);

const TURN_HELD = "A turn runs: the change applies from the next turn.";

// The popover's root as a small DOM: a part keeps its parent, so the page can swap it in place.
class FakeNode {
  constructor(tag) { Object.assign(this, {tag, attrs: {}, dataset: {}, style: {}, kids: [], parent: null, textContent: ""}); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith("data-")) this.dataset[k.slice(5)] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener() {}
  descendants() { return this.kids.flatMap((k) => [k, ...k.descendants()]); }
  matches(sel) { return sel.startsWith(".") ? (this.attrs.class || "").split(" ").includes(sel.slice(1)) : this.attrs[sel.slice(1, -1)] !== undefined; }
  querySelectorAll(sel) { return this.descendants().filter((n) => n.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
  detach() { if (this.parent) this.parent.kids = this.parent.kids.filter((k) => k !== this); this.parent = null; return this; }
  append(...nodes) { for (const n of nodes) { n.detach(); n.parent = this; this.kids.push(n); } }
  replaceChildren(...nodes) { for (const k of this.kids) k.parent = null; this.kids = []; this.append(...nodes); }
  replaceWith(n) { const {parent} = this, at = parent.kids.indexOf(this); this.detach(); n.detach(); n.parent = parent; parent.kids.splice(at, 0, n); }
  after(n) { const {parent} = this, at = parent.kids.indexOf(this); n.detach(); n.parent = parent; parent.kids.splice(at + 1, 0, n); }
  remove() { this.detach(); }
  isEqualNode(o) { return this.outer() === o.outer(); }
  outer() { return `${this.tag}${JSON.stringify(this.attrs)}${this.textContent}(${this.kids.map((k) => k.outer()).join("")})`; }
}

// Points the page's #livepick at a FakeNode root; returns the root.
function popoverRoot(p) {
  p.run(FakeNode.toString());
  return p.run(`(() => { const root = new FakeNode("div");
    document.getElementById = (id) => (id === "livepick" ? root : null);
    document.createElement = (tag) => new FakeNode(tag);
    document.createTextNode = (text) => Object.assign(new FakeNode("#text"), {textContent: text});
    return root; })()`);
}

test("the popover starts from the stated config", async () => {
  const p = page();
  await opened(p);
  assert.deepEqual(p.json("ModelPick.config(catOf(livePick), pickOf(livePick))"), {model: "gpt-6", effort: "low"});
});

test("a model applies on select, with no Apply step", async () => {
  const p = page();
  await opened(p);
  p.run(`pickModel(livePick, "gpt-6-astra")`);
  await p.settle();
  assert.deepEqual(sent(p), [{sessionId: "s_live0001", config: {model: "gpt-6-astra", effort: null}}]);
});

test("an effort applies on select; Default sends null", async () => {
  const p = page();
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  p.run(`pickEffort(livePick, null)`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{effort: "high"}, {effort: null}]);
});

test("Agent default clears the model", async () => {
  const p = page();
  await opened(p);
  p.run(`pickModel(livePick, null)`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{model: null}]);
});

test("a typed id applies when it is committed, not while it is typed", async () => {
  const p = page();
  await opened(p);
  p.run(`typeModel(livePick, true); typeModel(livePick, true, "gpt-7-preview");`);
  await p.settle();
  assert.deepEqual(sent(p), []);
  p.run(`livePicked(livePick)`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{model: "gpt-7-preview"}]);
});

test("a stated model the catalog does not list stays the pick", async () => {
  const p = page({sessions: [row({config: {model: "gpt-5-old"}})]});
  await opened(p);
  assert.equal(p.run("ModelPick.chosen(catOf(livePick), pickOf(livePick)).id"), "gpt-5-old");
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{effort: "high"}]);
});

test("a change held for the running turn reads as next turn, on the popover and the icon", async () => {
  const p = page({status: "held", sessions: [row({reported: {model: "gpt-6", effort: "low", at: 50}})]});
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.match(p.run("livePick.said.text"), /next turn/);
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · gpt-6 · low · next turn: high");
  assert.equal(p.run("liveLabel(livePick)"), "codex · gpt-6 · low · next turn: high");
});

test("the icon reads the reported model, and a change as applying until the agent reports it", async () => {
  const p = page({sessions: [row({reported: {model: "gpt-6-20261001", effort: "low", at: 50}})]});
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · gpt-6-20261001 · low");
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(p.run("fleet.list.sessions[0].configAt"), 100);
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · gpt-6-20261001 · low · applying: high");
  assert.equal(p.run("liveLabel(livePick)"), "codex · gpt-6-20261001 · low · applying: high");
});

test("before any report the icon reads the stated config", () => {
  const p = page();
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · gpt-6 · low");
});

test("a refusal shows on the popover and the pick goes back to the stated config", async () => {
  const p = page({refuse: "effort: session s_live0001 is running in a terminal: Take over or Fork into hage"});
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(p.run("livePick.said.kind"), "failed");
  assert.match(p.run("livePick.said.text"), /running in a terminal/);
  assert.equal(p.run("pickOf(livePick).effort"), "low");
});

test("a pane session gets a read-only popover: the reported model first, then the stated config, and no change is sent", async () => {
  const p = page({sessions: [row({runsIn: "pane", drives: false, reported: {model: "gpt-6-astra", effort: "high", at: null}})]});
  await opened(p);
  assert.equal(p.run("livePick.readOnly"), "Runs in a pane: change it there with /model");
  assert.deepEqual(p.json("liveRows(livePick)"), [["Reported", "gpt-6-astra · high"], ["Model", "gpt-6"], ["Effort", "low"]]);
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · gpt-6-astra · high");
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.deepEqual(sent(p), []);
});

test("a pane session the agent has not reported on yet says so", async () => {
  const p = page({sessions: [row({runsIn: "pane", drives: false})]});
  await opened(p);
  assert.deepEqual(p.json("liveRows(livePick)[0]"), ["Reported", null]);
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · not reported yet");
});

test("an agent with no live config change gets a read-only popover", async () => {
  const p = page({sessions: [row({agent: "agy", config: {model: "gemini-4-argon-high"}})]});
  await opened(p);
  assert.match(p.run("livePick.readOnly"), /agy/);
});

test("with no catalog read yet, every surface reads the short id, as before (#615)", async () => {
  const p = page({sessions: [row({config: {model: "gpt-6-astra"}, reported: {model: "gpt-6-astra", effort: "low", at: NOW - 10}})]});
  assert.deepEqual(p.json("extSessionForm(fleet.list.sessions[0]).model"),
    {model: "gpt-6-astra", effort: "low", mark: null, target: {}, label: "codex · gpt-6-astra · low", name: null});
  await opened(p);
  assert.equal(p.run("liveRows(livePick)[0][1]"), "gpt-6-astra · low · just now");
});

test("a model reads as the name its agent's catalog gives it: the head, the node's line, the popover's Reported row (#615)", async () => {
  const p = page({sessions: [row({config: {model: "gpt-6-astra"}, reported: {model: "gpt-6-astra", effort: "low", at: NOW - 10}})]});
  assert.equal(await p.run(`Catalogs.refresh(["codex"], rpc)`), true);
  assert.deepEqual(p.json("extSessionForm(fleet.list.sessions[0]).model"),
    {model: "gpt-6-astra", effort: "low", mark: null, target: {}, label: "codex · GPT-6 Astra · low", name: "GPT-6 Astra"});
  assert.equal(p.run("modelLabel(fleet.list.sessions[0])"), "codex · GPT-6 Astra · low");
  await opened(p);
  assert.equal(p.run("liveRows(livePick)[0][1]"), "GPT-6 Astra · low · just now");
  assert.equal(p.run("liveLabel(livePick)"), "codex · GPT-6 Astra · low");
});

test("the session form carries the running jobs and whether a real turn runs, as the Job glow reads them", () => {
  const running = {count: 1, newest: "just check", jobs: [{id: "4242", label: "just check", startedAt: 70, subagentLabel: null}]};
  const form = (over) => page({sessions: [row(over)]}).json("((f) => [f.jobs, f.realTurn])(extSessionForm(fleet.list.sessions[0]))");
  assert.deepEqual(form({turn: "idle", ext: {"background-jobs": {running}}}), [running, false]);
  assert.deepEqual(form({turn: "running"}), [null, true]);
});

test("card G's Full ≈ text takes the Description uncut by Text length", () => {
  const description = "a Description long enough to pass the Text length of 80 characters, so the core cuts it short";
  const p = page({sessions: [row({description})]});
  p.run(`settings.textLength = "80"; Ext.setting = () => false;`);
  assert.ok(p.json("extSessions()[0].line").endsWith("…"));
  p.run(`Ext.setting = (ext, key) => ext === "session-node" && key === "fullText";`);
  assert.equal(p.json("extSessions()[0].line"), description);
});

function recordDrawnElements(p) {
  p.run(`document.createElement = (tag) => ({tag, attrs: {}, kids: [], textContent: "", dataset: {}, style: {},
    setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {}, append(k) { this.kids.push(k); }});
    document.createTextNode = (text) => ({textContent: text, kids: []});`);
}

const chips = (p) => p.json(`(() => { const out = [];
  const walk = (n) => { if (n.tag === "button") out.push({text: n.textContent, on: n.attrs["aria-checked"] === "true",
    unlisted: (n.attrs.class || "").split(" ").includes("unlisted"), title: n.attrs.title ?? null}); (n.kids || []).forEach(walk); };
  walk(effortRow(livePick)); return out; })()`);

const hint = (p) => p.json(`(() => { const walk = (n) => (n.attrs?.class || "").includes("mp-ehint") ? n.textContent
  : (n.kids || []).map(walk).find(Boolean) || null; return walk(effortRow(livePick)); })()`);

test("a stated effort the catalog does not list is an extra chip, selected and marked; with none stated, no such chip (#615)", async () => {
  const p = page({sessions: [row({config: {model: "gpt-6", effort: "max"}})]});
  await opened(p);
  recordDrawnElements(p);
  assert.deepEqual(chips(p), [
    {text: "Default (medium)", on: false, unlisted: false, title: null},
    {text: "low", on: false, unlisted: false, title: null},
    {text: "medium", on: false, unlisted: false, title: null},
    {text: "high", on: false, unlisted: false, title: null},
    {text: "max", on: true, unlisted: true, title: "not in the catalog"}]);
  assert.equal(hint(p), "max is not in the catalog.");
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{effort: "high"}]);
  assert.deepEqual(chips(p).map((c) => [c.text, c.on, c.unlisted]),
    [["Default (medium)", false, false], ["low", false, false], ["medium", false, false], ["high", true, false]]);
  assert.equal(hint(p), null);
});

test("an open popover's head follows the session's row at each poll (#615)", async () => {
  const sessions = [row({config: {model: "gpt-6", effort: "max"}, configAt: 100})];
  const p = page({sessions});
  await opened(p);
  recordDrawnElements(p);
  assert.equal(p.run("liveLabel(livePick)"), "codex · gpt-6 · max");
  Object.assign(sessions[0], {config: {model: "gpt-6-astra", effort: "max"}, configAt: 200});
  await p.run("poll()");
  await p.settle();
  assert.equal(p.run("liveLabel(livePick)"), "codex · gpt-6-astra · max");
  assert.equal(p.run("liveHead(livePick).kids[0].kids.at(-1).textContent"), "codex · gpt-6-astra · max");
  assert.equal(p.run("pickOf(livePick).model"), "gpt-6-astra");
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{effort: "high"}]);
});

const statusLine = (root) => root.querySelector(".lp-said")?.textContent ?? null;

test("a held change that applies at the turn's end takes its status line off the open popover (#972)", async () => {
  const sessions = [row({configAt: 50})];
  const p = page({sessions, status: "held"});
  const root = popoverRoot(p);
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(statusLine(root), TURN_HELD);
  Object.assign(sessions[0], {config: {model: "gpt-6", effort: "high"}, heldConfig: {}, configAt: 200});
  await p.run("poll()");
  await p.settle();
  assert.equal(statusLine(root), null);
});

test("a change another client holds while the popover is open adds its status line (#972)", async () => {
  const sessions = [row({configAt: 50})];
  const p = page({sessions});
  const root = popoverRoot(p);
  await opened(p);
  assert.equal(statusLine(root), null);
  Object.assign(sessions[0], {heldConfig: {effort: "high"}, configAt: 200});
  await p.run("poll()");
  await p.settle();
  assert.equal(statusLine(root), TURN_HELD);
});

test("another client's hold replaces this client's earlier Applied. line (#972)", async () => {
  const sessions = [row({configAt: 50})];
  const p = page({sessions});
  const root = popoverRoot(p);
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(statusLine(root), "Applied.");
  Object.assign(sessions[0], {config: {model: "gpt-6", effort: "high"}, heldConfig: {effort: "max"}, configAt: 200});
  await p.run("poll()");
  await p.settle();
  assert.equal(statusLine(root), TURN_HELD);
});

test("a change saved for the session's next resume keeps its status line on the open popover (#972)", async () => {
  const sessions = [row({configAt: 100})];
  const p = page({sessions, status: "held", live: false});
  const root = popoverRoot(p);
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(statusLine(root), "Saved: it applies when the session resumes.");
  await p.run("poll()");
  await p.settle();
  assert.equal(statusLine(root), "Saved: it applies when the session resumes.");
});

test("another client's hold replaces an earlier Saved line with the turn line (#972)", async () => {
  const sessions = [row({configAt: 100})];
  const p = page({sessions, status: "held", live: false});
  const root = popoverRoot(p);
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(statusLine(root), "Saved: it applies when the session resumes.");
  Object.assign(sessions[0], {heldConfig: {effort: "max"}, configAt: 200});
  await p.run("poll()");
  await p.settle();
  assert.equal(statusLine(root), TURN_HELD);
});

test("a poll keeps this client's failed status line while the hold is unchanged (#972)", async () => {
  const sessions = [row({configAt: 50})];
  const p = page({sessions, status: "held"});
  const root = popoverRoot(p);
  await opened(p);
  p.run(`pickEffort(livePick, "high")`);
  await p.settle();
  assert.equal(statusLine(root), TURN_HELD);
  Object.assign(sessions[0], {heldConfig: {effort: "high"}, configAt: 100});
  p.setRefuse("effort: session s_live0001 is running in a terminal: Take over or Fork into hage");
  p.run(`pickEffort(livePick, "medium")`);
  await p.settle();
  assert.match(statusLine(root), /running in a terminal/);
  await p.run("poll()");
  await p.settle();
  assert.match(statusLine(root), /running in a terminal/);
});

test("a poll does not reset a change in flight or an id being typed (#615)", async () => {
  const sessions = [row({configAt: 100})];
  const p = page({sessions});
  await opened(p);
  p.run(`livePick.said = {kind: "applying", text: "applying…"}`);
  Object.assign(sessions[0], {config: {model: "gpt-6-astra"}, configAt: 200});
  await p.run("poll()");
  assert.equal(p.run("liveLabel(livePick)"), "codex · gpt-6 · low");
  p.run(`livePick.said = null; typeModel(livePick, true); typeModel(livePick, true, "gpt-7-preview")`);
  await p.run("poll()");
  assert.equal(p.run("liveLabel(livePick)"), "codex · gpt-6-astra");
  assert.equal(p.run("pickOf(livePick).typed"), "gpt-7-preview");
  Object.assign(sessions[0], {config: {model: "gpt-6-astra", effort: "high"}, configAt: 300});
  await p.run("poll()");
  p.run(`livePicked(livePick)`);
  await p.settle();
  assert.deepEqual(sent(p).map((x) => x.config), [{model: "gpt-7-preview"}]);
});

test("a spawn form draws no chip for an effort its list does not offer (#615)", async () => {
  const p = page();
  p.run(`openSpawn({kind: "fleet"})`);
  await p.settle();
  recordDrawnElements(p);
  p.run(`pickModel(spawning, "gpt-6"); pickOf(spawning).effort = "max"`);
  assert.deepEqual(p.json(`(() => { const out = []; const walk = (n) => { if (n.tag === "button") out.push(n.textContent);
    (n.kids || []).forEach(walk); }; walk(effortRow(spawning)); return out; })()`), ["Default (medium)", "low", "medium", "high"]);
});
