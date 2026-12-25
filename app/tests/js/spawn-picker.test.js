"use strict";
// The spawn form's model and effort picker (#594), through the page scripts loaded as the
// browser loads them: what `session.new` gets, and what the form keeps while it is open.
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

// The page over a daemon that answers agent.models from `catalogs` and records every call.
function page(catalogs = {codex: CODEX, claude: CLAUDE}, made = {}) {
  const calls = [];
  const timers = [];
  const agents = {defaultAgent: "codex", agents: [
    {agent: "codex", create: true, fork: true, pane: true, models: true},
    {agent: "claude", create: true, fork: true, pane: true, models: true}]};
  const answer = (method, params) => {
    if (method === "agent.list") return agents;
    if (method === "agent.models") return typeof catalogs[params.agent] === "function" ? catalogs[params.agent]() : catalogs[params.agent];
    if (method === "session.new") return {sessionId: "s_new1234567", runsIn: params.runsIn, start: null, prompted: false, ...made};
    if (method === "session.list") return {sessions: [], tasks: [], herdr: true};
    if (method === "ask.pending") return {asks: []};
    return {};
  };
  const fetch = async (url, init) => {
    const {method, params} = JSON.parse(init.body || "{}");
    calls.push([method, params]);
    return {ok: true, json: async () => ({result: answer(method, params)})};
  };
  const document = stub();
  const ctx = {document, console, URLSearchParams, URL, innerWidth: 1200, innerHeight: 800, scrollX: 0, scrollY: 0,
    setTimeout: (fn, ms) => (timers.push({fn, ms}), timers.length), setInterval: () => 0, clearTimeout() {}, clearInterval() {},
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
  run(`fleet = {list: {sessions: [], tasks: [], herdr: true}, asks: {asks: []}}; ui.agents = ${JSON.stringify(agents)};`);
  const settle = () => new Promise((r) => setImmediate(r));
  return {run, calls, timers, settle};
}

async function opened(p, runIn = "hage") {
  p.run(`openSpawn({kind: "fleet", runIn: "${runIn}"}); spawning.cwd = "/w";`);
  await p.settle();
}

const sent = (p) => p.calls.filter(([m]) => m === "session.new").map(([, params]) => params);

test("nothing picked: session.new gets no config", async () => {
  const p = page();
  await opened(p);
  await p.run("submitSpawn()");
  assert.equal("config" in sent(p)[0], false);
});

test("a picked model and effort go to session.new as config", async () => {
  const p = page();
  await opened(p);
  p.run(`pickModel(spawning, "gpt-6-astra"); pickEffort(spawning, "max");`);
  await p.run("submitSpawn()");
  assert.deepEqual(sent(p)[0].config, {model: "gpt-6-astra", effort: "max"});
});

test("a pane run passes the pick too", async () => {
  const p = page();
  await opened(p, "pane");
  p.run(`pickEffort(spawning, "high");`);
  await p.run("submitSpawn()").catch(() => {});
  assert.deepEqual([sent(p)[0].runsIn, sent(p)[0].config], ["pane", {effort: "high"}]);
});

test("a pane start's note goes into the notice", async () => {
  const p = page(undefined, {paneNote: "Herdr names no session"});
  await opened(p, "pane");
  await p.run("submitSpawn()");
  assert.match(p.run("ui.notice"), /in Herdr pane .*Herdr names no session/);
});

test("a typed id is sent as typed", async () => {
  const p = page();
  await opened(p);
  p.run(`typeModel(spawning, true); typeModel(spawning, true, "gpt-7-preview");`);
  await p.run("submitSpawn()");
  assert.deepEqual(sent(p)[0].config, {model: "gpt-7-preview"});
});

test("the pick is kept for each agent while the form is open; a new form starts clean", async () => {
  const p = page();
  await opened(p);
  p.run(`pickModel(spawning, "gpt-6-astra"); spawning.agent = "claude"; drawSpawn();`);
  await p.settle();
  assert.equal(p.run("JSON.stringify(pickConfig(spawning))"), "null");
  p.run(`spawning.agent = "codex"; drawSpawn();`);
  assert.equal(p.run("JSON.stringify(pickConfig(spawning))"), JSON.stringify({model: "gpt-6-astra"}));
  p.run("closeSpawn()");
  await opened(p);
  assert.equal(p.run("JSON.stringify(pickConfig(spawning))"), "null");
});

test("the agent button reads the pick", async () => {
  const p = page();
  await opened(p);
  p.run(`pickModel(spawning, "gpt-6-astra"); pickEffort(spawning, "max");`);
  assert.equal(p.run(`agentPickLabel(spawning, "codex")`), "codex · GPT-6 Astra · max");
  assert.equal(p.run(`agentPickLabel(spawning, "claude")`), "claude");
});

// #615: an option reads as the name the agent gives the model, in the sheet and in the chip
// alike, and never the id after it; a model the agent names with its own id keeps the id.
test("a model option reads as its name, else its id", async () => {
  const p = page({codex: {...CODEX, models: [...CODEX.models, {id: "openai/gpt-7", label: "openai/gpt-7", default: false, efforts: null, defaultEffort: null}]},
    claude: CLAUDE});
  await opened(p);
  const texts = () => p.run(`JSON.stringify(modelOptions(spawning, ModelPick.defaultOption(catOf(spawning), parentModel(spawning), spawning.view.live)).flat().filter(Boolean).map((o) => o.textContent))`);
  assert.equal(texts(), JSON.stringify(["Agent default (GPT-6)", "GPT-6", "GPT-6 Astra", "openai/gpt-7"]));
});

test("while the catalog refreshes, the form asks agent.models again about every 2 s until it stops", async () => {
  let n = 0;
  const p = page({codex: () => ({...CODEX, refreshing: ++n < 3}), claude: CLAUDE});
  await opened(p);
  for (let i = 0; i < 4; i++) {
    const next = p.timers.filter((t) => t.ms === 2000).shift();
    if (!next) break;
    p.timers.splice(p.timers.indexOf(next), 1);
    next.fn();
    await p.settle();
  }
  assert.equal(p.calls.filter(([m]) => m === "agent.models").length, 3);
  assert.equal(p.timers.some((t) => t.ms === 2000), false);
});

test("↻ asks for a refresh", async () => {
  const p = page();
  await opened(p);
  p.run(`refreshCatalog(spawning)`);
  await p.settle();
  assert.deepEqual(p.calls.filter(([m]) => m === "agent.models").at(-1)[1], {agent: "codex", refresh: true});
});

test("a fork's Default option names the parent's shown model, and sends nothing", async () => {
  const p = page();
  const parent = {sessionId: "s_parent0001", agent: "codex", cwd: "/w", runsIn: "hage", readable: true, liveness: "idle",
    config: {model: "gpt-6"}, reported: {model: "gpt-6-astra", effort: "high", at: 50}};
  p.run(`fleet = {list: ${JSON.stringify({sessions: [parent], tasks: [], herdr: true})}, asks: {asks: []}};`);
  p.run(`openSpawn({kind: "session", parentId: "s_parent0001", runIn: "hage"});`);
  await p.settle();
  assert.equal(p.run("spawning.start"), "fork");
  assert.equal(p.run("ModelPick.defaultOption(catOf(spawning), parentModel(spawning)).text"), "Default (parent: GPT-6 Astra)");
  await p.run("submitSpawn()");
  assert.equal("config" in sent(p)[0], false);
});

// Swaps the page's document.createElement for one that records attributes. The returned
// function puts the page's own back.
function recordingElements(p) {
  p.run(`globalThis.pageCreateElement = document.createElement;
    document.createElement = (tag) => ({tag, attrs: {}, append() {}, addEventListener() {}, setAttribute(k, v) { this.attrs[k] = v; }});`);
  return () => p.run("document.createElement = globalThis.pageCreateElement");
}

// A fork of a codex session whose shown model is GPT-6 Astra, with the spawn form open on it.
async function openForkOfGpt6Astra(p) {
  const parent = {sessionId: "s_parent0001", agent: "codex", cwd: "/w", runsIn: "hage", readable: true, liveness: "idle",
    config: {model: "gpt-6"}, reported: {model: "gpt-6-astra", effort: "high", at: 50}};
  p.run(`fleet = {list: ${JSON.stringify({sessions: [parent], tasks: [], herdr: true})}, asks: {asks: []}};`);
  p.run(`openSpawn({kind: "session", parentId: "s_parent0001", runIn: "hage"});`);
  await p.settle();
}

// An attribute the select does not carry reads as null, whether h() left it out or set it to null.
const selectTitle = (p) => p.run("modelSelect(spawning, 'pick mp-msel').attrs.title ?? null");

test("a fork's model select titles itself with the full Default text while Default is picked", async () => {
  const p = page();
  await openForkOfGpt6Astra(p);
  const restore = recordingElements(p);
  try {
    assert.equal(p.run("modelSelect(spawning, 'pick mp-msel').attrs.title"), "Agent default (parent's model: GPT-6 Astra)");
    p.run(`pickModel(spawning, "gpt-6");`);
    assert.equal(selectTitle(p), null);
  } finally {
    restore();
  }
});

test("a typed model id leaves the fork's model select without a title", async () => {
  const p = page();
  await openForkOfGpt6Astra(p);
  const restore = recordingElements(p);
  try {
    p.run(`typeModel(spawning, true); typeModel(spawning, true, "gpt-7-preview");`);
    assert.equal(p.run("ModelPick.chosen(catOf(spawning), pickOf(spawning)).typed"), true);
    assert.equal(selectTitle(p), null);
  } finally {
    restore();
  }
});

test("a parent whose fork the daemon would refuse does not start the form on Fork", async () => {
  const p = page();
  // A row whose session hage cannot fork (an OpenCode session of the user's own store), though its agent forks.
  const parent = {sessionId: "s_parent0001", agent: "codex", cwd: "/w", runsIn: "hage", readable: true, liveness: "idle",
    fork: false};
  p.run(`fleet = {list: ${JSON.stringify({sessions: [parent], tasks: [], herdr: true})}, asks: {asks: []}};`);
  p.run(`openSpawn({kind: "session", parentId: "s_parent0001", runIn: "hage"});`);
  await p.settle();
  assert.notEqual(p.run("spawning.start"), "fork");
});

test("the refusal of a Fork says why the daemon could not fork the parent", async () => {
  const p = page();
  const parent = {sessionId: "s_parent0001", agent: "codex", cwd: "/w", runsIn: "hage", readable: true, liveness: "idle",
    fork: false, notForkableReason: "is not in hage's store"};
  p.run(`fleet = {list: ${JSON.stringify({sessions: [parent], tasks: [], herdr: true})}, asks: {asks: []}};`);
  p.run(`openSpawn({kind: "session", parentId: "s_parent0001", runIn: "hage"});`);
  await p.settle();
  assert.match(p.run(`startBar(spawnParent(spawning), "fork")`), /cannot fork .*: it is not in hage's store$/);
});

test("a parent whose fork the daemon would refuse cannot be switched to Fork by hand", async () => {
  const p = page();
  const parent = {sessionId: "s_parent0001", agent: "codex", cwd: "/w", runsIn: "hage", readable: true, liveness: "idle",
    fork: false};
  p.run(`fleet = {list: ${JSON.stringify({sessions: [parent], tasks: [], herdr: true})}, asks: {asks: []}};`);
  p.run(`openSpawn({kind: "session", parentId: "s_parent0001", runIn: "hage"});`);
  await p.settle();
  assert.match(p.run(`startBar(spawnParent(spawning), "fork")`) || "", /cannot fork/);
  assert.equal(p.run(`startBar({...spawnParent(spawning), fork: true}, "fork")`), null);
});
