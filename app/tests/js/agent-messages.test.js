"use strict";
// The built-in agent-messages page half, through the real page host (#350, #353).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const DIR = path.join(__dirname, "../../src/hage/extensions/agent-messages");
const MANIFEST = JSON.parse(fs.readFileSync(path.join(DIR, "extension.json"), "utf8"));
const TAB = "agent-messages.messages";

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", disabled: false, isConnected: true,
    style: {setProperty: (k, v) => { node.style[k] = v; }},
    classList: {contains: (c) => (node.attrs.class || "").split(" ").includes(c), add: () => {}},
    append: (...ks) => {
      const added = ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
      for (const k of added) if (typeof k === "object") k.parent = node;
      node.kids.push(...added);
    },
    remove: () => { if (node.parent) node.parent.kids = node.parent.kids.filter((k) => k !== node); },
    focus: () => {},
    replaceChildren: (...ks) => { node.kids = []; node.append(...ks); },
    contains: (other) => other === node || node.kids.some((k) => typeof k === "object" && k.contains(other)),
    getBoundingClientRect: () => ({left: 10, top: 10, width: 10, height: 10, right: 20, bottom: 20}),
    get textContent() { return node.text + node.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); },
  };
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.text = String(v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node[k] = v;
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
const texts = (node, c) => find(node, cls(c)).map((n) => n.textContent);
const settle = () => new Promise((r) => setTimeout(r, 0));

const NOW = Date.now() / 1000;
const msg = (more) => ({id: "m-000001", sender: {kind: "session", id: "s_a"}, to: "s_b", body: "hello",
  replyWanted: false, reply: null, delivery: "delivered", why: null, woke: false, seq: 1, inReplyTo: null,
  sentAt: NOW - 60, deliveredAt: NOW - 59, turn: null, ...more});
const refusal = (more) => ({id: "r-000001", sender: {kind: "session", id: "s_b"}, verb: "send", address: "infra",
  why: "\"infra\" names 2 sessions", at: NOW - 30, seq: 5, turn: null, ...more});

// History's turn marks point, as the built-in history owns it.
let turnMarks = null;
const HISTORY = {default: (hage) => { turnMarks = hage.marks("turn", {public: true}); }};

// `activity`: session id → the entries `session.activity` gives, newest last.
async function page({messages = [], refused = [], refusing = [], activity = {}, values = {}} = {}) {
  const calls = [], notices = [], body = h("body", {}), tabs = {};
  let opened = null;
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.activity"],
    rpc: async (method, params) => {
      calls.push([method, params]);
      if (method === "extensions.list") {
        return {extensions: [
          {id: "history", name: "History", status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
            page: {file: "page.js", style: null}, needs: {}, wants: [], settings: [], public: {}},
          {id: "agent-messages", name: "Agent messages", status: "loaded", source: "built-in",
            version: 1, oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {},
            wants: MANIFEST.wants, settings: MANIFEST.settings, public: {}}]};
      }
      if (method === "ext.agent-messages.list") {
        return {messages, refused, busy: false, refusing, woken: []};
      }
      if (method === "ext.agent-messages.accept") return {text: `accept ${params.accept}`};
      if (method === "ext.agent-messages.deliver") return {text: `delivering ${params.id}`};
      if (method === "ext.agent-messages.discard") return {text: `${params.id} discarded`};
      if (method === "extensions.ui") return {badges: [], lines: [], status: []};
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/agent-messages/page.js" ? import(path.join(DIR, "page.js"))
      : url === "/ext/history/page.js" ? HISTORY : null),
    addStyle: () => {},
    stream: (onEvent) => { onEvent({event: "extensions.ready"}); return new Promise(() => {}); },
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    notice: (text, opts) => notices.push([text, opts]),
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        if (name !== "session.activity") throw new Error("no core call");
        return {sessionId: params.sessionId, entries: (activity[params.sessionId] || []).slice(-params.limit)};
      },
      focus: () => null,
      currentPanelTab: (sid) => tabs[sid] || "activity",
      open: (sid, e, opts) => { opened = [sid, opts]; },
      sessions: () => [{id: "s_a", name: "build-api"}, {id: "s_b", name: "docs-refresh"}, {id: "s_c", name: "spike"}],
      tasks: () => [], setting: () => null,
    },
    html: h, svg: h, body: () => body, focused: () => null,
    isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  await settle();
  host.polled();
  host.settingsValues({"agent-messages": values});
  const session = (sid) => ({id: sid, name: sid});
  const row = (sid) => {
    tabs[sid] = "activity";
    const [dt, dd] = host.panelSections(session(sid), "activity").flat();
    return {dt, mount: dd.kids[0]};
  };
  const actions = (sid) => { tabs[sid] = "activity"; return host.panelSections(session(sid), "actions")[0]; };
  const strip = (sid, tab) => { tabs[sid] = tab; return host.panelSections(session(sid), "end")[0]; };
  const tab = (sid) => { tabs[sid] = TAB; return host.panelTabBody(session(sid), TAB); };
  const popover = () => body.kids[0] || null;
  return {host, calls, notices, row, actions, strip, tab, popover, session, opened: () => opened};
}

