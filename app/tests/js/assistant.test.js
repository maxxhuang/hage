"use strict";
// The built-in assistant page half, through the real page host: opening a session's view sees it.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/assistant/page.js");

// One fake document: its keydown listeners, its body, and the element with the caret.
const DOC = {listeners: {}, body: null,
  addEventListener: (ev, fn) => { (DOC.listeners[ev] ||= []).push(fn); },
  removeEventListener: (ev, fn) => { DOC.listeners[ev] = (DOC.listeners[ev] || []).filter((f) => f !== fn); }};

function el(tag, props = {}, kids = []) {
  const classes = new Set();
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", ownerDocument: DOC, style: {setProperty: (k, v) => { node.style[k] = v; }},
    listeners: {}, value: "", scrollTop: 0, scrollHeight: 0,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)), remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, on = !classes.has(c)) => { if (on) classes.add(c); else classes.delete(c); return on; },
      contains: (c) => classes.has(c),
    },
    get className() { return [...classes].join(" "); },
    get children() { return node.kids.filter((k) => typeof k === "object"); },
    set textContent(v) { node.text = String(v); node.kids = []; },
    get textContent() { return node.text + node.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); },
    setAttribute: (k, v) => { node.attrs[k] = String(v); },
    addEventListener: (ev, fn) => { (node.listeners[ev] ||= []).push(fn); },
    // As the DOM's: a null becomes the text "null"; only the page's builder drops it.
    append: (...ks) => {
      for (const k of ks) {
        if (k && typeof k === "object") k.parent = node;
        node.kids.push(k && typeof k === "object" ? k : String(k));
      }
    },
    replaceChildren: (...ks) => { node.kids = []; node.append(...ks); },
    replaceWith: (other) => {
      if (!node.parent) return;
      const at = node.parent.kids.indexOf(node);
      node.parent.kids[at] = other;
      other.parent = node.parent;
    },
    remove: () => { if (node.parent) node.parent.kids = node.parent.kids.filter((k) => k !== node); },
    closest: (sel) => {
      for (let n = node; n; n = n.parent) if (n.tag === sel) return n;
      return null;
    },
  };
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.text = String(v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k === "class") String(v).split(" ").filter(Boolean).forEach((c) => classes.add(c));
    else node.attrs[k] = v;
  }
  node.append(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  return node;
}
const h = (tag, props, ...kids) => el(tag, props, kids);
const find = (node, pred) => (pred(node) ? node : node.kids?.map((k) => (typeof k === "object" ? find(k, pred) : null)).find(Boolean));
const all = (node, pred, out = []) => {
  if (node && typeof node === "object") {
    if (pred(node)) out.push(node);
    node.kids.forEach((k) => all(k, pred, out));
  }
  return out;
};
const has = (c) => (n) => n.classList?.contains(c);
const tick = () => new Promise((r) => setTimeout(r, 0));

const QUEUE = [
  {id: "ask/a1", sessionId: "s_ask", kind: "ask", tier: 1, at: 100, seenAt: null, items: [], reason: "", found: null,
    rule: null, draft: null, tail: "", askId: "a1", ask: {toolCall: {title: "git push --force"}, options: []}},
  {id: "t_1", sessionId: "s_1", kind: "decision", tier: 2, at: 110, seenAt: null,
    items: [{kind: "decision", quote: "Which one do you want?"}], reason: "Two fixes; it asks which.", found: "regex+model",
    rule: null, draft: "Take the first.", tail: "Two ways to fix it. Which one do you want?", askId: null, ask: null},
  {id: "t_2", sessionId: "s_2", kind: "offer", tier: 5, at: 120, seenAt: 130,
    items: [{kind: "offer", quote: "I can add tests."}], reason: "", found: "jev", rule: null, draft: null,
    tail: "Done. I can add tests.", askId: null, ask: null},
];

