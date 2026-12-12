"use strict";
// The page's model catalogs (#615): one `agent.models` reply per shown agent, read on the poll.
const test = require("node:test");
const assert = require("node:assert/strict");

const MODULE = require.resolve("../../src/hage/web/static/catalogs.js");

// A fresh store for each test: the module keeps one map for the page.
function fresh() {
  delete require.cache[MODULE];
  return require(MODULE);
}

const reply = (agent, refreshing = false) => ({agent, refreshing, models: [{id: `${agent}-1`, label: `${agent} one`}]});

test("a shown agent's catalog is read once, and a later poll reads nothing", async () => {
  const C = fresh(), calls = [];
  const call = async (method, params) => { calls.push([method, params]); return reply(params.agent); };
  assert.equal(await C.refresh(["codex", "codex", "claude"], call, 1000), true);
  assert.deepEqual(calls, [["agent.models", {agent: "codex"}], ["agent.models", {agent: "claude"}]]);
  assert.equal(C.get("codex").models[0].label, "codex one");
  assert.equal(C.get("pi"), null);
  assert.equal(await C.refresh(["codex", "claude"], call, 2000), false);
  assert.equal(calls.length, 2);
});

test("a catalog the daemon still refreshes is read again at the next poll, then after a minute", async () => {
  const C = fresh();
  let n = 0;
  const call = async (_, {agent}) => reply(agent, ++n === 1);
  await C.refresh(["codex"], call, 1000);
  assert.deepEqual(C.due(["codex"], 3000), ["codex"]);
  await C.refresh(["codex"], call, 3000);
  assert.deepEqual(C.due(["codex"], 4000), []);
  assert.deepEqual(C.due(["codex"], 3000 + 61_000), ["codex"]);
  assert.equal(n, 2);
});

test("a failed read keeps the last reply, waits a minute, and comes in as no change", async () => {
  const C = fresh();
  let fail = false;
  const call = async (_, {agent}) => { if (fail) throw new Error("down"); return reply(agent); };
  await C.refresh(["codex"], call, 1000);
  fail = true;
  assert.equal(await C.refresh(["codex"], call, 70_000), false);
  assert.equal(C.get("codex").models[0].id, "codex-1");
  assert.deepEqual(C.due(["codex"], 80_000), []);
});

test("the version moves only when a reply comes in", async () => {
  const C = fresh();
  const v0 = C.version();
  await C.refresh(["codex"], async (_, {agent}) => reply(agent), 1000);
  assert.equal(C.version(), v0 + 1);
  await C.refresh(["codex"], async () => { throw new Error("down"); }, 70_000);
  assert.equal(C.version(), v0 + 1);
});
