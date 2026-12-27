"use strict";
// The built-in session-node page half, through the real page host.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/session-node/page.js");

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", listeners: {},
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      remove: (...cs) => { node.attrs.class = (node.attrs.class || "").split(" ").filter((c) => c && !cs.includes(c)).join(" "); },
    },
    append: (...ks) => node.kids.push(...ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false)),
    prepend: (...ks) => node.kids.unshift(...ks),
    addEventListener: (name, fn) => { node.listeners[name] = fn; },
    replaceWith: (...ks) => { node.replacedBy = ks; },
    get textContent() { return node.text + node.kids.map((k) => k.textContent).join(""); },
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
const s = (tag, props, ...kids) => el(tag, props, kids);
const find = (node, pred, out = []) => {
  if (pred(node)) out.push(node);
  node.kids.forEach((k) => find(k, pred, out));
  return out;
};
const cls = (c) => (n) => (n.attrs.class || "").split(" ").includes(c);
const lines = (g) => find(g, (n) => n.tag === "text").map((n) => [n.attrs.class, n.text]);

const NOW = Date.now() / 1000;
function session(more = {}) {
  return {id: "s_1", agent: "claude", line: "fix tests", said: "“all green”", lineFrom: "description",
    saidFrom: "quote", saidCut: false, state: "running", mark: "obs", silent: false, attention: null,
    liveness: "alive", lastActivityAt: NOW - 300, createdAt: NOW - 900, taskId: null, parentId: null,
    start: null, cwd: "/Users/<user>/src/billing-api", name: null, now: {text: "“all green”", from: "quote"},
    needs: null, ...more};
}

// 6 px a character; a line wraps at a space when it is wider than the room.
const text = {
  width: (t) => t.length * 6,
  fit: (t, px, fontPx, em = 0.5) => {
    const n = Math.max(4, Math.floor(px / (fontPx * em)));
    return t.length > n ? t.slice(0, n - 1) + "…" : t;
  },
  wrap: (t, px) => {
    const out = [];
    let line = "";
    for (const w of t.split(" ")) {
      const next = line ? `${line} ${w}` : w;
      if (!line || next.length * 6 <= px) line = next; else { out.push(line); line = w; }
    }
    return line ? [...out, line] : out;
  },
};

const MANIFEST = require(path.join(__dirname, "../../src/hage/extensions/session-node/extension.json"));

async function hostWith({rows = [], modules = {}, values = {}, defaultAgent = "claude", sessions = []} = {}) {
  const node = {id: "session-node", name: "Session node", description: "the node", status: "loaded",
    source: "built-in", version: 1, oldestVersion: 1, halves: ["page"], page: {file: "page.js", style: null},
    needs: {}, settings: MANIFEST.settings, public: {methods: [], events: []}};
  const host = ExtHost.create({
    tabId: "t",
    rpc: async (method) => (method === "extensions.list" ? {apiLevel: 1, extensions: [node, ...rows]} : {}),
    importModule: (url) => (url === "/ext/session-node/page.js" ? import(PAGE) : modules[url]),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => {}, reload: () => {}, warn: () => {}, later: () => {},
    core: {
      sessions: () => sessions, shown: () => sessions, tasks: () => [], setting: () => null, open: () => {},
      nodeClass: () => "plate-obs", defaultAgent: () => defaultAgent,
      agentIcon: (agent) => ({href: `/static/agents/${agent}.svg`, color: "#D97757", glyph: "✳"}),
    },
    html: s, svg: s,
    isElement: (v) => Boolean(v && v.tag && v.classList),
    text,
  });
  await host.boot();
  host.settingsValues({"session-node": values});
  return host;
}

function drawn(host, x, ctx = {}) {
  const L = host.measureNode(x, {width: 304, sc: 1, ...ctx});
  const g = host.drawNode(x, {x: 0, y: 0, w: L.w, h: L.h}, {width: L.w, sc: 1, measured: L, ...ctx});
  return {L, g};
}
const slotOf = (g, key) => find(g, (n) => cls("slot")(n) && cls(key)(n))[0] || null;
const slotText = (g, key) => {
  const slot = slotOf(g, key);
  return slot ? find(slot, (n) => n.tag === "text").map((n) => n.text) : null;
};
const foot = (g) => find(g, cls("foot"))[0]?.text ?? null;
const stateBit = (g) => find(g, cls("st"))[0]?.text ?? null;

test("card G: the title, a Now slot, and a footer of repo and name; the id only on hover", async () => {
  const host = await hostWith();
  const {L, g} = drawn(host, session({name: "docs-refresh"}));
  assert.equal(L.w, 304);
  assert.ok(!cls("xbare")(g) && cls("leafg")(g) && cls("drag")(g));
  assert.equal(g.dataset.key, "s_1");
  assert.deepEqual(find(g, cls("ttl")).map((n) => n.text), ["fix tests"]);
  assert.deepEqual(slotText(g, "now"), ["Now", "“all green”"]);
  assert.equal(slotOf(g, "needs"), null);
  assert.equal(foot(g), "billing-api · docs-refresh");
  assert.equal(stateBit(g), "running · 5m");
  assert.ok(!find(g, (n) => n.tag === "text").some((n) => n.text === "s_1"));
  assert.match(find(g, (n) => n.tag === "title" && /s_1/.test(n.text))[0].text, /s_1/);
});

test("the title and each slot's label and content are 13 px at the default size, and no stripe is drawn", async () => {
  const host = await hostWith();
  const sc = 12.5 / 11, x = session();
  const L = host.measureNode(x, {width: 304 * sc, sc});
  const g = host.drawNode(x, {x: 0, y: 0, w: L.w, h: L.h}, {width: L.w, sc, measured: L});
  assert.ok(Math.abs(L.w - 345) < 1);
  const sizes = [...find(g, cls("ttl")), ...find(slotOf(g, "now"), (n) => n.tag === "text")].map((n) => n.attrs["font-size"]);
  for (const px of sizes) assert.ok(Math.abs(px - 13) < 0.1, px);
  assert.equal(find(g, cls("stripe")).length, 0);
});

test("a long title wraps to three lines and the third ends in an ellipsis", async () => {
  const host = await hostWith();
  const long = "a description long enough to wrap onto a second line of the card and then a third line too, and then on and on for a fourth";
  const one = drawn(host, session()).L, {L, g} = drawn(host, session({line: long}));
  const t = find(g, cls("ttl")).map((n) => n.text);
  assert.equal(t.length, 3);
  assert.ok(t[2].endsWith("…"));
  assert.ok(L.h > one.h);
});

test("a title word wider than the card breaks to stay inside it, after a / or - where it can", async () => {
  const host = await hostWith(), room = 304 - 55.1 - 10;
  const word = "worktree/PROJ-123456-introduce-new-codec-library";
  const ask = {text: "understand s_3b537faec448-child-2-and-its-very-long-purpose-name", from: "sessionAsk"};
  const {g} = drawn(host, session({line: word, ask}));
  const t = find(g, cls("ttl")).map((n) => n.text), sub = find(g, cls("ttl2")).map((n) => n.text);
  assert.ok(t.length > 1, t.join("|"));
  assert.equal(t.join(""), word);
  assert.ok(/[/-]$/.test(t[0]), t[0]);
  for (const line of [...t, ...sub]) assert.ok(line.length * 6 <= room, line);
});