async function panel({queue = QUEUE, sessions = SESSIONS, acts = [], sent = []} = {}) {
  const calls = [], widths = [], went = [], core = [];
  let push = null;
  const daemon = {queue: {items: queue}, lines: [], acts, sent, acting: false};
  const body = h("body", {});
  DOC.listeners = {};
  DOC.body = body;
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["terminal.focus", "settings.acting"],
    rpc: async (method, params) => {
      if (method === "extensions.list") {
        return {extensions: [{id: "assistant", name: "Assistant", status: "loaded", source: "built-in",
          version: 1, oldestVersion: 1, page: {file: "page.js"}, needs: {}, settings: [], public: {}}]};
      }
      if (method === "extensions.ui") return {badges: [], lines: [], status: []};
      if (method === "ext.assistant.queue") return daemon.queue;
      if (method === "ext.assistant.chatLog") return {lines: daemon.lines};
      if (method === "ext.assistant.acts") return {acts: daemon.acts};
      if (method === "ext.assistant.sentReplies") return {items: daemon.sent};
      calls.push([method, params]);
      if (method === "ext.assistant.promotionRules") return {rules: [{text: "A push offer is an approval.", on: true}]};
      if (method === "ext.assistant.setPromotionRules") return params;
      if (method === "ext.assistant.actingRules") return {rules: [{id: "r_1", kind: "approval", scope: "all",
        condition: "it waits to push a branch", answer: "Yes, push it.", act: "act", on: true}]};
      if (method === "ext.assistant.setActingRules") return params;
      return {changed: 1};
    },
    importModule: (url) => (url === "/ext/assistant/page.js" ? import(PAGE) : null),
    addStyle: () => {},
    stream: (onEvent) => new Promise(() => { push = onEvent; }),
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    later: () => {},
    side: (px) => widths.push(px),
    body: () => body,
    core: {call: async (name, params) => {
      core.push([name, params]);
      if (name === "settings.acting") {
        if (params.on !== undefined) daemon.acting = params.on;
        return {assistantActing: daemon.acting};
      }
      return {};
    }, sessions: () => sessions, tasks: () => [], herdr: () => false, setting: () => null,
      agentIcon: (agent) => ({href: `/icons/${agent}.svg`, color: "#000", glyph: agent[0]}),
      go: async (sid, opts) => { went.push([sid, opts]); return "centred"; }},
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  const send = async (event) => { push({event}); await tick(); await tick(); host.sweep(); };
  await send("extensions.ready");
  const draw = (x) => host.panelSections(x, "end");
  const rail = () => body.kids[0];
  return {calls, core, draw, host, widths, went, daemon, send, rail, body};
}

const SESSIONS = [{id: "s_1", name: "flaky-test", line: "fix the flaky test", lineFrom: "description", liveness: "alive", drives: false, terminal: null},
  {id: "s_2", name: null, line: "keys", lineFrom: "subject"},
  {id: "s_ask", name: "deploy", line: "deploy to prod", lineFrom: "description"}];

const form = (id, attention) => ({id, agent: "claude", name: null, liveness: "alive", attention,
  ...ExtHost.sessionFacts({drives: false, terminal: null})});

test("opening an unseen session's view tells the Assistant once, and nothing for a seen one", async () => {
  const {calls, draw} = await panel();
  draw(form("s_seen", null));
  draw(form("s_1", "unseen"));
  draw(form("s_1", "unseen"));
  assert.deepEqual(calls.filter(([m]) => m === "ext.assistant.seen"), [["ext.assistant.seen", {sessionId: "s_1"}]]);
});

test("opening a session reads its result to review, also one already seen in the Rail", async () => {
  const result = {id: "t_3", sessionId: "s_r", kind: "result", tier: 6, at: 140, seenAt: 150,
    items: [{kind: "result", quote: "Filed #524."}], reason: "", found: "report", rule: null, draft: null,
    tail: "Filed #524.", askId: null, ask: null};
  const {calls, draw} = await panel({queue: [...QUEUE, result]});
  draw(form("s_r", null));
  draw(form("s_r", null));
  assert.deepEqual(calls.filter(([m]) => m === "ext.assistant.seen"), [["ext.assistant.seen", {sessionId: "s_r"}]]);
});

test("a session unseen again is told again", async () => {
  const {calls, draw} = await panel();
  draw(form("s_2", "unseen"));
  draw(form("s_2", null));
  draw(form("s_2", "unseen"));
  assert.equal(calls.filter(([m]) => m === "ext.assistant.seen").length, 2);
});


test("the Promotion rules tab shows the stored rules and saves an added one", async () => {
  const {calls, host} = await panel();
  const tab = host.settingsTabPages().find((t) => t.name === "Promotion rules");
  const root = tab.draw();
  await tick();
  const rows = () => find(root, has("promotion-rules")).kids;
  assert.deepEqual(rows()[0].kids[1].kids, ["A push offer is an approval."]);
  find(root, (n) => n.text === "Add a rule").attrs.onclick();
  rows()[1].kids[1].attrs.oninput({target: {value: "A docs offer is an action."}});
  find(root, (n) => n.text === "Save").attrs.onclick();
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.setPromotionRules", {rules: [
    {text: "A push offer is an approval.", on: true}, {text: "A docs offer is an action.", on: true}]}]);
});