const byId = (lines) => Object.fromEntries(lines.map((l) => [find(l, cls("am-id"))[0]?.text, l]));

// ---------------------------------------------------------------- the manifest

test("the manifest wants history, needs the turn marks level, and has both view settings, default on", () => {
  assert.deepEqual(MANIFEST.wants, ["history"]);
  assert.ok(MANIFEST.api >= 17);
  const set = Object.fromEntries(MANIFEST.settings.map((s) => [s.key, s]));
  assert.deepEqual([set.messagesTab.kind, set.messagesTab.default], ["switch", true]);
  assert.deepEqual([set.wires.kind, set.wires.default], ["switch", true]);
});

// ---------------------------------------------------------------- the switch, always

test("the Do not accept switch is at the actions anchor and in the Messages tab, and sets the refuse", async () => {
  const p = await page({refusing: ["s_b"]});
  const [refusing] = find(p.actions("s_b"), cls("am-refuse"));
  const [accepting] = find(p.actions("s_a"), cls("am-refuse"));
  assert.match(p.actions("s_a").textContent, /Do not accept agent messages/);
  assert.equal(refusing.attrs.checked, true);
  assert.equal(accepting.attrs.checked, undefined);
  assert.equal(find(p.tab("s_b"), cls("am-refuse")).length, 1);
  refusing.onchange({currentTarget: {checked: false, disabled: false}});
  await settle();
  assert.deepEqual(p.calls.at(-1), ["ext.agent-messages.accept", {sessionId: "s_b", accept: true}]);
});

// ---------------------------------------------------------------- the activity row: not delivered yet

test("the activity row lists only what is not delivered yet, to the session first, with its actions", async () => {
  const p = await page({messages: [
    msg({id: "m-out", seq: 1, sender: {kind: "session", id: "s_b"}, to: "s_a", delivery: "failed", why: "x"}),
    msg({id: "m-held", seq: 2, delivery: "held", why: "in a turn", reply: "open", replyWanted: true,
      body: "first line\nsecond"}),
    msg({id: "m-fail", seq: 3, delivery: "failed", why: "the wake did not work"}),
    msg({id: "m-done", seq: 4}),
    msg({id: "m-gone", seq: 5, delivery: "discarded", reply: "withdrawn"}),
    msg({id: "m-took", seq: 6, delivery: "failed", why: "withdrawn before delivery", reply: "withdrawn"}),
  ]});
  const {dt, mount} = p.row("s_b");
  assert.match(dt.textContent, /agent messages/);
  const lines = find(mount, cls("am-l"));
  assert.deepEqual(lines.map((l) => find(l, cls("am-id"))[0].text), ["m-held", "m-fail", "m-took", "m-out"]);
  const got = byId(lines);
  assert.equal(find(got["m-held"], cls("am-dir"))[0].text, "from build-api");
  assert.equal(find(got["m-held"], cls("am-state"))[0].text, "held · in a turn");
  assert.equal(find(got["m-held"], cls("am-reply"))[0].text, "reply open");
  assert.equal(find(got["m-held"], cls("am-body"))[0].text, "first line");
  assert.equal(find(got["m-out"], cls("am-dir"))[0].text, "to build-api");
  assert.deepEqual(["m-held", "m-fail", "m-out", "m-took"].map((id) => texts(got[id], "am-deliver")),
    [["Deliver now"], ["Try again"], ["Try again"], []]);
  assert.deepEqual(["m-held", "m-fail", "m-out", "m-took"].map((id) => find(got[id], cls("am-discard")).length),
    [1, 1, 1, 1]);
  const button = find(got["m-held"], cls("am-deliver"))[0];
  button.onclick({currentTarget: button});
  await settle();
  assert.deepEqual(p.calls.at(-1), ["ext.agent-messages.deliver", {id: "m-held"}]);
  const discard = find(got["m-fail"], cls("am-discard"))[0];
  discard.onclick({currentTarget: discard});
  await settle();
  assert.deepEqual(p.calls.at(-1), ["ext.agent-messages.discard", {id: "m-fail"}]);
});