test("a long second title wraps too, on lines of its own", async () => {
  const host = await hostWith();
  const ask = "fix the parser and add tests for every case, then check the docs";
  const x = session({line: "fix tests", lineFrom: "description", ask: {text: ask, from: "sessionAsk"}});
  const {L, g} = drawn(host, x), sub = find(g, cls("ttl2")).map((n) => n.text);
  assert.ok(sub.length > 1, sub.join("|"));
  assert.equal(sub.join(" ").replace("≈ ", ""), ask);
  assert.ok(L.h > drawn(host, session({line: "fix tests", lineFrom: "description", ask: {text: "fix it", from: "sessionAsk"}})).L.h);
});

test("the second title carries a label: User for the session ask, Sub for the subject, none for a description", async () => {
  const label = (g) => {
    const [box] = find(g, (n) => cls("slot")(n) && (cls("user")(n) || cls("sub")(n)));
    return box ? find(box, (n) => n.tag === "text").map((n) => n.text) : [];
  };
  const host = await hostWith(), ask = {text: "fix the parser", from: "sessionAsk"};
  assert.deepEqual(label(drawn(host, session({line: "fix tests", lineFrom: "description", ask})).g), ["User"]);
  const subject = {line: "Parser fixes", lineFrom: "subject"};
  assert.deepEqual(label(drawn(host, session({...subject, ask}), {}).g), ["User"]);
  const askFirst = await hostWith({values: {titleOrder: "ask"}});
  assert.deepEqual(label(drawn(askFirst, session({...subject, ask})).g), ["Sub"]);
  assert.deepEqual(label(drawn(askFirst, session({line: "fix tests", lineFrom: "description", ask})).g), []);
});

test("a model's title keeps its ≈ mark; a session with no line shows its folder", async () => {
  const host = await hostWith();
  const inf = drawn(host, session({line: "≈ fix the parser", lineFrom: "subject", now: {text: "≈ reading files", from: "activity"}})).g;
  assert.deepEqual(find(inf, cls("ttl")).map((n) => [n.attrs.class, n.text]), [["ttl inf", "≈ fix the parser"]]);
  assert.deepEqual(slotText(inf, "now"), ["Now", "≈ reading files"]);
  assert.ok(cls("inf")(find(slotOf(inf, "now"), (n) => n.tag === "text")[1]));
  const none = drawn(host, session({line: "~/src/hage", lineFrom: null, now: null})).g;
  assert.deepEqual(find(none, cls("ttl")).map((n) => n.text), ["src/hage"]);
  assert.equal(slotOf(none, "now"), null);
});

const head = (g) => find(g, (n) => cls("ttl")(n) || cls("ttl2")(n)).map((n) => [n.attrs.class, n.text]);
const ASK = {text: "fix the parser", from: "sessionAsk"};

test("a Description is the title and a different Session ask is the second line, at the title's size", async () => {
  const host = await hostWith();
  const {g, L} = drawn(host, session({ask: {text: "fix the parser and add tests", from: "sessionAsk"}}));
  assert.deepEqual(head(g), [["ttl", "fix tests"], ["ttl2 inf", "≈ fix the parser and add tests"]]);
  const [first] = find(g, cls("ttl")), [second] = find(g, cls("ttl2"));
  assert.equal(second.attrs["font-size"], first.attrs["font-size"]);
  assert.ok(L.h > drawn(host, session()).L.h);
});

test("a Subject is the title and the Session ask the second line", async () => {
  const host = await hostWith();
  const x = session({line: "≈ Parser fixes", lineFrom: "subject", ask: ASK});
  assert.deepEqual(head(drawn(host, x).g), [["ttl inf", "≈ Parser fixes"], ["ttl2 inf", "≈ fix the parser"]]);
});

test("a Session ask equal to the title adds no second line", async () => {
  const host = await hostWith();
  assert.deepEqual(head(drawn(host, session({line: "fix the parser", ask: ASK})).g), [["ttl", "fix the parser"]]);
  assert.deepEqual(head(drawn(host, session({line: "≈ Fix the parser", lineFrom: "subject", ask: ASK})).g),
    [["ttl inf", "≈ Fix the parser"]]);
});

test("a Request or a first message of yours is never the second line", async () => {
  const host = await hostWith();
  const subject = {line: "≈ Parser fixes", lineFrom: "subject"};
  assert.deepEqual(head(drawn(host, session({...subject, ask: {text: "fix the parser", from: "request"}})).g), [["ttl inf", "≈ Parser fixes"]]);
  assert.deepEqual(head(drawn(host, session({...subject, ask: {text: "pls fix parser", from: "youWrote"}})).g), [["ttl inf", "≈ Parser fixes"]]);
  assert.deepEqual(head(drawn(host, session({ask: {text: "pls fix parser", from: "youWrote"}})).g), [["ttl", "fix tests"]]);
});

test("with no Subject the title falls back, and the Session ask still shows under it", async () => {
  const host = await hostWith();
  const agent = {line: "Parser work", lineFrom: "title"};
  assert.deepEqual(head(drawn(host, session({...agent, ask: ASK})).g), [["ttl", "Parser work"], ["ttl2 inf", "≈ fix the parser"]]);
  const first = {line: "pls fix parser", lineFrom: "first message"};
  assert.deepEqual(head(drawn(host, session({...first, ask: ASK})).g), [["ttl", "pls fix parser"], ["ttl2 inf", "≈ fix the parser"]]);
  assert.deepEqual(head(drawn(host, session({line: "~/src/hage", lineFrom: null, ask: null})).g), [["ttl", "src/hage"]]);
});

test("Title order: the ≈ Session ask first puts it above the title; with no ask, only the title", async () => {
  const host = await hostWith({values: {titleOrder: "ask"}});
  const x = session({line: "≈ Parser fixes", lineFrom: "subject", ask: ASK});
  assert.deepEqual(head(drawn(host, x).g), [["ttl inf", "≈ fix the parser"], ["ttl2 inf", "≈ Parser fixes"]]);
  assert.deepEqual(head(drawn(host, {...x, ask: null}).g), [["ttl inf", "≈ Parser fixes"]]);
});

test("a child's label names its parent by the line, not the Session ask", async () => {
  const host = await hostWith();
  const parent = session({id: "s_p", line: "≈ Parser fixes", lineFrom: "subject", ask: ASK});
  const kid = session({id: "s_k", parentId: "s_p", start: "spawn"});
  const L = host.measureNode(kid, {width: 400, sc: 1, session: (id) => (id === "s_p" ? parent : null)});
  assert.ok(L.kin.join(" ").includes("child of ≈ Parser fixes"), L.kin);
});

test("a session that waits on you shows a Needs slot with what it needs", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session({attention: "you", state: "waiting on you", needs: {kind: "ask", text: "wants to run: rm -rf build"}}));
  assert.deepEqual(slotText(g, "needs"), ["Needs", "ASK", "wants to run: rm -rf build"]);
  assert.deepEqual(slotText(g, "now"), ["Now", "“all green”"]);
});