test("the Acting rules tab shows the stored rules and saves an added never-act rule", async () => {
  const {calls, host} = await panel();
  const tab = host.settingsTabPages().find((t) => t.name === "Acting rules");
  const root = tab.draw();
  await tick();
  const rows = () => find(root, has("acting-rules")).kids;
  const area = (row, label) => find(row, (n) => n.tag === "textarea" && n.attrs["aria-label"] === label);
  const pick = (row, label) => find(row, (n) => n.tag === "select" && n.attrs["aria-label"] === label);
  assert.deepEqual(area(rows()[0], "When").kids, ["it waits to push a branch"]);
  find(root, (n) => n.text === "Add a rule").attrs.onclick();
  const added = rows()[1];
  pick(added, "Action").attrs.onchange({target: {value: "never"}});
  pick(added, "Scope").attrs.onchange({target: {value: "session:s_1"}});
  area(added, "When").attrs.oninput({target: {value: "it pushes to main"}});
  area(added, "Answer").attrs.oninput({target: {value: "-"}});
  find(root, (n) => n.text === "Save").attrs.onclick();
  await tick();
  const [method, params] = calls.at(-1);
  assert.equal(method, "ext.assistant.setActingRules");
  assert.deepEqual(params.rules[1], {kind: "approval", scope: "session:s_1", condition: "it pushes to main",
    answer: "-", act: "never", on: true});
  assert.ok(find(pick(added, "Scope"), (n) => n.tag === "option" && n.text === "session flaky-test"));
});

test("the Acting rules tab holds the Acting for you switch, turned through core's settings.acting", async () => {
  const {core, host} = await panel();
  const root = host.settingsTabPages().find((t) => t.name === "Acting rules").draw();
  await tick();
  const sw = () => find(root, has("ai-switch"));
  assert.equal(sw().textContent, "Acting: off");
  sw().attrs.onclick();
  await tick();
  assert.deepEqual(core.filter(([m]) => m === "settings.acting").at(-1), ["settings.acting", {on: true}]);
  assert.equal(sw().textContent, "Acting: on");
});

test("a sent reply makes a rule with its kind, its session and the sent words", async () => {
  const {ruleFromReply} = await import(path.join(__dirname, "../../src/hage/extensions/assistant/acting-rules.js"));
  const item = {sessionId: "s_1", items: [{kind: "action", quote: "Restart it."},
    {kind: "approval", quote: "Want me to open a PR?", rule: "landing offers"}], sent: {text: "Yes, open the PR.", at: 1}};
  assert.deepEqual(ruleFromReply(item), {kind: "offer", scope: "session:s_1", act: "act", on: true,
    condition: 'The agent asks the same as: "Want me to open a PR?"', answer: "Yes, open the PR."});
});

test("Make a rule from this reply shows only on an item whose reply was sent", async () => {
  const sent = {...QUEUE[1], id: "t_9", sent: {text: "Take the first.", at: 200}};
  const {rail} = await panel({queue: [QUEUE[1], sent]});
  for (const id of ["t_1", "t_9"]) press(find(rowOf(rail(), id), has("ai-rowh")));
  await tick();
  assert.equal(button(rowOf(rail(), "t_1"), "Make a rule from this reply"), undefined);
  assert.ok(button(rowOf(rail(), "t_9"), "Make a rule from this reply"));
});

test("a reply you sent stays in Sent by you after its item left, with Make a rule from this reply", async () => {
  const gone = {...QUEUE[1], id: "t_8", sent: {text: "Take the second.", at: 200}, left: {why: "superseded", at: 210}};
  const {rail} = await panel({sent: [gone]});
  await tick();
  const fold = find(rail(), has("ai-sent"));
  assert.match(fold.textContent, /Sent by you · 1/);
  assert.match(fold.textContent, /fix the flaky test.*Which one do you want\?.*Take the second\./);
  assert.ok(button(fold, "Make a rule from this reply"));
});


const rowOf = (rail, id) => find(rail, (n) => n.tag === "li" && n.dataset.id === id);
const press = (node, ev = {}) => node.attrs.onclick({currentTarget: node, preventDefault() {}, ...ev});
const button = (root, text) => find(root, (n) => n.tag === "button" && n.textContent === text);