test("the activity row is empty when all is delivered; a message to the Assistant has no Deliver now", async () => {
  const p = await page({messages: [msg({}),
    msg({id: "m-as", seq: 2, sender: {kind: "session", id: "s_c"}, to: "assistant", delivery: "held",
      why: "the Assistant reads its own messages"})]});
  assert.equal(p.row("s_b").mount.kids.length, 0);
  const [line] = find(p.row("s_c").mount, cls("am-l"));
  assert.equal(find(line, cls("am-dir"))[0].text, "to the Assistant");
  assert.equal(find(line, cls("am-deliver")).length, 0);
});

test("a message held because the live session has no channel has no Deliver now and shows why", async () => {
  const p = await page({messages: [
    msg({id: "m-none", seq: 1, delivery: "held", why: "not driven; claude has no channel", noChannel: true}),
    msg({id: "m-typ", seq: 2, delivery: "held", why: "you are typing", noChannel: false})]});
  const got = byId(find(p.row("s_b").mount, cls("am-l")));
  assert.equal(find(got["m-none"], cls("am-state"))[0].text, "held · not driven; claude has no channel");
  assert.deepEqual(texts(got["m-none"], "am-deliver"), []);
  assert.equal(find(got["m-none"], cls("am-discard")).length, 1);
  assert.deepEqual(texts(got["m-typ"], "am-deliver"), ["Deliver now"]);
});

// ---------------------------------------------------------------- the ✉n mark

test("the ✉n mark counts what is not delivered yet to the session, and its press opens the Messages tab", async () => {
  const p = await page({messages: [
    msg({id: "m-1", delivery: "held", why: "exited"}),
    msg({id: "m-2", seq: 2, delivery: "failed", why: "x"}),
    msg({id: "m-3", seq: 3}),
  ]});
  const [mark] = p.host.flags(p.session("s_b"));
  assert.equal(mark.textContent, "✉2");
  assert.match(mark.attrs.title, /1 held, 1 failed/);
  assert.equal(p.host.flags(p.session("s_a")).length, 0);
  mark.onclick({stopPropagation() {}, preventDefault() {}});
  assert.deepEqual(p.opened(), ["s_b", {tab: TAB}]);
});

// ---------------------------------------------------------------- the Messages tab

test("the Messages tab shows with its setting on, and its title counts what is not delivered yet", async () => {
  const p = await page({messages: [msg({delivery: "held", why: "exited"})]});
  assert.deepEqual(p.host.panelTabHeads(p.session("s_b")).map((t) => [t.key, t.title]), [[TAB, "Messages 1"]]);
  assert.deepEqual(p.host.panelTabHeads(p.session("s_a")).map((t) => t.title), ["Messages"]);
  p.host.settingsValues({"agent-messages": {messagesTab: false}});
  assert.deepEqual(p.host.panelTabHeads(p.session("s_b")), []);
});

