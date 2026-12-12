"use strict";
// The built-in open-turn page half: its fold of the journal alone, then through the real page
// host. The module keeps its streams per session across tests, so each host test uses its own
// session id.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const DIR = path.join(__dirname, "../../src/hage/extensions/open-turn");
let LiveTurn;
test.before(async () => { LiveTurn = await import(path.join(DIR, "turn.js")); });

let seq = 0;
const entry = (update) => ({sessionId: "s_1", update, seq: ++seq, at: 1760000000 + seq});
const started = (prompt = "fix the seq gap", from = "web") =>
  entry({sessionUpdate: "turn_started", requestId: "r1", from, prompt});
const said = (text) => entry({sessionUpdate: "agent_message_chunk", content: {type: "text", text}});
const tool = (id, title, status = "pending") => entry({sessionUpdate: "tool_call", toolCallId: id, title, status});
const ended = (more = {}) => entry({sessionUpdate: "turn_ended", requestId: "r1", stopReason: "end_turn", ...more});
const run = (...entries) => entries.reduce(LiveTurn.fold, LiveTurn.empty());

test("a turn shows its prompt, the agent's text as one line, and each tool", () => {
  const st = run(started(), said("The gap comes "), said("from _seq()"), tool("t1", "Read journal.py"));
  const v = LiveTurn.view(st);
  assert.equal(v.from, "web");
  assert.deepEqual(v.lines.map((l) => [l.who, l.text]), [
    ["you", "fix the seq gap"], ["agent", "The gap comes from _seq()"], ["tool", "Read journal.py"]]);
});

test("a turn the agent started by itself shows its notice, not as yours (#231)", () => {
  const st = run(started("Background job SleepyProbe has completed.", "agent"), said("got it"));
  assert.deepEqual(LiveTurn.view(st).lines.map((l) => [l.who, l.text]), [
    ["note", "Background job SleepyProbe has completed."], ["agent", "got it"]]);
});

test("a seeded turn shows its handoff line before its prompt", () => {
  const handoffLine = "You continue work that a claude agent session started. Read it before you answer.";
  const st = run(entry({sessionUpdate: "turn_started", requestId: "r1", from: "web", prompt: "go on", handoffLine}));
  assert.deepEqual(LiveTurn.view(st).lines.map((l) => [l.who, l.text]), [
    ["note", handoffLine], ["you", "go on"]]);
});

test("a seed with no handoff line shows no handoff", () => {
  const seed = "You continue work. Read it before you answer.\n\n<handoff>x</handoff>";
  const st = run(entry({sessionUpdate: "turn_started", requestId: "r1", from: "web", prompt: "go on", seed}));
  assert.deepEqual(LiveTurn.view(st).lines.map((l) => [l.who, l.text]), [["you", "go on"]]);
});

test("a scheduled prompt shows as a note, not as yours (#300)", () => {
  const st = run(started("Say PING.", "scheduled"), said("PING"));
  const v = LiveTurn.view(st);
  assert.equal(v.from, "scheduled");
  assert.deepEqual(v.lines.map((l) => [l.who, l.text]), [["note", "Say PING."], ["agent", "PING"]]);
});

test("a turn start with no prompt shows no empty line (#300)", () => {
  const st = run(entry({sessionUpdate: "turn_started", requestId: "r1", from: "agent"}), said("done"));
  assert.deepEqual(LiveTurn.view(st).lines.map((l) => [l.who, l.text]), [["agent", "done"]]);
});

test("a tool's update changes its line, and a failed tool says so", () => {
  const st = run(started(), tool("t1", "Bash: pytest"),
    entry({sessionUpdate: "tool_call_update", toolCallId: "t1", status: "failed"}));
  assert.deepEqual(LiveTurn.view(st).lines[1], {who: "tool", text: "Bash: pytest", id: "t1", status: "failed"});
});

test("an ask shows while it waits and says when it is answered", () => {
  const start = started();
  const ask = entry({sessionUpdate: "permission_requested", askId: "a1", toolCall: {title: "Bash: uv run pytest"}, options: []});
  const waiting = run(start, ask);
  assert.deepEqual(LiveTurn.view(waiting).lines[1], {who: "ask", text: "Bash: uv run pytest", askId: "a1", open: true});
  const answered = LiveTurn.fold(waiting, entry({sessionUpdate: "permission_resolved", askId: "a1", optionId: "allow"}));
  assert.equal(LiveTurn.view(answered).lines[1].open, false);
});