test("the Needs line (an open ask) has a small boxed tag in capitals before its words, and the words start after it", async () => {
  const host = await hostWith();
  const quote = "asks: Use the v2 index or rebuild v1? It takes an hour.";
  const {g} = drawn(host, session({attention: "you", needs: {kind: "ask", text: quote}}));
  const [tag] = find(slotOf(g, "needs"), cls("kt"));
  assert.ok(cls("k-ask")(tag));
  const [box] = find(tag, (n) => n.tag === "rect"), [label] = find(tag, (n) => n.tag === "text");
  assert.equal(label.text, "ASK");
  const words = find(slotOf(g, "needs"), cls("slot-t"));
  assert.equal(words.length, 2);
  assert.ok(words[0].attrs.x > box.attrs.x + box.attrs.width);
  assert.equal(words[1].attrs.x, box.attrs.x);
  for (const n of words) assert.ok(Math.abs(n.attrs["font-size"] - 11.45) < 0.01);
  assert.equal(words.map((n) => n.text).join(" "), quote);
  const long = drawn(host, session({attention: "you", needs: {kind: "ask", text: `${quote} ${quote} ${quote}`}})).g;
  const cut = find(slotOf(long, "needs"), cls("slot-t")).map((n) => n.text);
  assert.equal(cut.length, 2);
  assert.ok(cut[1].endsWith("…"), cut[1]);
});

test("a red loose end is the Next line, its kind in a coloured boxed tag in capitals before the agent's quote", async () => {
  const host = await hostWith();
  const quote = "“Use the v2 index or rebuild v1? It takes an hour.”";
  const {g} = drawn(host, session({id: "s_d", next: {text: quote, from: "decision"}}));
  assert.equal(slotOf(g, "needs"), null);
  const words = slotText(g, "next");
  assert.deepEqual(words.slice(0, 2), ["Next", "DECISION"]);
  assert.equal(words.slice(2).join(" "), quote, "the quote wraps to a second line, as the Needs line does");
  const [tag] = find(slotOf(g, "next"), cls("kt"));
  assert.ok(cls("k-decision")(tag));
  for (const kind of ["approval", "error", "interrupted", "action"]) {
    const [k] = find(slotOf(drawn(host, session({next: {text: quote, from: kind}})).g, "next"), cls("kt"));
    assert.ok(cls(`k-${kind}`)(k), kind);
  }
});

test("a loose end's kind tag is a link that opens the Assistant on that session's item", async () => {
  const host = await hostWith();
  const [tag] = find(slotOf(drawn(host, session({id: "s_d", next: {text: "“v1?”", from: "error"}})).g, "next"), cls("kt"));
  assert.equal(tag.dataset.assistantOpen, "s_d");
  assert.ok(cls("link")(tag));
  assert.equal(find(tag, (n) => n.tag === "title")[0].text, "open it in the Assistant");
  const [offer] = find(slotOf(drawn(host, session({next: {text: "“PR?”", from: "offer"}})).g, "next"), cls("kt"));
  assert.equal(offer.dataset.assistantOpen, undefined);
});

test("trail: a red loose end ends the trail as its Next, with its kind tag", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session({state: "idle", trail: trail(), next: {text: "“v1 or v2?”", from: "decision"}}));
  assert.deepEqual(trailOf(g).at(-1), ["step nx", "next | DECISION | “v1 or v2?”"]);
});

test("a slot with no data (Next) is not drawn; given the data, it is, with a tag for a plan item or an offer", async () => {
  const host = await hostWith();
  assert.equal(slotOf(drawn(host, session()).g, "next"), null);
  assert.deepEqual(slotText(drawn(host, session({next: {text: "your turn: read the result", from: "turnEnd"}})).g, "next"),
    ["Next", "your turn: read the result"]);
  assert.deepEqual(slotText(drawn(host, session({next: {text: "Write the fix", from: "plan"}})).g, "next"),
    ["Next", "plan", "Write the fix"]);
  assert.deepEqual(slotText(drawn(host, session({next: {text: "“Open a PR?”", from: "offer"}})).g, "next"),
    ["Next", "offer", "“Open a PR?”"]);
  assert.deepEqual(slotText(drawn(host, session({next: {text: "“Fixed 3 files.”", from: "result"}})).g, "next"),
    ["Next", "result", "“Fixed 3 files.”"]);
});

function trail(open = false, ...texts) {
  return {steps: (texts.length ? texts : ["read the tests", "wrote the fix", "ran the suite; green"])
    .map((text, i) => ({text, at: NOW - 600 + i})), open};
}
function trailOf(g) {
  const [t] = find(g, cls("trail"));
  return t ? find(t, cls("step")).map((r) => [r.attrs.class, find(r, (n) => n.tag === "text").map((n) => n.text).join(" | ")]) : null;
}

test("trail: the last steps, the newest highlighted, then a dotted Next; it takes the place of the slots", async () => {
  const host = await hostWith();
  const ended = session({state: "idle", trail: trail(), next: {text: "your turn: read the result", from: "turnEnd"}});
  const {g} = drawn(host, ended);
  assert.deepEqual(trailOf(g), [
    ["step", "read the tests"], ["step", "wrote the fix"], ["step cur pre-nx", "ran the suite; green"],
    ["step nx", "next | your turn: read the result"]]);
  assert.equal(slotOf(g, "now"), null);
  assert.equal(slotOf(g, "next"), null);
  assert.equal(find(g, cls("dot")).length, 4);
  const plain = drawn(host, session({state: "idle", trail: trail()})).g;
  assert.deepEqual(trailOf(plain).at(-1), ["step cur", "ran the suite; green"]);
});

test("trail: while a turn runs, Now is the current step after the last two", async () => {
  const host = await hostWith();
  const run = session({trail: trail(true), now: {text: "≈ editing backoff jitter", from: "activity"},
    next: {text: "Write the fix", from: "plan"}});
  const {g} = drawn(host, run);
  assert.deepEqual(trailOf(g), [
    ["step", "wrote the fix"], ["step", "ran the suite; green"], ["step cur pre-nx", "≈ editing backoff jitter"],
    ["step nx", "next | plan | Write the fix"]]);
  assert.ok(find(g, (n) => cls("tr-t")(n) && cls("inf")(n)).length === 1);
});

test("trail: a waiting session ends with its Needs line, and shows no Next", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session({trail: trail(), attention: "you", needs: {kind: "ask", text: "wants to run: rm -rf build"},
    next: {text: "x", from: "plan"}}));
  assert.deepEqual(trailOf(g), [
    ["step", "read the tests"], ["step", "wrote the fix"], ["step pre-nx", "ran the suite; green"],
    ["step ask", "ASK | wants to run: rm -rf build"]]);
});

test("trail: the Needs and Next words are 13 px at the default size, after a boxed tag", async () => {
  const host = await hostWith(), sc = 12.5 / 11;
  const at = (x) => {
    const L = host.measureNode(x, {width: 304 * sc, sc});
    return host.drawNode(x, {x: 0, y: 0, w: L.w, h: L.h}, {width: L.w, sc, measured: L});
  };
  const ask = at(session({trail: trail(), attention: "you", needs: {kind: "ask", text: "asks: v1 or v2?"}}));
  const next = at(session({state: "idle", trail: trail(), next: {text: "Write the fix", from: "plan"}}));
  for (const [g, row] of [[ask, "ask"], [next, "nx"]]) {
    const [r] = find(g, (n) => cls("step")(n) && cls(row)(n));
    for (const t of find(r, cls("tr-t"))) assert.ok(Math.abs(t.attrs["font-size"] - 13) < 0.1, row);
    assert.equal(find(r, (n) => cls("kt")(n)).length, 1, row);
  }
});