test("the Rail takes its room at the right edge and shows the queue by tier, each row with its session and words", async () => {
  const {rail, widths} = await panel();
  assert.ok(rail().classList.contains("xside"));
  assert.equal(widths.at(-1), 490);
  const tiers = all(rail(), has("ai-tier"));
  assert.deepEqual(tiers.map((t) => t.kids[0].textContent), ["Asks1", "Decisions and approvals1", "Offers1"]);
  const decision = rowOf(rail(), "t_1");
  assert.equal(find(decision, has("ai-who")).textContent, "fix the flaky test");
  assert.equal(find(decision, has("ai-what")).textContent, "Which one do you want?");
  assert.equal(find(rowOf(rail(), "ask/a1"), has("ai-what")).textContent, "git push --force");
  assert.ok(rowOf(rail(), "t_2").classList.contains("seen"));
  assert.equal(find(rail(), has("ai-count")).textContent, "3 in the queue · 1 unseen");
  assert.doesNotMatch(rail().textContent, /null|undefined/);
});

test("an item opens in its row: it is seen, its words are marked in the quote, with provenance, the reply and its buttons", async () => {
  const {rail, calls} = await panel();
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.seen", {id: "t_1"}]);
  const open = rowOf(rail(), "t_1");
  assert.ok(open.classList.contains("open"));
  const marked = find(open, (n) => n.tag === "mark");
  assert.deepEqual([marked.textContent, marked.classList.contains("k-decision")], ["Which one do you want?", true]);
  assert.match(find(open, has("ai-quote")).textContent, /Two ways to fix it\. Which one/);
  assert.equal(find(open, has("ai-prov")).textContent, "inferred · found by the phrase check and the model");
  assert.equal(find(open, has("ai-draft")).value, "Take the first.");
  assert.deepEqual(all(find(open, has("ai-acts")), (n) => n.tag === "button").map((b) => b.textContent),
    ["Open session", "Copy reply", "Dismiss"]);
  assert.doesNotMatch(rail().textContent, /null|undefined/);
});

// A press on a card's loose-end kind tag (`data-assistant-open`, card G's Next line).
const pressTag = (sessionId) => {
  const tag = {dataset: {assistantOpen: sessionId}};
  const e = {target: {closest: (sel) => (sel === "[data-assistant-open]" ? tag : null)}, stopped: false,
    stopPropagation() { e.stopped = true; }, preventDefault() {}};
  for (const fn of DOC.listeners.click || []) fn(e);
  return e;
};

test("a card's loose-end kind tag opens the Rail at that session's top item; an ask is not one", async () => {
  const {rail, calls} = await panel();
  const e = pressTag("s_1");
  await tick();
  assert.ok(e.stopped, "the press does not also pick the card");
  assert.ok(rowOf(rail(), "t_1").classList.contains("open"));
  assert.deepEqual(calls.at(-1), ["ext.assistant.seen", {id: "t_1"}]);
  assert.equal(pressTag("s_ask").stopped, false);
  assert.equal(pressTag("s_none").stopped, false);
  assert.equal(all(rail(), (n) => n.tag === "li" && n.classList.contains("open")).length, 1);
});

test("parts of one kind are one chip with a count; it lights their numbered words in the quote", async () => {
  const words = ["Reserve the name on PyPI.", "Push the snapshot.", "Turn on Discussions."];
  const four = {id: "t_4", sessionId: "s_4", kind: "action", tier: 4, at: 140, seenAt: null,
    items: words.map((quote) => ({kind: "action", quote})), reason: "", found: "model", rule: null, draft: null,
    tail: `Left for you: ${words.join(" ")}`, askId: null, ask: null};
  const {rail} = await panel({queue: [...QUEUE, four]});
  press(find(rowOf(rail(), "t_4"), has("ai-rowh")));
  await tick();
  const open = rowOf(rail(), "t_4");
  const chips = all(open, has("ai-chip"));
  assert.deepEqual(chips.map((c) => c.tag), ["button"]);
  assert.match(chips[0].textContent, / action ×3$/);
  const marks = all(open, (n) => n.tag === "mark");
  assert.deepEqual(marks.map((m) => [m.textContent, m.dataset.n]), [[words[0], "1"], [words[1], "2"], [words[2], "3"]]);
  chips[0].attrs.onmouseenter();
  assert.ok(marks.every((m) => m.classList.contains("lit")));
  chips[0].attrs.onmouseleave();
  assert.ok(marks.every((m) => !m.classList.contains("lit")));
  assert.equal(find(open, has("ai-note")).textContent, "3 items in one turn · ranked as its most blocking");
  const one = all(rowOf(rail(), "t_1"), has("ai-chip"));
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  await tick();
  assert.equal(find(rowOf(rail(), "t_1"), (n) => n.tag === "mark").dataset.n, undefined);
  assert.equal(one.length, 0);
});

