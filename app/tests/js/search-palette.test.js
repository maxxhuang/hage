"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const DIR = path.join(__dirname, "../../src/hage/extensions/search");
const rows = () => import(path.join(DIR, "rows.js"));

// ---------------------------------------------------------------- the row model, no DOM

test("parse: tokens become filters, the rest is the query; an unknown value is named", async () => {
  const {parse} = await rows();
  assert.deepEqual(parse("billing kind:session,message state:archived,disk task:Release since:7d in:session"), {
    query: "billing", filters: {kind: ["sessions", "messages"], state: ["archived", "disk"], task: ["Release"], since: "7d", scope: "session"},
    invalid: [],
  });
  assert.deepEqual(parse("task:\"Ops, night\" kind:bogus since:year").filters.task, ["Ops, night"]);
  assert.deepEqual(parse("kind:bogus since:year").invalid, ["bogus", "since:year"]);
  assert.equal(parse("kind:").query, "kind:", "a token with no value stays as typed");
});

test("tokensOf and withFilters: the chips write the same tokens the text reads", async () => {
  const {parse, tokensOf, withFilters} = await rows();
  const f = parse("kind:session state:live since:30d in:session").filters;
  assert.deepEqual(tokensOf(f), ["kind:session", "state:live", "since:30d", "in:session"]);
  assert.equal(withFilters("billing", {...f, state: null}), "billing kind:session since:30d in:session");
  assert.equal(withFilters("", {kind: null, state: null, task: ["a, b"], since: null, scope: "all"}), "task:\"a, b\"");
});

test("request: kinds, filters and scope; today starts at local midnight, counted back from the search's time", async () => {
  const {parse, request} = await rows();
  const now = new Date(2026, 10, 25, 15, 30).getTime();
  const req = request(parse("kind:tasks state:disk since:today in:session"), {now, picked: "s9"});
  assert.deepEqual(req.kinds, ["tasks"]);
  assert.deepEqual(req.filters, {task: null, state: ["disk"], lastActivity: 15.5 * 3600, asOf: now / 1000, kind: null, status: null});
  assert.equal(req.filters.asOf - req.filters.lastActivity, new Date(2026, 10, 25).getTime() / 1000);
  assert.equal(request(parse("x"), {now}).filters.asOf, null);
  assert.equal(req.scope, "s9", "in:session needs a picked session");
  assert.equal(request(parse("x in:session"), {picked: null}).scope, "all");
  assert.deepEqual(request(parse("")).kinds, ["sessions", "tasks", "messages", "artifacts"]);
  assert.equal(request(parse("x since:7d")).filters.lastActivity, 7 * 86400);
});

test("sections: the kinds in their order, a kind not asked for is absent", async () => {
  const {sections} = await rows();
  const out = sections({messages: {count: 0, hits: []}, sessions: {count: 2, hits: [{key: "a"}]}});
  assert.deepEqual(out.map((s) => [s.kind, s.title, s.count]), [["sessions", "Sessions", 2], ["messages", "Messages", 0]]);
});

test("actionsFor: the actions of each place, and a task hit filters", async () => {
  const {actionsFor} = await rows();
  assert.deepEqual(actionsFor({kind: "sessions", place: "live", sessionId: "s"}), ["go"]);
  assert.deepEqual(actionsFor({kind: "sessions", place: "archived"}), ["open", "unarchive", "resume"]);
  assert.deepEqual(actionsFor({kind: "messages", place: "forgotten"}), ["restore", "resume"]);
  assert.deepEqual(actionsFor({kind: "sessions", place: "disk", binding: "claude/x"}), ["resume", "adopt", "index"]);
  assert.deepEqual(actionsFor({kind: "sessions", place: "disk", binding: "claude/x"}, {indexed: new Set(["claude/x"])}),
    ["resume", "adopt", "unindex"]);
  assert.deepEqual(actionsFor({kind: "artifacts", place: "live", sessionId: "s", artifactId: 4}), ["openFile", "reveal", "goOwner"]);
  assert.deepEqual(actionsFor({kind: "artifacts", place: "forgotten", sessionId: "s", artifactId: 4}), ["openFile", "reveal", "restore"]);
  assert.deepEqual(actionsFor({kind: "artifacts", place: "live", artifactId: 4}), ["openFile", "reveal"]);
  assert.deepEqual(actionsFor({kind: "tasks", place: "live"}), ["filterTask"]);
});

test("runs: the highlight spans cut the snippet, in order and without overlap", async () => {
  const {runs} = await rows();
  assert.deepEqual(runs("the ledger totals", [[4, 10]]), [
    {text: "the ", mark: false}, {text: "ledger", mark: true}, {text: " totals", mark: false}]);
  assert.deepEqual(runs("abc", [[2, 9]]), [{text: "abc", mark: false}], "a span past the text is dropped");
});

test("pickerView: one agent, the filter, indexed sessions hidden, temporary folders apart", async () => {
  const {pickerView} = await rows();
  const s = (key, state, title = key) => ({key, state, title, agentSessionId: key, lastActivityAt: 1});
  const view = {agents: [{agent: "claude", count: 3, indexed: 1}, {agent: "pi", count: 1, indexed: 0}], groups: [
    {agent: "claude", cwd: "/work/billing", temporary: false, sessions: [s("a", "none"), s("b", "indexed")], indexed: 1, lastActivityAt: 1},
    {agent: "claude", cwd: null, temporary: true, sessions: [s("t", "none", "scratch")], indexed: 0, lastActivityAt: 1},
    {agent: "pi", cwd: "/work/x", temporary: false, sessions: [s("p", "none")], indexed: 0, lastActivityAt: 1},
  ]};
  const hidden = pickerView(view, {agent: "claude"});
  assert.deepEqual(hidden.folders.map((g) => g.sessions.map((x) => x.key)), [["a"]]);
  assert.deepEqual(hidden.temporary.map((g) => g.sessions.map((x) => x.key)), [["t"]]);
  const all = pickerView(view, {agent: "claude", showIndexed: true, filter: "BILL"});
  assert.deepEqual(all.folders.map((g) => g.sessions.map((x) => x.key)), [["a", "b"]]);
  assert.equal(all.temporary.length, 0, "the filter keeps only the folders that match");
});