test("trail: off, or with no finished step, the card keeps its slots; each step makes it taller", async () => {
  const off = await hostWith({values: {trail: false}});
  const x = session({state: "idle", trail: trail(), next: {text: "your turn: read the result", from: "turnEnd"}});
  const g = drawn(off, x).g;
  assert.equal(trailOf(g), null);
  assert.deepEqual(slotText(g, "next"), ["Next", "your turn: read the result"]);
  const host = await hostWith();
  assert.equal(trailOf(drawn(host, session({trail: null})).g), null);
  assert.ok(drawn(host, x).L.h > drawn(off, x).L.h);
});

test("trail, lean: only the current step, then Next after an arrow", async () => {
  const host = await hostWith({values: {lean: true}});
  assert.deepEqual(trailOf(drawn(host, session({state: "idle", trail: trail(), next: {text: "read it", from: "turnEnd"}})).g),
    [["step cur pre-nx", "ran the suite; green"], ["step nx", "→ | read it"]]);
});

test("the footer adds the ticket and branch when the form has them", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session({name: "rt", ticket: "B-12", branch: "fx"}));
  assert.equal(foot(g), "billing-api · B-12 · fx · rt");
});

const chips = (g) => find(g, cls("plus-chip")).map((c) => find(c, (n) => n.tag === "text")[0].text);

test("+ last time you wrote: a chip with how long ago, on by default; none when you never wrote", async () => {
  const host = await hostWith();
  assert.deepEqual(chips(drawn(host, session({youWroteAt: NOW - 3 * 3600})).g), ["you wrote 3h ago"]);
  assert.deepEqual(chips(drawn(host, session({youWroteAt: NOW - 10})).g), ["you wrote just now"]);
  assert.deepEqual(chips(drawn(host, session({youWroteAt: null})).g), []);
  const off = await hostWith({values: {youWrote: false}});
  const plain = drawn(off, session({youWroteAt: NOW - 3 * 3600}));
  assert.deepEqual(chips(plain.g), []);
  assert.ok(plain.L.h < drawn(host, session({youWroteAt: NOW - 3 * 3600})).L.h);
});

test("the state bit has silent, the start of a spawned session and why a pulled one is shown", async () => {
  const host = await hostWith();
  assert.equal(stateBit(drawn(host, session({state: "idle", silent: true, start: "fork"})).g), "idle · 5m silent · fork");
  assert.equal(stateBit(drawn(host, session({state: "idle", start: "seeded"}), {pulled: "archived"}).g), "idle · 5m · seeded · archived");
});

test("lean: no Now label, the state only when unusual, the age only when old or waiting, the branch on hover", async () => {
  const host = await hostWith({values: {lean: true}});
  const run = drawn(host, session({branch: "feat/retry", name: "retry"})).g;
  assert.deepEqual(slotText(run, "now"), ["“all green”"]);
  assert.equal(stateBit(run), null);
  assert.equal(foot(run), "billing-api · retry");
  assert.equal(stateBit(drawn(host, session({state: "exited", liveness: "exited", lastActivityAt: NOW - 7200})).g), "exited · 2h");
  assert.equal(stateBit(drawn(host, session({state: "waiting on you", attention: "you"})).g), "5m");
  assert.deepEqual(slotText(drawn(host, session({next: {text: "Write the fix", from: "plan"}})).g, "next"), ["→", "plan", "Write the fix"]);
});

test("a card in the Lanes is the Constellation's card: lean keeps the state word there too", async () => {
  const host = await hostWith({values: {lean: true}});
  const old = session({state: "exited", liveness: "exited", lastActivityAt: NOW - 7200});
  assert.equal(stateBit(drawn(host, old, {view: "lanes"}).g), stateBit(drawn(host, old).g));
  assert.equal(stateBit(drawn(host, old, {view: "lanes"}).g), "exited · 2h");
  const full = await hostWith();
  assert.equal(stateBit(drawn(full, old, {view: "lanes"}).g), "exited · 2h");
});

test("the agent icon is always drawn, lean or not", async () => {
  const full = await hostWith();
  const icons = (host, x) => find(drawn(host, x).g, (n) => n.tag === "image").length;
  assert.equal(icons(full, session()), 1);
  const lean = await hostWith({values: {lean: true}});
  assert.equal(icons(lean, session()), 1);
  assert.equal(icons(lean, session({agent: "codex"})), 1);
});

test("each display flag is a setting with its default; a flag whose data is not built yet is hidden", () => {
  const flags = Object.fromEntries(MANIFEST.settings.map((d) => [d.key, [d.default ?? d.options[0][0], Boolean(d.hidden)]]));
  assert.deepEqual(flags, {
    titleOrder: ["line", false], trail: [true, false], fullText: [false, false], plan: [true, false], youWrote: [true, false], children: ["expanded", false],
    lean: [false, false], pr: [false, false], files: [false, false]});
});

const toned = (g) => find(g, cls("plus-chip")).map((c) => [c.attrs.class, find(c, (n) => n.tag === "text")[0].text]);

test("+ Plan progress: done of all and the current item; none without a plan; dimmed when out of date", async () => {
  const plan = (more) => ({done: 3, total: 7, current: "Write the fix", stale: false, ...more});
  const host = await hostWith({values: {youWrote: false}});
  const with_ = (p) => session({state: "idle", trail: trail(), plan: p});
  assert.deepEqual(toned(drawn(host, with_(plan())).g), [["plus-chip", "3/7 · Write the fix"]]);
  assert.deepEqual(toned(drawn(host, with_(plan({done: 7, current: null}))).g), [["plus-chip", "7/7"]]);
  assert.deepEqual(toned(drawn(host, with_(plan({stale: true}))).g), [["plus-chip stale", "3/7 · Write the fix"]]);
  assert.deepEqual(toned(drawn(host, with_(null)).g), []);
  assert.deepEqual(toned(drawn(host, with_(plan({done: 0, total: 0, current: null}))).g), []);
  const off = await hostWith({values: {youWrote: false, plan: false}});
  assert.deepEqual(toned(drawn(off, with_(plan())).g), []);
});

test("a plan item that is out of date is Next, dimmed", async () => {
  const host = await hostWith({values: {trail: false}});
  const g = drawn(host, session({next: {text: "Write the fix", from: "plan", stale: true}})).g;
  assert.ok(cls("stale")(slotOf(g, "next")));
  const on = await hostWith();
  const t = drawn(on, session({state: "idle", trail: trail(), next: {text: "Write the fix", from: "plan", stale: true}})).g;
  assert.ok(find(t, (n) => cls("nx")(n) && cls("stale")(n)).length === 1);
  assert.ok(!cls("stale")(slotOf(drawn(host, session({next: {text: "Write the fix", from: "plan"}})).g, "next")));
});