test("an ask opens with its tool's words and only Open session: it is not seen from the Rail and cannot be dismissed", async () => {
  const {rail, calls} = await panel();
  press(find(rowOf(rail(), "ask/a1"), has("ai-rowh")));
  await tick();
  assert.equal(calls.filter(([m]) => m === "ext.assistant.seen").length, 0);
  const open = rowOf(rail(), "ask/a1");
  assert.equal(find(open, (n) => n.tag === "mark").textContent, "git push --force");
  assert.deepEqual(all(find(open, has("ai-acts")), (n) => n.tag === "button").map((b) => b.textContent), ["Open session"]);
});

// #628: expanding an item centres its session's node, with no panel; collapsing moves nothing.
test("expanding an item goes to its session's node without opening the panel", async () => {
  const {rail, went} = await panel();
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  assert.deepEqual(went, [["s_1", {tab: null, from: null, focus: true, panel: false}]]);
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  assert.equal(went.length, 1);
});

test("Open session goes to the session's node and its Conversation; Dismiss asks the daemon", async () => {
  const {rail, went, calls} = await panel();
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  const open = rowOf(rail(), "t_1");
  const go = button(open, "Open session");
  go.closest = () => open;
  press(go);
  assert.deepEqual(went.at(-1), ["s_1", {tab: "conversation", from: open, focus: true, panel: true}]);
  press(button(open, "Dismiss"));
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.dismiss", {id: "t_1"}]);
});

test("a row that did not change keeps its element across a new snapshot; a changed one is built again", async () => {
  const {rail, daemon, send} = await panel();
  const ask = rowOf(rail(), "ask/a1"), offer = rowOf(rail(), "t_2");
  daemon.queue = {items: [QUEUE[0], {...QUEUE[1], seenAt: 140}, QUEUE[2]]};
  await send("assistant.changed");
  assert.equal(rowOf(rail(), "ask/a1"), ask);
  assert.equal(rowOf(rail(), "t_2"), offer);
  assert.ok(rowOf(rail(), "t_1").classList.contains("seen"));
  daemon.queue = {items: [QUEUE[0]]};
  await send("assistant.changed");
  assert.equal(rowOf(rail(), "t_1"), undefined);
});

test("the toggle collapses the Rail to the 52 px strip, with one icon per waiting kind, and expands it again", async () => {
  const {rail, widths} = await panel();
  const toggle = find(rail(), has("ai-toggle"));
  press(toggle);
  assert.equal(widths.at(-1), 52);
  assert.ok(find(rail(), has("ai-rail")).classList.contains("shut"));
  const kinds = all(rail(), has("ai-strip-k"));
  assert.deepEqual(kinds.map((k) => find(k, has("ai-strip-c")).textContent), ["1", "1", "1"]);
  assert.equal(find(rail(), has("ai-strip-n")).textContent, "3");
  press(toggle);
  assert.equal(widths.at(-1), 490);
});

test("the chat starts folded under the queue; its head opens it and folds it again", async () => {
  const {rail} = await panel();
  const chat = find(rail(), has("ai-chat")), head = find(rail(), has("ai-chathead"));
  assert.equal(chat.classList.contains("open"), false);
  assert.equal(head.attrs["aria-expanded"], "false");
  press(head);
  assert.equal(chat.classList.contains("open"), true);
  assert.equal(head.attrs["aria-expanded"], "true");
  press(head);
  assert.equal(chat.classList.contains("open"), false);
});

test("the chat sends the human's line to the Assistant and shows the lines with the Assistant's reply", async () => {
  const {rail, calls, daemon, send} = await panel();
  const input = find(rail(), has("ai-chatin"));
  input.value = "what waits?";
  find(rail(), has("ai-chatform")).attrs.onsubmit({preventDefault() {}});
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.chat", {text: "what waits?"}]);
  daemon.lines = [{id: "1", from: "you", text: "what waits?"}, {id: "2", from: "assistant", text: "Three things."}];
  await send("assistant.chat");
  assert.deepEqual(all(find(rail(), has("ai-chatlog")), has("ai-msg")).map((m) => [m.classList.contains("am-assistant"), m.kids.at(-1).textContent]),
    [[false, "what waits?"], [true, "Three things."]]);
});

test("the chat with an item open still goes to the global Assistant, and a Task's Assistant line shows its name", async () => {
  const {rail, calls, daemon, send} = await panel();
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  await tick();
  find(rail(), has("ai-chatin")).value = "is it safe?";
  find(rail(), has("ai-chatform")).attrs.onsubmit({preventDefault() {}});
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.chat", {text: "is it safe?"}]);
  daemon.lines = [{id: "1", from: "assistant", text: "Yes.", scope: "k_ship", name: "ship-assistant"}];
  await send("assistant.chat");
  assert.match(find(rail(), has("ai-chatlog")).textContent, /ship-assistant Yes\./);
});

