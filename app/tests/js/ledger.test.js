"use strict";
// The built-in Ledger page half, through the real page host. The module keeps its folds per
// session across tests, so each test uses its own session ids.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/ledger/page.js");
const SUBAGENTS = path.join(__dirname, "../../src/hage/extensions/subagents/page.js");
const NOW = Date.now() / 1000;

// The fake keeps what hage.keep reads: a child list with parents, and isEqualNode over tag, attributes
// (not listeners), dataset, style, text and children.
const plain = (m) => Object.fromEntries(Object.entries(m).filter(([, v]) => typeof v !== "function"));
const sameMap = (a, b) => JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());
function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", on: {}, parentNode: null,
    style: {props: {}, setProperty(k, v) { this.props[k] = v; }},
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      remove: (...cs) => { node.attrs.class = (node.attrs.class || "").split(" ").filter((c) => !cs.includes(c)).join(" "); },
    },
    addEventListener: (ev, fn) => { node.on[ev] = fn; },
    get childNodes() { return node.kids; },
    remove: () => { if (node.parentNode) node.parentNode.kids = node.parentNode.kids.filter((k) => k !== node); node.parentNode = null; },
    insertBefore: (kid, ref) => {
      if (kid.parentNode) kid.remove();
      kid.parentNode = node;
      const at = ref ? node.kids.indexOf(ref) : -1;
      if (at < 0) node.kids.push(kid); else node.kids.splice(at, 0, kid);
    },
    append: (...ks) => {
      for (const k of ks.flat(Infinity)) {
        if (k === null || k === undefined || k === false) continue;
        if (typeof k === "object") node.insertBefore(k, null); else node.kids.push(k);
      }
    },
    replaceChildren: (...ks) => { for (const k of node.kids) if (typeof k === "object") k.parentNode = null; node.kids = []; node.append(...ks); },
    isEqualNode: (o) => Boolean(o) && o.tag === node.tag && sameMap(plain(node.attrs), plain(o.attrs)) && sameMap(node.dataset, o.dataset)
      && sameMap(node.style.props, o.style.props) && node.text === o.text && node.kids.length === o.kids.length
      && node.kids.every((k, i) => (typeof k === "string" ? k === o.kids[i] : k.isEqualNode(o.kids[i]))),
    querySelectorAll: () => [],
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
  if (typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  node.kids.forEach((k) => find(k, pred, out));
  return out;
};
const cls = (c) => (n) => (n.attrs.class || "").split(" ").includes(c);
const byTag = (t) => (n) => n.tag === t;
const settle = () => new Promise((r) => setTimeout(r, 0));

const form = (id, more = {}) => ({id, agent: "claude", line: `name ${id}`, said: `said ${id}`, lineFrom: "title", saidFrom: "quote",
  saidCut: false, lineHint: null, saidHint: null, state: "running", mark: "obs", silent: false, attention: null, liveness: "alive",
  lastActivityAt: NOW - 60, createdAt: 1, taskId: null, parentId: null, start: null, cwd: "/Users/<user>/src/hage", drives: true,
  terminal: null, description: null, taskAssignedBy: null, keptOut: false, standingGrant: false, subagents: [], turnStartedAt: null,
  ...more});