test("pickerView: a session hage holds shows with its place, and is never picked", async () => {
  const {pickerView, pickable, tick} = await rows();
  const s = (key, state, place) => ({key, state, place, title: key, agentSessionId: key, lastActivityAt: 1});
  const view = {agents: [{agent: "claude", count: 3, indexed: 1, inHage: 1}], groups: [
    {agent: "claude", cwd: "/work/billing", temporary: false, indexed: 1, inHage: 1, lastActivityAt: 1,
      sessions: [s("a", "none"), s("h", "held", "exited"), s("b", "indexed")]},
  ]};
  const shown = pickerView(view, {agent: "claude"});
  assert.deepEqual(shown.folders[0].sessions.map((x) => x.key), ["a", "h"], "the held one shows, the indexed one is hidden");
  assert.equal(pickable(shown.folders[0].sessions[1]), false);
  assert.equal(tick(shown.folders[0], new Set()), "none");
});

test("tick and pick: a group is all, some or none of its pickable sessions", async () => {
  const {pick, tick} = await rows();
  const group = {sessions: [{key: "a", state: "none"}, {key: "b", state: "indexed"}, {key: "c", state: "none"}]};
  assert.equal(tick(group, new Set()), "none");
  assert.equal(tick(group, new Set(["a"])), "some");
  const all = pick(new Set(), group, true);
  assert.deepEqual([...all].sort(), ["a", "c"], "an indexed session is never picked");
  assert.equal(tick(group, all), "all");
  assert.deepEqual([...pick(all, group, false)], []);
});

test("resume helpers: the lead, the model and effort choices, the failed checks", async () => {
  const {resumeLead, modelChoices, effortChoices, failedChecks} = await rows();
  assert.equal(resumeLead("disk"), "hage adopts it by its binding, then resumes it.");
  assert.equal(resumeLead("forgotten"), "hage restores its record, then resumes it.");
  const cat = {efforts: ["low", "high", "max"], models: [
    {id: "opus", label: "Opus", default: false, efforts: ["low", "high"], defaultEffort: "high"},
    {id: "haiku", default: true, efforts: null, defaultEffort: null},
    {id: "plain", default: false, efforts: [], defaultEffort: null},
  ]};
  assert.deepEqual(modelChoices(cat), [{id: "opus", label: "Opus", isDefault: false}, {id: "haiku", label: "haiku", isDefault: true},
    {id: "plain", label: "plain", isDefault: false}]);
  assert.deepEqual(effortChoices(cat, "opus"), {list: ["low", "high"], none: false, def: "high"});
  assert.deepEqual(effortChoices(cat, "haiku"), {list: ["low", "high", "max"], none: false, def: null}, "unknown: the agent's union");
  assert.equal(effortChoices(cat, "plain").none, true);
  assert.deepEqual(effortChoices(cat, null).list, ["low", "high", "max"], "no model: the default model's list");
  assert.deepEqual(failedChecks([{name: "folder", ok: false, reason: "gone", next: "Check again"}, {name: "t", ok: true}]),
    [{name: "folder", reason: "gone", next: "Check again"}]);
});

test("meaningLine: the footer says meaning search is off, and why; nothing when it is on", async () => {
  const {meaningLine} = await rows();
  assert.equal(meaningLine({on: false, reason: "HAGE_INFERENCE=off"}), "meaning search off: HAGE_INFERENCE=off");
  assert.equal(meaningLine({on: false, reason: null}), "meaning search off");
  assert.equal(meaningLine({on: true, reason: null}), null);
  assert.equal(meaningLine(undefined), null);
});

test("diskLine and indexingLine: the scan's date, and the sums of the progress", async () => {
  const {diskLine, indexingLine} = await rows();
  assert.equal(diskLine(null).scanned, false);
  const view = {snapshot: {inventoryId: "i", at: 1.7e9, scanning: false}, indexSet: [{indexedAt: 1}, {indexedAt: null}]};
  const line = diskLine(view);
  assert.equal(line.scanned, true);
  assert.equal(line.indexSet, 2);
  assert.equal(indexingLine({done: 449, total: 1792}, {indexSet: []}), "Indexing 449 / 1,792 — results may be partial");
  assert.equal(indexingLine({done: 5, total: 5}, {indexSet: [{indexedAt: 2}]}), null);
  assert.equal(indexingLine({done: 1, total: 1}, {indexSet: [{indexedAt: null}]}), "Indexing 1 / 2 — results may be partial");
});

// ---------------------------------------------------------------- the controller, with a fake core

const settle = () => new Promise((r) => setImmediate(r));

async function palette(replies = {}, core = {}, exts = {}) {
  const {createPalette} = await import(path.join(DIR, "palette.js"));
  const {timers} = await import(path.join(DIR, "timers.js"));
  const w = {calls: [], core: [], went: [], later: [], handlers: {}, closed: 0, ext: {}, on: {}};
  timers.later = (fn, ms) => { const t = {fn, ms}; w.later.push(t); return t; };
  const answer = (map) => async (method, params) => {
    w.calls.push([method, params]);
    if (!map[method]) throw new Error(`no reply for ${method}`);
    return map[method](params);
  };
  const extCall = (owner) => async (method, params) => {
    ((w.ext[owner] ||= {})[method] ||= []).push(params);
    return exts[owner][method](params);
  };
  const hage = {
    call: answer(replies),
    ext: (owner) => ({call: extCall(owner)}),
    core: {call: async (method, params) => { w.core.push([method, params]); return (core[method] || (() => ({})))(params); },
      on: (event, fn) => { w.handlers[event] = fn; }},
    panel: {go: async (id) => { w.went.push(id); }},
    on: (event, fn) => { w.on[event] = fn; },
  };
  const c = createPalette(hage);
  c.ui.close = () => { w.closed += 1; };
  return {c, w, timers};
}

const callsTo = (list, m) => list.filter(([n]) => n === m).map(([, p]) => p);
const hit = (over = {}) => ({kind: "sessions", key: "claude/d-1", title: "Fix tests", place: "disk", agent: "claude", binding: "claude/d-1",
  sessionId: null, lastActivityAt: 1, highlights: [], snippet: "", ...over});

test("submit sends the request at once; a result selects its first hit", async () => {
  const result = {sessions: {count: 1, hits: [hit({place: "archived", key: "s1", sessionId: "s1", binding: null})]}};
  const {c, w} = await palette({search: () => result, context: () => ({})});
  c.setText("kind:session state:archived");
  await c.submit();
  await settle();
  const [req] = callsTo(w.calls, "search");
  assert.deepEqual([req.kinds, req.filters.state], [["sessions"], ["archived"]]);
  assert.equal(c.selected().key, "s1");
});

