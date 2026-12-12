"use strict";
// The built-in history page half: its view alone, then through the real page host. The module
// keeps its reads per session across tests, so each host test uses its own session id.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const DIR = path.join(__dirname, "../../src/hage/extensions/history");
let HistoryView;
test.before(async () => { HistoryView = await import(path.join(DIR, "view.js")); });

const turn = (more = {}) => ({kind: "turn", startOffset: 100, endOffset: 900, startedAt: 1760000000,
  endedAt: 1760000300, endReason: "completed", source: "human", open: false,
  request: "fix the ledger sort", line: "sorted by last activity; tests pass", ...more});
const reply = (entries, more = {}) => ({sessionId: "s_1", entries, olderUnread: 0, inferring: true, ...more});

test("a closed turn shows its Request, its end line and its end reason, both texts inferred", () => {
  const [e] = HistoryView.view(reply([turn()])).entries;
  assert.deepEqual(e.request, {text: "fix the ledger sort", inferred: true});
  assert.deepEqual(e.line, {text: "sorted by last activity; tests pass", inferred: true});
  assert.equal(e.at, 1760000000);
  assert.equal(e.state, "completed");
  assert.equal(e.open, false);
  assert.deepEqual(e.range, {start: 100, end: 900});
});

test("an open turn shows its Request and the session's current Activity line", () => {
  const open = turn({open: true, endOffset: null, endedAt: null, endReason: null, line: null});
  const [e] = HistoryView.view(reply([open]), {activity: "running the web tests"}).entries;
  assert.equal(e.open, true);
  assert.equal(e.state, "in progress");
  assert.deepEqual(e.line, {text: "running the web tests", inferred: true});
  assert.deepEqual(e.range, {start: 100, end: null});
});

test("text not inferred yet says so, and says the model is off when it is", () => {
  const bare = turn({request: null, line: null});
  const [waiting] = HistoryView.view(reply([bare])).entries;
  assert.deepEqual(waiting.request, {text: "not inferred yet", inferred: false, pending: true});
  assert.deepEqual(waiting.line, {text: "not inferred yet", inferred: false, pending: true});
  const [off] = HistoryView.view(reply([bare], {inferring: false})).entries;
  assert.deepEqual(off.request, {text: "the model is off", inferred: false, pending: true});
});

test("a group of quiet loop turns is one entry that shows its latest turn and its size", () => {
  const latest = turn({startOffset: 5000, endOffset: 5600, startedAt: 1760009000, source: "scheduled",
    request: "check the deploy", line: "deploy still green"});
  const group = {kind: "group", startOffset: 3000, count: 4, from: 1760005000, to: 1760009100,
    members: [3000, 3800, 4400, 5000], source: "scheduled", request: latest.request, line: latest.line, latest};
  const [e] = HistoryView.view(reply([group])).entries;
  assert.equal(e.key, 3000);
  assert.equal(e.at, 1760005000);
  assert.equal(e.note, "×4 scheduled, same prompt");
  assert.deepEqual(e.request, {text: "check the deploy", inferred: true});
  assert.deepEqual(e.line, {text: "deploy still green", inferred: true});
  assert.equal(e.state, "completed");
  assert.deepEqual(e.range, {start: 5000, end: 5600});
});

test("a turn not started by a plain human message says where it came from", () => {
  const notes = ["human", "skill", "scheduled", "unknown"].map(
    (source) => HistoryView.view(reply([turn({source})])).entries[0].note);
  assert.deepEqual(notes, [null, "skill", "scheduled", "may not be from a human"]);
});

test("a turn an extension started says who sent its prompt, even with no extension to mark it", () => {
  const from = (more) => HistoryView.view(reply([turn({source: "extension", ...more})])).entries[0].note;
  assert.equal(from({ext: "agent-messages", sender: "s_a", hop: 1}), "from s_a");
  assert.equal(from({ext: "trigger", sender: null, hop: 1}), "from trigger");
});