// A page with the Ledger loaded (and the built-in subagents when `subagents`): `state` is what
// core holds, and what the view did.
async function ledger(state = {}) {
  const s = {sessions: [], shown: null, tasks: [], picked: null, pickedTask: null, order: [], settings: {}, pulled: {},
    halo: {}, glow: {}, panelHere: false, taskPanelHere: false, columns: [], badges: [], calls: [], did: [], replies: [], subagents: false, ...state};
  const built = (id, name) => ({id, name, status: "loaded", source: "built-in", version: 1,
    oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}});
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.assign"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [built("ledger", "Ledger"), ...(s.subagents ? [built("subagents", "Subagents")] : []),
        {id: "cols", name: "Cols", status: "loaded", source: "local", version: 1, oldestVersion: 1,
          page: {file: "page.js", style: null}, needs: {}, settings: [], public: {}}]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/ledger/page.js" ? import(PAGE) : url === "/ext/subagents/page.js" ? import(SUBAGENTS)
      : {default: (hage) => {
        s.columns.forEach((c) => hage.ledger.column(c));
        s.badges.forEach((b) => hage.session.badge(b.key, b.fn, {press: b.press}));
        if (s.extRows) hage.session.rows("gen", s.extRows);
      }}),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => s.did.push(["redraw"]), reload: () => {}, warn: (w) => { throw new Error(w); }, later: () => {},
    core: {
      call: async (name, params) => {
        s.calls.push([name, params]);
        const r = s.replies.shift();
        if (r instanceof Error) throw r;
        return r;
      },
      sessions: () => s.sessions, shown: () => s.shown || s.sessions,
      tasks: () => s.tasks, setting: (key) => s.settings[key] ?? null,
      picked: () => s.picked, pick: (sid) => s.did.push(["pick", sid]),
      open: (sid, e, opts) => s.did.push(["open", sid, opts]),
      pulled: (sid) => s.pulled[sid] || null, halo: (sid) => s.halo[sid] || null,
      glow: (sid) => s.glow[sid] || null,
      node: (sid, opts) => (s.nodes ? h("svg", {class: "view-node", dataset: {sid, under: String(opts.under), folded: String(opts.folded),
        glow: String(opts.glow), plain: String(opts.plain), width: String(opts.width ?? "default")}}) : null),
      children: () => s.children || "expanded",
      panelHere: (at) => { if (!s.panelHere) return false; at.append(h("div", {class: "ctx ctx-inline"})); return true; },
      taskPanelHere: (at, taskId) => { if (s.taskPanelHere !== taskId) return false; at.append(h("div", {class: "ctx ctx-inline task"})); return true; },
      pickedTask: () => s.pickedTask, taskOrder: () => s.order, setTaskOrder: (keys) => s.did.push(["order", keys]),
      hold: (on) => s.did.push(["hold", on]), editTask: (t) => s.did.push(["edit", t]), newSession: (t) => s.did.push(["new", t]),
      agentIcon: (agent) => ({href: `/static/agents/${agent}.svg`, color: "#888", glyph: "●"}),
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  const draw = () => host.view("ledger.ledger");
  return {host, s, draw};
}
const sects = (root) => find(root, byTag("details"));
const rowsOf = (root) => find(root, byTag("tr")).filter((tr) => tr.dataset.session);
const flagsOf = (tr) => find(tr, cls("flag")).map((f) => f.textContent);

test("the Ledger is a view beside the Constellation, before the other views", async () => {
  const {host} = await ledger();
  assert.deepEqual(host.views(), [["ledger.ledger", "Ledger"]]);
});

test("no session in the window says so", async () => {
  const {draw} = await ledger();
  assert.equal(find(draw(), cls("empty"))[0].textContent, "No session in this window.");
});

test("a table per task: the order you dragged, then more sessions first, Unassigned last; waiting rows first", async () => {
  const tasks = [{id: "t_a", name: "alpha", description: "A", archived: false, colour: "var(--task-1)"},
    {id: "t_b", name: "beta", description: null, archived: false, colour: "var(--task-2)"},
    {id: "t_c", name: "gamma", description: null, archived: false, colour: "var(--task-3)"}];
  const sessions = [form("g1a", {taskId: "t_a"}), form("g1b", {taskId: "t_b"}), form("g1c", {taskId: "t_b", attention: "you", lastActivityAt: 1}),
    form("g1d", {taskId: "t_c"}), form("g1e")];
  const {draw} = await ledger({sessions, tasks, order: ["t_c"]});
  const root = draw();
  assert.deepEqual(sects(root).map((d) => d.dataset.key), ["t_c", "t_b", "t_a", "unassigned"]);
  assert.deepEqual(sects(root).map((d) => d.style.props["--hue"]), ["var(--task-3)", "var(--task-2)", "var(--task-1)", "var(--task-none)"]);
  assert.deepEqual(rowsOf(sects(root)[1]).map((tr) => tr.dataset.session), ["g1c", "g1b"]);
  assert.ok(cls("att")(rowsOf(sects(root)[1])[0]));
  const summary = find(sects(root)[2], byTag("summary"))[0];
  assert.equal(summary.dataset.task, "t_a");
  assert.match(summary.textContent, /alpha1 sessionsA/);
});

test("a row: its state, its flags, the badges and columns of extensions, the halo, and a press picks it", async () => {
  const sessions = [form("r1", {taskAssignedBy: "rule", taskId: "t_a", standingGrant: true, silent: true, lastActivityAt: NOW - 3 * 86400,
    mark: "sig", state: "waiting on you", attention: "you"}), form("r2", {keptOut: true, taskAssignedBy: "human"})];
  const tasks = [{id: "t_a", name: "alpha", description: null, archived: false, colour: "x"}];
  const {draw, s} = await ledger({sessions, tasks, picked: "r1", halo: {r1: "--halo-end:9000"},
    columns: [{key: "tok", title: "tokens", cell: (x) => `${x.id}-tok`}]});
  const root = draw();
  const [r1, r2] = rowsOf(root);
  assert.deepEqual(flagsOf(r1), ["by rule", "standing grant", "silent 3d"]);
  assert.deepEqual(flagsOf(r2), ["kept out"]);
  assert.ok(cls("picked")(r1) && cls("halo")(r1) && cls("att")(r1));
  assert.equal(r1.attrs.style, "--halo-end:9000");
  assert.ok(find(r1, cls("stale-age")).length);
  assert.equal(find(r1, (n) => n.tag === "td" && cls("xcol")(n))[0].textContent, "r1-tok");
  assert.deepEqual(find(find(root, byTag("thead"))[0], byTag("th")).map((th) => th.textContent),
    ["session", "agent", "state", "last wrote", "said", "working directory", "task", "tokens"]);
  r2.attrs.onclick({});
  assert.deepEqual(s.did.at(-1), ["pick", "r2"]);
});