test("the Messages tab lists to and from the session, replies under what they answer, and refused sends", async () => {
  const p = await page({
    messages: [
      msg({id: "m-ask", seq: 1, replyWanted: true, reply: "replied", body: "can you look?"}),
      msg({id: "m-ans", seq: 3, sender: {kind: "session", id: "s_b"}, to: "s_a", inReplyTo: "m-ask",
        delivery: "held", why: "in a turn", body: "yes"}),
      msg({id: "m-new", seq: 4, sender: {kind: "trigger", id: "trigger:nightly", name: "nightly"}}),
      msg({id: "m-other", seq: 6, to: "s_c"}),
    ],
    refused: [refusal({seq: 5})],
  });
  const body = p.tab("s_b");
  const [ins, outs] = find(body, cls("am-group"));
  assert.match(find(ins, cls("am-h"))[0].text, /To this session · 2/);
  assert.deepEqual(find(ins, cls("am-l")).map((l) => find(l, cls("am-id"))[0].text), ["m-new", "m-ask"]);
  assert.equal(find(ins, cls("am-dir"))[0].text, "from trigger nightly");
  assert.match(find(outs, cls("am-h"))[0].text, /From this session · 2/);
  const fromLines = find(outs, cls("am-l"));
  assert.deepEqual(fromLines.map((l) => cls("am-refused")(l) ? "refused" : find(l, cls("am-id"))[0].text),
    ["refused", "m-ans"]);
  assert.equal(find(fromLines[0], cls("am-dir"))[0].text, "to infra");
  assert.equal(find(fromLines[0], cls("am-state"))[0].text, "refused: \"infra\" names 2 sessions");
  assert.ok(cls("am-indent")(fromLines[1]));
  assert.match(fromLines[1].textContent, /answers m-ask/);
  assert.equal(find(fromLines[1], cls("am-body"))[0].text, "yes");
});

// ---------------------------------------------------------------- the strip over the Conversation

const woken = () => turn({source: "extension", ext: "agent-messages", sender: "assistant:helper", requestId: "r-1"});

test("the strip says who woke the session while its newest turn is the one the message woke, only on the Conversation tab", async () => {
  const p = await page({messages: [msg({woke: true, startedTurn: "r-1", sender: {kind: "assistant", id: "assistant:helper"}})],
    activity: {s_b: [turn({}), woken()], s_a: [woken()]}});
  p.strip("s_b", "conversation");
  await settle();
  assert.equal(p.strip("s_b", "conversation").textContent, "↻ woken by an agent message from the Assistant · m-000001");
  assert.equal(p.strip("s_b", "activity").textContent, "");
  p.strip("s_a", "conversation");
  await settle();
  assert.equal(p.strip("s_a", "conversation").textContent, "");
});

test("any newer turn ends the strip: an agent's own turn, another extension's, a scheduled one", async () => {
  for (const newest of [turn({source: "agent"}), turn({source: "extension", ext: "triggers", requestId: "r-2"}),
    turn({source: "scheduled"})]) {
    const p = await page({messages: [msg({woke: true, startedTurn: "r-1", sender: {kind: "assistant", id: "assistant:helper"}})],
      activity: {s_b: [woken(), newest]}});
    p.strip("s_b", "conversation");
    await settle();
    assert.equal(p.strip("s_b", "conversation").textContent, "", newest.source);
  }
});

test("the strip reads the newest turn once per change of the session, not at each draw", async () => {
  const p = await page({activity: {s_b: [woken()]}});
  for (let i = 0; i < 3; i++) { p.strip("s_b", "conversation"); await settle(); }
  assert.equal(p.calls.filter(([name]) => name === "session.activity").length, 1);
  assert.deepEqual(p.calls.find(([name]) => name === "session.activity")[1], {sessionId: "s_b", limit: 1});
});

// ---------------------------------------------------------------- the wires

test("one wire per sender and recipient pair, its line the most urgent state, with a count", async () => {
  const p = await page({messages: [
    msg({id: "m-1", seq: 1}),
    msg({id: "m-2", seq: 2, delivery: "held", why: "in a turn"}),
    msg({id: "m-3", seq: 3, sender: {kind: "session", id: "s_b"}, to: "s_a"}),
    msg({id: "m-4", seq: 4, to: "s_c", delivery: "failed", why: "x"}),
    msg({id: "m-old", seq: 5, sender: {kind: "session", id: "s_c"}, to: "s_a", sentAt: NOW - 7200, deliveredAt: NOW - 7200}),
    msg({id: "m-open", seq: 6, sender: {kind: "session", id: "s_c"}, to: "s_b", sentAt: NOW - 7200,
      deliveredAt: NOW - 7200, replyWanted: true, reply: "open"}),
    msg({id: "m-as", seq: 7, sender: {kind: "assistant", id: "assistant:helper"}, to: "s_a", delivery: "held"}),
  ]});
  const at = () => ({x: 0, y: 0, w: 10, h: 10});
  const g = p.host.wires(at, {sc: 1});
  const wires = find(g, cls("xwire")).map((w) => [w.dataset.from, w.dataset.to,
    ["caution", "info", "quiet"].find((t) => cls(`tone-${t}`)(w)),
    ["dotted", "dashed", "solid"].find((l) => cls(`line-${l}`)(w)), find(w, cls("xwire-bead"))[0].textContent]);
  assert.deepEqual(wires.sort(), [
    ["s_a", "s_b", "info", "dashed", "2"],
    ["s_a", "s_c", "caution", "dotted", "1"],
    ["s_b", "s_a", "quiet", "solid", "1"],
    ["s_c", "s_b", "quiet", "solid", "1"],
  ]);
  p.host.settingsValues({"agent-messages": {wires: false}});
  assert.equal(p.host.wires(at, {sc: 1}), null);
});