test("+ PR / CI: the PR of the branch and its CI state, only with the flag on and a PR", async () => {
  const pr = (more) => ({number: 431, state: "open", draft: false, ci: "pass", url: "https://x/431", ...more});
  const off = await hostWith();
  assert.deepEqual(toned(drawn(off, session({pr: pr()})).g), []);
  const host = await hostWith({values: {pr: true}});
  const one = (x) => toned(drawn(host, session(x)).g);
  assert.deepEqual(one({pr: pr()}), [["plus-chip pass", "PR 431 · CI ✓"]]);
  assert.deepEqual(one({pr: pr({ci: "fail"})}), [["plus-chip fail", "PR 431 · CI ✗"]]);
  assert.deepEqual(one({pr: pr({draft: true, ci: "run"})}), [["plus-chip run", "PR 431 draft · CI …"]]);
  assert.deepEqual(one({pr: pr({ci: null})}), [["plus-chip", "PR 431"]]);
  assert.deepEqual(one({pr: pr({state: "merged"})}), [["plus-chip merged", "PR 431 merged"]]);
  assert.deepEqual(one({pr: null}), []);
  const g = drawn(host, session({pr: pr()})).g;
  assert.ok(find(g, (n) => n.tag === "title" && n.text === "https://x/431").length);
});

test("+ Files touched: how many files the session changed and the last one, only with the flag on", async () => {
  const off = await hostWith();
  assert.deepEqual(toned(drawn(off, session({files: {count: 3, last: "retry.py"}})).g), []);
  const host = await hostWith({values: {files: true}});
  assert.deepEqual(toned(drawn(host, session({files: {count: 3, last: "retry.py"}})).g), [["plus-chip", "3 files · retry.py"]]);
  assert.deepEqual(toned(drawn(host, session({files: {count: 1, last: "a.md"}})).g), [["plus-chip", "1 file · a.md"]]);
  assert.deepEqual(toned(drawn(host, session({files: null})).g), []);
});

test("a + chip makes the node one row taller", async () => {
  const host = await hostWith({values: {files: true}});
  const bare = host.measureNode(session(), {width: 304, sc: 1}).h;
  assert.equal(host.measureNode(session({files: {count: 2, last: "a"}}), {width: 304, sc: 1}).h, bare + 15);
});

test("the halo and the ring are drawn when the page asks", async () => {
  const host = await hostWith();
  const plain = drawn(host, session()).g;
  assert.equal(find(plain, cls("halo")).length + find(plain, cls("ring")).length, 0);
  const lit = drawn(host, session(), {halo: "--halo-end:9000", picked: true}).g;
  assert.equal(find(lit, cls("halo"))[0].attrs.style, "--halo-end:9000");
  assert.equal(find(lit, cls("ring")).length, 1);
  assert.ok(cls("plate-picked")(lit));
});

test("a pick or a halo keeps the node's other parts in their places, so a redraw matches them", async () => {
  const host = await hostWith();
  const plain = drawn(host, session()).g;
  const lit = drawn(host, session(), {halo: "--halo-end:9000", picked: true}).g;
  const under = (g) => g.kids.findIndex(cls("under"));
  assert.equal(lit.kids.length, plain.kids.length);
  assert.equal(under(lit), under(plain));
  assert.equal(under(drawn(host, session(), {picked: true}).g), under(plain));
});

test("a status glow is a bloom behind the plate; under a halo it holds still", async () => {
  const host = await hostWith();
  assert.equal(find(drawn(host, session()).g, cls("bloom")).length, 0);
  const glow = {state: "offer", style: "--glow-c:var(--glow-offer)"};
  const lit = drawn(host, session(), {glow}).g;
  const [bloom] = find(lit, cls("bloom"));
  assert.match(bloom.attrs.style, /^--glow-c:var\(--glow-offer\)/);
  assert.equal(bloom.dataset.glow, "offer");
  assert.deepEqual(find(lit, (n) => cls("bloom")(n) || cls("plate")(n)).map((n) => n.attrs.class), ["bloom", "plate"]);
  assert.ok(!cls("held")(bloom));
  assert.ok(cls("held")(find(drawn(host, session(), {glow, halo: "--halo-end:9000"}).g, cls("bloom"))[0]));
  assert.ok(cls("held")(find(drawn(host, session(), {glow: {...glow, steady: true}}).g, cls("bloom"))[0]));
});

test("a halo on a node that glows runs in the glow's colour; on one that does not, in violet", async () => {
  const host = await hostWith();
  const glow = {state: "running", style: "--glow-c:var(--glow-running)"};
  const lit = find(drawn(host, session(), {glow, halo: "--halo-end:9000"}).g, cls("halo"))[0];
  assert.equal(lit.attrs.style, "--halo-end:9000;--halo-c:var(--glow-running)");
  const plain = find(drawn(host, session(), {halo: "--halo-end:9000"}).g, cls("halo"))[0];
  assert.equal(plain.attrs.style, "--halo-end:9000");
});

test("hage draws the bloom outside the drawer, so a wrap that draws its own node keeps it", async () => {
  const host = await hostWith({
    rows: [{id: "pill", name: "Pill", description: "p", status: "loaded", source: "local", version: 1,
      oldestVersion: 1, halves: ["page"], page: {file: "page.js", style: null}, needs: {"session-node": 1},
      settings: [], public: {methods: [], events: []}}],
    modules: {"/ext/pill/page.js": {default: (hage) => {
      hage.ext("session-node").slot("node").wrap(() => ({
        measure: () => ({w: 120, h: 24}), draw: (x, box, ctx) => ctx.svg("g", {class: "task-pill"})}));
    }}},
  });
  const glow = {state: "action", style: "--glow-c:var(--glow-action)"};
  const {g} = drawn(host, session(), {glow});
  const [bloom] = find(g, cls("bloom"));
  assert.equal(bloom.dataset.glow, "action");
  assert.deepEqual([bloom.attrs.width, bloom.attrs.height], [130, 34]);
});

test("an agent icon that does not load gives way to the agent's glyph", async () => {
  const host = await hostWith();
  const icon = find(drawn(host, session()).g, (n) => n.tag === "image")[0];
  assert.equal(icon.attrs.href, "/static/agents/claude.svg");
  icon.listeners.error();
  assert.deepEqual(icon.replacedBy.map((n) => n.tag), ["circle", "text"]);
  assert.equal(icon.replacedBy[1].text, "✳");
});

test("acceptance: another extension wraps the node and uses it only for some sessions, with no change to core", async () => {
  const host = await hostWith({
    rows: [{id: "projects", name: "Projects", description: "p", status: "loaded", source: "local", version: 1,
      oldestVersion: 1, halves: ["page"], page: {file: "page.js", style: null}, needs: {"session-node": 1},
      settings: [], public: {methods: [], events: []}}],
    modules: {"/ext/projects/page.js": {default: (hage) => {
      hage.ext("session-node").slot("node").wrap((prev) => ({
        measure: (x, ctx) => (x.taskId ? {w: 120, h: 24} : prev.measure(x, ctx)),
        draw: (x, box, ctx) => (x.taskId ? ctx.svg("g", {class: "task-pill"}) : prev.draw(x, box, ctx)),
      }));
      hage.session.badge("task", (x) => (x.taskId ? {text: x.taskId} : null));
    }}},
  });
  const pill = drawn(host, session({taskId: "t_1"}));
  assert.equal(pill.L.w, 120);
  assert.ok(cls("task-pill")(pill.g) && cls("leafg")(pill.g));
  assert.deepEqual(find(pill.g, cls("xbadge")).map((b) => find(b, (n) => n.tag === "text")[0].text), ["t_1"]);
  const full = drawn(host, session());
  assert.deepEqual(find(full.g, cls("ttl")).map((n) => n.text), ["fix tests"]);
});