test("typed words wait for submit: the field is dirty, nothing is sent, the hits on show stay", async () => {
  const {c, w} = await palette({search: (p) => ({sessions: {count: 1, hits: [hit({key: p.query || "none"})]}}), context: () => ({})});
  c.setText("old");
  await c.submit();
  c.setField("new words");
  assert.equal(c.dirty(), true);
  assert.equal(callsTo(w.calls, "search").length, 1);
  assert.equal(c.st.shown, "old");
  await c.submit();
  assert.deepEqual([c.dirty(), c.st.shown, callsTo(w.calls, "search").at(-1).query], [false, "new words", "new words"]);
});

test("a filter press, or a typed word that becomes a chip, searches at once", async () => {
  const {c, w} = await palette({search: () => ({}), context: () => ({})});
  c.setKind("messages");
  await settle();
  assert.equal(callsTo(w.calls, "search").length, 1);
  c.setField("retry state:archived ");
  await settle();
  assert.equal(callsTo(w.calls, "search").length, 2);
  assert.deepEqual(callsTo(w.calls, "search").at(-1).filters.state, ["archived"]);
  c.setField("retry budget");
  await settle();
  assert.equal(callsTo(w.calls, "search").length, 2, "a plain word waits");
});

test("a running search: running and its start while it waits, the time it took after; stop drops its answer", async () => {
  let release;
  const {c} = await palette({search: () => new Promise((r) => { release = r; }), context: () => ({})});
  c.setText("slow");
  const first = c.submit();
  assert.equal(c.st.running, true);
  assert.equal(typeof c.st.startedAt, "number");
  release({sessions: {count: 0, hits: []}});
  await first;
  assert.equal(c.st.running, false);
  assert.equal(typeof c.st.took, "number");
  c.setText("slower");
  const second = c.submit();
  c.stop();
  assert.equal(c.st.running, false);
  release({sessions: {count: 5, hits: []}});
  await second;
  assert.deepEqual([c.st.result.sessions.count, c.st.shown], [0, "slow"], "the stopped answer is dropped");
  assert.equal(c.dirty(), true, "the stopped words wait for Enter again");
  assert.equal(c.st.stopped, true);
  c.setText("slower still");
  assert.equal(c.st.stopped, false, "a new word ends the stop");
});

test("a result that arrives late does not replace a newer one", async () => {
  let release;
  const slow = new Promise((r) => { release = r; });
  const {c, w} = await palette({search: (p) => (p.query === "old" ? slow : {sessions: {count: 0, hits: []}}), disk: () => ({
    snapshot: {inventoryId: null}, indexSet: [], groups: [], agents: []})});
  c.setText("old");
  const first = c.submit();
  c.setText("new");
  const second = c.submit();
  await second;
  release({sessions: {count: 9, hits: []}});
  await first;
  assert.equal(c.st.result.sessions.count, 0);
});

test("Open and Reveal on an artifact hit call the artifacts extension's public open, and a refusal is said", async () => {
  const open = ({id}) => (id === 8 ? {opened: null, refused: "the file is gone"} : {opened: "/f", refused: null});
  const {c, w} = await palette({search: () => ({})}, {}, {artifacts: {open, opener: () => ({reveal: "Show in Finder"})}});
  const art = hit({kind: "artifacts", place: "live", sessionId: "s1", artifactId: 7, key: "7", binding: null, title: "notes.md"});
  await c.act("openFile", art);
  await c.act("reveal", art);
  assert.deepEqual(w.ext.artifacts.open, [{id: 7, reveal: false}, {id: 7, reveal: true}]);
  await c.act("openFile", {...art, artifactId: 8});
  assert.match(c.st.said.text, /Open failed: the file is gone/);
});

test("restore: session.unforget, then the panel opens, and the palette closes", async () => {
  const {c, w} = await palette({}, {"session.unforget": ({sessionId}) => ({sessionId})});
  await c.act("restore", hit({place: "forgotten", sessionId: "f1", key: "f1", binding: null}));
  assert.deepEqual(callsTo(w.core, "session.unforget"), [{sessionId: "f1"}]);
  assert.deepEqual(w.went, ["f1"]);
  assert.equal(w.closed, 1);
});

test("index and unindex take the binding key; the picker hands its picks over", async () => {
  const disk = () => ({snapshot: {inventoryId: "i1", at: 1, scanning: false}, indexSet: [], groups: [], agents: [{agent: "claude", count: 1}]});
  const {c, w} = await palette({index: ({targets}) => ({picked: targets, skipped: []}), unindex: () => ({removed: []}), disk, search: () => ({})});
  await c.loadDisk();
  await c.act("index", hit());
  assert.deepEqual(callsTo(w.calls, "index"), [{targets: ["claude/d-1"]}]);
  c.openPicker();
  c.togglePick("claude/d-2", true);
  await c.pickerIndex();
  assert.deepEqual(callsTo(w.calls, "index").at(-1), {targets: ["claude/d-2"]});
  assert.equal(c.picker(), null, "the picker closes after the index");
});

test("Resume sheet: a failed check refuses, and a clean one resumes with the model and effort chosen", async () => {
  const failing = {ok: false, checks: [{name: "folder", ok: false, reason: "the working folder /x is gone", next: "Check again once it is back"}]};
  const clean = {ok: true, checks: [{name: "transcript", ok: true, reason: null, next: null}]};
  const catalog = {agent: "claude", efforts: ["low", "high"], models: [{id: "opus", default: false, efforts: ["low", "high"], defaultEffort: "high"}]};
  let checks = failing;
  const {c, w} = await palette({check: () => checks, resume: ({model, effort}) => ({sessionId: "n1", model, effort}), "agent.models": () => catalog},
    {"agent.models": () => catalog, "session.resume": () => ({})});
  await c.openResume(hit());
  assert.equal(c.st.resume.failed.length, 1);
  await c.confirmResume();
  assert.deepEqual(callsTo(w.calls, "resume"), [], "a failed check starts nothing");
  checks = clean;
  await c.openResume(hit());
  c.chooseModel("opus");
  c.chooseEffort("high");
  await c.confirmResume();
  assert.deepEqual(callsTo(w.calls, "resume").at(-1), {key: "claude/d-1", model: "opus", effort: "high"});
  assert.deepEqual(w.went, ["n1"]);
});

