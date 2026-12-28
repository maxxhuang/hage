"use strict";
// The schedules page's pure logic: the Agenda groups, the Cards groups, the session tab's rows and
// the form's checks and payloads. Run: node --test app/tests/js/scheduler-page.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const page = (f) => path.join(__dirname, "../../src/hage/extensions/scheduler/page", f);
const UTC_8AM = Date.UTC(2026, 11, 1, 8) / 1000;

test("the Agenda groups a fire by how far it is and by the calendar day in its zone", async () => {
  const {bucketOf} = await import(page("agenda.js"));
  const now = UTC_8AM;
  assert.equal(bucketOf(now + 30, now, "UTC"), "Now");
  assert.equal(bucketOf(now + 600, now, "UTC"), "Next hour");
  assert.equal(bucketOf(now + 2 * 3600, now, "UTC"), "Today");
  assert.equal(bucketOf(now + 24 * 3600, now, "UTC"), "Tomorrow");
  assert.equal(bucketOf(now + 3 * 86400, now, "UTC"), "Later");
  assert.equal(bucketOf(now + 16 * 3600, now, "UTC"), "Tomorrow");
});

test("the Cards group a schedule under its owner: global, a task, or a session", async () => {
  const {groupCards} = await import(page("cards.js"));
  const groups = groupCards([
    {id: "a", owner: {kind: "global", id: null}},
    {id: "b", owner: {kind: "task", id: "t1"}},
    {id: "c", owner: {kind: "session", id: "s9"}},
    {id: "d", owner: {kind: "global", id: null}},
  ], {t1: "Release"});
  assert.deepEqual(groups.map((g) => g.label), ["Global", "Task Release", "Session s9"]);
  assert.deepEqual(groups[0].items.map((s) => s.id), ["a", "d"]);
});

test("the session tab lists what a session owns, what targets it, and its agent schedules", async () => {
  const {rowsOf, titleOf, summaryOf} = await import(page("tab-rows.js"));
  const model = {
    shownSchedules: [
      {id: "1", owner: {kind: "session", id: "s1"}, action: {kind: "prompt", sessionId: "s1"}},
      {id: "2", owner: {kind: "global", id: null}, action: {kind: "message", to: "s1"}},
      {id: "3", owner: {kind: "global", id: null}, action: {kind: "prompt", sessionId: "s2"}},
    ],
    schedules: [],
    agents: [{sessionId: "s1", key: "k"}, {sessionId: "s2", key: "j"}],
  };
  model.schedules = model.shownSchedules;
  const rows = rowsOf("s1", model);
  assert.deepEqual(rows.hage.map((r) => [r.s.id, r.role]), [["1", "owns · targets"], ["2", "targets"]]);
  assert.equal(rows.agents.length, 1);
  assert.equal(titleOf(rows), "Schedules 3");
  assert.equal(summaryOf(rows), "1 owned · 2 target it · 1 agent");
  assert.equal(titleOf({hage: [], agents: []}), "Schedules");
});

async function withDom(run, file = "tab.js") {
  class FakeNode {
    constructor(tag) {
      Object.assign(this, {tag, children: [], attrs: {}, listeners: {}, style: {}, dataset: {}, textContent: ""});
    }
    setAttribute(k, v) { this.attrs[k] = v; }
    querySelector() { return null; }
    addEventListener(k, fn) { this.listeners[k] = fn; }
    append(...kids) { this.children.push(...kids); }
    replaceChildren(...kids) { this.children = kids; }
    get text() { return [this.textContent, ...this.children.map((c) => c.text)].join(" "); }
  }
  const {mount} = await import(page(file));
  const base = (model) => ({model: () => model, filter: {tabDone: false}, look: () => "table", paintKey: () => "k",
    refresh() {}, openForm() {}, openConfirm() {}, openSession() {}, verb: async () => {}});
  const ctx = {session: {id: "s1"}, tasks: () => [], sessions: () => [], agentIcon: () => null};
  const mounted = (model) => {
    const el = new FakeNode("div");
    mount(el, ctx, base(model));
    return el;
  };
  const painted = (model) => mounted(model).text;
  const saved = {document: globalThis.document, Node: globalThis.Node};
  globalThis.Node = FakeNode;
  globalThis.document = {
    createElement: (tag) => new FakeNode(tag),
    createElementNS: (_ns, tag) => new FakeNode(tag),
    createTextNode: (textContent) => Object.assign(new FakeNode("#text"), {textContent}),
  };
  try {
    return await run(painted, mounted);
  } finally {
    globalThis.document = saved.document;
    globalThis.Node = saved.Node;
  }
}

test("the session tab says it is loading before the first read, and shows the read's error, not the no-schedule note", async () => {
  await withDom((painted) => {
    const idle = {schedules: [], agents: [], now: UTC_8AM, zone: "UTC", loaded: false, error: null};
    const loading = painted(idle);
    assert.match(loading, /Reading schedules/);
    assert.doesNotMatch(loading, /No schedule owns|0 owned/);

    const failed = painted({...idle, error: "the daemon is not running"});
    assert.match(failed, /the daemon is not running/);
    assert.doesNotMatch(failed, /No schedule owns|0 owned/);

    const empty = painted({...idle, loaded: true});
    assert.match(empty, /No schedule owns or targets this session\./);
    assert.match(empty, /0 owned · 0 target it · 0 agent/);
  });
});