test("a plain node, for a view that draws HTML, has the face and its glow, but no badges or edges", async () => {
  const host = await hostWith({
    rows: [{id: "marks", name: "Marks", description: "m", status: "loaded", source: "local", version: 1,
      oldestVersion: 1, halves: ["page"], page: {file: "page.js", style: null}, needs: {}, wants: [],
      settings: [], public: {methods: [], events: []}}],
    modules: {"/ext/marks/page.js": {default: (hage) => {
      hage.session.badge("b", () => ({text: "3 files"}));
      hage.session.edge("e", {measure: () => ({h: 20}), draw: (x, at, ctx) => ctx.svg("g", {class: "my-edge"})});
    }}},
  });
  const glow = {state: "offer", style: "--glow-c:var(--glow-offer)"};
  const full = drawn(host, session(), {glow});
  assert.equal(find(full.g, cls("xbadge")).length, 1);
  assert.equal(find(full.g, cls("my-edge")).length, 1);
  const L = host.measureNode(session(), {width: 304, sc: 1, plain: true});
  const g = host.drawNode(session(), {x: 0, y: 0, w: L.w, h: L.h}, {width: 304, sc: 1, measured: L, plain: true, glow});
  assert.ok(L.h < full.L.h);
  assert.equal(find(g, cls("xbadge")).length + find(g, cls("my-edge")).length, 0);
  assert.equal(find(g, cls("bloom")).length, 1);
});

test("a fault in the session node's drawer leaves the bare node, and the fault is session-node's", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session({line: 42}));
  assert.ok(cls("xbare")(g));
  const faults = host.status()[0].faults;
  assert.equal(faults.length, 1);
  assert.match(faults[0], /^session-node\.node measure: /);
});

test("an unseen result draws a quiet dot on the node; an ask or nothing draws none", async () => {
  const host = await hostWith();
  const dots = (x) => find(drawn(host, x).g, cls("unseen-dot"));
  const [dot] = dots(session({attention: "unseen"}));
  assert.equal(dot.tag, "circle");
  assert.match(find(dot, (n) => n.tag === "title")[0].text, /unseen result/);
  assert.equal(dots(session()).length, 0);
  assert.equal(dots(session({attention: "you"})).length, 0);
});

// ---------------------------------------------------------------- children (#571)

const kin = (g) => find(g, cls("kin")).map((n) => n.text);
const strip = (g) => find(g, cls("kids"))[0] || null;
const counts = (g) => find(strip(g), cls("kn")).map((n) => n.text);
const kidChips = (g) => find(strip(g), cls("kc")).map((n) => [n.attrs.class, find(n, (k) => k.tag === "text")[0].text]);

function family() {
  const parent = session({id: "p", line: "≈ refund flow rewrite", lineFrom: "subject"});
  return [parent,
    session({id: "k1", parentId: "p", start: "blank", line: "check the refund endpoint", liveness: "alive", createdAt: NOW - 800}),
    session({id: "k2", parentId: "p", start: "seeded", line: "review coverage", attention: "you", mark: "sig", waitsOnYou: true,
      needsYou: {kind: "ask", tier: 1}, liveness: "alive", createdAt: NOW - 700}),
    session({id: "k3", parentId: "p", start: "fork", line: "try the other schema", liveness: "exited", mark: "gone", createdAt: NOW - 600}),
    session({id: "g1", parentId: "k1", start: "blank", line: "grandchild", liveness: "exited", mark: "gone", createdAt: NOW - 500})];
}

test("a child drawn away from its parent says whose child it is, with the parent's intent; under its parent it does not", async () => {
  const rows = family(), host = await hostWith({sessions: rows});
  assert.deepEqual(kin(drawn(host, rows[1]).g), ["↳ child of ≈ refund flow rewrite"]);
  assert.deepEqual(kin(drawn(host, rows[3]).g), ["⑂ fork of ≈ refund flow rewrite"]);
  assert.deepEqual(kin(drawn(host, rows[1], {under: true}).g), []);
  assert.deepEqual(kin(drawn(host, rows[0]).g), []);
  const orphan = session({id: "o", parentId: "gone"});
  assert.deepEqual(kin(drawn(host, orphan).g), []);
  assert.ok(drawn(host, rows[1]).L.h > drawn(host, rows[1], {under: true}).L.h);
});

test("a parent's strip counts its children: needs you, running, done, and its forks", async () => {
  const rows = family(), host = await hostWith({sessions: rows});
  const {g} = drawn(host, rows[0]);
  assert.deepEqual(counts(g), ["▾ 3 children", "1 needs you", "1 running", "1 done", "⑂ 1 fork"]);
  assert.ok(cls("sig")(strip(g)));
  assert.deepEqual(kidChips(g), []);
  assert.equal(strip(drawn(host, rows[3]).g), null);
});

test("a child counts as needing you when a session under it does", async () => {
  const rows = family();
  rows[4] = session({...rows[4], attention: "you", mark: "sig", waitsOnYou: true, needsYou: {kind: "ask", tier: 1}});
  const host = await hostWith({sessions: rows});
  assert.deepEqual(counts(drawn(host, rows[0]).g).slice(0, 3), ["▾ 3 children", "2 needs you", "1 done"]);
});

test("a child needs you by the form's needsYou, not by a crimson plate", async () => {
  const rows = family();
  rows[2] = session({...rows[2], waitsOnYou: false, needsYou: null, attention: null});
  rows[4] = session({...rows[4], mark: "sig"});
  const host = await hostWith({sessions: rows});
  assert.deepEqual(counts(drawn(host, rows[0]).g).slice(0, 3), ["▾ 3 children", "2 running", "1 done"]);
});

test("collapsed: the strip has a chip per child, crimson for one that needs you", async () => {
  const rows = family(), host = await hostWith({sessions: rows, values: {children: "collapsed"}});
  const {g, L} = drawn(host, rows[0]);
  assert.equal(counts(g)[0], "▸ 3 children");
  assert.deepEqual(kidChips(g).map(([c]) => c), ["kc run", "kc you k-ask", "kc done"]);
  assert.equal(kidChips(g)[1][1], "review coverage");
  assert.ok(L.h > drawn(host, rows[0], {folded: false}).L.h);
  assert.deepEqual(kidChips(drawn(host, rows[0], {folded: false}).g), []);
});

test("a child with a red loose end needs you in its kind's colour; only an ask makes the strip crimson", async () => {
  const rows = family();
  rows[2] = session({...rows[2], waitsOnYou: false, attention: null, mark: "obs", needsYou: {kind: "decision", tier: 2}});
  const host = await hostWith({sessions: rows, values: {children: "collapsed"}});
  const {g} = drawn(host, rows[0]);
  assert.equal(counts(g)[1], "1 needs you");
  assert.ok(cls("k-decision")(find(strip(g), (n) => cls("kn")(n) && cls("you")(n))[0]));
  assert.ok(!cls("sig")(strip(g)));
  assert.deepEqual(kidChips(g).map(([c]) => c), ["kc run", "kc you k-decision", "kc done"]);
  const asks = family(), crimson = drawn(await hostWith({sessions: asks, values: {children: "collapsed"}}), asks[0]).g;
  assert.ok(cls("sig")(strip(crimson)));
  assert.ok(cls("k-ask")(find(strip(crimson), (n) => cls("kn")(n) && cls("you")(n))[0]));
});