test("a row's text cells hold their full text on hover: the session id, the state with its flags, the task, the directory", async () => {
  const tasks = [{id: "t_a", name: "billing exporter migration", description: null, archived: false, colour: "x"}];
  const sessions = [form("w1", {taskId: "t_a", taskAssignedBy: "rule", silent: true, lastActivityAt: NOW - 3 * 86400,
    state: "waiting on you", attention: "you", cwd: "/Users/<user>/src/billing/exporter"}), form("w2")];
  const [w1, w2] = rowsOf((await ledger({sessions, tasks})).draw());
  assert.equal(find(w1, cls("id"))[0].attrs.title, "w1");
  assert.equal(find(w1, cls("st"))[0].attrs.title, "waiting on you · by rule · silent 3d");
  assert.equal(find(w1, byTag("select"))[0].attrs.title, "billing exporter migration");
  assert.equal(find(w1, cls("cw"))[0].attrs.title, "/Users/<user>/src/billing/exporter");
  assert.equal(find(w2, byTag("select"))[0].attrs.title, "Unassigned");
});

test("a row with a status glow says its state, and its dot breathes with the halo's end", async () => {
  const sessions = [form("r1"), form("r2"), form("r3")];
  const glow = {r1: {state: "running", style: "--glow-c:var(--glow-running)"},
    r2: {state: "decision", style: "--glow-c:var(--glow-decision)", steady: true}};
  const {draw} = await ledger({sessions, glow, halo: {r2: "--halo-end:9000"}});
  const [r1, r2, r3] = rowsOf(draw());
  assert.equal(r1.dataset.glow, "running");
  assert.equal(r1.attrs.style, "--glow-c:var(--glow-running)");
  assert.equal(r1.dataset.glowSteady, undefined);
  assert.equal(r2.attrs.style, "--halo-end:9000;--glow-c:var(--glow-decision)");
  assert.equal(r2.dataset.glowSteady, "");
  assert.equal(r3.dataset.glow, undefined);
  assert.equal(r3.attrs.style, undefined);
});

test("a row shows the session's card G with no plate glow (its dot glows), where core draws one; else the name and said line", async () => {
  const {draw} = await ledger({sessions: [form("g1")], nodes: true, glow: {g1: {state: "decision", style: "--glow-c:x"}}});
  const [g1] = rowsOf(draw());
  const sd = find(g1, cls("sd"))[0];
  assert.deepEqual(find(sd, cls("view-node")).map((n) => [n.dataset.sid, n.dataset.glow]), [["g1", "false"]]);
  assert.equal(g1.dataset.glow, "decision");
  assert.equal(find(sd, cls("nm")).length, 0);
});

test("a name and said line: a Subject and an Activity are marked, a cut quote says so, a hint is the title", async () => {
  const sessions = [form("p1", {lineFrom: "subject", line: "≈ fixing", lineHint: "fixing\n\nnote", saidFrom: "activity", said: "≈ runs"}),
    form("p2", {lineFrom: null, line: "hage", saidFrom: "quote", saidCut: true})];
  const {draw} = await ledger({sessions});
  const [p1, p2] = rowsOf(draw());
  const nm1 = find(p1, cls("nm"))[0], nm2 = find(p2, cls("nm"))[0];
  assert.ok(cls("inf")(nm1) && !cls("fb")(nm1));
  assert.equal(nm1.attrs.title, "fixing\n\nnote");
  assert.ok(cls("inf")(find(p1, cls("qt"))[0]));
  assert.ok(cls("fb")(nm2));
  assert.equal(nm2.textContent, "");
  assert.equal(find(p2, cls("cut"))[0].textContent, " last words cut at 80 characters");
});