// ---------------------------------------------------------------- Send (#500)

const withS1 = (facts) => [{...SESSIONS[0], ...facts}, ...SESSIONS.slice(1)];
const acts = (open) => all(find(open, has("ai-acts")), (n) => n.tag === "button").map((b) => b.textContent);
async function opened(opts) {
  const p = await panel(opts);
  press(find(rowOf(p.rail(), "t_1"), has("ai-rowh")));
  await tick();
  return {...p, open: () => rowOf(p.rail(), "t_1")};
}

test("Send prompts a driven session with the text in the box, as the human edited it", async () => {
  const {open, calls} = await opened({sessions: withS1({drives: true})});
  assert.deepEqual(acts(open()), ["Open session", "Send", "Copy reply", "Dismiss"]);
  find(open(), has("ai-draft")).attrs.oninput({target: {value: "Take the second."}});
  press(button(open(), "Send"));
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.send", {id: "t_1", text: "Take the second."}]);
});

test("an exited session's item offers Resume and send; a live one in a known pane offers Send", async () => {
  const exited = await opened({sessions: withS1({liveness: "exited"})});
  assert.ok(acts(exited.open()).includes("Resume and send"));
  const pane = await opened({sessions: withS1({terminal: {pane: "w1:p2", resume: null}})});
  assert.ok(acts(pane.open()).includes("Send"));
});

test("a live session in no known terminal offers only Copy reply", async () => {
  const {open} = await opened();
  assert.deepEqual(acts(open()), ["Open session", "Copy reply", "Dismiss"]);
});

test("a refusal shows why on the item and keeps the typed text; no-channel offers Copy and focus", async () => {
  const sessions = withS1({terminal: {pane: "w1:p2", resume: null}});
  const {open, daemon, send, core} = await opened({sessions});
  find(open(), has("ai-draft")).attrs.oninput({target: {value: "my words"}});
  daemon.queue = {items: [QUEUE[0], {...QUEUE[1], refused: {why: "typing", at: 200, text: "my words"}}, QUEUE[2]]};
  await send("assistant.changed");
  assert.match(find(open(), has("ai-sendnote")).textContent, /you are typing in the pane/);
  assert.equal(find(open(), has("ai-draft")).value, "my words");
  assert.ok(acts(open()).includes("Copy and focus"));
  daemon.queue = {items: [QUEUE[0], {...QUEUE[1], refused: {why: "no-channel", at: 210, text: "my words"}}, QUEUE[2]]};
  await send("assistant.changed");
  assert.match(find(open(), has("ai-sendnote")).textContent, /paste/);
  press(button(open(), "Copy and focus"));
  await tick();
  assert.deepEqual(core.at(-1), ["terminal.focus", {sessionId: "s_1"}]);
});

test("a sent reply says it waits for the turn to start", async () => {
  const {open, daemon, send} = await opened({sessions: withS1({drives: true})});
  daemon.queue = {items: [QUEUE[0], {...QUEUE[1], sent: {text: "yes", at: 200, how: "queued"}}, QUEUE[2]]};
  await send("assistant.changed");
  assert.match(find(open(), has("ai-sendnote")).textContent, /queued/);
});

// ---------------------------------------------------------------- the Desk (#499)

const key = (k, target = {closest: () => null}) => {
  const e = {key: k, target, prevented: false, preventDefault() { e.prevented = true; }, stopPropagation() {},
    stopImmediatePropagation() {}};
  for (const fn of DOC.listeners.keydown || []) fn(e);
  return e;
};
const typing = {closest: () => ({}), blur() { typing.blurred = true; }};
const deskOf = (body) => find(body, has("ai-desk"));
const said = (desk) => all(desk, has("ai-msg")).map((m) => m.kids.at(-1).textContent);
const liveCard = (desk) => find(desk, (n) => n.classList?.contains("ai-card") && n.classList.contains("live"));

async function openDesk(opts) {
  const p = await panel(opts);
  const status = p.host.headerStatus().find((x) => x.ext === "assistant");
  status.press("btn");
  await tick();
  return {...p, status, desk: () => deskOf(p.body)};
}