test("a forgotten session's Resume restores it, then starts it with the choice", async () => {
  const {c, w} = await palette({"agent.models": () => ({models: []})},
    {"session.unforget": () => ({}), "session.resume": () => ({}), "agent.models": () => ({models: []})});
  c.st.resume = {hit: hit({place: "forgotten", sessionId: "f2", key: "claude/f", binding: "claude/f"}), key: "claude/f", agent: "claude",
    where: "forgotten", model: "opus", effort: null, failed: [], busy: false, error: null};
  await c.confirmResume();
  assert.deepEqual(callsTo(w.core, "session.unforget"), [{sessionId: "f2"}]);
  assert.deepEqual(callsTo(w.core, "session.resume"), [{sessionId: "f2", model: "opus"}]);
});

test("an exited session's Resume starts it through the search extension, on its own conversation", async () => {
  const catalog = {agent: "claude", efforts: ["low", "high"], models: [{id: "opus", default: false, efforts: ["low", "high"], defaultEffort: "high"}]};
  const {c, w} = await palette({resume: ({model}) => ({sessionId: "e1", model}), "agent.models": () => catalog}, {"agent.models": () => catalog});
  await c.openResume(hit({place: "exited", sessionId: "e1", key: "claude/e", binding: "claude/e"}));
  assert.deepEqual(callsTo(w.calls, "check"), [{key: "claude/e"}], "the server checks a held session too");
  c.chooseModel("opus");
  await c.confirmResume();
  assert.deepEqual(callsTo(w.calls, "resume"), [{key: "claude/e", model: "opus"}]);
  assert.deepEqual(w.went, ["e1"]);
});

test("the Resume sheet starts on the model and effort the session last reported, tagged last used", async () => {
  const catalog = {agent: "claude", efforts: ["low", "high"], models: [
    {id: "opus", default: false, efforts: ["low", "high"], defaultEffort: "high"},
    {id: "sonnet", default: true, efforts: ["low", "medium"], defaultEffort: "medium"}]};
  const {c, w} = await palette({check: () => ({ok: true, checks: [], lastUsed: null}), "agent.models": () => catalog}, {"agent.models": () => catalog});
  w.on.sessions([{id: "e1", name: "billing", model: {model: "opus", effort: "high"}}]);
  await c.openResume(hit({place: "exited", sessionId: "e1", key: "claude/e", binding: "claude/e"}));
  assert.deepEqual([c.st.resume.model, c.st.resume.effort], ["opus", "high"]);
  assert.deepEqual(c.st.resume.lastUsed, {model: "opus", effort: "high"});
  await c.openResume(hit({place: "disk", key: "claude/d", binding: "claude/d"}));
  assert.deepEqual([c.st.resume.model, c.st.resume.effort, c.st.resume.lastUsed], [null, null, null], "a session on disk has no last-used config");
});

test("a refusal offers Check again, and Restore only for a forgotten session, Adopt this one for a file a process writes", async () => {
  const {refusalActions} = await rows();
  assert.deepEqual(refusalActions("forgotten", [{name: "folder"}]), ["check", "restore"]);
  assert.deepEqual(refusalActions("disk", [{name: "writer"}]), ["check", "adopt"]);
  assert.deepEqual(refusalActions("disk", [{name: "folder"}]), ["check"]);
  assert.deepEqual(refusalActions("exited", [{name: "folder"}]), ["check"]);
});

test("Restore only restores the forgotten record and does not start the agent; Adopt this one adopts a disk session", async () => {
  const failing = {ok: false, checks: [{name: "writer", ok: false, reason: "a process writes the conversation now", next: "Check again when it stops"}]};
  const {c, w} = await palette({check: () => failing, "agent.models": () => ({models: []})},
    {"session.unforget": ({sessionId}) => ({sessionId}), "agent.models": () => ({models: []}),
      "session.inventoryAdopt": () => ({sessionId: "a1"})},
    {});
  await c.openResume(hit({place: "forgotten", sessionId: "f9", key: "claude/f", binding: "claude/f"}));
  await c.restoreOnly();
  assert.deepEqual(callsTo(w.core, "session.unforget"), [{sessionId: "f9"}]);
  assert.deepEqual(callsTo(w.calls, "resume"), [], "Restore only starts nothing");
  assert.deepEqual(w.went, ["f9"]);
  await c.openResume(hit({place: "disk", key: "claude/d", binding: "claude/d"}));
  await c.adoptResume();
  assert.equal(callsTo(w.core, "session.inventoryAdopt").length, 1);
  assert.deepEqual(w.went, ["f9", "a1"]);
});

test("the State filter offers exited, and its token reads and writes it", async () => {
  const {parse, tokensOf, actionsFor, PLACE_LABEL} = await rows();
  assert.deepEqual(parse("billing state:exited,live").filters.state, ["exited", "live"]);
  assert.deepEqual(tokensOf({state: ["live", "exited"]}), ["state:live,exited"]);
  assert.equal(PLACE_LABEL.exited, "Exited");
  assert.deepEqual(actionsFor({kind: "sessions", place: "exited", sessionId: "s"}), ["resume", "go"]);
});

test("Undo: a restorable forget offers Undo for 10 s, which restores the record only", async () => {
  const {c, w} = await palette({search: () => ({})}, {"session.unforget": () => ({})});
  w.handlers["session.forgotten"]({sessionId: "x1", restorable: false});
  assert.equal(c.undoable(), null, "a forget that keeps no record offers nothing");
  w.handlers["session.forgotten"]({sessionId: "x1", restorable: true});
  assert.equal(c.undoText(), "Closed «x1»");
  assert.ok(w.later.some((t) => t.ms === 10000));
  await c.undoClose();
  assert.deepEqual(callsTo(w.core, "session.unforget"), [{sessionId: "x1"}]);
  assert.deepEqual(w.went, [], "the panel is not opened");
  assert.equal(c.undoable(), null);
});

test("Undo ends after its 10 s without a press", async () => {
  const {c, w} = await palette({});
  w.handlers["session.forgotten"]({sessionId: "x2", restorable: true});
  assert.notEqual(c.undoable(), null);
  w.later.find((t) => t.ms === 10000).fn();
  assert.equal(c.undoable(), null);
});

// ---------------------------------------------------------------- the inspector (#741)

test("marks: the whole query, then each word of 3 or more characters, overlaps merged", async () => {
  const {marks} = await rows();
  assert.deepEqual(marks("why is the rounding off", "the rounding"),
    [{text: "why is ", mark: false}, {text: "the rounding", mark: true}, {text: " off", mark: false}]);
  assert.deepEqual(marks("Rounding, then ROUNDING", "rounding x"),
    [{text: "Rounding", mark: true}, {text: ", then ", mark: false}, {text: "ROUNDING", mark: true}]);
  assert.deepEqual(marks("no match", ""), [{text: "no match", mark: false}]);
});