test("the end of the turn clears the block", () => {
  const st = run(started(), said("done"), ended());
  assert.equal(LiveTurn.view(st), null);
});

test("only the newest lines show, and the count of the hidden ones", () => {
  const st = run(started(), ...Array.from({length: 20}, (_, i) => tool(`t${i}`, `step ${i}`)));
  const v = LiveTurn.view(st, {last: 5});
  assert.deepEqual(v.lines.map((l) => l.text), ["step 15", "step 16", "step 17", "step 18", "step 19"]);
  assert.equal(v.hidden, 16);
});

test("the cursor moves with each entry; an entry at or before it is a repeat and changes nothing", () => {
  const start = started();
  const first = said("once");
  const st = run(start, first);
  assert.equal(st.seq, first.seq);
  assert.deepEqual(LiveTurn.fold(st, first), st);
  assert.deepEqual(LiveTurn.fold(st, {...said("transcript"), seq: undefined}), st);
});

test("a long agent text keeps its end", () => {
  const st = run(started(), said("x".repeat(5000) + "the end"));
  const text = LiveTurn.view(st).lines[1].text;
  assert.ok(text.startsWith("…"));
  assert.ok(text.length < 1000);
  assert.ok(text.endsWith("the end"));
});

// ---------------------------------------------------------------- the panel section

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "",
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

const form = (more = {}) => ({id: "o_1", agent: "claude", name: "fix tests", liveness: "alive", state: "working",
  drives: true, ...more});

async function panel({others = []} = {}) {
  const follows = [];
  const row = (id, name) => ({id, name, status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
    page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}});
  const pages = {"/ext/open-turn/page.js": path.join(DIR, "page.js"),
    "/ext/history/page.js": path.join(DIR, "../history/page.js")};
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.journal"],
    rpc: async (method) => {
      if (method === "extensions.list") return {extensions: [row("open-turn", "The open turn"), ...others.map((id) => row(id, id))]};
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (pages[url] ? import(pages[url]) : null),
    addStyle: () => {}, stream: async () => {}, later: () => {},
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async () => { throw new Error("no core call"); },
      follow: (name, params, onLine) => {
        const f = {name, params, onLine, stopped: false};
        follows.push(f);
        return () => { f.stopped = true; };
      },
      sessions: () => [], tasks: () => [], setting: () => null,
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  const draw = (x) => {
    const parts = host.panelSections(x, "activity").flat();
    const i = parts.findIndex((p) => p.dataset.ext === "open-turn");
    return {parts, dt: parts[i], dd: parts[i + 1], mount: parts[i + 1]?.kids[0]};
  };
  return {host, follows, draw};
}

let at = 0;
const line = (update) => ({sessionId: "o", update, seq: ++at, at: 1760000000 + at});
const turnStarted = (prompt = "fix the seq gap") => line({sessionUpdate: "turn_started", requestId: "r1", from: "web", prompt});

test("the section is a now row after activity that follows a driven session's journal from its latest turn", async () => {
  const {follows, draw} = await panel();
  const x = form({id: "o_1"});
  const {dt, mount} = draw(x);
  assert.equal(dt.text, "now");
  assert.deepEqual(follows.map((f) => [f.name, f.params]), [["session.journal", {sessionId: "o_1", lastTurn: true}]]);
  assert.equal(mount.kids.length, 0);
  follows[0].onLine(turnStarted());
  follows[0].onLine(line({sessionUpdate: "tool_call", toolCallId: "t1", title: "Read journal.py", status: "pending"}));
  assert.match(mount.textContent, /turn · from web.*you.*fix the seq gap.*tool.*Read journal.py/);
});

test("a session hage does not drive is not followed, and its row is empty", async () => {
  const {follows, draw} = await panel();
  const {mount} = draw(form({id: "o_2", drives: false}));
  assert.deepEqual(follows, []);
  assert.equal(mount.kids.length, 0);
});