test("spawned sessions hang under their parent; a fold hides them and counts what waits under it", async () => {
  const sessions = [form("f1", {createdAt: 1}), form("f2", {parentId: "f1", start: "fork", createdAt: 2}),
    form("f3", {parentId: "f2", start: "seeded", createdAt: 3, attention: "you"})];
  const {draw, s} = await ledger({sessions});
  let rows = rowsOf(draw());
  assert.deepEqual(rows.map((tr) => [tr.dataset.session, find(tr, cls("indent"))[0].attrs.style]),
    [["f1", "--d:0"], ["f2", "--d:1"], ["f3", "--d:2"]]);
  assert.deepEqual(flagsOf(rows[1]), ["fork"]);
  const twist = find(rows[0], cls("twist"))[0];
  assert.equal(twist.attrs["aria-expanded"], "true");
  twist.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(s.did.at(-1), ["redraw"]);
  rows = rowsOf(draw());
  assert.deepEqual(rows.map((tr) => tr.dataset.session), ["f1"]);
  assert.deepEqual(flagsOf(rows[0]), ["1 spawned", "1 waits on you"]);
  assert.ok(cls("sig")(find(rows[0], cls("twist"))[0]));
});

test("card G in a row: under its parent or not, and folded or open, so its strip says the same as the row", async () => {
  const sessions = [form("c1", {createdAt: 1}), form("c2", {parentId: "c1", start: "blank", createdAt: 2, attention: "you"})];
  const {draw} = await ledger({sessions, nodes: true});
  const node = (tr) => find(tr, cls("view-node"))[0].dataset;
  let rows = rowsOf(draw());
  assert.deepEqual(rows.map((tr) => [node(tr).under, node(tr).folded]), [["false", "false"], ["true", "false"]]);
  find(rows[0], cls("twist"))[0].attrs.onclick({stopPropagation() {}});
  rows = rowsOf(draw());
  assert.deepEqual(rows.map((tr) => [tr.dataset.session, node(tr).folded]), [["c1", "true"]]);
  assert.deepEqual(flagsOf(rows[0]), [], "card G's strip counts the children, not a flag");
  find(rows[0], cls("twist"))[0].attrs.onclick({stopPropagation() {}});
});

test("Children collapsed: every parent row starts folded; its twist opens it", async () => {
  const sessions = [form("d1", {createdAt: 1}), form("d2", {parentId: "d1", start: "blank", createdAt: 2})];
  const {draw} = await ledger({sessions, nodes: true, children: "collapsed"});
  let rows = rowsOf(draw());
  assert.deepEqual(rows.map((tr) => tr.dataset.session), ["d1"]);
  find(rows[0], cls("twist"))[0].attrs.onclick({stopPropagation() {}});
  rows = rowsOf(draw());
  assert.deepEqual(rows.map((tr) => tr.dataset.session), ["d1", "d2"]);
  find(rows[0], cls("twist"))[0].attrs.onclick({stopPropagation() {}});
});

test("a session drawn only for one under it is dimmed and says why", async () => {
  const sessions = [form("d1"), form("d2", {parentId: "d1", start: "blank"})];
  const {draw} = await ledger({sessions, pulled: {d1: "archived"}});
  const [d1] = rowsOf(draw());
  assert.ok(cls("dimmed")(d1));
  assert.deepEqual(flagsOf(d1), ["archived"]);
});

test("anchored, the picked session's panel opens in a row under it, after its subagent rows", async () => {
  const sessions = [form("a1", {subagents: [{id: "x", state: "running", startedAt: NOW - 5}]}), form("a2")];
  const {draw} = await ledger({sessions, picked: "a1", panelHere: true, settings: {subagentsTree: "all", subagentNodes: "beads"},
    columns: [{key: "c", title: "c", cell: () => ""}], subagents: true});
  const trs = find(draw(), byTag("tr")).filter((tr) => !find(tr, byTag("th")).length);
  assert.deepEqual(trs.map((tr) => tr.dataset.session || tr.dataset.row || tr.attrs.class),
    ["a1", "x", "ctxrow", "a2"]);
  assert.equal(find(trs[2], byTag("td"))[0].attrs.colspan, "8");
});

test("each section gives its visible width to the panel's limit, and a section that leaves is not watched", async () => {
  const watchers = [];
  globalThis.ResizeObserver = class {
    constructor(cb) { this.cb = cb; this.on = new Set(); watchers.push(this); }
    observe(t) { this.on.add(t); }
    unobserve(t) { this.on.delete(t); }
    disconnect() { this.on.clear(); }
  };
  try {
    const tasks = [{id: "t_w", name: "wide", description: null, archived: false, colour: "x"}];
    const {s, draw} = await ledger({sessions: [form("w1", {taskId: "t_w"}), form("w2")], tasks});
    const [first, second] = sects(draw()), [ro] = watchers;
    assert.deepEqual([...ro.on], [first, second]);
    ro.cb([{target: first, contentRect: {width: 562}}]);
    assert.equal(first.style.props["--section-w"], "562px");
    s.sessions = [form("w2")];
    assert.deepEqual(sects(draw()), [second]);
    assert.deepEqual([...ro.on], [second]);
  } finally {
    delete globalThis.ResizeObserver;
  }
});