test("titleOf: a session in the fleet takes its node's line; one with no form takes the saved title", async () => {
  const {titleOf} = await rows();
  const facts = {title: "Fix the ledger", titleFrom: "description"};
  assert.deepEqual(titleOf(facts, null), {text: "Fix the ledger", from: "description", inf: false});
  assert.deepEqual(titleOf({title: "Retry the read", titleFrom: "subject"}, null), {text: "Retry the read", from: "subject", inf: true});
  assert.deepEqual(titleOf(facts, {line: "Retry the PTY read", lineFrom: "subject"}), {text: "Retry the PTY read", from: "subject", inf: true});
  assert.deepEqual(titleOf(facts, {line: "Data/hage", lineFrom: null}), {text: "Data/hage", from: "folder", inf: false});
  assert.deepEqual(titleOf(facts, {line: "Flaky tests", lineFrom: "title"}), {text: "Flaky tests", from: "agentTitle", inf: false});
});

test("askLine: the ≈ Session ask is the second line only when it differs from the title", async () => {
  const {askLine} = await rows();
  assert.equal(askLine({text: "Fix it"}, "Should the retry go in config?"), "≈ Should the retry go in config?");
  assert.equal(askLine({text: "Fix it"}, "  fix it "), null);
  assert.equal(askLine({text: "Fix it"}, null), null);
});

test("cardOf: card G from the node's form, or a dashed card from the saved record or the disk scan", async () => {
  const {cardOf} = await rows();
  const now = 10_000;
  const facts = {sessionId: "s1", agent: "claude", name: "fix-flakes", cwd: "/work/Data/hage", title: "Fix the ledger",
    titleFrom: "description", ask: "Should the retry go in config?", place: "live", lastActivityAt: now - 7200};
  const form = {id: "s1", agent: "claude", line: "Fix the ledger", lineFrom: "description", ask: {text: "Retry count?", from: "sessionAsk"},
    now: {text: "Committed the retry", from: "activity"}, model: {name: "Opus 5.5", label: "opus"}, branch: "fix-toad",
    name: "fix-flakes", cwd: "/work/Data/hage", state: "idle", lastActivityAt: now - 60, pr: {number: 688}};
  const live = cardOf(facts, form, now);
  assert.deepEqual([live.title.text, live.ask, live.now, live.saved, live.note],
    ["Fix the ledger", "≈ Retry count?", {text: "≈ Committed the retry", inf: true}, false, null]);
  assert.equal(live.foot, "Opus 5.5 · Data/hage · #688 · fix-toad · fix-flakes");
  assert.equal(live.state, "idle · 1 min ago");
  assert.equal(live.agent, "claude");
  const gone = cardOf({...facts, place: "forgotten", model: "opus"}, null, now);
  assert.deepEqual([gone.saved, gone.note, gone.ask, gone.now], [true, "No node: from its saved record", "≈ Should the retry go in config?", null]);
  assert.equal(gone.foot, "opus · Data/hage · fix-flakes");
  assert.equal(gone.state, "forgotten · 2 h ago");
  const disk = cardOf({...facts, place: "disk", sessionId: null, name: null}, null, now);
  assert.deepEqual([disk.saved, disk.note, disk.state], [true, "Not in hage: from the disk scan", "on disk · 2 h ago"]);
});

test("factRows: the facts card G leaves out; the fact that made the title is not said twice", async () => {
  const {factRows} = await rows();
  const now = 10_000;
  const facts = {sessionId: "s1", agent: "claude", model: "opus", description: "Fix the ledger", subject: "Retry the read",
    agentTitle: "Flaky tests", firstMessage: "the tests fail", task: "hage", cwd: "/work/Data/hage", place: "forgotten",
    createdAt: now - 7200, lastActivityAt: now - 60, title: "Fix the ledger", titleFrom: "description"};
  assert.deepEqual(factRows(facts, null, now).map(([k]) => k),
    ["≈ Subject", "Agent title", "First message", "Task", "Folder", "Agent", "Session", "Started", "Last wrote"]);
  const bySubject = factRows({...facts, description: null, titleFrom: "subject", title: "Retry the read"}, null, now);
  assert.equal(bySubject.some(([k]) => k === "≈ Subject"), false);
  const form = {line: "Retry the read", lineFrom: "subject", branch: "fix-toad", model: {name: "Opus 5.5"}, lastActivityAt: now - 30};
  const live = Object.fromEntries(factRows(facts, form, now).map(([k, v, cls]) => [k, [v, cls]]));
  assert.deepEqual([live.Description, live.Branch, live.Agent, live.Folder], [["Fix the ledger", null], ["fix-toad", "mono"],
    ["claude · Opus 5.5", null], ["/work/Data/hage", "mono"]]);
  assert.equal(live["≈ Subject"], undefined);
  const disk = Object.fromEntries(factRows({...facts, place: "disk", sessionId: null}, null, now));
  assert.equal(disk.Place, "On disk, not adopted; its messages are not indexed");
  assert.equal(disk.Session, undefined);
});

test("badgesOf: an On disk hit whose messages are indexed says so", async () => {
  const {badgesOf} = await rows();
  const disk = hit({place: "disk", binding: "claude/d-1"});
  assert.deepEqual(badgesOf(disk, {indexed: new Set(["claude/d-1"])}), ["messages indexed"]);
  assert.deepEqual(badgesOf(disk, {indexed: new Set()}), []);
  assert.deepEqual(badgesOf({...hit({place: "live"}), match: "meaning", transcriptGone: true}, {indexed: new Set()}),
    ["transcript gone"], "a meaning hit says so in its match tag, not in a badge");
});

test("factRows: the Place of an On disk hit says whether its messages are indexed", async () => {
  const {factRows} = await rows();
  const disk = {place: "disk", binding: "claude/d-1"};
  assert.equal(Object.fromEntries(factRows(disk, null, 0, {indexed: new Set(["claude/d-1"])})).Place,
    "On disk, not adopted; its messages are indexed");
  assert.equal(Object.fromEntries(factRows(disk, null, 0, {indexed: new Set()})).Place,
    "On disk, not adopted; its messages are not indexed");
  assert.equal(Object.fromEntries(factRows({place: "disk"}, null)).Place, "On disk, not adopted; its messages are not indexed");
});