test("a turn another session started names that session, not an extension", () => {
  const [e] = HistoryView.view(reply([turn({source: "session", sender: "s_a", senderLabel: 'session "build-api"', hop: 2})])).entries;
  assert.equal(e.note, 'from session "build-api"');
});

test("older entries are offered a page at a time; with none left the start of the session shows", () => {
  const many = HistoryView.view(reply([turn()], {olderUnread: 7}), {step: 3});
  assert.deepEqual(many.older, {unread: 7, next: 3, label: "Show 3 older"});
  const few = HistoryView.view(reply([turn()], {olderUnread: 2}), {step: 3});
  assert.equal(few.older.label, "Show 2 older");
  const none = HistoryView.view(reply([turn()]), {step: 3});
  assert.equal(none.older, null);
  assert.equal(none.start, 1760000000);
});

const said = (sessionUpdate, text, more = {}) => ({sessionUpdate, content: {type: "text", text}, ...more});
const range = (updates, more = {}) => ({sessionId: "s_1", start: 100, end: 900, updates, truncated: false, ...more});

test("an entry's records read as one line each: who, then the words; no thinking, no tool output", () => {
  const ev = HistoryView.records(range([
    said("user_message_chunk", "fix the\n  ledger sort", {provenance: "human"}),
    said("agent_thought_chunk", "the key is wrong"),
    said("agent_message_chunk", "I'll look at the sort key first."),
    {sessionUpdate: "tool_call", toolCallId: "t1", title: "Read fleet.js", kind: "read"},
    {sessionUpdate: "tool_call_update", toolCallId: "t1", status: "completed", content: [{type: "content"}]},
    said("user_message_chunk", "also the rows", {provenance: "steering"}),
    {sessionUpdate: "turn_end", reason: "completed"},
  ]));
  assert.equal(ev.head, "7 records · bytes 100–900");
  assert.deepEqual(ev.lines, [
    {who: "you", text: "fix the ledger sort"},
    {who: "agent", text: "I'll look at the sort key first."},
    {who: "tool", text: "Read fleet.js"},
    {who: "you · steered", text: "also the rows"},
    {who: "end", text: "completed"},
  ]);
  assert.equal(ev.hidden, 0);
});

test("a long entry shows its first 40 lines until all are asked for; a cut range says so", () => {
  const updates = Array.from({length: 45}, (_, i) => said("agent_message_chunk", `step ${i}`));
  const first = HistoryView.records(range(updates, {truncated: true}));
  assert.equal(first.lines.length, 40);
  assert.equal(first.hidden, 5);
  assert.equal(first.head, "45 records · bytes 100–900 · only the first 1 MB is read");
  assert.equal(HistoryView.records(range(updates), {all: true}).lines.length, 45);
});

test("an end hage inferred says it is the end that was inferred", () => {
  const [e] = HistoryView.view(reply([turn({endReason: "inferred"})])).entries;
  assert.equal(e.state, "end inferred");
  const ev = HistoryView.records(range([{sessionUpdate: "turn_end", reason: "inferred"}]));
  assert.deepEqual(ev.lines, [{who: "end", text: "end inferred"}]);
});

const estimate = (more = {}) => ({calls: 140, requests: 70, lines: 70, costUsd: 1.9, seconds: 240,
  rough: false, ...more});
const wholeReply = (read = null, more = {}) => reply([turn({request: null, line: null})],
  {olderUnread: 12, wholeSession: {estimate: estimate(), read}, ...more});

test("Read whole session is offered only when older entries lack text", () => {
  assert.deepEqual(HistoryView.whole(wholeReply()), {state: "offer", label: "Read whole session"});
  assert.equal(HistoryView.whole(wholeReply(null, {olderUnread: 0})), null);
  const noCalls = wholeReply(null, {wholeSession: {estimate: estimate({calls: 0}), read: null}});
  assert.equal(HistoryView.whole(noCalls), null);
  assert.equal(HistoryView.whole(reply([turn()])), null);
});