test("a chip and a child-of line with no title to show use the session's name, so children with one folder differ", async () => {
  const p = session({id: "p", line: "~/src/billing-api", lineFrom: null, name: "lead"});
  const k = session({id: "k", parentId: "p", start: "blank", line: "~/src/billing-api", lineFrom: null, name: "probe"});
  const host = await hostWith({sessions: [p, k], values: {children: "collapsed"}});
  assert.deepEqual(kidChips(drawn(host, p).g).map(([, t]) => t), ["probe"]);
  assert.deepEqual(kin(drawn(host, k).g), ["↳ child of lead"]);
});

test("lean: the strip keeps the counts and only the chip of a child that needs you", async () => {
  const rows = family(), host = await hostWith({sessions: rows, values: {children: "collapsed", lean: true}});
  const {g} = drawn(host, rows[0]);
  assert.deepEqual(counts(g), ["▸ 3 children", "1 needs you", "1 running", "1 done"]);
  assert.deepEqual(kidChips(g).map(([c]) => c), ["kc you k-ask"]);
});

test("the agent icon's tooltip reads the session's model and effort, with no new line on the node", async () => {
  const host = await hostWith();
  const {L, g} = drawn(host, session({model: {model: "opus", effort: "high", mark: null, target: {}, label: "claude · opus · high"}}));
  assert.equal(L.h, drawn(host, session()).L.h);
  const icon = find(g, cls("agicon"))[0];
  assert.deepEqual(find(icon, (n) => n.tag === "title").map((n) => n.text), ["claude · opus · high"]);
  assert.equal(find(icon, (n) => n.tag === "image").length, 1);
});

test("with no model fact the icon's tooltip is the agent", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session());
  assert.deepEqual(find(find(g, cls("agicon"))[0], (n) => n.tag === "title").map((n) => n.text), ["claude"]);
});

const corner = (g, at) => find(g, (n) => cls("xcorner")(n) && n.dataset.corner === at)[0] || null;
const marksOf = (g, at) => (corner(g, at) ? find(find(corner(g, at), cls("xcol"))[0], cls("xmark")).map((m) => m.dataset.mark) : []);
const withLinks = (g) => {
  const link = (n) => n.kids.forEach((k) => { k.parentNode = n; link(k); });
  link(g);
  return g;
};
const cardText = (host, mark) => host.edgePart(find(mark, (n) => n.tag === "circle")[0]).card().map((n) => n.textContent).join(" | ");

test("a session with a loose end has the clear bead on its top-right corner; one without has none", async () => {
  const host = await hostWith();
  assert.deepEqual(marksOf(drawn(host, session({looseEnd: "decision"})).g, "top-right"), ["clear"]);
  assert.deepEqual(marksOf(drawn(host, session()).g, "top-right"), []);
});

test("the clear bead has a hover card, so a hover on it shows the card and not the panel preview", async () => {
  const x = session({looseEnd: "decision"});
  const host = await hostWith({sessions: [x]});
  const g = withLinks(drawn(host, x).g);
  const [bead] = find(corner(g, "top-right"), cls("xmark"));
  assert.match(cardText(host, bead), /Clear the loose end.*loose ends/);
});

test("a press on the clear bead scrubs it and asks the Assistant to dismiss the session's loose ends", async () => {
  const x = session({looseEnd: "decision"});
  const calls = [];
  const host = await hostWith({sessions: [x], rows: [{id: "assistant", name: "Assistant", description: "a", status: "loaded", source: "built-in", version: 1,
    oldestVersion: 1, halves: ["daemon"], page: null, needs: {}, settings: [], public: {methods: ["dismissSession"], events: []}}]});
  host.deps.rpc = async (method, params) => { calls.push([method, params]); return {}; };
  const g = withLinks(drawn(host, x).g);
  const [bead] = find(corner(g, "top-right"), cls("xmark"));
  assert.equal(host.edgePart(find(bead, (n) => n.tag === "circle")[0]).press({}), true);
  assert.ok(find(drawn(host, x).g, cls("clear-scrub"))[0].attrs.style.includes("clear-scrub"), "the next draw picks the scrub up where it is");
  await new Promise((r) => setTimeout(r, 320));
  assert.deepEqual(calls.filter(([m]) => /dismissSession/.test(m)).map(([, p]) => p), [{sessionId: "s_1"}]);
});

test("a child has the start mark first on the top-left corner, with its words and the parent's name on hover", async () => {
  const parent = session({id: "s_p", line: "migrate the store", lineFrom: "description"});
  const words = {fork: /fork/, seeded: /seeded/, blank: /blank/};
  for (const start of ["fork", "seeded", "blank"]) {
    const kid = session({id: "s_k", parentId: "s_p", start});
    const host = await hostWith({sessions: [parent, kid]});
    const g = withLinks(drawn(host, kid).g);
    const [mark] = find(corner(g, "top-left"), cls("xmark"));
    assert.equal(mark.dataset.mark, "start");
    assert.equal(find(mark, cls("xmark-icon")).length, 1);
    const said = cardText(host, mark);
    assert.match(said, words[start]);
    assert.match(said, /Parent: migrate the store/);
  }
});

test("the start mark takes the signal colour only for a child that waits on you, as the old badge did", async () => {
  const host = await hostWith();
  const sig = (x) => cls("sig")(find(corner(drawn(host, x).g, "top-left"), cls("xmark"))[0]);
  const kid = {id: "s_k", parentId: "s_p", start: "fork"};
  assert.equal(sig(session({...kid, attention: "you", mark: "sig", waitsOnYou: true})), true);
  assert.equal(sig(session({...kid, mark: "sig", unsentPrompt: true})), false, "a first prompt not sent is red on the plate, not on the mark");
  assert.equal(sig(session({...kid, mark: "sig", state: "turn cut by a daemon stop"})), false);
  assert.equal(sig(session(kid)), false);
});

test("a session that began on its own has no start mark, and neither has a plain node", async () => {
  const kid = session({id: "s_k", parentId: "s_p", start: "fork"});
  const host = await hostWith({sessions: [session({id: "s_p"}), kid]});
  assert.deepEqual(marksOf(drawn(host, session()).g, "top-left"), []);
  assert.deepEqual(marksOf(drawn(host, kid).g, "top-left"), ["start"]);
  assert.equal(corner(drawn(host, kid, {plain: true}).g, "top-left"), null);
});

test("a start mark of a child whose parent is not listed still says how it began", async () => {
  const kid = session({id: "s_k", parentId: "gone", start: "blank"});
  const host = await hostWith({sessions: [kid]});
  const g = withLinks(drawn(host, kid).g);
  assert.match(cardText(host, find(corner(g, "top-left"), cls("xmark"))[0]), /blank/);
});

test("the footer starts with the model, without its effort", async () => {
  const host = await hostWith();
  const {g} = drawn(host, session({model: {model: "opus", effort: "high", mark: null, target: {}, label: "claude · opus · high"}}));
  assert.match(foot(g), /^opus · /);
  assert.doesNotMatch(foot(g), /high/);
});