test("not anchored, no panel row", async () => {
  const {draw} = await ledger({sessions: [form("n1")], picked: "n1", panelHere: false});
  assert.equal(find(draw(), cls("ctxrow")).length, 0);
});

test("a spawned session's task is its root's; a root's picker files it and keeps the choice until the poll", async () => {
  const tasks = [{id: "t_a", name: "alpha", description: null, archived: false, colour: "x"},
    {id: "t_z", name: "zeta", description: null, archived: true, colour: "x"}];
  const sessions = [form("k1", {taskId: "t_a"}), form("k2", {parentId: "k1", start: "fork", taskId: "t_a"})];
  const {draw, s} = await ledger({sessions, tasks, replies: [{}]});
  let [k1, k2] = rowsOf(draw());
  assert.equal(find(k2, cls("follows"))[0].textContent, "alpha · its root's");
  const select = find(k1, byTag("select"))[0];
  assert.deepEqual(find(select, byTag("option")).map((o) => o.textContent), ["Unassigned", "alpha"]);
  select.attrs.onchange({target: {value: "", blur() {}}});
  await settle();
  assert.deepEqual(s.calls, [["session.assign", {sessionId: "k1", task: null}]]);
  [k1] = rowsOf(draw());
  assert.equal(find(k1, byTag("option")).find((o) => o.attrs.selected).textContent, "Unassigned");
});

const subRowsOf = (root) => find(root, cls("xrow"));

test("subagents: the rows under a session come from the subagents extension; with it off, none", async (t) => {
  t.mock.method(Date, "now", () => NOW * 1000);
  const at = NOW;
  const subs = [{id: "e1", type: "Explore", description: "probe", state: "running", startedAt: at - 10, lastStep: "Bash(ls)", background: true},
    {id: "e2", state: "failed", startedAt: at - 20, endedAt: at - 15, parentId: "e1"}];
  const settings = {subagentsTree: "all", subagentNodes: "beads"};
  const off = await ledger({sessions: [form("e0s", {subagents: subs})], settings});
  assert.equal(subRowsOf(off.draw()).length, 0);
  const {draw} = await ledger({sessions: [form("e1s", {subagents: subs})], settings, subagents: true,
    columns: [{key: "c", title: "c", cell: () => "x"}]});
  const rows = subRowsOf(draw());
  assert.deepEqual(rows.map((r) => [r.dataset.sid, r.dataset.row, find(r, cls("indent"))[0].attrs.style]),
    [["e1s", "e1", "--d:1"], ["e1s", "e2", "--d:2"]]);
  assert.ok(cls("ext-subagents")(rows[0]));
  const tds = find(rows[0], byTag("td"));
  assert.equal(tds.length, 8);
  assert.deepEqual(tds.map((td) => td.textContent), ["", "Explore", "runningsubagentbg", "10 s", "probeBash(ls)", "", "", ""]);
  assert.deepEqual(flagsOf(rows[0]), ["subagent", "bg"]);
  assert.match(rows[1].textContent, /failed.*ran 5 s.*e2—/);
});

test("subagents: Tab is a count row that opens the rows, and a press on one opens the panel at it", async () => {
  const subs = [{id: "s1", type: "Explore", description: "probe", state: "running", startedAt: NOW - 10, lastStep: "Bash(ls)"},
    {id: "s2", state: "done", startedAt: NOW - 20, endedAt: NOW - 15}];
  const {draw, s} = await ledger({sessions: [form("t1", {subagents: subs})], picked: "t1",
    settings: {subagentsTree: "all", subagentNodes: "tab"}, subagents: true});
  let subRows = subRowsOf(draw());
  assert.equal(subRows.length, 1);
  assert.match(subRows[0].textContent, /1 running · 1 done ▸/);
  assert.equal(subRows[0].attrs["aria-expanded"], "false");
  subRows[0].attrs.onclick({stopPropagation() {}});
  assert.deepEqual(s.did.at(-1), ["redraw"]);
  subRows = subRowsOf(draw());
  assert.equal(subRows[0].attrs["aria-expanded"], "true");
  assert.deepEqual(subRows.slice(1).map((r) => r.dataset.row), ["s1", "s2"]);
  assert.ok(!cls("xlit")(subRows[1]));
  assert.match(subRows[1].textContent, /probe/);
  // The press goes through the host: the panel opens on Activity, and the row it went to is lit.
  subRows[1].attrs.onclick({stopPropagation() {}});
  assert.deepEqual(s.did.at(-1), ["open", "t1", {tab: "activity"}]);
  subRows = subRowsOf(draw());
  assert.ok(cls("xlit")(subRows[1]) && !cls("xlit")(subRows[2]));
});