test("a failed refresh keeps the rows and their summary, and shows the error with them", async () => {
  const sched = {id: "1", name: "nightly", state: "active", next: UTC_8AM, when: {kind: "once", zone: "UTC", at: UTC_8AM},
    owner: {kind: "global", id: null}, action: {kind: "prompt", sessionId: "s1"}};
  const good = {schedules: [sched], agents: [], now: UTC_8AM, zone: "UTC", loaded: true, error: null};
  await withDom((painted) => {
    const shown = painted(good);
    assert.match(shown, /nightly/);
    assert.match(shown, /0 owned · 1 target it · 0 agent/);

    const refreshFailed = painted({...good, error: "the daemon is not running"});
    assert.match(refreshFailed, /nightly/);
    assert.match(refreshFailed, /0 owned · 1 target it · 0 agent/);
    assert.match(refreshFailed, /Could not read schedules: the daemon is not running/);
  });
});

test("a failed overview read still shows the session's agent rows, with the error and no summary", async () => {
  const agent = {sessionId: "s1", key: "s1:c1", source: "session-cron", state: "active", prompt: "check the build", nextFireAt: null};
  await withDom((painted) => {
    const shown = painted({schedules: [], agents: [agent], now: UTC_8AM, zone: "UTC", loaded: false, error: "the daemon is not running"});
    assert.match(shown, /check the build/);
    assert.match(shown, /Could not read schedules: the daemon is not running/);
    assert.doesNotMatch(shown, /owned ·/);
  });
});

test("each schedules view shows the read's error, with its rows or without them", async () => {
  const sched = {id: "1", name: "nightly", state: "active", next: UTC_8AM + 3600, when: {kind: "once", zone: "UTC", at: UTC_8AM},
    owner: {kind: "global", id: null}, action: {kind: "prompt", sessionId: "s1"}, whenWords: "once", actionWords: "prompt",
    recentRuns: [], lastRun: null};
  const failed = {schedules: [], agents: [], shownSchedules: [], shownAgents: [], now: UTC_8AM, zone: "UTC", loaded: false,
    error: "the daemon is not running"};
  for (const file of ["table.js", "agenda.js", "cards.js"]) {
    await withDom((painted) => {
      const noRows = painted(failed);
      assert.match(noRows, /Could not read schedules: the daemon is not running/, `${file}: error without rows`);
      assert.doesNotMatch(noRows, /Reading schedules|Nothing is scheduled|No schedule yet/, `${file}: no empty note with the error`);

      const withRows = painted({...failed, schedules: [sched], shownSchedules: [sched], loaded: true});
      assert.match(withRows, /nightly/, `${file}: keeps its rows`);
      assert.match(withRows, /Could not read schedules: the daemon is not running/, `${file}: error with rows`);
    }, file);
  }
});

test("a failed read draws the Cards error note and no empty group under it", async () => {
  const failed = {schedules: [], agents: [], shownSchedules: [], shownAgents: [], now: UTC_8AM, zone: "UTC", loaded: false,
    error: "the daemon is not running"};
  await withDom((_painted, mounted) => {
    const sections = [];
    const walk = (node) => {
      if (node.tag === "section") sections.push(node);
      node.children.forEach(walk);
    };
    walk(mounted(failed));
    assert.deepEqual(sections, [], "the Cards view draws no group when there are no schedules");
  }, "cards.js");
});

test("the form checks a draft and builds the add payload the daemon takes", async () => {
  const core = await import(page("form/core.js"));
  const d = core.newDraft("s1", Date.UTC(2026, 11, 1, 8));
  d.name = "tidy";
  d.when = {kind: "interval", zone: "UTC", every: 0, unit: "min", ends: "", maxRuns: ""};
  d.action = {...core.blankAction("prompt", "s1"), text: "go"};
  const found = core.problems(d, UTC_8AM).map((p) => p.f);
  assert.deepEqual(found, ["every"]);
  d.when.every = 60;
  assert.deepEqual(core.problems(d, UTC_8AM), []);
  const spec = core.addSpec(d);
  assert.deepEqual(spec.when, {kind: "interval", zone: "UTC", every: 3600, ends: null, maxRuns: null});
  assert.deepEqual(spec.action, {kind: "prompt", target: "existing", session: "s1", text: "go"});
  assert.deepEqual(spec.owner, {kind: "global", id: null});
});

const stored = (action, over = {}) => ({id: "k1", name: "nightly", when: {kind: "once", zone: "UTC", at: UTC_8AM},
  owner: {kind: "global", id: null}, missed: {policy: "catchUp"}, grace: null, timeout: null, action, ...over});
const SESSION = {agent: "claude", cwd: "/tmp", model: null, effort: null, mode: null, sessionName: null, forkOf: null};