test("labelRows: all labels, the matched ones first, each in its order", async () => {
  const {labelRows} = await rows();
  const labels = [{label: "Name", text: "a", highlights: []}, {label: "Folder", text: "/x/billing", highlights: [[3, 10]]},
    {label: "Task", text: "t", highlights: []}, {label: "Session ask", text: "billing?", highlights: [[0, 7]]}];
  assert.deepEqual(labelRows(labels).map((l) => [l.label, l.hit]),
    [["Folder", true], ["Session ask", true], ["Name", false], ["Task", false]]);
});

test("windowOf: Earlier and Later add 3 messages; ▲ and ▼ add 5 lines; a session or task asks for none", async () => {
  const {windowOf} = await rows();
  assert.deepEqual(windowOf("messages", {above: 0, below: 0}), {before: 1, after: 1});
  assert.deepEqual(windowOf("messages", {above: 2, below: 1}), {before: 7, after: 4});
  assert.deepEqual(windowOf("artifacts", {above: 1, below: 0}), {before: 7, after: 2});
  assert.deepEqual(windowOf("sessions", {above: 3, below: 3}), {before: 0, after: 0});
});

test("kindTabs: All and each kind with its count; the one the kind filter names is on", async () => {
  const {kindTabs} = await rows();
  const result = {sessions: {count: 3, hits: []}, tasks: {count: 0, hits: []}, messages: {count: 12, hits: []}, artifacts: {count: 1, hits: []}};
  assert.deepEqual(kindTabs(result, null).map((t) => [t.kind, t.count, t.on]),
    [["all", 16, true], ["sessions", 3, false], ["tasks", 0, false], ["messages", 12, false], ["artifacts", 1, false]]);
  assert.deepEqual(kindTabs({messages: {count: 12, hits: []}}, ["messages"]).map((t) => [t.kind, t.on]),
    [["all", false], ["sessions", false], ["tasks", false], ["messages", true], ["artifacts", false]]);
});

test("stateCounts: the whole match of each state over sessions, messages and artifacts; filterChips: one removable chip per active filter", async () => {
  const {stateCounts, filterChips} = await rows();
  const result = {
    sessions: {count: 2, hits: [{place: "live"}], states: {live: 1, exited: 0, archived: 0, forgotten: 0, disk: 1}},
    messages: {count: 1, hits: [], states: {live: 1, exited: 0, archived: 0, forgotten: 0, disk: 0}},
    tasks: {count: 9, hits: [], states: {live: 9, exited: 0, archived: 0, forgotten: 0, disk: 0}},
  };
  assert.deepEqual(stateCounts(result), {live: 2, exited: 0, archived: 0, forgotten: 0, disk: 1});
  assert.deepEqual(filterChips({kind: ["messages"], state: ["live", "disk"], task: ["hage"], since: "7d", scope: "session"}),
    [{name: "state", value: "live", label: "Live"}, {name: "state", value: "disk", label: "On disk"},
      {name: "since", value: "7d", label: "Last 7 d"}, {name: "task", value: "hage", label: "Task: hage"},
      {name: "scope", value: "session", label: "This session"}]);
  assert.deepEqual(filterChips({kind: null, state: null, task: null, since: "today", scope: "all"}),
    [{name: "since", value: "today", label: "Today"}]);
});

test("the inspector asks context for any hit, with its kind and the query; Earlier widens only the top", async () => {
  const art = hit({kind: "artifacts", key: "7", place: "live", sessionId: "s1", binding: null});
  const result = {artifacts: {count: 1, hits: [art]}};
  const {c, w} = await palette({search: () => result, context: () => ({lines: []})});
  c.setText("retry budget");
  await c.submit();
  await settle();
  c.more("above");
  await settle();
  const asked = callsTo(w.calls, "context");
  assert.deepEqual(asked[0], {hit: {key: "7", kind: "artifacts"}, query: "retry budget", before: 2, after: 2});
  assert.deepEqual([asked[1].before, asked[1].after], [7, 2]);
  assert.equal(c.st.context.fresh, "above");
  c.select("artifacts:7");
  assert.deepEqual([c.st.context.above, c.st.context.below], [0, 0]);
});

test("setKind sets the kind filter, and All clears it", async () => {
  const {c} = await palette({search: () => ({}), context: () => ({})});
  c.setKind("messages");
  assert.equal(c.st.text, "kind:message");
  c.setKind("all");
  assert.equal(c.st.text, "");
});

test("takeField: a typed token becomes a filter once a space ends it; a token still being typed is not sent", async () => {
  const {takeField, parse} = await rows();
  const none = parse("").filters;
  assert.deepEqual(takeField("retry state:archived ", none), {field: "retry ", text: "retry state:archived"});
  assert.deepEqual(takeField("retry task:ha", none), {field: "retry task:ha", text: "retry"});
  const archived = parse("state:archived").filters;
  assert.deepEqual(takeField("pty since:7d budget", archived), {field: "pty budget", text: "pty budget state:archived since:7d"});
  assert.deepEqual(takeField("x state:nope ", none), {field: "x state:nope ", text: "x state:nope"});
});

test("setField: the field keeps the words, the filters become chips; a chip's removal keeps the words", async () => {
  const {c} = await palette({search: () => ({}), context: () => ({})});
  c.setField("retry state:archived ");
  assert.deepEqual([c.st.field, c.st.parsed.query, c.st.parsed.filters.state], ["retry ", "retry", ["archived"]]);
  c.toggleToken("state", "archived");
  assert.deepEqual([c.st.field, c.st.parsed.filters.state], ["retry ", null]);
  c.setText("task:hage");
  assert.equal(c.st.field, "");
});

test("the inspector's text: a quoted Now is quoted once, the agent is not said twice, an artifact is named by its file", async () => {
  const {cardOf, factRows, fileName} = await rows();
  const form = {line: "x", lineFrom: "description", now: {text: "“Next I fix it.”", from: "quote"}, model: {label: "agy · agent default"}};
  assert.deepEqual(cardOf({}, form, 0).now, {text: "“Next I fix it.”", inf: false});
  const agent = Object.fromEntries(factRows({agent: "agy"}, form, 0)).Agent;
  assert.equal(agent, "agy · agent default");
  assert.equal(Object.fromEntries(factRows({agent: "codex", model: "gpt-5"}, null, 0)).Agent, "codex · gpt-5");
  assert.equal(fileName({title: "/work/seed/budget-notes.md"}), "budget-notes.md");
  assert.equal(fileName({title: "Release notes"}), "Release notes");
});