test("the end of the turn empties the row; an ask says it waits above, then that it was answered", async () => {
  const {follows, draw} = await panel();
  const x = form({id: "o_3"});
  const {mount} = draw(x);
  follows[0].onLine(turnStarted());
  follows[0].onLine(line({sessionUpdate: "permission_requested", askId: "a1", toolCall: {title: "Bash: uv run pytest"}}));
  assert.match(find(mount, cls("live-ask"))[0].textContent, /Bash: uv run pytest — waits for you, above/);
  follows[0].onLine(line({sessionUpdate: "permission_resolved", askId: "a1", optionId: "allow"}));
  assert.match(find(mount, cls("live-ask"))[0].textContent, /— answered/);
  follows[0].onLine(line({sessionUpdate: "turn_ended", requestId: "r1"}));
  assert.equal(mount.kids.length, 0);
});

test("after the stream ends, a draw 2 s later follows again from the cursor", async (t) => {
  let clock = 1760000000000;
  t.mock.method(Date, "now", () => clock);
  const {follows, draw} = await panel();
  const x = form({id: "o_4"});
  draw(x);
  follows[0].onLine(turnStarted());
  const cursor = at;
  follows[0].onLine({end: {ended: true}});
  draw(x);
  assert.equal(follows.length, 1);
  assert.deepEqual(find(draw(x).mount, cls("live-err")), []);
  clock += 2000;
  draw(x);
  assert.deepEqual(follows[1].params, {sessionId: "o_4", since: cursor});
});

test("an error line shows under the turn and waits before it follows again", async (t) => {
  let clock = 1760000000000;
  t.mock.method(Date, "now", () => clock);
  const {follows, draw} = await panel();
  const x = form({id: "o_5"});
  const {mount} = draw(x);
  follows[0].onLine(turnStarted());
  follows[0].onLine({error: "http", message: "HTTP 500"});
  assert.match(find(mount, cls("live-err"))[0].text, /HTTP 500/);
  draw(x);
  assert.equal(follows.length, 1);
});

for (const message of ["the stream ended", "the stream broke"]) {
  test(`a dropped stream (${message}) says it reconnects, keeps the turn, follows again 2 s later, and clears the status at the next line`, async (t) => {
    let clock = 1760000000000;
    t.mock.method(Date, "now", () => clock);
    const {follows, draw} = await panel();
    const x = form({id: `o_8 ${message}`});
    const {mount} = draw(x);
    follows[0].onLine(turnStarted());
    const cursor = at;
    follows[0].onLine({error: "bridge-gone", message});
    assert.equal(find(mount, cls("live-err"))[0].text, "the live stream broke; it reconnects");
    assert.match(mount.textContent, /fix the seq gap/);
    draw(x);
    assert.equal(follows.length, 1);
    clock += 2000;
    draw(x);
    assert.deepEqual(follows[1].params, {sessionId: `o_8 ${message}`, since: cursor});
    assert.equal(find(mount, cls("live-err")).length, 1);
    follows[1].onLine(line({sessionUpdate: "agent_message_chunk", content: {type: "text", text: "back"}}));
    assert.deepEqual(find(mount, cls("live-err")), []);
    assert.match(mount.textContent, /fix the seq gap/);
  });
}

test("a new follow's first line clears the status even when it brings no new entry", async (t) => {
  let clock = 1760000000000;
  t.mock.method(Date, "now", () => clock);
  const {follows, draw} = await panel();
  const x = form({id: "o_9"});
  const {mount} = draw(x);
  const start = turnStarted();
  follows[0].onLine(start);
  follows[0].onLine({error: "bridge-gone", message: "the stream broke"});
  clock += 2000;
  draw(x);
  follows[1].onLine(start);
  assert.deepEqual(find(mount, cls("live-err")), []);
});

test("a panel that closes stops the stream; opened again, it goes on from its cursor", async () => {
  const {host, follows, draw} = await panel();
  const x = form({id: "o_6"});
  const {mount} = draw(x);
  follows[0].onLine(turnStarted("keep this"));
  const cursor = at;
  mount.isConnected = false;
  host.sweep();
  assert.equal(follows[0].stopped, true);
  const again = draw(x);
  assert.deepEqual(follows[1].params, {sessionId: "o_6", since: cursor});
  assert.match(again.mount.textContent, /keep this/);
});

test("at the activity anchor the now row comes before history", async () => {
  const {draw} = await panel({others: ["history"]});
  const {parts} = draw(form({id: "o_7"}));
  assert.deepEqual(parts.filter((p) => p.tag === "dt").map((p) => p.dataset.ext), ["open-turn", "history"]);
});