test("a prompt to a new session each run sends a prompt with target new, its end, agent, folder and mode", async () => {
  const core = await import(page("form/core.js"));
  const d = {...core.newDraft(null, Date.UTC(2026, 11, 1, 8)), name: "nightly"};
  d.when = {kind: "interval", zone: "UTC", every: 1, unit: "h", ends: "", maxRuns: ""};
  d.action = {...core.blankAction("spawn"), agent: "claude", cwd: "/tmp", prompt: "go", mode: "plan", end: "archive"};
  assert.deepEqual(core.addSpec(d).action,
    {kind: "prompt", target: "new", text: "go", ...SESSION, mode: "plan", end: "archive"});
});

test("a prompt to a kept session sends target kept, its end and session name, and no session id", async () => {
  const core = await import(page("form/core.js"));
  const d = {...core.newDraft(null, Date.UTC(2026, 11, 1, 8)), name: "keeper"};
  d.when = {kind: "interval", zone: "UTC", every: 1, unit: "h", ends: "", maxRuns: ""};
  d.action = {...core.blankAction("kept"), agent: "claude", cwd: "/tmp", prompt: "go", sessionName: "keeper", end: "leave"};
  assert.deepEqual(core.addSpec(d).action,
    {kind: "prompt", target: "kept", text: "go", ...SESSION, sessionName: "keeper", end: "leave"});
});

test("a started kept session edits its text and end, and sends no target and no agent", async () => {
  const core = await import(page("form/core.js"));
  const d = core.draftOf(stored({kind: "prompt", target: "kept", sessionId: "sess1", text: "go", ...SESSION, end: "archive"}));
  d.action.prompt = "go again";
  d.action.end = "leave";
  assert.deepEqual(Object.keys(core.editChanges(d)).sort(), ["end", "missed", "name", "owner", "text", "timeout", "when"]);
  assert.equal(core.editChanges(d).text, "go again");
  assert.equal(core.editChanges(d).end, "leave");
});

test("a new session needs an agent and a folder, and each names its own problem", async () => {
  const core = await import(page("form/core.js"));
  const d = {...core.newDraft(null, Date.UTC(2026, 11, 1, 8)), name: "nightly"};
  d.when = {kind: "interval", zone: "UTC", every: 1, unit: "h", ends: "", maxRuns: ""};
  d.action = {...core.blankAction("spawn"), agent: "claude", cwd: "", prompt: "go"};
  assert.deepEqual(core.problems(d, UTC_8AM).map((p) => p.f), ["cwd"]);
  d.action = {...core.blankAction("kept"), agent: "claude", cwd: "/tmp", prompt: ""};
  assert.deepEqual(core.problems(d, UTC_8AM).map((p) => p.f), ["prompt"]);
  d.action = {...core.blankAction("prompt", ""), text: "go"};
  assert.deepEqual(core.problems(d, UTC_8AM).map((p) => p.f), ["target"]);
});

test("a stored prompt reads as a new-session, kept or existing draft; a duplicate of a kept one starts again", async () => {
  const core = await import(page("form/core.js"));
  const kindOf = (action, opts) => core.draftOf(stored(action), opts).action;
  assert.equal(kindOf({kind: "prompt", target: "new", text: "go", ...SESSION}).kind, "spawn");
  assert.equal(kindOf({kind: "prompt", target: "new", text: "go", ...SESSION}).prompt, "go");
  const kept = kindOf({kind: "prompt", target: "kept", sessionId: "sess1", text: "go", ...SESSION});
  assert.equal(kept.kind, "kept");
  assert.equal(kept.sessionId, "sess1");
  const existing = kindOf({kind: "prompt", target: "existing", sessionId: "s1", text: "go"});
  assert.deepEqual([existing.kind, existing.target], ["prompt", "s1"]);
  assert.equal(kindOf({kind: "spawn", prompt: "go", ...SESSION}).kind, "spawn", "a stored spawn reads as a new session");
  const copy = core.draftOf(stored({kind: "prompt", target: "kept", sessionId: "sess1", text: "go", ...SESSION}),
    {duplicate: true});
  assert.equal(copy.id, null);
  assert.equal(copy.action.kind, "kept");
  assert.equal(copy.action.sessionId, null);
});

test("the mode choices are the agent's modes, default first, with the agent default as the empty choice", async () => {
  const {modeItems} = await import(page("form/shared.js"));
  const agents = {claude: {modes: ["plan", "default", "bypassPermissions"], default: "default"}};
  assert.deepEqual(modeItems(agents, "claude", ""),
    [["", "agent default"], ["default", "default"], ["plan", "plan"], ["bypassPermissions", "bypassPermissions"]]);
  assert.deepEqual(modeItems(agents, "unknown", ""), [["", "agent default"]]);
  assert.deepEqual(modeItems(agents, "claude", "gone").at(-1), ["gone", "gone"], "a saved mode the agent lost still shows");
});

test("a run's or a fire's Open turn opens the session's panel at that turn, on Activity", async () => {
  const {create} = await import(page("base.js"));
  const opened = [];
  const hage = {panel: {open: (sid, opts) => opened.push([sid, opts])}, core: {call: async () => ({sessions: []})}};
  create(hage).openTurn("s1", "s1:120");
  assert.deepEqual(opened, [["s1", {turn: "s1:120"}]]);
});