test("subagents: Rail folds after four with a +N more row that opens the rest", async () => {
  const subs = [1, 2, 3, 4, 5, 6].map((i) => ({id: `r${i}`, state: i === 1 ? "running" : "done", startedAt: NOW - 100 + i, endedAt: NOW - 50 + i}));
  const {draw} = await ledger({sessions: [form("rl1", {subagents: subs})], settings: {subagentsTree: "all", subagentNodes: "rail"}, subagents: true});
  let rows = subRowsOf(draw());
  assert.deepEqual(rows.map((r) => r.dataset.row), ["r1", "r6", "r5", "r4", "more"]);
  assert.match(rows[4].textContent, /\+2 more · 2 done ▾/);
  rows[4].attrs.onclick({stopPropagation() {}});
  rows = subRowsOf(draw());
  assert.deepEqual(rows.map((r) => r.dataset.row), ["r1", "r6", "r5", "r4", "r3", "r2", "more"]);
  assert.match(rows[6].textContent, /show four ▴/);
});

test("subagents: Off draws none; Running only the running ones", async () => {
  const subs = [{id: "o1", state: "running"}, {id: "o2", state: "done"}];
  const off = await ledger({sessions: [form("o1s", {subagents: subs})], settings: {subagentsTree: "off", subagentNodes: "beads"}, subagents: true});
  assert.equal(subRowsOf(off.draw()).length, 0);
  const running = await ledger({sessions: [form("o2s", {subagents: subs})], settings: {subagentsTree: "running", subagentNodes: "beads"}, subagents: true});
  assert.deepEqual(subRowsOf(running.draw()).map((r) => r.dataset.row), ["o1"]);
});

test("a task header edits the task and starts a session in it; the open task's panel goes under its header", async () => {
  const tasks = [{id: "t_h", name: "home", description: null, archived: false, colour: "x"}];
  const {draw, s} = await ledger({sessions: [form("h1", {taskId: "t_h"}), form("h2")], tasks, pickedTask: "t_h", taskPanelHere: "t_h"});
  const [home, loose] = sects(draw());
  assert.ok(cls("sect-picked")(home));
  assert.ok(cls("task")(home.kids[1]));
  const stop = {preventDefault() {}, stopPropagation() {}};
  const [edit, spawn] = find(home, byTag("button"));
  edit.attrs.onclick(stop);
  spawn.attrs.onclick(stop);
  assert.deepEqual(find(loose, byTag("button")).map((b) => b.textContent), ["new session"]);
  find(loose, byTag("button"))[0].attrs.onclick(stop);
  assert.deepEqual(s.did.slice(-3), [["edit", "t_h"], ["new", "t_h"], ["new", null]]);
});

test("a task dragged onto another holds the draw, and the drop gives core the new order", async () => {
  const tasks = [{id: "t_1", name: "one", description: null, archived: false, colour: "x"},
    {id: "t_2", name: "two", description: null, archived: false, colour: "x"}];
  const {draw, s} = await ledger({sessions: [form("m1", {taskId: "t_1"}), form("m2", {taskId: "t_1"}), form("m3", {taskId: "t_2"})], tasks});
  const [one, two] = sects(draw());
  const summary = find(two, byTag("summary"))[0];
  summary.attrs.ondragstart({dataTransfer: {setData() {}}});
  one.getBoundingClientRect = () => ({top: 0, height: 100});
  one.on.dragover({preventDefault() {}, clientY: 0});
  one.on.drop({preventDefault() {}});
  summary.attrs.ondragend();
  assert.deepEqual(s.did, [["hold", true], ["order", ["t_2", "t_1"]], ["hold", false]]);
});

test("an unseen result marks its row with an ink dot by the state; the row is not crimson", async () => {
  const sessions = [form("u1", {attention: "unseen", state: "idle"}), form("u2", {attention: "you"}), form("u3")];
  const {draw} = await ledger({sessions});
  const rows = Object.fromEntries(rowsOf(draw()).map((tr) => [tr.dataset.session, tr]));
  const [dot] = find(rows.u1, cls("unseen"));
  assert.match(dot.attrs.title, /unseen result/);
  assert.ok(!cls("att")(rows.u1));
  assert.equal(find(rows.u2, cls("unseen")).length + find(rows.u3, cls("unseen")).length, 0);
});

// A forgotten parent or a deleted task: the row keeps the label saved when it went (#331).
const GONE = {sessionId: "s_gone1234", name: "planner", description: "plans the sprint", agent: "claude", cwd: "/src/hage"};
const trsOf = (root) => find(root, byTag("tr")).filter((tr) => tr.dataset.session || cls("ghost")(tr));
const keyOf = (tr) => (tr.dataset.session ? [tr.dataset.session, find(tr, cls("indent"))[0].attrs.style] : ["ghost", find(tr, cls("nm"))[0].textContent]);

