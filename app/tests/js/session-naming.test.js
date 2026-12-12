"use strict";
// The panel header's rename control: what it asks the daemon, and when it asks you first.
const test = require("node:test");
const assert = require("node:assert/strict");
const SessionNaming = require("../../src/hage/web/static/session-naming.js");

const WARNING = "'old' stays an address of this session. Agents and people that know it can still reach it,"
  + " and text that names it does not change. `hage name new --release old` frees it.";

// A daemon with one session named `held` by s_other; it records each call.
function daemon(names = {s_1: null}) {
  const calls = [];
  const rpc = async (method, params) => {
    calls.push([method, params]);
    const name = params.name ? params.name.toLowerCase() : null;
    if (name === "held") {
      throw Object.assign(new Error("the name 'held' is taken"), {code: -32011, data: {holder: "s_other"}});
    }
    const had = names[params.sessionId];
    const warning = had && name && name !== had ? WARNING : null;
    if (!params.dryRun) names[params.sessionId] = params.clear ? null : name;
    return {sessionId: params.sessionId, name: params.clear ? null : name, warning, ...(params.dryRun ? {dryRun: true} : {})};
  };
  return {rpc, calls, names};
}

test("a first name is saved at once, with no confirm step", async () => {
  const d = daemon();
  const done = await SessionNaming.save({...SessionNaming.open({sessionId: "s_1", name: null}), value: "Docs"}, d.rpc);
  assert.equal(done.step, "done");
  assert.equal(d.names.s_1, "docs");
});

test("a new name for a named session asks first, with the daemon's warning, and saves only on confirm", async () => {
  const d = daemon({s_1: "old"});
  const asked = await SessionNaming.save({...SessionNaming.open({sessionId: "s_1", name: "old"}), value: "new"}, d.rpc);
  assert.deepEqual([asked.step, asked.warning], ["confirm", WARNING]);
  assert.equal(d.names.s_1, "old");
  const done = await SessionNaming.confirm(asked, d.rpc);
  assert.equal(done.step, "done");
  assert.equal(d.names.s_1, "new");
});

test("a taken name shows the refusal and the session that holds it, and nothing is saved", async () => {
  const d = daemon({s_1: "old"});
  const refused = await SessionNaming.save({...SessionNaming.open({sessionId: "s_1", name: "old"}), value: "held"}, d.rpc);
  assert.equal(refused.step, "edit");
  assert.equal(refused.error, "the name 'held' is taken");
  assert.equal(refused.holder, "s_other");
  assert.equal(d.names.s_1, "old");
});

test("clear needs no confirm step", async () => {
  const d = daemon({s_1: "old"});
  const done = await SessionNaming.clear(SessionNaming.open({sessionId: "s_1", name: "old"}), d.rpc);
  assert.equal(done.step, "done");
  assert.equal(d.names.s_1, null);
  assert.deepEqual(d.calls.map(([, p]) => p), [{sessionId: "s_1", clear: true}]);
});

test("the same name, in any case, sends nothing", async () => {
  const d = daemon({s_1: "old"});
  const done = await SessionNaming.save({...SessionNaming.open({sessionId: "s_1", name: "old"}), value: " OLD "}, d.rpc);
  assert.equal(done.step, "done");
  assert.deepEqual(d.calls, []);
});

test("an empty name is not sent: clear is the way to drop a name", async () => {
  const d = daemon({s_1: "old"});
  const st = await SessionNaming.save({...SessionNaming.open({sessionId: "s_1", name: "old"}), value: "  "}, d.rpc);
  assert.equal(st.step, "edit");
  assert.match(st.error, /Clear/);
  assert.deepEqual(d.calls, []);
});

test("a fixed name offers no rename control; any other session does", () => {
  assert.equal(SessionNaming.renamable({sessionId: "s_1", name: "hage-assistant", nameFixed: true}), false);
  assert.equal(SessionNaming.renamable({sessionId: "s_2", name: "docs", nameFixed: false}), true);
  assert.equal(SessionNaming.renamable({sessionId: "s_3", name: null}), true);
});

// Advice (#406): `session.name {advise: true}` saves nothing; the dialog shows it as ghost text.
function advising(reply) {
  const calls = [];
  const rpc = async (method, params) => {
    calls.push([method, params]);
    if (reply instanceof Error) throw reply;
    return {sessionId: params.sessionId, ...reply};
  };
  return {rpc, calls};
}
const ADVICE = {current: null, name: "refresh-readme", source: "description", from: "Refresh the README"};

test("a session with no name gets the daemon's advice as ghost text and a source line", async () => {
  const d = advising(ADVICE);
  const st = await SessionNaming.advise(SessionNaming.open({sessionId: "s_1", name: null}), d.rpc);
  assert.deepEqual(d.calls, [["session.name", {sessionId: "s_1", advise: true}]]);
  assert.equal(SessionNaming.ghost(st), "refresh-readme");
  assert.equal(SessionNaming.adviceLine(st), 'Advised from Description "Refresh the README".');
  assert.equal(st.value, "");
});

const advised = (value = "") => ({...SessionNaming.open({sessionId: "s_1", name: null}),
  advice: {name: "refresh-readme", source: "description", from: "Refresh the README"}, value});

test("a typed prefix keeps the rest grey; other text removes it", () => {
  assert.equal(SessionNaming.ghost(advised("Refr")), "esh-readme");
  assert.equal(SessionNaming.ghost(advised("docs")), "");
  assert.equal(SessionNaming.adviceLine(advised("docs")), "");
  assert.equal(SessionNaming.ghost(advised("refresh-readme")), "");
});