test("the estimate shows calls, API-equivalent dollars and time, and says when it is rough", () => {
  assert.deepEqual(HistoryView.whole(wholeReply(), {asking: true}),
    {state: "asking", label: "≈ 140 calls, ≈ $1.90 API-equivalent, ≈ 4 min"});
  assert.equal(HistoryView.estimateText(estimate({calls: 1, costUsd: 0.004, seconds: 5, rough: true})),
    "≈ 1 call, < $0.01 API-equivalent, ≈ 5 s (rough)");
  assert.equal(HistoryView.estimateText(estimate({seconds: 4500})).split(", ")[2], "≈ 1 h 15 min");
});

test("an estimate whose cost the CLI did not price at list says the cost is unknown", () => {
  assert.equal(HistoryView.estimateText(estimate({costUsd: null})),
    "≈ 140 calls, cost unknown, ≈ 4 min");
});

test("a running read shows its progress in every client, and its stop", () => {
  const running = {total: 7, done: 2, failed: 0, running: true, stopped: false};
  assert.deepEqual(HistoryView.whole(wholeReply(running)), {state: "reading", label: "Reading 2 of 7…"});
  assert.deepEqual(HistoryView.whole(wholeReply({...running, stopped: true}), {asking: true}),
    {state: "stopping", label: "Stopping: 2 of 7 read; the calls running finish"});
});

test("a read that ended, and was not stopped, asks for the whole session", () => {
  const was = {total: 7, done: 3, failed: 0, running: true, stopped: false};
  assert.equal(HistoryView.readEnded(was, {...was, done: 7, running: false}), true);
  assert.equal(HistoryView.readEnded(was, {...was, running: false, stopped: true}), false);
  assert.equal(HistoryView.readEnded(null, {...was, running: false}), false);
  assert.equal(HistoryView.readEnded(was, was), false);
});

// ---------------------------------------------------------------- the panel section

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "",
    classList: {contains: (c) => (node.attrs.class || "").split(" ").includes(c)},
    append: (...ks) => node.kids.push(...ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false)),
    replaceChildren: (...ks) => { node.kids = []; node.append(...ks); },
    get textContent() { return node.text + node.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); },
  };
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.text = String(v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else node.attrs[k] = v;
  }
  node.append(kids);
  return node;
}
const h = (tag, props, ...kids) => el(tag, props, kids);
const find = (node, pred, out = []) => {
  if (pred(node)) out.push(node);
  node.kids.forEach((k) => typeof k === "object" && find(k, pred, out));
  return out;
};
const cls = (c) => (n) => (n.attrs.class || "").split(" ").includes(c);
const button = (node, text) => find(node, (n) => n.tag === "button" && n.text === text)[0];
const settle = () => new Promise((r) => setTimeout(r, 0));

const form = (more = {}) => ({id: "h_1", agent: "claude", name: "fix tests", liveness: "alive", state: "working",
  said: "", saidFrom: null, ...more});

async function panel({replies = {}, settings = {}, rows = [], modules = {}}) {
  const calls = [];
  const opened = [];
  let picked = null;
  let forms = [];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.activity", "session.range", "session.activity.read", "session.activity.stop"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [{id: "history", name: "Activity history", status: "loaded", source: "built-in", version: 1,
          oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}}, ...rows]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/history/page.js" ? import(path.join(DIR, "page.js")) : modules[url]),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        const r = (replies[name] || []).shift();
        if (r instanceof Error) throw r;
        return r;
      },
      sessions: () => forms, tasks: () => [],
      setting: (key) => ({historyStyle: "list", historyCount: 3, ...settings})[key] ?? null,
      picked: () => picked,
      open: (id, e, opts) => opened.push([id, opts]),
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  const draw = (x) => {
    const [dt, dd] = host.panelSections(x, "activity").flat();
    return {dt, dd, mount: dd.kids[0]};
  };
  const poll = (list) => { forms = list; host.polled(); };
  return {calls, draw, poll, host, opened, pick: (sid) => { picked = sid; }};
}

test("the section is a history row after activity: a History button, and nothing read until it is pressed", async () => {
  const {calls, draw} = await panel({});
  const {dt, mount} = draw(form({id: "h_1"}));
  assert.equal(dt.text, "history");
  assert.equal(button(mount, "History").attrs["aria-expanded"], "false");
  assert.deepEqual(calls, []);
});