test("a verb's undo reaches the toast as the API's {label, run} shape, and runs the undo", async () => {
  const {create} = await import(page("base.js"));
  const toasts = [];
  const hage = {
    call: async () => ({state: "paused"}),
    core: {call: async () => ({sessions: []})},
    toast: (def) => toasts.push(def),
  };
  const base = create(hage);
  let undone = 0;
  await base.verb("pause", {schedule: "s1"}, {text: "Paused.", undo: () => { undone += 1; }});
  assert.equal(toasts.length, 1);
  assert.equal(toasts[0].text, "Paused.");
  assert.equal(typeof toasts[0].undo.run, "function");
  toasts[0].undo.run();
  assert.equal(undone, 1);
});

test("the inspector offers Run now on a done schedule, and Cancel run while one runs", async () => {
  const {actionsOf} = await import(page("actions.js"));
  const ids = (x, live = null) => actionsOf(x, live).map((a) => a.id);
  assert.deepEqual(ids({state: "done"}), ["run-now", "edit", "duplicate", "delete"]);
  assert.deepEqual(ids({state: "paused"}), ["run-now", "resume", "edit", "duplicate", "delete"]);
  assert.deepEqual(ids({state: "active"}), ["run-now", "pause", "edit", "duplicate", "delete"]);
  const live = {id: "r7"};
  const cancel = actionsOf({state: "active"}, live).find((a) => a.id === "cancel");
  assert.deepEqual(cancel.params, {run: "r7"});
  assert.equal(ids({state: "active"}, live).includes("run-now"), false);
});

test("a fire links to its hage turn only when one was linked, and shows that turn's state", async () => {
  const {fireTurn} = await import(page("detail.js"));
  assert.deepEqual(fireTurn({at: 1, hageTurnId: null, turnState: null}), {linked: false, text: "no turn linked", tone: "faint"});
  assert.deepEqual(fireTurn({at: 1, hageTurnId: "s1:9", turnState: "running"}), {linked: true, text: "running", tone: "run"});
});

test("a command's env is shown as KEY=value lines, values included", async () => {
  const {envLines} = await import(page("actions.js"));
  assert.deepEqual(envLines({API_MODE: "fast", TOKEN_FILE: "/tmp/t"}), ["API_MODE=fast", "TOKEN_FILE=/tmp/t"]);
  assert.deepEqual(envLines({}), []);
});

test("a session a schedule started has the clock mark; one started by anything else has none", async () => {
  const {marks} = await import(page("mark.js"));
  const [clock] = marks({startedBy: {extension: "scheduler", label: "schedule nightly"}});
  assert.deepEqual([clock.key, clock.title, typeof clock.icon], ["clock", "started by schedule nightly", "function"]);
  assert.deepEqual(marks({startedBy: {extension: "other"}}), []);
  assert.deepEqual(marks({startedBy: null}), []);
});

test("the Table has one header for each of its eight cells, and the state is one of them", async () => {
  const {COLUMNS} = await import(page("table.js"));
  assert.equal(COLUMNS.length, 8);
  assert.equal(COLUMNS.at(-1), "State");
});

test("a spawn names its model, effort, mode and fork, and a command sends its env pairs", async () => {
  const core = await import(page("form/core.js"));
  const spawn = {...core.newDraft("s1", Date.UTC(2026, 11, 1, 8)), name: "nightly"};
  spawn.when = {kind: "interval", zone: "UTC", every: 1, unit: "h", ends: "", maxRuns: ""};
  spawn.action = {...core.blankAction("spawn"), agent: "claude", cwd: "/tmp", prompt: "go",
    model: "opus", effort: "high", mode: "plan", forkOf: "s9"};
  assert.deepEqual(core.addSpec(spawn).action,
    {kind: "prompt", target: "new", text: "go", agent: "claude", cwd: "/tmp", model: "opus", effort: "high", mode: "plan",
      sessionName: null, forkOf: "s9", end: "forget"});
  const command = {...spawn, action: {...core.blankAction("command"), command: "tidy", cwd: "/tmp",
    env: [["API_MODE", "fast"], ["", ""]]}};
  assert.deepEqual(core.addSpec(command).action,
    {kind: "command", command: "tidy", cwd: "/tmp", env: {API_MODE: "fast"}});
});

test("an edit sends a prompt's or a message's session, and a spawn's edit sends none", async () => {
  const core = await import(page("form/core.js"));
  const base = {...core.newDraft("s1", Date.UTC(2026, 11, 1, 8)), id: "s-1", name: "nightly"};
  base.when = {kind: "interval", zone: "UTC", every: 1, unit: "h", ends: "", maxRuns: ""};
  const prompt = {...base, action: {...core.blankAction("prompt", "s2"), text: "go"}};
  assert.equal(core.editChanges(prompt).session, "s2");
  const message = {...base, action: {...core.blankAction("message", "s3"), text: "hi"}};
  assert.equal(core.editChanges(message).session, "s3");
  const spawn = {...base, action: {...core.blankAction("spawn"), agent: "claude", cwd: "/tmp", prompt: "go"}};
  assert.equal("session" in core.editChanges(spawn), false);
  assert.deepEqual(core.EDITABLE.prompt, ["text", "target"]);
});