test("the header says Assistant · N; its press opens the Desk, where the Assistant speaks first and shows the first card", async () => {
  const {status, desk} = await openDesk();
  assert.equal(status.text, "Assistant · 3");
  assert.ok(desk(), "the Desk is open");
  assert.deepEqual(said(desk()), ["3 things wait: 1 ask, 1 decision, 1 offer.", "First: the ask in deploy to prod."]);
  const card = liveCard(desk());
  assert.ok(card.classList.contains("k-ask"));
  assert.equal(find(card, has("ai-cardh")).kids.find((k) => k.tag === "h3").textContent, "deploy to prod");
  assert.equal(find(card, (n) => n.tag === "mark").textContent, "git push --force");
  assert.equal(find(desk(), has("ai-at")).textContent, "1 of 3");
  assert.doesNotMatch(desk().textContent, /null|undefined/);
});

test("a banner's link (?assistant=<item>) opens the Desk at that item", async () => {
  globalThis.location = {search: "?assistant=t_1"};
  try {
    const {body} = await panel();
    await tick();
    const desk = deskOf(body);
    assert.ok(desk, "the Desk is open");
    assert.equal(liveCard(desk).dataset.id, "t_1");
  } finally {
    delete globalThis.location;
  }
});

test("j shows the next card and sees it; k goes back; keys do nothing while you type", async () => {
  const {desk, calls} = await openDesk();
  key("j");
  await tick();
  assert.equal(said(desk()).at(-1), "Next: the decision in fix the flaky test.");
  const card = liveCard(desk());
  assert.match(find(card, has("ai-quote")).textContent, /Which one do you want\?/);
  assert.equal(find(card, has("ai-draft")).value, "Take the first.");
  assert.deepEqual(calls.at(-1), ["ext.assistant.seen", {id: "t_1"}]);
  assert.equal(key("j", typing).prevented, false);
  assert.equal(said(desk()).at(-1), "Next: the decision in fix the flaky test.");
  key("k");
  assert.equal(said(desk()).at(-1), "Back: the ask in deploy to prod.");
});

test("d dismisses the card and the next one comes in; an ask is not dismissed", async () => {
  const {desk, calls} = await openDesk();
  key("d");
  await tick();
  assert.equal(calls.filter(([m]) => m === "ext.assistant.dismiss").length, 0);
  key("j");
  key("d");
  await tick();
  await tick();
  assert.deepEqual(calls.filter(([m]) => m === "ext.assistant.dismiss"), [["ext.assistant.dismiss", {id: "t_1"}]]);
  assert.equal(said(desk()).at(-1), "Dismissed. 2 left. Next: the offer in keys (seen).");
});

test("e presses the card's Send when a piece adds one, and says so when none is there", async () => {
  const {RAIL} = await import(PAGE);
  const {desk, host} = await openDesk();
  key("j");
  key("e");
  assert.match(host.notices().at(-1).text, /no Send/);
  const sent = [];
  RAIL.actions.push({key: "send", draw: (item, api) => api.html("button", {class: "act", text: "Send", onclick: () => sent.push([item.id, api.draft(item)])})});
  try {
    key("k");
    key("j");
    key("e");
    assert.deepEqual(sent, [["t_1", "Take the first."]]);
  } finally {
    RAIL.actions.pop();
  }
});

test("o closes the Desk and goes to the session, the keyboard kept on the page; the pill and b open the Desk again at the same card", async () => {
  const {desk, went, body} = await openDesk();
  key("j");
  const card = liveCard(desk());
  key("o");
  await tick();
  assert.equal(desk(), undefined);
  assert.deepEqual(went.at(-1), ["s_1", {tab: "conversation", from: card, focus: false, panel: true}]);
  const pill = find(body, has("ai-backpill"));
  assert.match(pill.textContent, /Back to the Assistant/);
  assert.match(pill.textContent, /3 left/);
  key("b");
  await tick();
  assert.ok(desk());
  assert.equal(find(body, has("ai-backpill")), undefined);
  assert.equal(said(desk()).at(-1), "Next: the decision in fix the flaky test.");
  assert.equal(find(desk(), has("ai-at")).textContent, "2 of 3");
});

test("Esc in the chat box lets go of the caret and the Desk stays; Esc again goes back to the fleet", async () => {
  const {desk, host} = await openDesk();
  DOC.activeElement = typing;
  assert.equal(host.escape({key: "Escape", target: typing, stopImmediatePropagation() {}, preventDefault() {}}), true);
  assert.equal(typing.blurred, true);
  assert.ok(desk());
  DOC.activeElement = null;
  host.escape({key: "Escape", target: {closest: () => null}, stopImmediatePropagation() {}, preventDefault() {}});
  assert.equal(desk(), undefined);
});