test("Tab, or the right arrow at the end, takes the advice only while ghost text shows", () => {
  assert.equal(SessionNaming.key(advised("re"), {key: "Tab", atEnd: true}).value, "refresh-readme");
  assert.equal(SessionNaming.key(advised("re"), {key: "ArrowRight", atEnd: true}).value, "refresh-readme");
  assert.equal(SessionNaming.key(advised("re"), {key: "ArrowRight", atEnd: false}), null);
  assert.equal(SessionNaming.key(advised("docs"), {key: "Tab", atEnd: true}), null);
  assert.equal(SessionNaming.key(advised("re"), {key: "Shift", atEnd: true}), null);
  assert.equal(SessionNaming.key(SessionNaming.open({sessionId: "s_1", name: null}), {key: "Tab", atEnd: true}), null);
});

test("advice not taken is never saved: Save on an empty box sends nothing", async () => {
  const d = daemon();
  const st = await SessionNaming.save(advised(""), d.rpc);
  assert.equal(st.step, "edit");
  assert.deepEqual(d.calls, []);
  assert.equal(d.names.s_1, null);
});

test("a named session, a named child among them, opens as a rename with no advice asked", async () => {
  const d = advising(ADVICE);
  const st = await SessionNaming.advise(SessionNaming.open({sessionId: "s_1", name: "docs-child-1"}), d.rpc);
  assert.deepEqual(d.calls, []);
  assert.equal(SessionNaming.ghost(st), "");
});

test("no advice when the daemon has none, finds a name already set, or fails", async () => {
  const blank = SessionNaming.open({sessionId: "s_1", name: null});
  for (const reply of [{current: null, name: null, source: null, from: null}, {...ADVICE, current: "docs"},
    new Error("daemon is gone")]) {
    assert.equal((await SessionNaming.advise(blank, advising(reply).rpc)).advice, null);
  }
});

test("the placeholder hides while ghost text shows, so the two never overlap", () => {
  assert.equal(SessionNaming.placeholder(advised("")), "");
  assert.equal(SessionNaming.placeholder(advised("re")), "");
  assert.equal(SessionNaming.placeholder(advised("docs")), "docs-refresh");
  assert.equal(SessionNaming.placeholder(SessionNaming.open({sessionId: "s_1", name: null})), "docs-refresh");
});

// A model suggestion (#406): `ext.inferred.suggestName`, asked only at a click; it saves nothing.
function suggesting(replies) {
  const calls = [];
  const rpc = async (method, params) => {
    calls.push([method, params]);
    const reply = replies[method];
    if (reply instanceof Error) throw reply;
    return reply;
  };
  return {rpc, calls};
}
const blank = () => SessionNaming.open({sessionId: "s_1", name: null});

test("the button shows only for a session with no name when inferred has a model", async () => {
  const on = suggesting({"ext.inferred.canSuggest": {ok: true}});
  assert.equal(await SessionNaming.suggestable(blank(), on.rpc), true);
  assert.deepEqual(on.calls, [["ext.inferred.canSuggest", {}]]);
  assert.equal(await SessionNaming.suggestable(blank(), suggesting({"ext.inferred.canSuggest": {ok: false}}).rpc), false);
  const off = suggesting({"ext.inferred.canSuggest": new Error("unknown method 'ext.inferred.canSuggest'")});
  assert.equal(await SessionNaming.suggestable(blank(), off.rpc), false);
  const named = suggesting({"ext.inferred.canSuggest": {ok: true}});
  assert.equal(await SessionNaming.suggestable(SessionNaming.open({sessionId: "s_1", name: "docs"}), named.rpc), false);
  assert.deepEqual(named.calls, []);

  assert.equal(SessionNaming.suggestButton(blank()).hidden, true);
  assert.deepEqual(SessionNaming.suggestButton({...blank(), canSuggest: true}),
    {hidden: false, disabled: false, text: "Suggest with a model"});
  assert.deepEqual(SessionNaming.suggestButton({...blank(), canSuggest: true, suggesting: true}),
    {hidden: false, disabled: true, text: "Suggesting…"});
});

const SUGGESTED = {sessionId: "s_1", name: "api-docs", source: "model", error: null};

test("a suggestion replaces the ghost text, with its own source line, and types nothing", async () => {
  const d = suggesting({"ext.inferred.suggestName": SUGGESTED});
  const patch = await SessionNaming.suggest(advised(""), d.rpc);
  assert.deepEqual(d.calls, [["ext.inferred.suggestName", {sessionId: "s_1"}]]);
  const st = {...advised(""), ...patch};
  assert.equal(SessionNaming.ghost(st), "api-docs");
  assert.equal(SessionNaming.adviceLine(st), "Suggested by a model.");
  assert.equal(st.value, "");
  assert.equal(SessionNaming.key(st, {key: "Tab", atEnd: true}).value, "api-docs");
});

test("typed text stays: the suggestion shows only while the box is a prefix of it", () => {
  const st = {...advised("docs"), advice: {name: "api-docs", source: "model", from: null}};
  assert.equal(st.value, "docs");
  assert.equal(SessionNaming.ghost(st), "");
  assert.equal(SessionNaming.ghost({...st, value: "api"}), "-docs");
});

test("a suggestion that fails says why and keeps the advice", async () => {
  const none = suggesting({"ext.inferred.suggestName": {...SUGGESTED, name: null, error: "the model gave no name"}});
  assert.deepEqual(await SessionNaming.suggest(advised(""), none.rpc), {error: "the model gave no name"});
  const gone = suggesting({"ext.inferred.suggestName": new Error("extension inferred did not answer")});
  assert.deepEqual(await SessionNaming.suggest(advised(""), gone.rpc), {error: "extension inferred did not answer"});
});