test("the Filters counts: the daemon's whole-match counts stay on while a State filter is on", async () => {
  const states = {live: 1, exited: 0, archived: 0, forgotten: 1, disk: 0};
  const result = {sessions: {count: 2, hits: [hit({place: "live", key: "a"})], states}};
  const {c, w} = await palette({search: () => result, context: () => ({})});
  c.setText("rounding");
  await c.submit();
  await settle();
  c.setText("rounding state:forgotten");
  await c.submit();
  await settle();
  assert.deepEqual([c.stateCounts().live, c.stateCounts().forgotten], [1, 1]);
});

test("the Filters counts: none before a search has answered", async () => {
  const {c} = await palette({search: () => ({}), context: () => ({})});
  assert.equal(c.stateCounts(), null);
});

test("titleOf: a node line from the first message says so, though the form names it a title", async () => {
  const {titleOf, factRows} = await rows();
  const facts = {agentTitle: null, firstMessage: "the tests fail about one run in ten", agent: "claude"};
  const form = {line: "the tests fail about one run in…", lineFrom: "title"};
  assert.equal(titleOf(facts, form).from, "firstMessage");
  assert.equal(titleOf({agentTitle: "Flaky tests", firstMessage: "the tests fail"}, {line: "Flaky tests", lineFrom: "title"}).from, "agentTitle");
  assert.equal(factRows(facts, form, 0).some(([k]) => k === "First message"), false);
});

test("filtersPlacement: each Filters layout says where the button, the popover and the inline row go", async () => {
  const {filtersPlacement, FILTERS_LAYOUTS} = await rows();
  assert.deepEqual(FILTERS_LAYOUTS, ["fold", "popover", "inline", "button", "band"]);
  assert.deepEqual(filtersPlacement("popover"), {button: "right", pop: "button", inline: false, fold: false});
  assert.deepEqual(filtersPlacement("inline"), {button: null, pop: null, inline: true, fold: false});
  assert.deepEqual(filtersPlacement("fold"), {button: null, pop: null, inline: true, fold: true});
  assert.deepEqual(filtersPlacement("button"), {button: "left", pop: "button", inline: false, fold: false});
  assert.deepEqual(filtersPlacement("band"), {button: "right", pop: "band", inline: false, fold: false});
  assert.deepEqual(filtersPlacement(undefined), filtersPlacement("fold"));
});

test("filtersLayout and chipsSide read their settings, else the folding row and the chips on the left", async () => {
  const {createPalette} = await import(path.join(DIR, "palette.js"));
  const base = {call: async () => ({}), core: {call: async () => ({}), on: () => {}}, on: () => {}, ext: () => ({})};
  const set = createPalette({...base, settings: {get: (k) => ({filtersLayout: "band", chipsSide: "right"})[k] ?? null}});
  assert.deepEqual([set.filtersLayout(), set.chipsSide()], ["band", "right"]);
  assert.deepEqual([createPalette(base).filtersLayout(), createPalette(base).chipsSide()], ["fold", "left"]);
});

test("Task takes several tasks: a token for each, one chip for each, and the request sends the list", async () => {
  const {parse, tokensOf, filterChips, request} = await rows();
  const p = parse("retry task:hage task:\"Ops, night\" task:sched,docs");
  assert.deepEqual(p.filters.task, ["hage", "Ops, night", "sched", "docs"]);
  assert.deepEqual(tokensOf(p.filters), ["task:hage", "task:\"Ops, night\"", "task:sched", "task:docs"]);
  assert.deepEqual(filterChips(p.filters).map((c) => c.label), ["Task: hage", "Task: Ops, night", "Task: sched", "Task: docs"]);
  assert.deepEqual(request(p).filters.task, ["hage", "Ops, night", "sched", "docs"]);
});

test("toggleToken on a task adds it to the others, or takes it away", async () => {
  const {c} = await palette({search: () => ({}), context: () => ({})});
  c.toggleToken("task", "hage");
  c.toggleToken("task", "sched");
  assert.deepEqual(c.st.parsed.filters.task, ["hage", "sched"]);
  c.toggleToken("task", "hage");
  assert.deepEqual(c.st.parsed.filters.task, ["sched"]);
});

test("several kinds: each kind press adds or takes away that kind; All clears them", async () => {
  const {kindTabs} = await rows();
  const result = {sessions: {count: 3, hits: []}, messages: {count: 12, hits: []}};
  assert.deepEqual(kindTabs(result, ["sessions", "messages"]).map((t) => [t.kind, t.on]),
    [["all", false], ["sessions", true], ["tasks", false], ["messages", true], ["artifacts", false]]);
  const {c} = await palette({search: () => ({}), context: () => ({})});
  c.setKind("sessions");
  c.setKind("messages");
  assert.equal(c.st.text, "kind:session,message");
  c.setKind("sessions");
  assert.equal(c.st.text, "kind:message");
  c.setKind("all");
  assert.equal(c.st.text, "");
});

test("since takes any number of days: a token, a request in seconds and a chip", async () => {
  const {parse, request, filterChips, sinceDays} = await rows();
  const p = parse("retry since:12d");
  assert.deepEqual([p.filters.since, p.invalid], ["12d", []]);
  assert.equal(request(p).filters.lastActivity, 12 * 86400);
  assert.deepEqual(filterChips(p.filters).map((c) => c.label), ["Last 12 d"]);
  assert.deepEqual(parse("since:0d").invalid, ["since:0d"]);
  assert.deepEqual([sinceDays("12d"), sinceDays("7d"), sinceDays("today"), sinceDays(null)], [12, 7, null, null]);
});

test("taskList: the ticked tasks first, then the first few; the rest behind Show all, or by the filter", async () => {
  const {taskList} = await rows();
  const tasks = ["a", "b", "c", "d", "e", "f", "g", "h"].map((name) => ({name}));
  const shut = taskList(tasks, ["g"], {open: false, filter: "", limit: 3});
  assert.deepEqual([shut.shown.map((t) => t.name), shut.more], [["g", "a", "b", "c"], 4]);
  assert.deepEqual(taskList(tasks, ["g"], {open: true, filter: "", limit: 3}).shown.length, 8);
  const found = taskList(tasks, [], {open: false, filter: "F", limit: 3});
  assert.deepEqual([found.shown.map((t) => t.name), found.more], [["f"], 0]);
  assert.equal(taskList(tasks.slice(0, 2), [], {open: false, filter: "", limit: 3}).more, 0);
});