test("a session's Resume line names the asleep session crons that come back with it", async () => {
  const {resumeLineOf} = await import(page("tab-rows.js"));
  const agents = [
    {state: "asleep", source: "session-cron", prompt: "tidy the tests"},
    {state: "asleep", source: "durable-cron", prompt: "next claude"},
    {state: "asleep", source: "session-cron", prompt: "poll the build"},
    {state: "active", source: "session-cron", prompt: "awake"},
  ];
  assert.equal(resumeLineOf(agents), "Resume brings back 2 session crons: tidy the tests, poll the build");
  assert.equal(resumeLineOf([agents[3]]), null);
});

test("the session tab's own Done chip shows a done schedule that the view hides", async () => {
  const {rowsOf} = await import(page("tab-rows.js"));
  const schedules = [
    {id: "1", state: "active", owner: {kind: "session", id: "s1"}, action: {kind: "prompt", sessionId: "s1"}},
    {id: "2", state: "done", owner: {kind: "session", id: "s1"}, action: {kind: "prompt", sessionId: "s1"}},
  ];
  const model = {schedules, shownSchedules: schedules.filter((s) => s.state !== "done"), agents: []};
  assert.deepEqual(rowsOf("s1", model).hage.map((r) => r.s.id), ["1"]);
  assert.deepEqual(rowsOf("s1", model, {done: true}).hage.map((r) => r.s.id), ["1", "2"]);
});

test("the session tab groups its rows as the chosen Look does", async () => {
  const {sectionsOf} = await import(page("tab-rows.js"));
  const now = UTC_8AM;
  const items = [
    {next: null, zone: "UTC", owner: {kind: "global", id: null}, label: "c"},
    {next: now + 2 * 3600, zone: "UTC", owner: null, label: "b"},
    {next: now + 30, zone: "UTC", owner: {kind: "session", id: "s1"}, label: "a"},
  ].sort((a, b) => (a.next ?? Infinity) - (b.next ?? Infinity));
  assert.deepEqual(sectionsOf("table", items, now).map((s) => s.items.length), [3]);
  assert.deepEqual(sectionsOf("agenda", items, now).map((s) => s.label), ["Now", "Today", "Not scheduled"]);
  assert.deepEqual(sectionsOf("cards", items, now).map((s) => s.label), ["Session s1", "Agent schedules", "Global"]);
});

test("a run strip shows each recent run as a dot in its tone, oldest first", async () => {
  const {dotsOf} = await import(page("strip.js"));
  assert.deepEqual(dotsOf([
    {state: "succeeded"},
    {state: "failed"},
    {state: "running", waitingOnYou: true},
  ]).map((d) => d.tone), ["ok", "fail", "signal"]);
});

test("a draft reads in plain words: its when, its zone, its end and its run limit", async () => {
  const {whenWords} = await import(page("form/core.js"));
  const w = (over) => ({kind: "cron", zone: "UTC", cron: "0 9 * * *", every: 1, unit: "h", at: "", ends: "", maxRuns: "", ...over});
  assert.equal(whenWords(w({cron: "0 9 * * 1-5"})), "Every weekday at 09:00, UTC");
  assert.equal(whenWords(w({cron: "30 8 * * 5"})), "Every Friday at 08:30, UTC");
  assert.equal(whenWords(w({kind: "interval", every: 2, unit: "h"})), "Every 2 h, UTC");
  assert.equal(whenWords(w({kind: "interval", every: 30, unit: "min"})), "Every 30 min, UTC");
  assert.equal(whenWords(w({kind: "once", at: "2026-12-01T09:00"})), "Once on Tue 1 Dec 09:00, UTC");
  assert.equal(whenWords(w({ends: "2027-01-31", maxRuns: "10"})), "Every day at 09:00, UTC; until 2027-01-31; at most 10 runs");
});

test("each Cards step owns the problems of its own fields, so Next stops on the first one", async () => {
  const core = await import(page("form/core.js"));
  const d = core.newDraft("s1", Date.UTC(2026, 11, 1, 8));
  d.name = "";
  d.when = {kind: "cron", zone: "UTC", cron: "0 9 * * *", every: 1, unit: "h", at: "", ends: "", maxRuns: ""};
  d.action = {...core.blankAction("prompt", ""), text: ""};
  const fields = core.problemsByStep(d, UTC_8AM).map((list) => list.map((p) => p.f));
  assert.deepEqual(fields, [[], ["target", "text"], ["name"]]);
  assert.equal(core.firstStepWithProblem(d, UTC_8AM), 1);
  d.action = {...core.blankAction("prompt", "s1"), text: "go"};
  d.name = "tidy";
  assert.equal(core.firstStepWithProblem(d, UTC_8AM), -1);
});