test("History opens the list in the style of Settings, newest entries by History entries, and closes again", async () => {
  const sid = "h_2";
  const {calls, draw} = await panel({settings: {historyStyle: "rail", historyCount: 5},
    replies: {"session.activity": [reply([turn()], {sessionId: sid})]}});
  button(draw(form({id: sid})).mount, "History").attrs.onclick();
  assert.deepEqual(calls, [["session.activity", {sessionId: sid, limit: 5}]]);
  await settle();
  const {mount} = draw(form({id: sid}));
  assert.equal(find(mount, cls("hist-B")).length, 1);
  assert.match(find(mount, cls("hist-e"))[0].textContent, /≈ fix the ledger sort.*≈ sorted by last activity; tests pass/);
  button(mount, "Hide history").attrs.onclick();
  assert.equal(find(draw(form({id: sid})).mount, cls("hist")).length, 0);
});

test("an open turn's line is the session's Activity, without its mark", async () => {
  const sid = "h_3";
  const open = turn({open: true, endOffset: null, endedAt: null, endReason: null, line: null});
  const {draw} = await panel({replies: {"session.activity": [reply([open], {sessionId: sid})]}});
  const x = form({id: sid, said: "≈ running the web tests", saidFrom: "activity"});
  button(draw(x).mount, "History").attrs.onclick();
  await settle();
  assert.equal(find(draw(x).mount, cls("hist-line"))[0].text, "≈ running the web tests");
  const asked = form({id: sid, said: "waiting on you: Bash", saidFrom: "ask"});
  assert.equal(find(draw(asked).mount, cls("hist-line"))[0].text, "not inferred yet");
});

test("a change of the session's state reads the history again at once", async () => {
  const sid = "h_4";
  const {calls, draw, poll} = await panel({replies: {"session.activity": [reply([turn()]), reply([turn()])]}});
  poll([form({id: sid})]);
  button(draw(form({id: sid})).mount, "History").attrs.onclick();
  await settle();
  draw(form({id: sid}));
  poll([form({id: sid})]);
  draw(form({id: sid}));
  assert.equal(calls.length, 1);
  poll([form({id: sid, state: "idle"})]);
  draw(form({id: sid, state: "idle"}));
  assert.equal(calls.length, 2);
});

test("an entry opens the records it was inferred from; a failed read says so", async () => {
  const sid = "h_5";
  const {calls, draw} = await panel({replies: {
    "session.activity": [reply([turn()])],
    "session.range": [{sessionId: sid, start: 100, end: 900, truncated: false,
      updates: [{sessionUpdate: "user_message_chunk", content: {text: "fix it"}}]}]}});
  button(draw(form({id: sid})).mount, "History").attrs.onclick();
  await settle();
  find(draw(form({id: sid})).mount, cls("hist-hit"))[0].attrs.onclick();
  assert.deepEqual(calls.at(-1), ["session.range", {sessionId: sid, start: 100, end: 900}]);
  await settle();
  assert.match(find(draw(form({id: sid})).mount, cls("hist-ev"))[0].textContent, /1 records.*you.*fix it/);

  const broken = await panel({replies: {"session.activity": [new Error("daemon gone")]}});
  button(broken.draw(form({id: "h_6"})).mount, "History").attrs.onclick();
  await settle();
  assert.match(broken.draw(form({id: "h_6"})).mount.textContent, /could not read the history: daemon gone/);
});