// Full ≈ text (#680): a model's lines are not cut; verbatim lines wrap to three lines at most.
const LONG = "a line long enough to need many lines on the card: it names the file, the test, the branch and the reason";
function longSession(more = {}) {
  return session({line: `${LONG}, and then the title runs on for a fourth line and a fifth`, state: "idle", attention: "you",
    needs: {kind: "ask", text: `${LONG} ${LONG}`}, plan: {done: 3, total: 5, current: LONG, stale: false},
    files: {count: 2, last: "app/src/hage/extensions/session-node/a-file-name-with-no-spaces-at-all-that-runs-past-the-card.js"},
    name: "a-session-name", ticket: "#680", branch: "feat/a-branch-with-a-long-name-that-does-not-fit-on-one-line",
    cwd: "/Users/<user>/src/a-repository-with-a-long-folder-name", ...more});
}
const allText = (g) => find(g, (n) => n.tag === "text").map((n) => n.text);
const chipLines = (g) => find(g, cls("plus-chip")).map((c) => find(c, (n) => n.tag === "text").map((n) => n.text));
const foots = (g) => find(g, cls("foot")).map((n) => n.text);

test("full text off: long lines are cut with an ellipsis, as before", async () => {
  const host = await hostWith({values: {files: true}});
  const {g} = drawn(host, longSession());
  assert.equal(find(g, cls("ttl")).length, 3);
  assert.equal(find(slotOf(g, "needs"), cls("slot-t")).length, 2);
  assert.ok(allText(g).some((t) => t.endsWith("…")));
  assert.equal(foots(g).length, 1);
  assert.ok(foots(g)[0].endsWith("…"));
  assert.ok(chipLines(g).every((c) => c.length === 1));
});

test("full ≈ text on: a model's lines show whole; the card grows", async () => {
  const off = await hostWith(), host = await hostWith({values: {fullText: true}});
  const long = `${LONG}, and then the title runs on for a fourth line and a fifth`;
  const x = session({line: long, lineFrom: "subject", ask: {text: `${LONG} ${LONG}`, from: "sessionAsk"},
    now: {text: `≈ ${LONG} ${LONG}`, from: "activity"}}), {L, g} = drawn(host, x);
  assert.ok(find(g, cls("ttl")).length > 3);
  assert.equal(find(g, cls("ttl")).map((n) => n.text).join(" "), x.line);
  assert.ok(find(g, cls("ttl2")).length > 3);
  const now = find(slotOf(g, "now"), cls("slot-t")).map((n) => n.text);
  assert.ok(now.length > 3);
  assert.equal(now.join(" "), x.now.text);
  assert.ok(!allText(g).some((t) => t.includes("…")), allText(g).filter((t) => t.includes("…")).join(" | "));
  assert.ok(L.h > drawn(off, x).L.h);
});

test("full ≈ text on: verbatim lines wrap to three lines at most, then …", async () => {
  const host = await hostWith({values: {files: true, fullText: true}});
  const x = longSession({now: {text: `“${LONG} ${LONG}”`, from: "quote"}, needs: null, attention: null,
    next: {text: `“${LONG} ${LONG}”`, from: "decision"}}), {g} = drawn(host, x);
  for (const key of ["now", "next", "plan"]) {
    const lines = find(slotOf(g, key), cls("slot-t")).map((n) => n.text);
    assert.ok(lines.length === 3 || (key === "plan" && lines.length > 1), `${key}: ${lines.length}`);
    if (key !== "plan") assert.ok(lines[2].endsWith("…"), lines[2]);
  }
  assert.equal(find(g, cls("ttl")).length, 3);
  assert.ok(find(g, cls("ttl"))[2].text.endsWith("…"));
  const needs = find(slotOf(drawn(host, longSession()).g, "needs"), cls("slot-t")).map((n) => n.text);
  assert.equal(needs.length, 3);
  assert.ok(needs[2].endsWith("…"));
  assert.ok(foots(g).length > 1 && foots(g).length <= 3);
});

test("full ≈ text on: + chips flow into rows, a chip wraps its own text to three lines, and nothing passes the edge", async () => {
  const host = await hostWith({values: {files: true, fullText: true, trail: true}});
  const x = longSession({trail: trail(), files: {count: 2, last: `${"a-long-file-name/".repeat(12)}x.js`}}), {g} = drawn(host, x);
  const room = 304 - 55.1 - 10, mono = 8.4 * 0.6;
  const rects = find(g, cls("plus-chip")).map((c) => find(c, (n) => n.tag === "rect")[0].attrs);
  for (const r of rects) assert.ok(r.x + r.width <= 55.1 + room + 0.01, `${r.x} + ${r.width}`);
  assert.ok(new Set(rects.map((r) => r.y)).size > 1);
  const [plan, files] = chipLines(g);
  assert.ok(plan.length > 1 && files.length === 3);
  assert.ok(files[2].endsWith("…"));
  for (const t of [...plan, ...files]) assert.ok(t.length * mono <= room - 10, t);
  const ffs = 8.8;
  for (const t of foots(g)) assert.ok(t.length * ffs * 0.6 <= room, t);
});

test("full ≈ text on: model trail steps wrap whole; the child-of line wraps to three lines", async () => {
  const host = await hostWith({values: {fullText: true}});
  const {g} = drawn(host, session({state: "idle", trail: trail(false, `${LONG} ${LONG}`), next: {text: LONG, from: "turnEnd"}}));
  const [step] = find(find(g, cls("trail"))[0], cls("step"));
  assert.ok(find(step, cls("tr-t")).length > 3);
  assert.ok(!find(step, cls("tr-t")).some((n) => n.text.includes("…")));
  const parent = session({id: "p", line: `${LONG} ${LONG}`});
  const kid = session({id: "k", parentId: "p", start: "blank", line: "child"});
  const fam = await hostWith({values: {fullText: true}, sessions: [parent, kid]});
  const lines = kin(drawn(fam, kid).g);
  assert.equal(lines.length, 3);
  assert.ok(lines[2].endsWith("…"));
});

test("trail off: + Plan progress is a Plan line under Next, not a chip; trail on: the chip", async () => {
  const plan = {done: 3, total: 5, current: "Write the fix", stale: false};
  const off = await hostWith({values: {trail: false, youWrote: false}});
  const {g} = drawn(off, session({state: "idle", trail: trail(), next: {text: "read it", from: "turnEnd"}, plan}));
  assert.deepEqual(toned(g), []);
  assert.deepEqual(slotText(g, "plan"), ["Plan", "3/5 · Write the fix"]);
  const keys = find(g, cls("slot")).map((n) => n.attrs.class.split(" ")[1]);
  assert.deepEqual(keys, ["now", "next", "plan"]);
  assert.ok(cls("stale")(slotOf(drawn(off, session({plan: {...plan, stale: true}})).g, "plan")));
  const none = await hostWith({values: {trail: false, youWrote: false, plan: false}});
  assert.equal(slotOf(drawn(none, session({plan})).g, "plan"), null);
  const on = await hostWith({values: {youWrote: false}});
  const t = drawn(on, session({state: "idle", trail: trail(), plan})).g;
  assert.deepEqual(toned(t), [["plus-chip", "3/5 · Write the fix"]]);
  assert.equal(slotOf(t, "plan"), null);
});