// ---------------------------------------------------------------- the Palette's pick state

const PICK_FORMS = {
  s_driven: {id: "s_driven", name: "nightly", drives: true, resumable: false, notResumableReason: null},
  s_never: {id: "s_never", name: "old", drives: false, resumable: false, notResumableReason: "has nothing to resume: claude saved no conversation"},
};
const pickState = (f) => (f.drives ? {state: "driven", can: true, now: true, label: "Driven", reason: null}
  : {state: "never", can: false, now: false, label: "Cannot be prompted", reason: "transcript gone"});
function pickArgs(done = []) {
  return {title: "Pick a session", promptable: pickState, done: (f) => done.push(f), form: (sid) => PICK_FORMS[sid] ?? null};
}
const pickResult = () => ({sessions: {count: 2, hits: [
  hit({kind: "sessions", key: "a", sessionId: "s_driven", place: "live", binding: null}),
  hit({kind: "sessions", key: "b", sessionId: "s_never", place: "exited", binding: null}),
]}});

test("a pick asks for sessions in live, exited and archived only: no disk, no forgotten, no tasks", async () => {
  const {c, w} = await palette({search: () => pickResult(), context: () => ({})});
  c.openPalette(null, pickArgs());
  await settle();
  const [req] = callsTo(w.calls, "search");
  assert.deepEqual([req.kinds, req.filters.state], [["sessions"], ["live", "exited", "archived"]]);
  assert.equal(callsTo(w.calls, "disk").length, 0);
});

test("a pick hides a session that cannot take a prompt until Show all; the count says how many", async () => {
  const {c} = await palette({search: () => pickResult(), context: () => ({})});
  c.openPalette(null, pickArgs());
  await settle();
  assert.deepEqual(c.hits().map((h) => h.sessionId), ["s_driven"]);
  assert.equal(c.hiddenCount(), 1);
  c.togglePickAll();
  assert.deepEqual(c.hits().map((h) => h.sessionId), ["s_driven", "s_never"]);
});

test("the press of a pick is Pick: a promptable row gives its form back and the Palette closes", async () => {
  const {c, w} = await palette({search: () => pickResult(), context: () => ({})});
  const done = [];
  c.openPalette(null, pickArgs(done));
  await settle();
  const driven = c.hits()[0];
  assert.equal(c.primary(driven), "pick");
  await c.act(c.primary(driven), driven);
  assert.deepEqual(done, [PICK_FORMS.s_driven]);
  assert.equal(w.closed, 1);
});

test("a pick of a row that cannot take a prompt is refused with its reason, and nothing is picked", async () => {
  const {c, w} = await palette({search: () => pickResult(), context: () => ({})});
  const done = [];
  c.openPalette(null, pickArgs(done));
  await settle();
  c.togglePickAll();
  const never = c.hits().find((h) => h.sessionId === "s_never");
  await c.act("pick", never);
  assert.deepEqual(done, []);
  assert.equal(w.closed, 0);
  assert.match(c.st.said.text, /transcript gone/);
});

test("cancelling a pick closes the Palette and picks nothing; closing drops the pick state", async () => {
  const {c, w} = await palette({search: () => pickResult(), context: () => ({})});
  const done = [];
  c.openPalette(null, pickArgs(done));
  c.cancelPick();
  assert.equal(w.closed, 1);
  assert.deepEqual(done, []);
  c.closePalette();
  assert.equal(c.st.pick, null);
});

// ---------------------------------------------------------------- Sort and pages (#905)

test("request: the sort and the first hit of the page; Best match and 0 by default", async () => {
  const {parse, request} = await rows();
  const req = request(parse("billing"));
  assert.equal(req.sort, "best");
  assert.equal(req.offset, 0);
  const paged = request(parse("billing"), {sort: "recent", offset: 40});
  assert.deepEqual([paged.sort, paged.offset], ["recent", 40]);
});

test("SORTS: Best match first, then Most recent, each with its tip", async () => {
  const {SORTS} = await rows();
  assert.deepEqual(SORTS, [
    ["best", "Best match", "Closest matches first: your exact words, then the closest topic."],
    ["recent", "Most recent", "Latest activity first. Word and meaning matches are mixed."],
  ]);
});

test("matchTag: exact, all words or meaning, with the meaning score in percent", async () => {
  const {matchTag} = await rows();
  assert.equal(matchTag({level: "exact", score: 0.623}), "exact · 62%");
  assert.equal(matchTag({level: "words", score: null}), "all words");
  assert.equal(matchTag({level: "meaning", score: 0.55}), "meaning · 55%");
  assert.equal(matchTag({level: null}), null, "an empty query's hit has no tag");
});

test("sectionRows: a separator before each level on the page, with the total over the whole list", async () => {
  const {sectionRows} = await rows();
  const hit = (key, level) => ({key, level});
  const best = {exactTotal: 2, relatedTotal: 3, hits: [hit("a", "exact"), hit("b", "exact"), hit("c", "words"), hit("d", "meaning")]};
  assert.deepEqual(sectionRows(best).map((r) => r.sep ? `${r.sep} · ${r.n}` : r.key),
    ["Exact words · 2", "a", "b", "Related · 3", "c", "d"]);
  const later = {exactTotal: 2, relatedTotal: 30, hits: [hit("x", "words")]};
  assert.deepEqual(sectionRows(later).map((r) => r.sep ?? r.key), ["Related", "x"], "a page in Related shows only its separator");
  const alone = {exactTotal: 0, relatedTotal: 3, hits: [hit("c", "words")]};
  assert.deepEqual(sectionRows(alone), alone.hits, "one level alone has no separator");
  const recent = {hits: [hit("d", "meaning"), hit("a", "exact")]};
  assert.deepEqual(sectionRows(recent), recent.hits, "Most recent has none");
});

test("pagerOf: the page numbers with gaps and the range of the page; none for one page", async () => {
  const {pagerOf} = await rows();
  const hits = (n) => Array.from({length: n}, (_, i) => ({key: String(i)}));
  assert.deepEqual(pagerOf({count: 105, offset: 20, hits: hits(20)}, 20),
    {page: 2, pages: 6, numbers: [1, 2, 3, null, 6], range: "21–40 of 105"});
  assert.deepEqual(pagerOf({count: 105, offset: 100, hits: hits(5)}, 20).numbers, [1, null, 5, 6]);
  assert.equal(pagerOf({count: 20, offset: 0, hits: hits(20)}, 20), null);
});