test("another extension's marks on history.turn are chips on the turn row; a press does not open the records", async () => {
  const sid = "h_marks";
  const seen = [], pressed = [];
  const mail = {id: "mail", name: "Mail", status: "loaded", source: "local", version: 1, oldestVersion: 1,
    page: {file: "page.js", style: null}, needs: {}, wants: ["history"], settings: [], public: {}};
  const {calls, draw} = await panel({rows: [mail],
    replies: {"session.activity": [reply([turn({source: "extension", ext: "mail", sender: "s_a", hop: 1}),
      turn({startOffset: 1000, endOffset: 1500})], {sessionId: sid})]},
    modules: {"/ext/mail/page.js": {default: (hage) => {
      hage.ext("history").marks("turn").add("sent", (t, session) => {
        seen.push([t.startOffset, t.sender, session.id]);
        return t.sender ? {text: "✉ from s_a", tone: "info", title: "the message", press: (el) => pressed.push(el)}
          : {text: "shared", href: "https://example.com/artifact/1"};
      });
    }}}});
  button(draw(form({id: sid})).mount, "History").attrs.onclick();
  await settle();
  const {mount} = draw(form({id: sid}));
  const [first, second] = find(mount, cls("hist-e"));
  const [chip] = find(first, cls("hist-mark"));
  assert.equal(chip.text, "✉ from s_a");
  assert.ok(cls("tone-info")(chip));
  assert.equal(chip.attrs.title, "the message\nfrom mail");
  // The same chip in the next draw is the same popover anchor.
  assert.deepEqual({...chip.dataset}, {ext: "mail", key: "sent", turn: "100"});
  const [link] = find(second, cls("hist-mark"));
  assert.deepEqual([link.tag, link.attrs.href, link.attrs.target, link.attrs.rel], ["a", "https://example.com/artifact/1", "_blank", "noopener"]);
  assert.match(first.textContent, /from s_a/);
  assert.deepEqual(seen.slice(0, 2), [[100, "s_a", sid], [1000, null, sid]]);
  let stopped = false;
  chip.attrs.onclick({stopPropagation: () => { stopped = true; }});
  assert.deepEqual([pressed, stopped], [[chip], true]);
  assert.deepEqual(calls.filter(([name]) => name === "session.range"), []);
});

test("a turn focus opens the history, reads on until its entry is in, then lights and reveals it once", async () => {
  const sid = "h_7";
  const newest = turn({startOffset: 200, endOffset: 280, request: "newest ask", line: "newest line"});
  const target = turn({startOffset: 100, endOffset: 180, request: "target ask", line: "target line"});
  const revealed = [];
  let ctx = null;
  const other = {id: "other", name: "Other", status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
    page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}};
  const {calls, draw, host, opened, pick} = await panel({
    rows: [other],
    modules: {"/ext/other/page.js": {default: (hage) => {
      hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
    }}},
    replies: {"session.activity": [
      reply([newest], {sessionId: sid, olderUnread: 1}),
      reply([target, newest], {sessionId: sid}),
    ]}});
  Object.assign(host.deps, {reveal: (el) => revealed.push(el)});
  await host.boot();
  host.view("other.v");
  pick(sid);
  ctx.open(sid, null, {turn: `${sid}:100`});
  assert.deepEqual(opened.at(-1), [sid, {tab: "activity"}]);
  draw(form({id: sid}));
  await settle();
  draw(form({id: sid}));
  await settle();
  const mount = draw(form({id: sid})).mount;
  assert.deepEqual(calls.map(([, p]) => p.limit), [3, 4]);
  const lit = find(mount, cls("focus"));
  assert.deepEqual(lit.map((li) => li.textContent.includes("target ask")), [true]);
  assert.equal(revealed.length, 1);
  assert.deepEqual([revealed[0].attrs.class, revealed[0].textContent.includes("target ask")], ["hist-e focus", true]);
  draw(form({id: sid}));
  assert.equal(revealed.length, 1);
});

test("a journal turn that failed shows the error it ended with, and no record is read for it", () => {
  const failed = turn({endReason: "error", line: null, request: "Reply OK.", journal: true,
    error: "Upgrade your plan to continue"});
  const [e] = HistoryView.view(reply([failed])).entries;
  assert.equal(e.state, "error");
  assert.equal(e.error, "Upgrade your plan to continue");
  assert.equal(e.request.text, "Reply OK.");
});

test("a turn that did not fail has no error line", () => {
  const [e] = HistoryView.view(reply([turn()])).entries;
  assert.equal(e.error, null);
});