test("each Agenda bracket shows its value in words: the repeat, the time, the session and the owner", async () => {
  const {valueText} = await import(page("form/agenda.js"));
  const core = await import(page("form/core.js"));
  const names = core.namesOf([{id: "t1", name: "Release"}], [{id: "s1", name: "tidy-up"}]);
  const d = core.newDraft(null, UTC_8AM * 1000);
  d.when = {kind: "cron", zone: "Asia/Taipei", cron: "30 8 * * 1-5", every: 1, unit: "h", at: "", ends: "", maxRuns: ""};
  assert.equal(valueText("preset", d, names), "Every weekday");
  assert.equal(valueText("value", d, names), "08:30");
  assert.equal(valueText("zone", d, names), "Asia/Taipei");
  d.when = {...d.when, kind: "interval", every: 2, unit: "h"};
  assert.equal(valueText("preset", d, names), "Every");
  assert.equal(valueText("value", d, names), "2 h");
  d.action = {...core.blankAction("prompt", "s1"), text: ""};
  assert.equal(valueText("target", d, names), "tidy-up");
  assert.equal(valueText("text", d, names), "write the text");
  d.owner = {kind: "task", id: "t1"};
  assert.equal(valueText("owner", d, names), "task Release");
  d.when = {...d.when, kind: "once", at: ""};
  assert.equal(valueText("value", d, names), "pick a time");
});

test("the Ask to cancel button is for an active schedule its agent can cancel, in a session hage drives", async () => {
  const {canAsk} = await import(page("detail.js"));
  const {agentRows} = await import(page("base.js"));
  const open = {source: "agy-cron", state: "active", live: true, drives: true, cancellable: true};
  assert.equal(canAsk(open), true);
  assert.equal(canAsk({...open, drives: false}), false, "a session in a terminal is never prompted (ADR 0002)");
  assert.equal(canAsk({...open, cancellable: false}), false, "the daemon says the agent has no cancel prompt for it");
  assert.equal(canAsk({...open, state: "asleep"}), false);
  assert.equal(canAsk({...open, state: "ended"}), false);
  const [row] = agentRows([{sessionId: "s1", live: true, drives: false, agent: "claude",
    schedules: [{id: "c1", source: "session-cron", state: "active"}]}]);
  assert.equal(row.drives, false);
});

test("an agent row names its session by the sessionId that session.list gives", async () => {
  const {agentRows} = await import(page("base.js"));
  const [row] = agentRows([{sessionId: "s_1", name: "builder", live: true, agent: "agy",
    schedules: [{id: "c1", source: "agy-cron", state: "active"}]}]);
  assert.equal(row.sessionId, "s_1");
  assert.equal(row.key, "s_1:c1");
  assert.equal(row.sessionName, "builder");
});

test("a read that brings only a new clock is not a change, so the view does not paint again", async () => {
  const {create} = await import(page("base.js"));
  let overview = {now: 1, schedules: [{id: "a", name: "nightly"}], switch: true};
  const hage = {
    call: async () => structuredClone(overview),
    core: {call: async () => ({sessions: [{sessionId: "s_1", schedules: [{id: "c1", state: "active"}]}]})},
  };
  const base = create(hage);
  await base.refresh(null, {force: true});
  const first = base.paintKey();
  overview = {...overview, now: 2};
  await base.refresh(null, {force: true});
  assert.equal(base.paintKey(), first);
  overview = {...overview, schedules: [{id: "a", name: "nightly", state: "paused"}]};
  await base.refresh(null, {force: true});
  assert.notEqual(base.paintKey(), first);
  const changed = base.paintKey();
  base.filter.done = true;
  assert.notEqual(base.paintKey(), changed, "a filter change paints again");
});

test("a session's schedules are those it owns or targets: a kept prompt its kept session, a new one its fork source", async () => {
  const {roleOf} = await import(page("tab-rows.js"));
  const owner = {kind: "global", id: null};
  const kept = {owner, action: {kind: "prompt", target: "kept", sessionId: "s1"}};
  const forked = {owner, action: {kind: "prompt", target: "new", sessionId: null, forkOf: "s1"}};
  const fresh = {owner, action: {kind: "prompt", target: "new", sessionId: null, forkOf: null}};
  assert.equal(roleOf(kept, "s1"), "targets");
  assert.equal(roleOf(forked, "s1"), "targets");
  assert.equal(roleOf(fresh, "s1"), null);
});

test("a schedule's problem raises one Needs you problem with Open schedule and Pause, and clears it when the daemon drops it", async () => {
  const {create} = await import(page("problems.js"));
  const calls = [];
  const hage = {notice: (text, opts) => calls.push({text, opts})};
  const opened = [];
  const paused = [];
  const problems = create(hage, {open: (id) => opened.push(id), pause: (id) => paused.push(id)});
  const problem = {code: "target-unpromptable", text: "Schedule nightly did not run: nothing to resume.", fingerprint: "r-1-3"};
  problems.sync({schedules: [{id: "s-1", name: "nightly", problem}, {id: "s-2", name: "ok", problem: null}]});
  problems.sync({schedules: [{id: "s-1", name: "nightly", problem}]});
  assert.equal(calls.length, 1, "the same fingerprint is not raised again");
  assert.equal(calls[0].text, problem.text);
  assert.equal(calls[0].opts.kind, "problem");
  assert.equal(calls[0].opts.key, "schedule:s-1");
  assert.equal(calls[0].opts.fingerprint, "r-1-3");
  assert.deepEqual(calls[0].opts.actions.map((a) => a.label), ["Open schedule", "Pause"]);
  calls[0].opts.actions[0].run();
  calls[0].opts.actions[1].run();
  assert.deepEqual(opened, ["s-1"]);
  assert.deepEqual(paused, ["s-1"]);
  problems.sync({schedules: [{id: "s-1", name: "nightly", problem: null}]});
  assert.deepEqual(calls[1], {text: "", opts: {kind: "problem", key: "schedule:s-1"}});
  problems.sync({schedules: []});
  assert.equal(calls.length, 2, "a key already cleared is not cleared again");
});