test("children of a forgotten parent hang under one ghost entry, which cannot be picked and has no key (#331)", async () => {
  const sessions = [form("z1", {lastActivityAt: NOW - 10}), form("z2", {parentId: "s_gone1234", missingParent: GONE, lastActivityAt: NOW - 20, createdAt: 2}),
    form("z3", {parentId: "s_gone1234", missingParent: GONE, lastActivityAt: NOW - 30, createdAt: 3}),
    form("z4", {parentId: "s_lost5678", missingParent: {sessionId: "s_lost5678"}, lastActivityAt: NOW - 40}),
    form("z5", {parentId: "z2", start: "fork", lastActivityAt: NOW - 50, createdAt: 5})];
  const root = (await ledger({sessions})).draw();
  const trs = trsOf(root);
  assert.deepEqual(trs.map(keyOf), [["z1", "--d:0"], ["ghost", "planner"], ["z2", "--d:1"], ["z5", "--d:2"], ["z3", "--d:1"],
    ["ghost", "lost5678"], ["z4", "--d:1"]]);
  const ghost = trs[1];
  assert.equal(ghost.dataset.key, undefined);
  assert.equal(ghost.attrs.onclick, undefined);
  assert.deepEqual(flagsOf(ghost), ["forgotten parent"]);
  assert.match(ghost.textContent, /gone1234.*claude.*planner.*plans the sprint.*~\/src\/hage|gone1234.*claude.*planner.*plans the sprint.*\/src\/hage/s);
  assert.equal(find(ghost, byTag("select")).length, 0, "no task picker on a ghost");
  assert.deepEqual(rowsOf(root).map((tr) => tr.dataset.session), ["z1", "z2", "z5", "z3", "z4"]);
});

test("a deleted task is a ghost flag in the task cell; the picker still files the row (#331)", async () => {
  const tasks = [{id: "t_a", name: "alpha", description: null, archived: false, colour: "x"}];
  const sessions = [form("m1", {missingTask: {taskId: "t_old", name: "old plan", description: null}})];
  const [m1] = rowsOf((await ledger({sessions, tasks})).draw());
  const tk = find(m1, cls("tk"))[0];
  assert.deepEqual(find(tk, cls("flag")).map((f) => [f.textContent, cls("ghost")(f)]), [["was in old plan · task deleted", true]]);
  const picker = find(tk, byTag("select"))[0];
  assert.deepEqual(find(picker, byTag("option")).map((o) => [o.text, Boolean(o.attrs.selected)]), [["Unassigned", true], ["alpha", false]]);
});

function memoryStorage(init = {}) {
  const m = new Map(Object.entries(init));
  return {getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), m};
}
const detailsMenu = (root) => find(root, (n) => n.tag === "select" && n.kids.some((o) => o.attrs.value === "plain"))[0];
const nodesOf = (root) => find(root, cls("view-node")).map((n) => n.dataset);

test("Card details: Plain is the default and a narrow card; Full draws the whole node; the choice is kept as hage.ledger.details", async () => {
  const store = memoryStorage();
  globalThis.localStorage = store;
  try {
    const {draw} = await ledger({sessions: [form("d1")], nodes: true});
    const root = draw();
    assert.equal(detailsMenu(root).kids.length, 2);
    assert.deepEqual(nodesOf(root).map((d) => [d.plain, d.glow]), [["true", "false"]]);
    assert.ok(Number(nodesOf(root)[0].width) < 345);
    detailsMenu(root).attrs.onchange({target: {value: "full"}});
    assert.equal(store.m.get("hage.ledger.details"), "full");
    assert.deepEqual(nodesOf(draw()).map((d) => [d.plain, d.glow, d.width]), [["false", "false", "default"]]);
  } finally { delete globalThis.localStorage; }
});

test("Card details: a stored value other than Full or Plain is ignored and Plain stays", async () => {
  globalThis.localStorage = memoryStorage({"hage.ledger.details": "wide"});
  try {
    const {draw} = await ledger({sessions: [form("d2")], nodes: true});
    assert.deepEqual(nodesOf(draw()).map((d) => d.plain), ["true"]);
  } finally { delete globalThis.localStorage; }
});

test("Card details: a stored Full is kept across a load", async () => {
  globalThis.localStorage = memoryStorage({"hage.ledger.details": "full"});
  try {
    const {draw} = await ledger({sessions: [form("d3")], nodes: true});
    assert.deepEqual(nodesOf(draw()).map((d) => d.plain), ["false"]);
  } finally { delete globalThis.localStorage; }
});