test("the Desk's chat goes to the Assistant, and its lines come into the conversation", async () => {
  const {desk, calls, daemon, send} = await openDesk();
  const input = find(desk(), has("ai-chatin"));
  input.value = "why that one?";
  find(desk(), has("ai-chatform")).attrs.onsubmit({preventDefault() {}});
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.chat", {text: "why that one?", sessionId: "s_ask"}]);
  const now = Date.now() / 1000 + 1;
  daemon.lines = [{id: "1", from: "you", text: "why that one?", at: now}, {id: "2", from: "assistant", text: "It blocks a push.", at: now}];
  await send("assistant.chat");
  assert.deepEqual(said(desk()).slice(-2), ["why that one?", "It blocks a push."]);
});


// -- acting as the human (#502) ------------------------------------------------------------

test("an act that waits shows its countdown and Stop on the item; Stop asks the daemon", async () => {
  const waiting = {...QUEUE[1], acting: {state: "act", rule: "r_push", answer: "Take the first."},
    act: {state: "waiting", rule: "r_push", due: Date.now() / 1000 + 14.5}};
  const {rail, calls} = await panel({queue: [waiting]});
  press(find(rowOf(rail(), "t_1"), has("ai-rowh")));
  await tick();
  const line = find(rowOf(rail(), "t_1"), has("ai-acting"));
  assert.match(line.textContent, /Acting as you in 15 s: “Take the first\.” \(rule r_push\)Stop$/);
  find(line, (n) => n.tag === "button").attrs.onclick({currentTarget: {}});
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.stopAct", {id: "t_1"}]);
});

test("the Acting switch in the Rail header shows the core switch and turns it", async () => {
  const {rail, core} = await panel();
  const sw = () => find(rail(), has("ai-switch"));
  await tick();
  assert.equal(sw().textContent, "Acting: off");
  sw().attrs.onclick();
  await tick();
  assert.deepEqual(core.filter(([m]) => m === "settings.acting").at(-1), ["settings.acting", {on: true}]);
  assert.equal(sw().textContent, "Acting: on");
  assert.equal(sw().attrs["aria-checked"], "true");
});

test("Done as you is a fold under the queue, each act a card with Send, Open session, Dismiss and Turn this rule off", async () => {
  const acts = [{id: "d1", at: 100, itemId: "t_1", sessionId: "s_1", kind: "approval", rule: "r_push",
    condition: "it asks to push", quote: "Shall I push?", text: "Yes, push.", answers: null, how: "started",
    dismissed: false, reply: null}, {id: "d0", at: 50, sessionId: "s_1", rule: "r_x", text: "old", dismissed: true}];
  const {rail, calls} = await panel({acts});
  await tick();
  const fold = find(rail(), has("ai-done"));
  assert.match(fold.textContent, /Done as you · 1/);
  const card = find(fold, has("ai-did"));
  assert.match(card.textContent, /Shall I push\?.*sent as you: Yes, push\..*under the rule r_push: when it asks to push/);
  assert.deepEqual(all(find(card, has("ai-acts")), (n) => n.tag === "button").map((b) => b.textContent),
    ["Send", "Open session", "Dismiss", "Turn this rule off"]);
  find(card, (n) => n.text === "Turn this rule off").attrs.onclick();
  await tick();
  assert.deepEqual(calls.at(-1), ["ext.assistant.ruleOff", {id: "r_push"}]);
});

test("a hover on a job row shows each running job's label, newest first; its text stays", async (t) => {
  // A job row's age ticks; a real interval would keep the test process alive.
  t.mock.timers.enable({apis: ["setInterval"]});
  const jobs = (...labels) => ({count: labels.length, newest: labels[0],
    jobs: labels.map((label, k) => ({id: `j${k}`, label, startedAt: 70, subagentLabel: null}))});
  const s = {...SESSIONS[0], agent: "codex", turnRuns: false, realTurn: false,
    jobs: jobs("Wait for the four review agents to finish", "npm test", "just check")};
  const {rail, host} = await panel({queue: [], sessions: [s]});
  const head = () => find(rowOf(rail(), "job/s_1"), has("ai-rowh"));
  assert.equal(find(head(), has("ai-what")).textContent, "running 3 jobs, newest: Wait for the four review agents to finish");
  assert.equal(head().attrs.title, "Wait for the four review agents to finish\nnpm test\njust check");
  s.jobs = jobs("Wait for the four review agents to finish", "npm test");
  host.sweep();
  assert.equal(find(head(), has("ai-what")).textContent, "running 2 jobs, newest: Wait for the four review agents to finish");
  assert.equal(head().attrs.title, "Wait for the four review agents to finish\nnpm test");
});