test("a gone kept session's problem adds Start a new kept session, which asks the daemon for a new one", async () => {
  const {create} = await import(page("problems.js"));
  const calls = [];
  const hage = {notice: (text, opts) => calls.push({text, opts})};
  const restarted = [];
  const problems = create(hage, {open: () => {}, pause: () => {}, restart: (id) => restarted.push(id)});
  const problem = {code: "kept-session-gone", text: "Schedule nightly did not run: the kept session is gone.", fingerprint: "r-2-1"};
  problems.sync({schedules: [{id: "s-2", name: "nightly", problem}]});
  assert.deepEqual(calls[0].opts.actions.map((a) => a.label), ["Open schedule", "Pause", "Start a new kept session"]);
  calls[0].opts.actions[2].run();
  assert.deepEqual(restarted, ["s-2"]);
});

test("the Session field: hage.pickSession gives the session, the draft keeps its id and name; a cancel keeps the target", async () => {
  const core = await import(page("form/core.js"));
  const a = core.blankAction("prompt");
  const hage = {pickSession: async () => ({id: "s_9", name: "nightly"})};
  assert.equal(core.targetLabel(a, []), "Pick a session…");
  assert.equal(await core.pickTarget(hage, a), true);
  assert.equal(a.target, "s_9");
  assert.equal(core.targetLabel(a, []), "nightly");
  hage.pickSession = async () => null;
  assert.equal(await core.pickTarget(hage, a), false);
  assert.equal(a.target, "s_9");
});

test("the Session field names a target by its picked name, else by its listed session, else by its id", async () => {
  const core = await import(page("form/core.js"));
  assert.equal(core.targetLabel({target: "s_1", targetName: "picked"}, [{id: "s_1", name: "listed"}]), "picked");
  assert.equal(core.targetLabel({target: "s_1"}, [{id: "s_1", name: "listed"}]), "listed");
  assert.equal(core.targetLabel({target: "s_7"}, []), "s_7");
});

test("the Cards name a session owner by its name, and hint its id", async () => {
  const {groupCards} = await import(page("cards.js"));
  const [named, unknown] = groupCards([
    {id: "a", owner: {kind: "session", id: "s9"}},
    {id: "b", owner: {kind: "session", id: "s8"}},
  ], {}, {s9: "nightly"});
  assert.equal(named.label, "Session nightly");
  assert.equal(named.hint, "s9");
  assert.equal(unknown.label, "Session s8");
});

test("the owner words name a session by its listed name, else its id", async () => {
  const core = await import(page("form/core.js"));
  const names = core.namesOf([{id: "t1", name: "Release"}], [{id: "s9", name: "nightly"}]);
  assert.equal(core.ownerWords({kind: "session", id: "s9"}, names), "session nightly");
  assert.equal(core.ownerWords({kind: "session", id: "s8"}, names), "session s8");
  assert.equal(core.ownerWords({kind: "task", id: "t1"}, names), "task Release");
});

test("a prompt names the session the picker gave, before the session list has it", async () => {
  const core = await import(page("form/core.js"));
  const names = core.namesOf([], []);
  const a = {...core.blankAction("prompt"), target: "s_9", targetName: "nightly", text: "go"};
  assert.equal(core.actionWords(a, names), "prompt nightly");
});

test("the Cards Review names the end of run of a new or kept session, and none for a prompt to a session", async () => {
  const core = await import(page("form/core.js"));
  const {reviewRows} = await import(page("form/cards.js"));
  const names = core.namesOf([], []);
  const draft = (kind, extra = {}) => ({...core.newDraft(null, Date.UTC(2026, 11, 1, 8)), name: "nightly",
    when: {kind: "interval", zone: "UTC", every: 1, unit: "h", ends: "", maxRuns: ""},
    action: {...core.blankAction(kind), agent: "claude", cwd: "/tmp", prompt: "go", ...extra}});
  const labels = (rows) => rows.map(([k]) => k);
  const spawn = reviewRows(draft("spawn"), names);
  assert.deepEqual(labels(spawn).slice(2, 4), ["Do", "End"]);
  assert.equal(spawn.find(([k]) => k === "End")[1], "Forget the session when it succeeds");
  const kept = reviewRows(draft("kept", {end: "archive"}), names);
  assert.equal(kept.find(([k]) => k === "End")[1], "Archive it");
  const prompt = reviewRows(draft("prompt", {target: "s_9", targetName: "nightly"}), names);
  assert.equal(labels(prompt).includes("End"), false);
});