test("Card details: a Full row draws no badge or subagent row its node already draws; Plain draws both", async () => {
  const at = Date.now() / 1000;
  const subs = [{id: "f1", type: "Explore", description: "probe", state: "running", startedAt: at - 10}];
  const settings = {subagentsTree: "all", subagentNodes: "beads"};
  const run = async (details) => {
    globalThis.localStorage = memoryStorage({"hage.ledger.details": details});
    try {
      const {draw} = await ledger({sessions: [form("f0", {subagents: subs})], nodes: true, settings, subagents: true,
        badges: [{key: "mk", fn: () => ({text: "mk"})}]});
      const [row] = rowsOf(draw());
      return {badges: find(row, cls("xflag")).length, subRows: subRowsOf(draw()).length};
    } finally { delete globalThis.localStorage; }
  };
  assert.deepEqual(await run("plain"), {badges: 1, subRows: 1});
  assert.deepEqual(await run("full"), {badges: 0, subRows: 0});
});

test("a redraw keeps a row whose content did not change, and replaces the one that changed", async () => {
  const tasks = [{id: "t_k", name: "keep", description: null, archived: false, colour: "x"}];
  const {draw, s} = await ledger({sessions: [form("k1", {taskId: "t_k"}), form("k2", {taskId: "t_k"})], tasks});
  const [k1, k2] = rowsOf(draw());
  s.sessions = [form("k1", {taskId: "t_k"}), form("k2", {taskId: "t_k", state: "idle"})];
  const [again1, again2] = rowsOf(draw());
  assert.equal(again1, k1);
  assert.notEqual(again2, k2);
  assert.match(again2.textContent, /idle/);
});

test("a task's section, header and table stay the same element across a redraw, and a drag that spans one still drops", async () => {
  const tasks = [{id: "t_1", name: "one", description: null, archived: false, colour: "x"},
    {id: "t_2", name: "two", description: null, archived: false, colour: "x"}];
  const {draw, s} = await ledger({sessions: [form("m1", {taskId: "t_1"}), form("m2", {taskId: "t_1"}), form("m3", {taskId: "t_2"})], tasks});
  const [one, two] = sects(draw());
  const summary = find(two, byTag("summary"))[0];
  summary.attrs.ondragstart({dataTransfer: {setData() {}}});
  s.sessions = [...s.sessions, form("m4", {taskId: "t_2"})];
  const [one2, two2] = sects(draw());
  assert.equal(one2, one);
  assert.equal(two2, two);
  assert.equal(find(two2, byTag("summary"))[0], summary);
  one2.getBoundingClientRect = () => ({top: 0, height: 100});
  one2.on.dragover({preventDefault() {}, clientY: 0});
  one2.on.drop({preventDefault() {}});
  summary.attrs.ondragend();
  assert.deepEqual(s.did.filter((d) => d[0] === "order"), [["order", ["t_2", "t_1"]]]);
});

test("a kept twist reads the Children setting at the click, not the one it was drawn with", async () => {
  const sessions = [form("w1", {createdAt: 1}), form("w2", {parentId: "w1", start: "blank", createdAt: 2})];
  const {draw, s} = await ledger({sessions, nodes: true, children: "collapsed"});
  find(rowsOf(draw())[0], cls("twist"))[0].attrs.onclick({stopPropagation() {}});
  assert.deepEqual(rowsOf(draw()).map((tr) => tr.dataset.session), ["w1", "w2"]);
  const twist = find(rowsOf(draw())[0], cls("twist"))[0];
  s.children = "expanded";
  assert.equal(find(rowsOf(draw())[0], cls("twist"))[0], twist, "the row is kept, so its twist is the one clicked");
  twist.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(rowsOf(draw()).map((tr) => tr.dataset.session), ["w1"]);
});

test("a kept badge's press reads its session as it is at the press, not as it was drawn", async () => {
  const pressed = [];
  const badges = [{key: "mk", fn: () => ({text: "mk"}), press: (x) => pressed.push(x.terminal)}];
  const {draw, s} = await ledger({sessions: [form("b1", {terminal: "first"})], badges});
  const before = find(rowsOf(draw())[0], cls("xpress"))[0];
  s.sessions = [form("b1", {terminal: "second"})];
  const after = find(rowsOf(draw())[0], cls("xpress"))[0];
  assert.equal(after, before, "the badge is kept, so only its press can be stale");
  before.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(pressed, ["second"]);
});

test("a kept extension row presses with the press of the latest draw", async () => {
  const pressed = [];
  let gen = 1;
  const extRows = () => [{key: "row", title: "a row", press: ((g) => () => pressed.push(g))(gen)}];
  const {draw} = await ledger({sessions: [form("g1s")], extRows});
  const row = find(draw(), cls("xrow"))[0];
  gen = 2;
  assert.equal(find(draw(), cls("xrow"))[0], row, "the row is kept, so its listener is the one from the first draw");
  row.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(pressed, [2]);
});