test("a press on a wire lists the pair's messages in a card, the most urgent first", async () => {
  const p = await page({messages: [
    msg({id: "m-1", seq: 1}),
    msg({id: "m-2", seq: 2, delivery: "held", why: "exited"}),
  ]});
  const g = p.host.wires(() => ({x: 0, y: 0, w: 10, h: 10}), {sc: 1});
  const [w] = find(g, cls("xwire"));
  w.onclick({stopPropagation() {}, preventDefault() {}});
  const card = p.popover();
  assert.equal(find(card, cls("am-cardt"))[0].text, "build-api → docs-refresh · 2 messages");
  assert.deepEqual(find(card, cls("am-l")).map((l) => find(l, cls("am-id"))[0].text), ["m-2", "m-1"]);
  assert.deepEqual(texts(card, "am-deliver"), ["Deliver now"]);
});

test("the card's A− and A+ change its text size, and the next card keeps it", async () => {
  const p = await page({messages: [msg({id: "m-1"})]});
  const open = () => {
    const [w] = find(p.host.wires(() => ({x: 0, y: 0, w: 10, h: 10}), {sc: 1}), cls("xwire"));
    w.onclick({stopPropagation() {}, preventDefault() {}});
    return find(p.popover(), cls("am-card"))[0];
  };
  let card = open();
  assert.equal(card.style["--am-size"], "13px");
  assert.match(find(card, cls("am-cardt"))[0].text, /· 1 message$/);
  const [smaller, larger] = find(card, cls("am-size"));
  larger.onclick();
  larger.onclick();
  assert.equal(card.style["--am-size"], "15px");
  smaller.onclick();
  assert.equal(card.style["--am-size"], "14px");
  p.host.escape({key: "Escape"});
  card = open();
  assert.equal(card.style["--am-size"], "14px");
});

test("a long message in the card is cut to 4 lines with More; More shows it whole, and a draw keeps it so", async () => {
  const p = await page({messages: [msg({id: "m-long", body: "1\n2\n3\n4\n5\n6"}), msg({id: "m-short", seq: 2, body: "hi"})]});
  const [w] = find(p.host.wires(() => ({x: 0, y: 0, w: 10, h: 10}), {sc: 1}), cls("xwire"));
  w.onclick({stopPropagation() {}, preventDefault() {}});
  const byId = () => Object.fromEntries(find(p.popover(), cls("am-l")).map((l) => [find(l, cls("am-id"))[0].text, l]));
  // The page lays out the text: the long one is higher than its 4 lines, the short one is not.
  const lay = () => {
    const got = byId();
    Object.assign(find(got["m-long"], cls("am-body"))[0], {scrollHeight: 120, clientHeight: 78});
    Object.assign(find(got["m-short"], cls("am-body"))[0], {scrollHeight: 20, clientHeight: 20});
  };
  lay();
  await settle();
  let got = byId();
  assert.ok(cls("am-fold")(find(got["m-long"], cls("am-body"))[0]));
  assert.equal(find(got["m-long"], cls("am-more"))[0].hidden, false);
  assert.equal(find(got["m-short"], cls("am-more"))[0].hidden, true);
  find(got["m-long"], cls("am-more"))[0].onclick();
  got = byId();
  assert.ok(!cls("am-fold")(find(got["m-long"], cls("am-body"))[0]));
  assert.equal(find(got["m-long"], cls("am-body"))[0].text, "1\n2\n3\n4\n5\n6");
  assert.equal(find(got["m-long"], cls("am-more"))[0].text, "Less");
  find(got["m-long"], cls("am-more"))[0].onclick();
  assert.ok(cls("am-fold")(find(byId()["m-long"], cls("am-body"))[0]));
});