test("an OpenCode automation reads with its own words, and an unknown source reads as itself", async () => {
  const {agentWhen} = await import(page("detail.js"));
  assert.equal(agentWhen({source: "opencode-automation", cron: "0 * * * *"}), "opencode automation: 0 * * * *");
  assert.equal(agentWhen({source: "opencode-automation", cron: null}), "opencode automation");
  assert.equal(agentWhen({source: "other-source", cron: null}), "other-source");
  assert.equal(agentWhen({source: "opencode-automation", every: "5 minutes"}), "opencode automation: every 5 minutes");
  assert.equal(agentWhen({source: "opencode-automation", at: "in 1 minute"}), "opencode automation: at in 1 minute");
  assert.equal(agentWhen({source: "opencode-automation", cron: "0 * * * *", tz: "Asia/Taipei"}),
    "opencode automation: 0 * * * * (Asia/Taipei)");
  assert.equal(agentWhen({source: "opencode-automation", every: "5 minutes", tz: "Asia/Taipei"}),
    "opencode automation: every 5 minutes", "the zone does not change an interval");
  assert.equal(agentWhen({source: "opencode-automation", at: "in 1 minute", tz: "UTC"}), "opencode automation: at in 1 minute");
  assert.equal(agentWhen({source: "opencode-automation", command: "ls"}), "opencode automation");
});

test("an agent row is labelled by its prompt, command, name, session or source", async () => {
  const {label} = await import(page("detail.js"));
  const x = {source: "opencode-automation", sessionName: "s", name: "nightly", command: "make", prompt: "ping"};
  assert.equal(label(x), "ping");
  assert.equal(label({...x, prompt: null}), "make");
  assert.equal(label({...x, prompt: null, command: null}), "nightly");
  assert.equal(label({...x, prompt: null, command: null, name: null}), "s");
  assert.equal(label({source: "opencode-automation"}), "opencode-automation");
  assert.equal(label({...x, prompt: "p".repeat(80)}).length, 60);
});

test("a paused agent schedule can be asked to cancel", async () => {
  const {canAsk} = await import(page("detail.js"));
  const open = {source: "opencode-automation", state: "paused", drives: true, cancellable: true};
  assert.equal(canAsk(open), true);
  assert.equal(canAsk({...open, drives: false}), false);
  assert.equal(canAsk({...open, state: "ended"}), false);
});

test("the Schedules page shows an open agent schedule, a paused one too, until the filter takes it out", async () => {
  const {create, AGENT_STATES} = await import(page("base.js"));
  const hage = {
    call: async () => ({now: 1, schedules: [], switch: true}),
    core: {call: async () => ({sessions: [{sessionId: "s_1", live: true, schedules: [
      {id: "a", state: "active"}, {id: "p", state: "paused"}, {id: "n", state: "asleep"}, {id: "e", state: "ended"}]}]})},
  };
  const base = create(hage);
  await base.refresh(null, {force: true});
  assert.deepEqual(base.model().shownAgents.map((a) => a.id), ["a", "p"]);
  assert.ok(AGENT_STATES.some(([k]) => k === "paused"), "a chip for the state");
  base.filter.agentStates = ["paused"];
  assert.deepEqual(base.model().shownAgents.map((a) => a.id), ["p"]);
});

test("a paused agent schedule's ask to cancel reads as open like an active one's", async () => {
  const {askOpen, askWords, agentState} = await import(page("detail.js"));
  const open = {source: "opencode-automation", state: "paused", ask: {answered: false}};
  assert.equal(askOpen(open), true);
  assert.deepEqual(agentState(open), {text: "cancel asked", tone: "caution"});
  assert.match(askWords(open), /^asked: the agent's turn runs/);
  assert.equal(askOpen({...open, ask: {answered: true}}), false);
  assert.equal(askWords({...open, ask: {answered: true}}), "asked; the turn ended and the schedule is still paused");
  assert.equal(askWords({...open, state: "ended", ask: {answered: true}}), "asked earlier");
  assert.equal(askOpen({...open, state: "ended"}), false);
  assert.deepEqual(agentState({state: "paused"}), {text: "paused", tone: "caution"});
});

test("an at trigger reads as a time in the page's zone, and the raw text stays when it is no time", async () => {
  const {agentWhen} = await import(page("detail.js"));
  const x = {source: "opencode-automation", at: "2026-12-01T08:00:00Z"};
  assert.equal(agentWhen(x, "UTC"), "opencode automation: at Tue 1 Dec 08:00");
  assert.equal(agentWhen(x, "Asia/Taipei"), "opencode automation: at Tue 1 Dec 16:00");
  assert.equal(agentWhen({...x, at: "in 1 minute"}, "UTC"), "opencode automation: at in 1 minute");
});

test("the agent facts list shows an agent schedule's name and command", async () => {
  const {agentFactRows} = await import(page("detail.js"));
  const keys = (x) => agentFactRows(x).map(([k]) => k);
  assert.deepEqual(keys({source: "x"}), []);
  assert.deepEqual(agentFactRows({name: "nightly", command: "make all"}), [["name", "nightly"], ["command", "make all"]]);
  assert.deepEqual(keys({name: "n"}), ["name"]);
});