// ---------------------------------------------------------------- the turn marks in history

const turn = (more) => ({kind: "turn", startOffset: 0, endOffset: 10, startedAt: NOW - 60, endedAt: NOW - 20, open: false,
  source: "hage", ext: null, sender: null, hop: 0, requestId: null, ...more});

test("a turn an agent message started has a mark with its sender and reply state; its press opens the card", async () => {
  // Delivered at the same moment, but into another turn: the turn's key decides, not the time.
  const p = await page({messages: [
    msg({id: "m-1", deliveredAt: NOW - 59, replyWanted: true, reply: "open", startedTurn: "r-1"}),
    msg({id: "m-2", seq: 2, deliveredAt: NOW - 59, startedTurn: "r-0"}),
  ]});
  const started = turn({source: "extension", ext: "agent-messages", sender: "s_a", hop: 1, requestId: "r-1"});
  const [mark] = turnMarks.marks(started, p.session("s_b"));
  assert.equal(mark.text, "✉ agent message from build-api · reply open");
  assert.match(mark.title, /m-1/);
  assert.deepEqual(turnMarks.marks(turn({}), p.session("s_b")), []);
  mark.press(h("span", {}));
  assert.deepEqual(find(p.popover(), cls("am-l")).map((l) => find(l, cls("am-id"))[0].text), ["m-1"]);
  assert.equal(find(p.popover(), cls("am-body"))[0].text, "hello");
});

test("a woken turn says woken by an agent message from its sender", async () => {
  const p = await page({messages: [msg({woke: true, startedTurn: "r-1", sender: {kind: "assistant", id: "assistant:helper"}})]});
  const [mark] = turnMarks.marks(woken(), p.session("s_b"));
  assert.equal(mark.text, "↻ woken by an agent message from the Assistant");
});

test("a turn a message started is found only by its key: one with no key has no message mark", async () => {
  const p = await page({messages: [msg({startedTurn: null})]});
  assert.deepEqual(turnMarks.marks(turn({source: "extension", ext: "agent-messages", requestId: null}),
    p.session("s_b")), []);
});

test("a turn's sends are found by the turn's key; a send in another keyed turn is not in it, though near in time", async () => {
  const mine = {source: "extension", requestId: "r-1"}, other = {source: "extension", requestId: "r-2"};
  const p = await page({messages: [
    msg({id: "m-1", sender: {kind: "session", id: "s_b"}, to: "s_a", sentAt: NOW - 50, turn: mine}),
    msg({id: "m-2", seq: 2, sender: {kind: "session", id: "s_b"}, to: "s_c", sentAt: NOW - 40, turn: other}),
    msg({id: "m-3", seq: 3, sender: {kind: "session", id: "s_b"}, to: "s_c", sentAt: NOW - 400, turn: mine}),
  ], refused: [refusal({at: NOW - 30, turn: other})]});
  const [mark] = turnMarks.marks(woken(), p.session("s_b"));
  assert.equal(mark.text.split("\n")[0], "sent 2: → build-api delivered, → spike delivered");
  // A turn with no key (the human's) goes by time, but not over a send that a keyed turn holds.
  const [human] = turnMarks.marks(turn({}), p.session("s_b"));
  assert.equal(human, undefined);
});

test("a turn's sends are one mark: each recipient with its state, refused ones too", async () => {
  const p = await page({
    messages: [
      msg({id: "m-1", sender: {kind: "session", id: "s_b"}, to: "s_a", delivery: "held", sentAt: NOW - 50}),
      msg({id: "m-2", seq: 2, sender: {kind: "session", id: "s_b"}, to: "s_c", sentAt: NOW - 40}),
      msg({id: "m-late", seq: 3, sender: {kind: "session", id: "s_b"}, to: "s_c", sentAt: NOW - 5}),
    ],
    refused: [refusal({at: NOW - 30})],
  });
  const marks = turnMarks.marks(turn({}), p.session("s_b"));
  assert.equal(marks.length, 1);
  assert.equal(marks[0].text, "sent 3: → build-api held, → spike delivered, → infra refused");
  assert.equal(marks[0].tone, "caution");
  marks[0].press(h("span", {}));
  assert.equal(find(p.popover(), cls("am-l")).length, 3);
});
