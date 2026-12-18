"use strict";
// The built-in Lanes page half: its pure arrangement, then the view through the real page host.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const PAGE = path.join(__dirname, "../../src/hage/extensions/lanes/page.js");
const NOW = Date.now() / 1000;

const form = (id, more = {}) => ({id, agent: "claude", line: `name ${id}`, said: `said ${id}`, lineFrom: "title", saidFrom: "quote",
  state: "running", mark: "obs", attention: null, liveness: "alive", turnRuns: true, lastActivityAt: NOW - 60, createdAt: 1, taskId: null,
  parentId: null, start: null, cwd: "/src/hage", needs: null, looseEnds: [], ...more});
const ended = {state: "exited", mark: "gone", liveness: "exited", turnRuns: false};
const idle = {state: "unknown", mark: "unk", liveness: "unknown", turnRuns: false};
const waits = {state: "waiting on you", mark: "sig", attention: "you", waitsOnYou: true, needsYou: {kind: "ask", tier: 1}};
// A red loose end (the Assistant's): in Needs you, on a normal plate.
const loose = (kind, tier) => ({...ended, needsYou: {kind, tier}, looseEnds: [kind]});

const keys = (ls) => ls.map((l) => l.key);
const roots = (g) => g.blocks.map((b) => b.root.id);

test("a session's kinds: an open ask, then the Assistant's loose ends by tier; else running, idle or done", async () => {
  const {kindsOf} = await import(PAGE);
  assert.deepEqual(kindsOf(form("a", waits)), ["ask"]);
  assert.deepEqual(kindsOf(form("a", {...waits, looseEnds: ["decision", "offer"]})), ["ask", "decision", "offer"]);
  assert.deepEqual(kindsOf(form("a", {...ended, looseEnds: ["result"]})), ["result"]);
  assert.deepEqual(kindsOf(form("a")), ["running"]);
  assert.deepEqual(kindsOf(form("a", {...idle, jobs: {count: 1}, realTurn: false})), ["running"]);
  assert.deepEqual(kindsOf(form("a", {turnRuns: false})), ["idle"]);
  assert.deepEqual(kindsOf(form("a", idle)), ["idle"]);
  assert.deepEqual(kindsOf(form("a", ended)), ["done"]);
  // A crimson plate that does not wait on you (a turn cut by a daemon stop) is done.
  assert.deepEqual(kindsOf(form("a", {...ended, mark: "sig"})), ["done"]);
});

test("the defaults: lanes by loose end, in columns, every kind, top kind only, one block a family, most urgent first, drag and collapse in this lane, a new group last, kind counts when collapsed, empty lanes hidden", async () => {
  const {CHOICES, defaults} = await import(PAGE);
  assert.deepEqual(CHOICES.map((c) => [c.key, c.label, c.values.map(([, word]) => word)]), [
    ["by", "Lanes by", ["Loose end", "Task"]],
    ["layout", "Layout", ["Columns", "Swimlanes", "Matrix"]],
    ["set", "Lane set", ["Every kind (9)", "Asks with decisions (7)", "Needs you (5)"]],
    ["multi", "Two kinds", ["Top kind only", "In each kind"]],
    ["families", "Families", ["One block", "Each session alone"]],
    ["order", "Group order", ["Most urgent first", "By name"]],
    ["scope", "Drag and collapse", ["This lane", "Every lane"]],
    ["newgrp", "New group", ["Goes last", "By urgency"]],
    ["fold", "Collapsed shows", ["Kind counts", "Count", "Names"]],
    ["empty", "Empty lanes", ["Hide", "Show"]],
    ["details", "Card details", ["Full", "Plain"]],
    ["wires", "Message wires", ["Show", "Hide"]],
  ]);
  assert.deepEqual(defaults(), {by: "kind", layout: "columns", set: "every", multi: "top", families: "together", order: "urgent",
    scope: "lane", newgrp: "last", fold: "chips", empty: "hide", details: "full", wires: "show"});
});

test("by loose end: a lane per kind in tier order, a group per task; an empty lane is hidden", async () => {
  const {arrange} = await import(PAGE);
  const tasks = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}];
  const rows = [form("ask", {...waits, taskId: "t_a"}), form("dec", {...ended, looseEnds: ["decision"]}),
    form("off", {...ended, looseEnds: ["offer"], taskId: "t_a"}), form("run", {taskId: "t_a"}), form("gone", ended)];
  const ls = arrange(rows, tasks);
  assert.deepEqual(ls.map((l) => [l.key, l.title, l.count]),
    [["ask", "Asks", 1], ["decide", "Decisions and approvals", 1], ["offer", "Offers", 1], ["run", "Running", 1], ["done", "Done", 1]]);
  assert.deepEqual(ls[0].groups.map((g) => [g.key, g.name]), [["t_a", "alpha"]]);
  assert.equal(ls[1].groups[0].name, "Unassigned");
  assert.equal(ls[0].colour, "var(--signal)");
  assert.equal(ls[1].colour, "var(--glow-hue-decision)");
});

test("empty lanes shown: every lane of the set, an empty one with 0", async () => {
  const {arrange} = await import(PAGE);
  const ls = arrange([form("run")], [], {empty: "show"});
  assert.deepEqual(keys(ls), ["ask", "decide", "fix", "act", "offer", "result", "run", "idle", "done"]);
  assert.deepEqual(ls.map((l) => l.count), [0, 0, 0, 0, 0, 0, 1, 0, 0]);
});

test("the lane sets: asks join decisions in 7; in 5 Needs you holds every red kind, and Idle and done share a lane", async () => {
  const {arrange} = await import(PAGE);
  const rows = [form("ask", waits), form("dec", {...ended, looseEnds: ["approval"]}), form("err", {...ended, looseEnds: ["error"]}),
    form("act", {...ended, looseEnds: ["action"]}), form("idl", idle), form("gone", ended)];
  const seven = arrange(rows, [], {set: "asks", empty: "show"});
  assert.deepEqual(seven.map((l) => [l.key, l.title, l.count]), [["decide", "Decisions and approvals", 2], ["fix", "Errors and actions", 2],
    ["offer", "Offers", 0], ["result", "Results to review", 0], ["run", "Running", 0], ["idle", "Idle", 1], ["done", "Done", 1]]);
  const five = arrange(rows, [], {set: "needs", empty: "show"});
  assert.deepEqual(five.map((l) => [l.key, l.title, l.count]), [["you", "Needs you", 4], ["offer", "Offers", 0],
    ["result", "Results to review", 0], ["run", "Running", 0], ["rest", "Idle and done", 2]]);
  assert.deepEqual(roots(five[0].groups[0]), ["ask", "dec", "err", "act"]);
});

test("in a lane, the most urgent first: by the Assistant's tier, then the most recent", async () => {
  const {arrange} = await import(PAGE);
  const rows = [
    form("act", {...ended, looseEnds: ["action"], lastActivityAt: NOW - 1}),
    form("err", {...ended, looseEnds: ["error"], lastActivityAt: NOW - 5}),
    form("dec", {...ended, looseEnds: ["decision"], lastActivityAt: NOW - 50}),
    form("ask", {...waits, lastActivityAt: NOW - 900}),
    form("dec2", {...ended, looseEnds: ["approval"], lastActivityAt: NOW - 10}),
  ];
  const [you] = arrange(rows, [], {set: "needs"});
  assert.deepEqual(roots(you.groups[0]), ["ask", "dec2", "dec", "err", "act"]);
});

test("two kinds: the top kind only, or a copy in each kind's lane that says where else it is", async () => {
  const {arrange} = await import(PAGE);
  const rows = [form("both", {...ended, looseEnds: ["decision", "offer"]})];
  assert.deepEqual(arrange(rows, []).map((l) => [l.key, l.groups[0].blocks[0].also]), [["decide", []]]);
  const each = arrange(rows, [], {multi: "each"});
  assert.deepEqual(each.map((l) => [l.key, roots(l.groups[0]), l.groups[0].blocks[0].also]),
    [["decide", ["both"], ["Offers"]], ["offer", ["both"], ["Decisions and approvals"]]]);
  // Two kinds in one lane make one copy.
  assert.equal(arrange([form("x", {...ended, looseEnds: ["decision", "approval"]})], [], {multi: "each"}).length, 1);
});

test("a family stays one block in the lane of its most urgent member", async () => {
  const {family} = await import(PAGE);
  const p = form("p", ended), k1 = form("k1", {...ended, parentId: "p"}), k2 = form("k2", {...idle, parentId: "p"});
  const g = form("g", {...waits, parentId: "k1"});
  const f = family([p, k1, k2, g], "p");
  assert.deepEqual(f.members.map(({x, depth}) => [x.id, depth]), [["p", 0], ["k1", 1], ["g", 2], ["k2", 1]]);
  assert.equal(f.urgent.id, "g");
  assert.equal(family([form("q", ended)], "q").urgent.id, "q");
});

test("among members of the same kind, the most recent is the urgent one; a parent that ties keeps it", async () => {
  const {family} = await import(PAGE);
  const p = form("p", {lastActivityAt: NOW - 600}), k = form("k", {parentId: "p", lastActivityAt: NOW - 5});
  assert.equal(family([p, k], "p").urgent.id, "k");
  const p2 = form("p2", {lastActivityAt: NOW - 5}), k2 = form("k2", {parentId: "p2", lastActivityAt: NOW - 5});
  assert.equal(family([p2, k2], "p2").urgent.id, "p2");
});

test("families: one block in its most urgent member's lane, or each session alone in its own lane", async () => {
  const {arrange} = await import(PAGE);
  const rows = [form("p", ended), form("k", {...waits, parentId: "p"})];
  const one = arrange(rows, []);
  assert.deepEqual(one.map((l) => [l.key, l.groups[0].blocks.map((b) => b.members.map((m) => [m.x.id, m.depth]))]),
    [["ask", [[["p", 0], ["k", 1]]]]]);
  const apart = arrange(rows, [], {families: "apart"});
  assert.deepEqual(apart.map((l) => [l.key, l.groups[0].blocks.map((b) => b.members.map((m) => [m.x.id, m.depth]))]),
    [["ask", [[["k", 0]]]], ["done", [[["p", 0]]]]]);
});

test("a spawned session follows its root's task", async () => {
  const {arrange} = await import(PAGE);
  const tasks = [{id: "t_b", name: "beta", colour: "var(--task-2)"}];
  const rows = [form("b1", {taskId: "t_b", ...ended}), form("bk", {parentId: "b1", ...waits})];
  assert.deepEqual(arrange(rows, tasks, {families: "apart"}).map((l) => l.groups.map((g) => g.key)), [["t_b"], ["t_b"]]);
});

test("group order: most urgent first, then the most recent; or by name; Unassigned last either way", async () => {
  const {arrange} = await import(PAGE);
  const tasks = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}, {id: "t_b", name: "beta", colour: "var(--task-2)"}];
  const rows = [form("u1", {lastActivityAt: NOW - 1}), form("a1", {taskId: "t_a", lastActivityAt: NOW - 300, cwd: "/src/web"}),
    form("a2", {taskId: "t_a", lastActivityAt: NOW - 100, cwd: "/src/hage"}), form("a3", {taskId: "t_a", ...ended, cwd: "/src/hage"}),
    form("b1", {taskId: "t_b", lastActivityAt: NOW - 50, cwd: "/src/beam"})];
  const [run] = arrange(rows, tasks);
  assert.deepEqual(run.groups.map((g) => [g.key, roots(g)]), [["t_b", ["b1"]], ["t_a", ["a2", "a1"]], ["unassigned", ["u1"]]]);
  assert.deepEqual(arrange(rows, tasks, {order: "name"})[0].groups.map((g) => g.key), ["t_a", "t_b", "unassigned"]);
  const alpha = run.groups[1];
  assert.deepEqual([alpha.name, alpha.repo, alpha.colour], ["alpha", "hage", "var(--task-1)"]);
  assert.equal(run.groups[2].repo, null);
});

test("by task: a lane per task, most urgent first and Unassigned last; a group per kind in the lane set's order", async () => {
  const {arrange} = await import(PAGE);
  const tasks = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}, {id: "t_b", name: "beta", colour: "var(--task-2)"}];
  const rows = [form("u1", waits), form("a1", {taskId: "t_a", cwd: "/src/hage"}), form("a2", {taskId: "t_a", ...ended, looseEnds: ["error"]}),
    form("a3", {taskId: "t_a", ...ended}), form("b1", {taskId: "t_b", ...ended, looseEnds: ["decision"], cwd: "/src/beam"})];
  const ls = arrange(rows, tasks, {by: "task"});
  assert.deepEqual(ls.map((l) => [l.key, l.title, l.repo, l.colour, l.count]),
    [["t_b", "beta", "beam", "var(--task-2)", 1], ["t_a", "alpha", "hage", "var(--task-1)", 3], ["unassigned", "Unassigned", null, "var(--task-none)", 1]]);
  assert.deepEqual(ls[1].groups.map((g) => [g.key, g.name, g.colour, roots(g)]),
    [["fix", "Errors and interruptions", "var(--glow-hue-error)", ["a2"]], ["run", "Running", "var(--glow-hue-running)", ["a1"]],
      ["done", "Done", "var(--ink-faint)", ["a3"]]]);
  // Group order does not apply: the groups keep the lane set's order.
  assert.deepEqual(arrange(rows, tasks, {by: "task", order: "name"})[1].groups.map((g) => g.key), ["fix", "run", "done"]);
});

// ---------------------------------------------------------------- dragged order and collapsed groups (#635)

const ABC = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}, {id: "t_b", name: "beta", colour: "var(--task-2)"},
  {id: "t_c", name: "gamma", colour: "var(--task-3)"}];
// Running: beta, alpha, Unassigned by urgency. Done: alpha, gamma.
const abc = () => [form("u1", {lastActivityAt: NOW - 900}), form("a1", {taskId: "t_a", lastActivityAt: NOW - 300}),
  form("b1", {taskId: "t_b", lastActivityAt: NOW - 50}), form("a2", {...ended, taskId: "t_a", lastActivityAt: NOW - 10}),
  form("c1", {...ended, taskId: "t_c", lastActivityAt: NOW - 20})];
const groupKeys = (ls) => Object.fromEntries(ls.map((l) => [l.key, l.groups.map((g) => g.key)]));

test("a dragged order wins over the group order, in its own lane only when the scope is This lane", async () => {
  const {arrange} = await import(PAGE);
  assert.deepEqual(groupKeys(arrange(abc(), ABC)), {run: ["t_b", "t_a", "unassigned"], done: ["t_a", "t_c"]});
  const dragged = {run: ["unassigned", "t_a", "t_b"], done: ["t_c", "t_a"]};
  assert.deepEqual(groupKeys(arrange(abc(), ABC, {groupOrder: {run: dragged.run}})), {run: ["unassigned", "t_a", "t_b"], done: ["t_a", "t_c"]});
  // Every lane: one order, under "*", for each lane; a key a lane does not hold is skipped.
  assert.deepEqual(groupKeys(arrange(abc(), ABC, {scope: "every", groupOrder: {"*": ["t_c", "t_a", "t_b", "unassigned"], run: ["unassigned"]}})),
    {run: ["t_a", "t_b", "unassigned"], done: ["t_c", "t_a"]});
});

test("a group that came after the drag goes last, or by urgency, among the dragged ones", async () => {
  const {arrange} = await import(PAGE);
  const groupOrder = {run: ["unassigned", "t_a"]};
  assert.deepEqual(arrange(abc(), ABC, {groupOrder})[0].groups.map((g) => g.key), ["unassigned", "t_a", "t_b"]);
  assert.deepEqual(arrange(abc(), ABC, {groupOrder, newgrp: "urgent"})[0].groups.map((g) => g.key), ["t_b", "unassigned", "t_a"]);
});

test("a collapsed group is marked, by its lane or in every lane; each group counts its sessions", async () => {
  const {arrange} = await import(PAGE);
  const shut = (ls) => ls.flatMap((l) => l.groups.filter((g) => g.collapsed).map((g) => `${l.key}|${g.key}`));
  assert.deepEqual(shut(arrange(abc(), ABC, {collapsed: ["run|t_a", "*|t_c"]})), ["run|t_a"]);
  assert.deepEqual(shut(arrange(abc(), ABC, {scope: "every", collapsed: ["run|t_a", "*|t_a"]})), ["run|t_a", "done|t_a"]);
  const fam = [form("p", {...ended, taskId: "t_a"}), form("k", {...ended, parentId: "p"}), form("q", {...ended, taskId: "t_a"})];
  assert.equal(arrange(fam, ABC)[0].groups[0].count, 3);
});

test("a collapsed group shows kind counts by tier, a count, or the names", async () => {
  const {arrange, collapsedShows} = await import(PAGE);
  const rows = [form("w", {...waits, taskId: "t_a", line: "Add a flag", createdAt: 1}), form("r1", {parentId: "w", line: "Run it", createdAt: 2}),
    form("r2", {parentId: "w", line: "Fix the failing retry test now", createdAt: 3})];
  const [g] = arrange(rows, ABC)[0].groups;
  assert.deepEqual(collapsedShows(g, "chips"),
    {chips: [["ask", 1, "var(--signal)"], ["running", 2, "var(--glow-hue-running)"]]});
  assert.deepEqual(collapsedShows(g, "count"), {text: "3 sessions"});
  assert.deepEqual(collapsedShows({blocks: [{members: [{x: form("o")}]}]}, "count"), {text: "1 session"});
  assert.deepEqual(collapsedShows(g, "names"), {text: "Add a flag · Run it · Fix the failing retry"});
});

// ---------------------------------------------------------------- the view, through the page host

const ExtHost = require("../../src/hage/web/static/ext-host.js");
const LEDGER = path.join(__dirname, "../../src/hage/extensions/ledger/page.js");

function el(tag, props = {}, kids = []) {
  const classes = new Set();
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", on: {}, style: {props: {}, setProperty(k, v) { this.props[k] = v; }},
    classList: {add: (...c) => c.forEach((x) => classes.add(x)), remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c)},
    // As the DOM's: each listener of an event runs.
    addEventListener: (ev, fn) => { const prev = node.on[ev]; node.on[ev] = prev ? (e) => { prev(e); fn(e); } : fn; },
    // As the DOM's: an array is not a node (the page's h flattens its kids, append does not).
    append: (...ks) => {
      if (ks.some(Array.isArray)) throw new Error("append takes nodes, not an array");
      for (const k of ks.filter((k) => k !== null && k !== undefined && k !== false)) {
        if (typeof k === "string") node.kids.push(k); else node.insertBefore(k, null);
      }
    },
    // As the DOM's: a null child would show as the text "null".
    replaceChildren: (...ks) => {
      if (ks.some((k) => k === null || k === undefined)) throw new Error("replaceChildren takes nodes, not null");
      for (const k of node.kids) k.parentNode = null;
      node.kids = []; node.append(...ks);
    },
    // The keep rule (keep.js) reads and places kids as the DOM does.
    get childNodes() { return node.kids; },
    parentNode: null,
    insertBefore: (kid, ref) => {
      if (kid.parentNode) kid.remove();
      const at = ref ? node.kids.indexOf(ref) : -1;
      kid.parentNode = node;
      if (at < 0) node.kids.push(kid); else node.kids.splice(at, 0, kid);
    },
    remove: () => {
      const up = node.parentNode;
      if (!up) return;
      up.kids = up.kids.filter((k) => k !== node);
      node.parentNode = null;
    },
    getAttribute: (k) => (k in node.attrs ? String(node.attrs[k]) : null),
    classNames: () => [...classes].sort(),
    isEqualNode: (other) => Boolean(other) && other.tag === node.tag && other.text === node.text
      && JSON.stringify([node.attrs, node.dataset, node.classNames()]) === JSON.stringify([other.attrs, other.dataset, other.classNames()])
      && node.kids.length === other.kids.length && node.kids.every((k, i) => k.isEqualNode(other.kids[i])),
    get textContent() { return node.text + node.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); },
  };
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.text = String(v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node.on[k.slice(2)] = v;
    else node.attrs[k] = v;
  }
  node.append(...kids.flat(Infinity));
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

// The artifacts task badge as that extension gives it; `s.art` maps a task id to its `{kept, new}`.
const artifactsBadge = (s) => (hage) => hage.task.badge("found", (t) => {
  const c = s.art[t.id];
  return c ? {text: `${c.kept}/${c.new}`, tone: c.new ? "info" : "quiet", title: `artifacts of ${t.id}`, data: c} : null;
}, {press: (t) => s.did.push(["artifacts", t.id])});

async function lanes(state = {}) {
  const s = {sessions: [], tasks: [], picked: null, nodes: true, panelHere: false, pulled: {}, room: {}, did: [], ledger: false, ...state};
  const built = (id) => ({id, name: id, status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
    page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}});
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.assign"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [built("lanes"), ...(s.ledger ? [built("ledger")] : []), ...(s.art ? [built("artifacts")] : []),
          ...(s.wires ? [built("msgs")] : [])]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/artifacts/page.js" ? {default: artifactsBadge(s)}
      : url === "/ext/msgs/page.js" ? {default: (hage) => hage.constellation.wires("pairs", () => s.wires)}
      : import(url === "/ext/lanes/page.js" ? PAGE : LEDGER)),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => s.did.push(["redraw"]), reload: () => {}, warn: (w) => { throw new Error(w); }, later: () => {},
    core: {
      call: async (name, params) => { s.did.push(["call", name, params]); if (s.fail) throw new Error(s.fail); return null; },
      sessions: () => s.sessions, shown: () => s.sessions, tasks: () => s.tasks, setting: () => null,
      picked: () => s.picked, pick: (sid) => s.did.push(["pick", sid]),
      pulled: (sid) => s.pulled[sid] || null, halo: () => null, glow: () => null,
      hold: (on) => s.did.push(["hold", on]),
      editTask: (t) => s.did.push(["edit", t]), newSession: (t) => s.did.push(["new", t]),
      node: (sid, opts) => (s.nodes ? h("svg", {class: "view-node", height: 100 + (s.room[sid] || 0),
        dataset: {sid, under: opts?.under ? "yes" : "no", view: opts?.view, plain: String(opts?.plain), plateH: "100"}}) : null),
      children: () => s.children || "expanded",
      panelHere: (at) => { if (!s.panelHere) return false; at.append(h("div", {class: "ctx ctx-inline"})); return true; },
      agentIcon: (agent) => ({href: `/static/agents/${agent}.svg`, color: "#888", glyph: "●"}),
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  return {host, s, draw: () => host.view("lanes.lanes")};
}
const laneEls = (root) => find(root, (n) => n.tag === "section");
const cardsOf = (root) => find(root, cls("lcard"));

test("the arrangements are Constellation, Lanes, Ledger: Lanes comes before the Ledger", async () => {
  const {host} = await lanes({ledger: true});
  assert.deepEqual(host.views(), [["lanes.lanes", "Lanes"], ["ledger.ledger", "Ledger"]]);
});

test("no session in the window says so", async () => {
  const {draw} = await lanes();
  const root = draw();
  assert.equal(find(root, cls("empty"))[0].textContent, "No session in this window.");
  assert.equal(laneEls(root).length, 0);
  assert.equal(find(root, cls("lanebar")).length, 1, "the toolbar stays, so a choice can be undone");
});

test("a lane per kind with its colour and its count; a group per task with its repo dot, name and repo; each card is card G", async () => {
  const tasks = [{id: "t_a", name: "alpha", description: null, archived: false, colour: "var(--task-1)"}];
  const sessions = [form("v1", {taskId: "t_a"}), form("v2", {...waits}), form("v3", {...ended, taskId: "t_a"})];
  const {draw} = await lanes({sessions, tasks});
  const root = draw();
  assert.deepEqual(laneEls(root).map((l) => [l.dataset.lane, find(l, (n) => n.tag === "h2")[0].textContent, find(l, cls("cnt"))[0].textContent]),
    [["ask", "Asks", "1"], ["run", "Running", "1"], ["done", "Done", "1"]]);
  assert.equal(find(laneEls(root)[0], cls("lhd"))[0].style.props["--lc"], "var(--signal)");
  const grp = find(laneEls(root)[1], cls("tgrp"))[0];
  assert.equal(grp.dataset.task, "t_a");
  assert.equal(grp.style.props["--hue"], "var(--task-1)");
  assert.equal(find(grp, (n) => n.tag === "h3")[0].textContent, "⋮⋮▾alpha· hage1");
  assert.equal(find(grp, cls("rd"))[0].attrs.style, "background:var(--task-1)");
  const unassigned = find(laneEls(root)[0], (n) => n.tag === "h3")[0];
  assert.equal(unassigned.textContent, "⋮⋮▾Unassigned1");
  assert.equal(find(unassigned, cls("rd"))[0].attrs.style, "background:var(--task-none)");
  assert.deepEqual(cardsOf(root).map((c) => find(c, cls("view-node"))[0].dataset.sid), ["v2", "v1", "v3"]);
});

test("each lane says in one line what it holds, under its title", async () => {
  const sessions = [form("r1"), form("i1", idle), form("d1", ended)];
  const root = (await lanes({sessions})).draw();
  assert.deepEqual(laneEls(root).map((l) => find(l, (n) => n.tag === "p" && cls("says")(n))[0]?.textContent),
    ["A turn runs. Nothing to do.", "No turn runs: open and waiting for a prompt, or not seen running.", "Ended."]);
});

test("a task group with no repo still has its task's dot", async () => {
  const tasks = [{id: "t_a", name: "alpha", description: null, archived: false, colour: "var(--task-1)"}];
  const root = (await lanes({sessions: [form("v1", {taskId: "t_a", cwd: null})], tasks})).draw();
  const head = find(root, (n) => n.tag === "h3")[0];
  assert.equal(head.textContent, "⋮⋮▾alpha1");
  assert.equal(find(head, cls("rd"))[0].attrs.style, "background:var(--task-1)");
});

test("a family is one block in its most urgent member's lane; a line says which child, and that child has an outline", async () => {
  const sessions = [form("f1", ended), form("f2", {...waits, parentId: "f1", line: "review the coverage of the fleet"})];
  const {draw} = await lanes({sessions});
  const you = laneEls(draw())[0];
  const fam = find(you, cls("fam"))[0];
  assert.deepEqual(cardsOf(fam).map((c) => c.dataset.session), ["f1", "f2"]);
  assert.equal(find(fam, cls("famwhy"))[0].textContent, "in this lane for its child ↓ review the coverage of the…");
  assert.equal(find(fam, cls("famwhy"))[0].attrs.style, "color:var(--signal)", "in the colour of the child's kind");
  assert.ok(cls("urg")(cardsOf(fam)[1]) && cls("kid")(cardsOf(fam)[1]) && cls("att")(cardsOf(fam)[1]));
  assert.ok(!cls("urg")(cardsOf(fam)[0]));
});

test("a sibling after a grandchild has a branch under the parent", async () => {
  const sessions = [form("p"), form("a", {parentId: "p", createdAt: 1}),
    form("b", {parentId: "p", createdAt: 2}), form("g", {parentId: "a"})];
  const {draw} = await lanes({sessions});
  const root = draw();
  const cards = new Map(cardsOf(root).map((card) => [card.dataset.session, card]));
  const branch = (id) => cards.get(id).parentNode;
  const children = (id) => branch(id).kids.slice(1).map((node) => node.kids[0].dataset.session);
  assert.ok(cls("lbranch")(branch("p")));
  assert.deepEqual(children("p"), ["a", "b"]);
  assert.deepEqual(children("a"), ["g"]);
  assert.deepEqual(children("b"), []);
  assert.deepEqual(children("g"), []);
});

test("the family lines get each plate's height and the parent's strip room under its plate", async () => {
  const sessions = [form("p"), form("a", {parentId: "p", createdAt: 1}), form("b", {parentId: "p", createdAt: 2}), form("g", {parentId: "a"})];
  const {draw} = await lanes({sessions, room: {p: 24}});
  const cards = new Map(cardsOf(draw()).map((card) => [card.dataset.session, card]));
  const upRoom = (id) => cards.get(id).parentNode.style.props["--up-room"];
  assert.deepEqual(["p", "a", "b", "g"].map((id) => cards.get(id).style.props["--plate-h"]), ["100px", "100px", "100px", "100px"]);
  assert.deepEqual(["p", "a", "b", "g"].map(upRoom), [undefined, "24px", "24px", "0px"]);
  const css = require("node:fs").readFileSync(path.join(__dirname, "../../src/hage/extensions/lanes/page.css"), "utf8");
  for (const v of ["--plate-h", "--up-room"]) assert.match(css, new RegExp(`var\\(${v}\\)`), `page.css draws the lines from ${v}`);
});

test("a text card, with no node to draw, is its own plate: no plate height, no strip room", async () => {
  const {draw} = await lanes({sessions: [form("p"), form("k", {parentId: "p"})], nodes: false});
  const [p, k] = cardsOf(draw());
  assert.deepEqual([p, k].map((c) => c.style.props["--plate-h"]), [undefined, undefined]);
  assert.equal(k.parentNode.style.props["--up-room"], undefined);
});

test("a family whose root is its most urgent member has no such line", async () => {
  const {draw} = await lanes({sessions: [form("r1"), form("r2", {...ended, parentId: "r1"})]});
  assert.equal(find(draw(), cls("famwhy")).length, 0);
});

test("a press on a card picks it; a pulled card is dimmed and says why", async () => {
  const {draw, s} = await lanes({sessions: [form("p1"), form("p2")], picked: "p2", pulled: {p1: "outside the window"}});
  const root = draw();
  const [c1, c2] = cardsOf(root);
  c1.on.click({});
  assert.deepEqual(s.did.at(-1), ["pick", "p1"]);
  assert.ok(cls("picked")(c2) && cls("dimmed")(c1));
  assert.equal(c1.attrs.title, "outside the window");
  assert.equal(find(root, cls("ctx-inline")).length, 0);
});

test("only an ask's card is marked crimson (att); a loose end's card is marked with its kind", async () => {
  const sessions = [form("p", ended), form("a", {...waits, parentId: "p"}), form("d", {...loose("decision", 2), parentId: "p"})];
  const {draw} = await lanes({sessions});
  const mark = (c) => [c.dataset.session, cls("att")(c), c.attrs.class.match(/\bk-\w+/)?.[0] ?? null];
  assert.deepEqual(cardsOf(draw()).map(mark), [["p", false, null], ["a", true, null], ["d", false, "k-decision"]]);
});

test("Lanes has no control to clear a loose end: a card is only card G", async () => {
  const {draw} = await lanes({sessions: [form("d", loose("decision", 2))]});
  assert.equal(laneEls(draw()).flatMap((l) => find(l, (n) => n.tag === "button" && !cls("chev")(n) && !cls("lfold")(n))).length, 0);
});

test("with no card G (session-node off), a card shows the name and the said line", async () => {
  const {draw} = await lanes({sessions: [form("n1")], nodes: false});
  assert.equal(cardsOf(draw())[0].textContent, "name n1said n1");
});

// ---------------------------------------------------------------- children collapsed (#571)

test("collapsed: a family is its root alone, in the root's lane", async () => {
  const {family} = await import(PAGE);
  const p = form("p", ended), k = form("k", {...waits, parentId: "p"});
  const f = family([p, k], "p", {folded: true});
  assert.deepEqual(f.members.map(({x}) => x.id), ["p"]);
  assert.equal(f.urgent.id, "p");
});

test("collapsed: a child that needs you gets its own block in its kind's lane, in its root's task; the others fold away", async () => {
  const {arrange} = await import(PAGE);
  const tasks = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}];
  const rows = [form("p", {...ended, taskId: "t_a"}), form("k1", {...waits, parentId: "p"}), form("k2", {parentId: "p"}),
    form("g", {...waits, parentId: "k2"})];
  const ls = arrange(rows, tasks, {folded: true});
  assert.deepEqual(ls.map((l) => [l.key, l.groups.map((g) => [g.key, g.blocks.map((b) => b.members.map((m) => m.x.id))])]),
    [["ask", [["t_a", [["k1"], ["g"]]]]], ["done", [["t_a", [["p"]]]]]]);
});

test("each card is card G, drawn for the Lanes view", async () => {
  const {draw} = await lanes({sessions: [form("n1")]});
  assert.deepEqual(find(draw(), cls("view-node")).map((n) => n.dataset.view), ["lanes"]);
});

test("Card details: Full draws the whole node (plain false); Plain draws today's face; the choice is kept as hage.lanes.details", async () => {
  const store = memoryStorage();
  globalThis.localStorage = store;
  try {
    const {draw} = await lanes({sessions: [form("n1")]});
    const root = draw();
    assert.deepEqual(find(root, cls("view-node")).map((n) => n.dataset.plain), ["false"]);
    const menu = find(root, (n) => n.tag === "select" && n.kids.some((o) => o.attrs.value === "plain"))[0];
    menu.on.change({target: {value: "plain"}});
    assert.equal(store.m.get("hage.lanes.details"), "plain");
    assert.deepEqual(find(draw(), cls("view-node")).map((n) => n.dataset.plain), ["true"]);
  } finally { delete globalThis.localStorage; }
});

test("the setting folds the view: a card under its parent is drawn as such; a child alone is not", async () => {
  const sessions = [form("p", ended), form("k", {...waits, parentId: "p"})];
  const under = (c) => [c.dataset.session, find(c, cls("view-node"))[0].dataset.under];
  const open = await lanes({sessions});
  assert.deepEqual(cardsOf(open.draw()).map(under), [["p", "no"], ["k", "yes"]]);
  const shut = await lanes({sessions, children: "collapsed"});
  assert.deepEqual(laneEls(shut.draw()).map((l) => cardsOf(l).map(under)), [[["k", "no"]], [["p", "no"]]]);
});

test("a lane card does not wear core's .card (the fixed, z-index 80 hover card), and an extension view is its own stacking context", async () => {
  const {draw} = await lanes({sessions: [form("a", ended)]});
  const card = cardsOf(draw())[0];
  assert.ok(!cls("card")(card));
  const ext = require("node:fs").readFileSync(path.join(__dirname, "../../src/hage/extensions/lanes/page.css"), "utf8");
  assert.doesNotMatch(ext.replace(/\/\*[\s\S]*?\*\//g, ""), /\.card\b/);
  const core = require("node:fs").readFileSync(path.join(__dirname, "../../src/hage/web/static/style.css"), "utf8");
  assert.match(core, /\.xview\{[^}]*position:relative;[^}]*z-index:0/);
});

// ---------------------------------------------------------------- the Lanes toolbar (#634)

function memoryStorage(init = {}) {
  const m = new Map(Object.entries(init));
  return {getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), m};
}
const bar = (root) => find(root, cls("lanebar"))[0];
const control = (root, key) => find(bar(root), (n) => n.dataset.choice === key)[0];
const segOn = (root, key) => find(control(root, key), cls("on")).map((b) => b.dataset.value);
const selectOf = (root, key) => find(control(root, key), (n) => n.tag === "select")[0];
const chosen = (root, key) => find(selectOf(root, key), (n) => n.tag === "option" && n.attrs.selected).map((o) => o.attrs.value)[0];

test("the toolbar: Lanes by and Layout as switches, the rest as menus, each on its default", async () => {
  globalThis.localStorage = memoryStorage();
  try {
    const {draw} = await lanes({sessions: [form("a")]});
    const root = draw();
    assert.equal(root.kids[0], bar(root), "the toolbar comes first, above the lanes");
    assert.deepEqual(find(bar(root), cls("lb")).map((n) => n.textContent),
      ["Lanes by", "Layout", "Lane set", "Two kinds", "Families", "Group order", "Drag and collapse", "New group", "Collapsed shows", "Empty lanes", "Card details", "Message wires"]);
    assert.deepEqual(find(bar(root), cls("all")).map((b) => [b.dataset.all, b.textContent]), [["collapse", "Collapse all"], ["expand", "Expand all"]]);
    assert.deepEqual(find(control(root, "by"), (n) => n.tag === "button").map((b) => b.textContent), ["Loose end", "Task"]);
    assert.deepEqual(segOn(root, "by"), ["kind"]);
    assert.deepEqual(find(control(root, "layout"), (n) => n.tag === "button").map((b) => b.textContent), ["Columns", "Swimlanes", "Matrix"]);
    assert.deepEqual(segOn(root, "layout"), ["columns"]);
    const order = bar(root).kids.map((k) => k.dataset.choice || (find(k, cls("all")).length ? "all" : "?"));
    assert.deepEqual(order.slice(0, 3), ["by", "layout", "all"], "Layout sits between Lanes by and Collapse all");
    assert.deepEqual(["set", "multi", "families", "order", "scope", "newgrp", "fold", "empty", "details", "wires"].map((k) => chosen(root, k)),
      ["every", "top", "together", "urgent", "lane", "last", "chips", "hide", "full", "show"]);
    assert.deepEqual(find(selectOf(root, "set"), (n) => n.tag === "option").map((o) => [o.attrs.value, o.textContent]),
      [["every", "Every kind (9)"], ["asks", "Asks with decisions (7)"], ["needs", "Needs you (5)"]]);
  } finally { delete globalThis.localStorage; }
});

test("a choice redraws the lanes at once and is kept per browser, under hage.lanes.*; a later load reads it", async () => {
  const store = memoryStorage();
  globalThis.localStorage = store;
  try {
    const tasks = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}];
    const {draw} = await lanes({sessions: [form("a", {taskId: "t_a"}), form("b", ended)], tasks});
    const root = draw();
    find(control(root, "by"), (n) => n.tag === "button")[1].on.click({});
    assert.deepEqual(laneEls(root).map((l) => l.dataset.lane), ["t_a", "unassigned"]);
    assert.deepEqual(segOn(root, "by"), ["task"]);
    selectOf(root, "empty").on.change({target: {value: "show"}});
    assert.deepEqual(Object.fromEntries(store.m), {"hage.lanes.by": "task", "hage.lanes.empty": "show"});
    const again = (await lanes({sessions: [form("a", {taskId: "t_a"})], tasks})).draw();
    assert.deepEqual(segOn(again, "by"), ["task"]);
    assert.equal(chosen(again, "empty"), "show");
  } finally { delete globalThis.localStorage; }
});

test("a kept value the toolbar does not offer, or no storage at all, falls back to the default", async () => {
  globalThis.localStorage = memoryStorage({"hage.lanes.by": "colour", "hage.lanes.set": "needs"});
  try {
    const root = (await lanes({sessions: [form("a")]})).draw();
    assert.deepEqual(segOn(root, "by"), ["kind"]);
    assert.equal(chosen(root, "set"), "needs");
  } finally { delete globalThis.localStorage; }
  const bare = (await lanes({sessions: [form("a")]})).draw();
  assert.deepEqual(segOn(bare, "by"), ["kind"]);
});

test("Group order does nothing by task, so its menu is off there and says why", async () => {
  globalThis.localStorage = memoryStorage({"hage.lanes.by": "task"});
  try {
    const sel = selectOf((await lanes({sessions: [form("a")]})).draw(), "order");
    assert.ok(sel.attrs.disabled);
    assert.match(sel.attrs.title, /lane set/i);
  } finally { delete globalThis.localStorage; }
});

test("a copy in another lane says where else it is, outside the card", async () => {
  globalThis.localStorage = memoryStorage({"hage.lanes.multi": "each"});
  try {
    const root = (await lanes({sessions: [form("both", {...ended, looseEnds: ["decision", "offer"]})]})).draw();
    const notes = laneEls(root).map((l) => find(l, cls("lnote")).map((n) => n.textContent));
    assert.deepEqual(notes, [["also in Offers"], ["also in Decisions and approvals"]]);
    for (const c of cardsOf(root)) assert.equal(find(c, cls("lnote")).length, 0);
  } finally { delete globalThis.localStorage; }
});

test("by task, the line over a block is in its child's kind colour, not the task's", async () => {
  globalThis.localStorage = memoryStorage({"hage.lanes.by": "task"});
  try {
    const tasks = [{id: "t_a", name: "alpha", colour: "var(--task-1)"}];
    const sessions = [form("f1", {...ended, taskId: "t_a"}), form("f2", {...waits, parentId: "f1"})];
    const root = (await lanes({sessions, tasks})).draw();
    assert.equal(find(root, cls("famwhy"))[0].attrs.style, "color:var(--signal)");
  } finally { delete globalThis.localStorage; }
});

// ---------------------------------------------------------------- collapse and drag (#635)

const groupEls = (root) => find(root, cls("tgrp"));
const groupIn = (root, lane, key) => find(laneEls(root).find((l) => l.dataset.lane === lane), cls("tgrp")).find((g) => g.dataset.group === key);
const shownGroups = (root) => Object.fromEntries(laneEls(root).map((l) => [l.dataset.lane,
  find(l, cls("tgrp")).map((g) => `${g.dataset.group}${cls("shut")(g) ? " (shut)" : ""}`)]));
// The kept order and collapsed groups, less what is empty.
const kept = (store) => Object.fromEntries([...store.m].filter(([k]) => /\.(order|collapsed)\./.test(k)).map(([k, v]) => [k, JSON.parse(v)])
  .filter(([, v]) => Object.keys(v).length));
const withStore = async (init, fn) => {
  const store = memoryStorage(init);
  globalThis.localStorage = store;
  try { await fn(store); } finally { delete globalThis.localStorage; }
};

test("a group header has a grip, a chevron, the dot, the name, the repo and its session count", async () => {
  const sessions = [form("a1", {taskId: "t_a", cwd: "/src/hage"}), form("a2", {taskId: "t_a", parentId: "a1"})];
  const root = (await lanes({sessions, tasks: ABC})).draw();
  const head = find(groupEls(root)[0], (n) => n.tag === "h3")[0];
  const grip = find(head, cls("grip"))[0], chev = find(head, cls("chev"))[0];
  assert.equal(grip.attrs.draggable, "true");
  assert.match(grip.attrs.title, /drag/);
  assert.equal(chev.tag, "button");
  assert.equal(chev.attrs["aria-expanded"], "true");
  assert.equal(head.kids.indexOf(grip), 0);
  assert.equal(head.kids.indexOf(chev), 1);
  assert.ok(find(head, cls("rd")).length);
  assert.equal(find(head, cls("nm"))[0].textContent, "alpha");
  assert.equal(find(head, cls("cnt"))[0].textContent, "2");
});

test("the chevron collapses a group in its lane only; it shows its kind counts, and the name opens it; kept per browser", async () => {
  await withStore({}, async (store) => {
    const {draw} = await lanes({sessions: abc(), tasks: ABC, children: "expanded"});
    const root = draw();
    const chev = (lane, key) => find(groupIn(root, lane, key), cls("chev"))[0];
    chev("run", "t_a").on.click({});
    assert.deepEqual(shownGroups(root), {run: ["t_b", "t_a (shut)", "unassigned"], done: ["t_a", "t_c"]});
    const shut = groupIn(root, "run", "t_a");
    assert.equal(cardsOf(shut).length, 0);
    assert.equal(chev("run", "t_a").attrs["aria-expanded"], "false");
    assert.deepEqual(find(shut, cls("chip")).map((c) => [c.textContent, c.attrs.style]), [["running 1", "--kc:var(--glow-hue-running)"]]);
    assert.deepEqual(kept(store), {"hage.lanes.collapsed.kind": ["run|t_a"]});
    const again = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.deepEqual(shownGroups(again).run, ["t_b", "t_a (shut)", "unassigned"]);
    find(groupIn(root, "run", "t_a"), cls("nm"))[0].on.click({});
    assert.deepEqual(shownGroups(root).run, ["t_b", "t_a", "unassigned"]);
    assert.deepEqual(kept(store), {});
  });
});

test("with Drag and collapse on Every lane, a group collapses in every lane", async () => {
  await withStore({"hage.lanes.scope": "every"}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    find(groupIn(root, "done", "t_a"), cls("chev"))[0].on.click({});
    assert.deepEqual(shownGroups(root), {run: ["t_b", "t_a (shut)", "unassigned"], done: ["t_a (shut)", "t_c"]});
    assert.deepEqual(kept(store), {"hage.lanes.collapsed.kind": ["*|t_a"]});
  });
});

test("Collapse all and Expand all fold and open every group shown", async () => {
  await withStore({}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    const all = (which) => find(bar(root), cls("all")).find((b) => b.dataset.all === which).on.click({});
    all("collapse");
    assert.deepEqual(shownGroups(root), {run: ["t_b (shut)", "t_a (shut)", "unassigned (shut)"], done: ["t_a (shut)", "t_c (shut)"]});
    assert.deepEqual(kept(store)["hage.lanes.collapsed.kind"].sort(), ["done|t_a", "done|t_c", "run|t_a", "run|t_b", "run|unassigned"]);
    all("expand");
    assert.deepEqual(shownGroups(root), {run: ["t_b", "t_a", "unassigned"], done: ["t_a", "t_c"]});
  });
});

test("Collapsed shows a count or the names", async () => {
  for (const [fold, text] of [["count", "1 session"], ["names", "name a1"]]) {
    await withStore({"hage.lanes.fold": fold, "hage.lanes.collapsed.kind": JSON.stringify(["run|t_a"])}, async () => {
      const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
      const shut = groupIn(root, "run", "t_a");
      assert.equal(find(shut, cls("sum"))[0].textContent, text);
      assert.equal(find(shut, cls("chip")).length, 0);
    });
  }
});

// A drag as the browser fires it: dragstart on the grip, dragover and drop on the target, dragend.
function dragGroup(root, lane, moved, target, after) {
  const grip = find(groupIn(root, lane, moved), cls("grip"))[0];
  grip.on.dragstart({dataTransfer: {setData() {}, setDragImage() {}}});
  const to = groupIn(root, lane, target);
  to.getBoundingClientRect = () => ({top: 0, height: 100});
  const ev = {preventDefault() {}, clientY: after ? 90 : 10};
  to.on.dragover(ev);
  to.on.drop(ev);
  grip.on.dragend({});
}

test("a group dragged by its grip moves in its lane, holds the draw meanwhile, and the order is kept per browser and category", async () => {
  await withStore({}, async (store) => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC});
    const root = draw();
    dragGroup(root, "run", "unassigned", "t_b", false);
    assert.deepEqual(shownGroups(root), {run: ["unassigned", "t_b", "t_a"], done: ["t_a", "t_c"]});
    assert.deepEqual(s.did.filter((d) => d[0] === "hold"), [["hold", true], ["hold", false]]);
    dragGroup(root, "run", "unassigned", "t_a", true);
    assert.deepEqual(shownGroups(root).run, ["t_b", "t_a", "unassigned"]);
    dragGroup(root, "run", "t_b", "t_a", true);
    assert.deepEqual(kept(store), {"hage.lanes.order.kind": {run: ["t_a", "t_b", "unassigned"]}});
    assert.deepEqual(shownGroups((await lanes({sessions: abc(), tasks: ABC})).draw()).run, ["t_a", "t_b", "unassigned"]);
    // By task has an order of its own.
    store.setItem("hage.lanes.by", "task");
    const byTask = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.deepEqual(shownGroups(byTask), {t_b: ["run"], t_a: ["run", "done"], t_c: ["done"], unassigned: ["run"]});
  });
});

test("with Every lane, a drag sets the order in every lane; a group from another lane is not dropped", async () => {
  await withStore({"hage.lanes.scope": "every"}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    // One order for every lane: a group the drag did not see goes last.
    dragGroup(root, "done", "t_c", "t_a", false);
    assert.deepEqual(shownGroups(root), {run: ["t_a", "t_b", "unassigned"], done: ["t_c", "t_a"]});
    // A drag in another lane keeps what the first one placed.
    dragGroup(root, "run", "unassigned", "t_a", false);
    assert.deepEqual(shownGroups(root), {run: ["unassigned", "t_a", "t_b"], done: ["t_c", "t_a"]});
    assert.deepEqual(kept(store), {"hage.lanes.order.kind": {"*": ["t_c", "unassigned", "t_a", "t_b"]}});
    const grip = find(groupIn(root, "run", "t_b"), cls("grip"))[0];
    grip.on.dragstart({dataTransfer: {setData() {}}});
    const to = groupIn(root, "done", "t_c");
    let allowed = false;
    to.on.dragover({preventDefault: () => { allowed = true; }, clientY: 0});
    assert.equal(allowed, false);
    grip.on.dragend({});
  });
});

// ---------------------------------------------------------------- the layouts (#636)

const layoutOf = (root) => root.kids[1];

test("Columns: a column per lane, its groups stacked", async () => {
  const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
  assert.ok(cls("lanes")(layoutOf(root)));
  assert.ok(cls("columns")(layoutOf(root)));
});

test("Swimlanes: a row per lane, its groups side by side, each card card G; the choice is kept per browser", async () => {
  await withStore({}, async (store) => {
    const {draw} = await lanes({sessions: abc(), tasks: ABC});
    const root = draw();
    find(control(root, "layout"), (n) => n.tag === "button")[1].on.click({});
    assert.deepEqual(segOn(root, "layout"), ["swimlanes"]);
    assert.equal(store.getItem("hage.lanes.layout"), "swimlanes");
    assert.ok(cls("swimlanes")(layoutOf(root)));
    const run = laneEls(root)[0];
    const row = find(run, cls("row"))[0];
    assert.deepEqual(row.kids.map((g) => g.dataset.group), ["t_b", "t_a", "unassigned"]);
    assert.deepEqual(shownGroups(root), {run: ["t_b", "t_a", "unassigned"], done: ["t_a", "t_c"]});
    assert.deepEqual(cardsOf(root).map((c) => find(c, cls("view-node"))[0].dataset.sid), ["b1", "a1", "u1", "a2", "c1"]);
    assert.ok(cardsOf(root).every((c) => find(c, cls("view-node"))[0].dataset.view === "lanes"));
    assert.deepEqual(segOn((await lanes({sessions: abc(), tasks: ABC})).draw(), "layout"), ["swimlanes"]);
  });
});

// A drag across: the drop side is read from clientX.
function dragAcross(root, lane, moved, target, after) {
  const grip = find(groupIn(root, lane, moved), cls("grip"))[0];
  grip.on.dragstart({dataTransfer: {setData() {}, setDragImage() {}}});
  const to = groupIn(root, lane, target);
  to.getBoundingClientRect = () => ({left: 0, width: 100, top: 0, height: 100});
  const ev = {preventDefault() {}, clientX: after ? 90 : 10, clientY: after ? 10 : 90};
  to.on.dragover(ev);
  assert.ok(to.classList.contains(after ? "drop-after" : "drop-before"));
  to.on.drop(ev);
  grip.on.dragend({});
}

test("Swimlanes: a drag moves a group left or right in its row, by the pointer's side; kept per browser", async () => {
  await withStore({"hage.lanes.layout": "swimlanes"}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    dragAcross(root, "run", "t_b", "unassigned", true);
    assert.deepEqual(shownGroups(root).run, ["t_a", "unassigned", "t_b"]);
    dragAcross(root, "run", "t_b", "t_a", false);
    assert.deepEqual(shownGroups(root).run, ["t_b", "t_a", "unassigned"]);
    assert.deepEqual(kept(store), {"hage.lanes.order.kind": {run: ["t_b", "t_a", "unassigned"]}});
  });
});

test("Swimlanes: a folded group is a narrow strip with its name and count; a click on the strip opens it", async () => {
  await withStore({"hage.lanes.layout": "swimlanes"}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    find(groupIn(root, "run", "t_a"), cls("chev"))[0].on.click({});
    const strip = groupIn(root, "run", "t_a");
    assert.ok(cls("shut")(strip));
    assert.ok(cls("strip")(strip));
    assert.equal(cardsOf(strip).length, 0);
    assert.equal(find(strip, cls("nm"))[0].textContent, "alpha");
    assert.equal(find(strip, cls("cnt"))[0].textContent, "1");
    assert.deepEqual(kept(store), {"hage.lanes.collapsed.kind": ["run|t_a"]});
    // A press on the grip is a drag, not an open.
    strip.on.click({target: {closest: (q) => (q === ".grip" ? {} : null)}});
    assert.ok(cls("shut")(groupIn(root, "run", "t_a")));
    strip.on.click({target: {closest: () => null}});
    assert.ok(!cls("shut")(groupIn(root, "run", "t_a")));
    assert.deepEqual(kept(store), {});
  });
});

test("Matrix rows: one per group across every lane, most urgent first and Unassigned last, or by name", async () => {
  const {arrange, matrixRows} = await import(PAGE);
  const o = {scope: "every"};
  const rows = matrixRows(arrange(abc(), ABC, o), o);
  assert.deepEqual(rows.map((r) => [r.key, r.name, Object.keys(r.cells), r.count]),
    [["t_b", "beta", ["run"], 1], ["t_a", "alpha", ["run", "done"], 2], ["t_c", "gamma", ["done"], 1], ["unassigned", "Unassigned", ["run"], 1]]);
  assert.deepEqual(rows[1].cells.done.blocks.map((b) => b.root.id), ["a2"]);
  const byName = {scope: "every", order: "name"};
  assert.deepEqual(matrixRows(arrange(abc(), ABC, byName), byName).map((r) => r.key), ["t_a", "t_b", "t_c", "unassigned"]);
});

test("Matrix rows: by task the rows are the kinds, in the lane set's order (the axes swap)", async () => {
  const {arrange, matrixRows} = await import(PAGE);
  const o = {scope: "every", by: "task"};
  const ls = arrange(abc(), ABC, o);
  assert.deepEqual(keys(ls), ["t_b", "t_a", "t_c", "unassigned"]);
  assert.deepEqual(matrixRows(ls, o).map((r) => [r.key, Object.keys(r.cells)]),
    [["run", ["t_b", "t_a", "unassigned"]], ["done", ["t_a", "t_c"]]]);
});

test("Matrix rows: the one dragged order, a new row last or by urgency; a row is collapsed by its every-lane key", async () => {
  const {arrange, matrixRows} = await import(PAGE);
  const o = {scope: "every", groupOrder: {"*": ["unassigned", "t_c"], run: ["t_a"]}, collapsed: ["*|t_c", "run|t_a"]};
  const rows = matrixRows(arrange(abc(), ABC, o), o);
  assert.deepEqual(rows.map((r) => [r.key, r.collapsed]), [["unassigned", false], ["t_c", true], ["t_b", false], ["t_a", false]]);
  const u = {...o, newgrp: "urgent"};
  assert.deepEqual(matrixRows(arrange(abc(), ABC, u), u).map((r) => r.key), ["t_b", "t_a", "unassigned", "t_c"]);
});

const mrows = (root) => find(root, cls("mrow"));
const mrow = (root, key) => mrows(root).find((r) => r.dataset.group === key);
const mheads = (root) => find(root, cls("mhead")).map((th) => th.dataset.lane);
// Each row: its key (shut or not) and, per lane column, the cards' sessions or the folded count.
const matrix = (root) => mrows(root).map((r) => [`${r.dataset.group}${cls("shut")(r) ? " (shut)" : ""}`,
  find(r, cls("cell")).map((c) => (cardsOf(c).length ? cardsOf(c).map((x) => x.dataset.session).join(",") : c.textContent))]);

test("Matrix: a column per lane, a row per group across them, each card card G; Drag and collapse is off and keeps its value", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.deepEqual(segOn(root, "layout"), ["matrix"]);
    assert.ok(cls("matrix")(layoutOf(root)));
    assert.deepEqual(mheads(root), ["run", "done"]);
    assert.deepEqual(find(root, cls("mhead")).map((th) => find(th, (n) => n.tag === "h2")[0].textContent), ["Running3", "Done2"]);
    assert.deepEqual(find(root, cls("mhead")).map((th) => find(th, cls("says"))[0].textContent), ["A turn runs. Nothing to do.", "Ended."]);
    assert.deepEqual(matrix(root), [["t_b", ["b1", ""]], ["t_a", ["a1", "a2"]], ["t_c", ["", "c1"]], ["unassigned", ["u1", ""]]]);
    assert.equal(find(mrow(root, "t_a"), (n) => n.tag === "h3")[0].textContent, "⋮⋮▾alpha· hage2");
    assert.ok(cardsOf(root).every((c) => find(c, cls("view-node"))[0].dataset.view === "lanes"));
    const scope = selectOf(root, "scope");
    assert.ok(scope.attrs.disabled);
    assert.match(scope.attrs.title, /whole row/);
    assert.equal(chosen(root, "scope"), "lane");
  });
});

test("Matrix: switching the category swaps the axes", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    find(control(root, "by"), (n) => n.tag === "button")[1].on.click({});
    assert.deepEqual(mheads(root), ["t_b", "t_a", "t_c", "unassigned"]);
    assert.deepEqual(matrix(root), [["run", ["b1", "a1", "", "u1"]], ["done", ["", "a2", "c1", ""]]]);
  });
});

test("Matrix: the chevron folds the whole row, which shows its kind counts and a count per lane; Collapse all folds every row", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    find(mrow(root, "t_a"), cls("chev"))[0].on.click({});
    assert.deepEqual(matrix(root)[1], ["t_a (shut)", ["1", "1"]]);
    assert.deepEqual(find(mrow(root, "t_a"), cls("chip")).map((c) => c.textContent), ["running 1", "done 1"]);
    assert.deepEqual(kept(store), {"hage.lanes.collapsed.kind": ["*|t_a"]});
    find(bar(root), cls("all")).find((b) => b.dataset.all === "collapse").on.click({});
    assert.deepEqual(kept(store)["hage.lanes.collapsed.kind"].sort(), ["*|t_a", "*|t_b", "*|t_c", "*|unassigned"]);
    // Back in Columns, the rows' folds are those of Every lane.
    store.setItem("hage.lanes.layout", "columns");
    store.setItem("hage.lanes.scope", "every");
    assert.deepEqual(shownGroups((await lanes({sessions: abc(), tasks: ABC})).draw()).done, ["t_a (shut)", "t_c (shut)"]);
  });
});

test("Matrix: a row dragged by its grip moves up or down for every lane, holds the draw meanwhile, and is kept", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async (store) => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC});
    const root = draw();
    const drag = (moved, target, after) => {
      const grip = find(mrow(root, moved), cls("grip"))[0];
      grip.on.dragstart({dataTransfer: {setData() {}, setDragImage() {}}});
      const to = mrow(root, target);
      to.getBoundingClientRect = () => ({left: 0, width: 100, top: 0, height: 100});
      const ev = {preventDefault() {}, clientX: after ? 10 : 90, clientY: after ? 90 : 10};
      to.on.dragover(ev);
      to.on.drop(ev);
      grip.on.dragend({});
    };
    drag("unassigned", "t_b", false);
    assert.deepEqual(mrows(root).map((r) => r.dataset.group), ["unassigned", "t_b", "t_a", "t_c"]);
    assert.deepEqual(s.did.filter((d) => d[0] === "hold"), [["hold", true], ["hold", false]]);
    drag("t_b", "t_c", true);
    assert.deepEqual(mrows(root).map((r) => r.dataset.group), ["unassigned", "t_a", "t_c", "t_b"]);
    assert.deepEqual(kept(store), {"hage.lanes.order.kind": {"*": ["unassigned", "t_a", "t_c", "t_b"]}});
    const again = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.deepEqual(mrows(again).map((r) => r.dataset.group), ["unassigned", "t_a", "t_c", "t_b"]);
  });
});

// ---------------------------------------------------------------- lanes and cards move (#638)

test("a dragged lane order wins over the lanes' own order; a lane it does not know goes at its own place", async () => {
  const {arrange} = await import(PAGE);
  assert.deepEqual(keys(arrange(abc(), ABC, {laneOrder: ["done", "run"]})), ["done", "run"]);
  assert.deepEqual(keys(arrange(abc(), ABC, {empty: "show", laneOrder: ["done", "ask"]})),
    ["done", "ask", "decide", "fix", "act", "offer", "result", "run", "idle"]);
  assert.deepEqual(keys(arrange(abc(), ABC, {by: "task", laneOrder: ["unassigned", "t_a"]})), ["t_b", "unassigned", "t_a", "t_c"]);
});

// Running: alpha holds a3 then a1 (most recent first); beta b1. Done: gamma c1.
const two = () => [form("a1", {taskId: "t_a", lastActivityAt: NOW - 300}), form("a3", {taskId: "t_a", lastActivityAt: NOW - 100}),
  form("b1", {taskId: "t_b", lastActivityAt: NOW - 50}), form("c1", {...ended, taskId: "t_c", lastActivityAt: NOW - 20})];

test("a dragged card order wins in its group; a card it does not know goes in at its urgency rank", async () => {
  const {arrange} = await import(PAGE);
  const run = (o) => arrange(two(), ABC, o).find((l) => l.key === "run").groups.find((g) => g.key === "t_a").blocks.map((b) => b.root.id);
  assert.deepEqual(run({}), ["a3", "a1"]);
  assert.deepEqual(run({cardOrder: {"run|t_a": ["a1", "a3"]}}), ["a1", "a3"]);
  const more = [...two(), form("a4", {taskId: "t_a", lastActivityAt: NOW - 1})];
  assert.deepEqual(arrange(more, ABC, {cardOrder: {"run|t_a": ["a1", "a3"]}}).find((l) => l.key === "run").groups[0].blocks.map((b) => b.root.id),
    ["a4", "a1", "a3"]);
});

test("a card drop: in its group it moves; in another task it asks to assign; in another kind it is refused", async () => {
  const {cardDrop} = await import(PAGE);
  const from = {lane: "run", group: "t_a", root: "a1"};
  assert.deepEqual(cardDrop("kind", from, {lane: "run", group: "t_a"}), {kind: "move"});
  assert.deepEqual(cardDrop("kind", from, {lane: "run", group: "t_b"}), {kind: "assign", task: "t_b"});
  assert.deepEqual(cardDrop("kind", from, {lane: "run", group: "unassigned"}), {kind: "assign", task: null});
  assert.deepEqual(cardDrop("kind", from, {lane: "done", group: "t_a"}), {kind: "refuse", why: "Its loose end decides this lane"});
  const byTask = {lane: "t_a", group: "run", root: "a1"};
  assert.deepEqual(cardDrop("task", byTask, {lane: "t_b", group: "run"}), {kind: "assign", task: "t_b"});
  assert.deepEqual(cardDrop("task", byTask, {lane: "t_b", group: "done"}), {kind: "refuse", why: "Its loose end decides this group"});
  assert.deepEqual(cardDrop("kind", {...from, spawned: true}, {lane: "run", group: "t_b"}),
    {kind: "refuse", why: "A spawned session follows its root's task"});
});

const laneIn = (root, key) => laneEls(root).find((l) => l.dataset.lane === key);
const laneHeadOf = (box) => find(box, cls("lhd"))[0];
const mheadEl = (root, key) => find(root, cls("mhead")).find((th) => th.dataset.lane === key);
const laneKeys = (root) => laneEls(root).map((l) => l.dataset.lane);
const keptJson = (store, key) => JSON.parse(store.getItem(key) ?? "null");
// A lane drag as the browser fires it: dragstart on the header, dragover and drop on the view, dragend.
// Each lane box is `w` wide (or tall, `axis` y), side by side from 0.
function dragLane(root, boxes, moved, at, axis = "x", w = 100) {
  boxes.forEach((b, i) => { b.getBoundingClientRect = () => (axis === "x" ? {left: i * w, right: (i + 1) * w, top: 0, bottom: 50, width: w, height: 50}
    : {top: i * w, bottom: (i + 1) * w, left: 0, right: 500, width: 500, height: w}); });
  const head = laneHeadOf(boxes.find((b) => b.dataset.lane === moved));
  head.on.dragstart({target: head, dataTransfer: {setData() {}, setDragImage() {}}, preventDefault() {}});
  const layout = root, ev = {preventDefault() {}, clientX: axis === "x" ? at : 10, clientY: axis === "y" ? at : 10};
  layout.on.dragover(ev);
  layout.on.drop(ev);
  head.on.dragend({});
}

test("Columns: a lane dragged by its header moves left or right, holds the draw, and is kept per category", async () => {
  await withStore({}, async (store) => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC});
    const root = draw();
    assert.equal(laneHeadOf(laneIn(root, "run")).attrs.draggable, "true");
    assert.match(laneHeadOf(laneIn(root, "run")).attrs.title, /drag/);
    dragLane(root, laneEls(root), "run", 190);
    assert.deepEqual(laneKeys(root), ["done", "run"]);
    assert.deepEqual(s.did.filter((d) => d[0] === "hold"), [["hold", true], ["hold", false]]);
    assert.deepEqual(keptJson(store, "hage.lanes.laneorder.kind"), ["done", "run"]);
    assert.deepEqual(laneKeys((await lanes({sessions: abc(), tasks: ABC})).draw()), ["done", "run"]);
    store.setItem("hage.lanes.by", "task");
    const byTask = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.deepEqual(laneKeys(byTask), ["t_b", "t_a", "t_c", "unassigned"]);
    // A drop in the margin before the first lane makes it first.
    dragLane(byTask, laneEls(byTask), "unassigned", -30);
    assert.deepEqual(laneKeys(byTask), ["unassigned", "t_b", "t_a", "t_c"]);
    assert.deepEqual(keptJson(store, "hage.lanes.laneorder.kind"), ["done", "run"]);
  });
});

test("a lane drag keeps the place of a hidden empty lane; a press on the fold icon or a group drag is no lane drag", async () => {
  await withStore({"hage.lanes.laneorder.kind": JSON.stringify(["ask", "done", "run"])}, async (store) => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC});
    const root = draw();
    dragLane(root, laneEls(root), "run", 10);
    assert.deepEqual(keptJson(store, "hage.lanes.laneorder.kind"), ["ask", "run", "done"]);
    const head = laneHeadOf(laneIn(root, "run"));
    let stopped = false;
    head.on.dragstart({target: {closest: (q) => (q.includes(".lfold") ? {} : null)}, preventDefault: () => { stopped = true; }, dataTransfer: {setData() {}}});
    assert.ok(stopped);
    const grip = find(groupIn(root, "run", "t_b"), cls("grip"))[0];
    grip.on.dragstart({dataTransfer: {setData() {}}});
    let allowed = false;
    root.on.dragover({preventDefault: () => { allowed = true; }, clientX: 0, clientY: 0});
    assert.equal(allowed, false);
    grip.on.dragend({});
    assert.equal(s.did.filter((d) => d[0] === "hold" && d[1]).length, 2);
  });
});

test("Swimlanes: a lane moves up or down; Matrix: a lane column moves left or right", async () => {
  await withStore({"hage.lanes.layout": "swimlanes"}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    dragLane(root, laneEls(root), "done", 10, "y");
    assert.deepEqual(laneKeys(root), ["done", "run"]);
    store.setItem("hage.lanes.layout", "matrix");
    const grid = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.deepEqual(mheads(grid), ["done", "run"]);
    dragLane(grid, find(grid, cls("mhead")), "done", 190);
    assert.deepEqual(mheads(grid), ["run", "done"]);
    assert.deepEqual(matrix(grid)[0], ["t_b", ["b1", ""]]);
    assert.deepEqual(keptJson(store, "hage.lanes.laneorder.kind"), ["run", "done"]);
  });
});

const famIn = (root, lane, group, sid) => find(groupIn(root, lane, group), cls("fam")).find((f) => f.dataset.fam === sid);
const famsOf = (root, lane, group) => find(groupIn(root, lane, group), cls("fam")).map((f) => f.dataset.fam);
// A card drag: dragstart on the family block, dragover and drop on `to`, dragend.
function dragCard(fam, to, after) {
  fam.on.dragstart({target: fam, dataTransfer: {setData() {}, setDragImage() {}}, preventDefault() {}, stopPropagation() {}});
  to.getBoundingClientRect = () => ({top: 0, height: 100, left: 0, width: 100});
  const ev = {preventDefault() {}, stopPropagation() {}, clientX: 10, clientY: after ? 90 : 10, dataTransfer: {}};
  to.on.dragover(ev);
  const mark = ["drop-before", "drop-after", "drop-end", "refuse", "assign"].filter((c) => to.classList.contains(c));
  to.on.drop(ev);
  fam.on.dragend({});
  return mark;
}
const toastOf = (root) => find(root, cls("ltoast"))[0];
const press = (root, word) => find(toastOf(root), (n) => n.tag === "button" && n.text === word)[0].on.click({});

test("a card dragged by the whole card moves in its group, holds the draw, and the order is kept per browser", async () => {
  await withStore({}, async (store) => {
    const {draw, s} = await lanes({sessions: two(), tasks: ABC});
    const root = draw();
    const fam = famIn(root, "run", "t_a", "a1");
    assert.equal(fam.attrs.draggable, "true");
    assert.deepEqual(dragCard(fam, famIn(root, "run", "t_a", "a3"), false), ["drop-before"]);
    assert.deepEqual(famsOf(root, "run", "t_a"), ["a1", "a3"]);
    assert.deepEqual(s.did.filter((d) => d[0] === "hold"), [["hold", true], ["hold", false]]);
    assert.deepEqual(keptJson(store, "hage.lanes.cards.kind"), {"run|t_a": ["a1", "a3"]});
    assert.deepEqual(famsOf((await lanes({sessions: two(), tasks: ABC})).draw(), "run", "t_a"), ["a1", "a3"]);
    // A drop on the group itself puts the card last.
    dragCard(famIn(root, "run", "t_a", "a1"), groupIn(root, "run", "t_a"));
    assert.deepEqual(famsOf(root, "run", "t_a"), ["a3", "a1"]);
  });
});

test("a press on a part of the node (a bead, a rail, the eraser) is never a card drag", async () => {
  const root = (await lanes({sessions: two(), tasks: ABC})).draw();
  let stopped = false;
  famIn(root, "run", "t_a", "a1").on.dragstart({target: {closest: (q) => (q.includes(".xpart") ? {} : null)},
    preventDefault: () => { stopped = true; }, dataTransfer: {setData() {}}});
  assert.ok(stopped);
});

test("a card dropped in another task's group asks to assign it; Assign calls session.assign, and Undo puts it back", async () => {
  await withStore({}, async () => {
    const {draw, s} = await lanes({sessions: two(), tasks: ABC});
    const root = draw();
    assert.deepEqual(dragCard(famIn(root, "run", "t_a", "a1"), groupIn(root, "run", "t_b")), ["assign"]);
    assert.match(toastOf(root).textContent, /Assign “name a1” to task beta\?/);
    assert.equal(s.did.filter((d) => d[0] === "call").length, 0);
    press(root, "Assign");
    await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(s.did.filter((d) => d[0] === "call"), [["call", "session.assign", {sessionId: "a1", task: "t_b"}]]);
    assert.match(toastOf(root).textContent, /Assigned to beta\./);
    press(root, "Undo");
    await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(s.did.filter((d) => d[0] === "call").at(-1), ["call", "session.assign", {sessionId: "a1", task: "t_a"}]);
    assert.equal(toastOf(root), undefined);
  });
});

test("Cancel on the ask assigns nothing; a failed assign says why", async () => {
  await withStore({}, async () => {
    const {draw, s} = await lanes({sessions: two(), tasks: ABC, fail: "nope"});
    const root = draw();
    dragCard(famIn(root, "run", "t_a", "a1"), groupIn(root, "run", "t_b"));
    press(root, "Cancel");
    assert.equal(toastOf(root), undefined);
    dragCard(famIn(root, "run", "t_a", "a1"), groupIn(root, "run", "t_b"));
    press(root, "Assign");
    await new Promise((r) => setTimeout(r, 0));
    assert.match(toastOf(root).textContent, /nope/);
    assert.equal(s.did.filter((d) => d[0] === "call").length, 1);
  });
});

test("a card dropped in another kind's lane is refused and says why; nothing moves", async () => {
  await withStore({}, async (store) => {
    const {draw, s} = await lanes({sessions: two(), tasks: ABC});
    const root = draw();
    assert.deepEqual(dragCard(famIn(root, "run", "t_a", "a1"), groupIn(root, "done", "t_c")), ["refuse"]);
    assert.equal(groupIn(root, "done", "t_c").attrs.title ?? null, null);
    assert.match(toastOf(root).textContent, /Its loose end decides this lane/);
    assert.equal(s.did.filter((d) => d[0] === "call").length, 0);
    assert.equal(store.getItem("hage.lanes.cards.kind"), null);
  });
});

test("Matrix: a card dropped in another task's row cell asks to assign it", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const root = (await lanes({sessions: two(), tasks: ABC})).draw();
    const fam = find(mrow(root, "t_a"), cls("fam")).find((f) => f.dataset.fam === "a1");
    const cell = find(mrow(root, "t_b"), cls("cell")).find((c) => c.dataset.lane === "run");
    assert.deepEqual(dragCard(fam, cell), ["assign"]);
    assert.match(toastOf(root).textContent, /to task beta/);
  });
});

test("Columns: the lane title is a band of its own in the lane colour; the count and the fold icon on the row under it", async () => {
  const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
  const head = laneHeadOf(laneIn(root, "run"));
  assert.equal(head.style.props["--lc"], "var(--glow-hue-running)");
  const band = find(head, cls("band"))[0];
  assert.equal(band.tag, "h2");
  assert.equal(band.textContent, "Running");
  const row = find(head, cls("lrow"))[0];
  assert.equal(find(row, cls("cnt"))[0].textContent, "3");
  assert.equal(find(row, cls("lfold")).length, 1);
});

test("Swimlanes has the band too; the Matrix keeps the title pill with its count as a badge", async () => {
  await withStore({"hage.lanes.layout": "swimlanes"}, async () => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    assert.equal(find(laneHeadOf(laneIn(root, "run")), cls("band"))[0].textContent, "Running");
  });
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const head = laneHeadOf(mheadEl((await lanes({sessions: abc(), tasks: ABC})).draw(), "run"));
    assert.equal(find(head, cls("ttl"))[0].textContent, "Running3");
    assert.equal(find(head, cls("band")).length, 0);
  });
});

const laneActs = (box) => Object.fromEntries(find(box, cls("lact")).map((b) => [b.dataset.act, b]));
test("by task, Columns: ✎ opens the lane's task panel and + its New session form; Unassigned has neither", async () => {
  await withStore({"hage.lanes.by": "task"}, async () => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC});
    const root = draw();
    const acts = laneActs(laneIn(root, "t_a"));
    assert.deepEqual(Object.keys(acts), ["edit", "new"]);
    acts.edit.on.click({stopPropagation() {}});
    acts.new.on.click({stopPropagation() {}});
    assert.deepEqual(s.did.filter((d) => d[0] === "edit" || d[0] === "new"), [["edit", "t_a"], ["new", "t_a"]]);
    assert.deepEqual(laneActs(laneIn(root, "unassigned")), {});
    assert.equal(find(laneHeadOf(laneIn(root, "t_a")), cls("band"))[0].textContent, "alpha");
  });
});

test("by task, Swimlanes and Matrix: the lane header has ✎ and + too", async () => {
  for (const layout of ["swimlanes", "matrix"]) {
    await withStore({"hage.lanes.by": "task", "hage.lanes.layout": layout}, async () => {
      const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
      const head = find(root, cls("lhd")).find((x) => find(x, (n) => n.tag === "h2")[0].textContent.startsWith("alpha"));
      assert.deepEqual(Object.keys(laneActs(head)), ["edit", "new"], layout);
    });
  }
});

test("by loose end, a lane has no task icons", async () => {
  const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
  assert.deepEqual(laneActs(laneIn(root, "run")), {});
});

test("a press on a lane's task icon never starts a lane drag", async () => {
  await withStore({"hage.lanes.by": "task"}, async () => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC});
    let stopped = false;
    laneHeadOf(laneIn(draw(), "t_a")).on.dragstart({target: {closest: (q) => (q.includes(".lact") ? {} : null)},
      preventDefault: () => { stopped = true; }, dataTransfer: {setData() {}}});
    assert.equal(stopped, true);
    assert.equal(s.did.filter((d) => d[0] === "hold").length, 0);
  });
});

const foldIcon = (box) => find(box, cls("lfold"))[0];
test("the lane fold icon collapses every group of its lane, then opens them; kept per browser", async () => {
  await withStore({}, async (store) => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    const icon = foldIcon(laneIn(root, "run"));
    assert.equal(icon.tag, "button");
    assert.equal(icon.attrs["aria-expanded"], "true");
    icon.on.click({stopPropagation() {}});
    assert.deepEqual(shownGroups(root), {run: ["t_b (shut)", "t_a (shut)", "unassigned (shut)"], done: ["t_a", "t_c"]});
    assert.equal(foldIcon(laneIn(root, "run")).attrs["aria-expanded"], "false");
    assert.deepEqual(kept(store)["hage.lanes.collapsed.kind"].sort(), ["run|t_a", "run|t_b", "run|unassigned"]);
    foldIcon(laneIn(root, "run")).on.click({stopPropagation() {}});
    assert.deepEqual(shownGroups(root).run, ["t_b", "t_a", "unassigned"]);
  });
});

test("Matrix: the lane fold icon folds its column to counts; Expand all opens it", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const root = (await lanes({sessions: abc(), tasks: ABC})).draw();
    foldIcon(mheadEl(root, "run")).on.click({stopPropagation() {}});
    assert.deepEqual(matrix(root), [["t_b", ["1", ""]], ["t_a", ["1", "a2"]], ["t_c", ["", "c1"]], ["unassigned", ["1", ""]]]);
    find(bar(root), cls("all")).find((b) => b.dataset.all === "expand").on.click({});
    assert.deepEqual(matrix(root)[1], ["t_a", ["a1", "a2"]]);
  });
});

const chipOf = (box) => find(box, cls("art-chip"))[0];
// The buttons at the right end of a lane header, by what they are.
const headEnd = (head) => {
  const row = find(head, (n) => n.kids.some?.(cls("lfold")))[0];
  return row.kids.filter((k) => k.tag === "button").map((b) => b.dataset.act || (cls("art-chip")(b) ? "chip" : "fold"));
};
const ART = {t_a: {kept: 2, new: 3}, t_c: {kept: 4, new: 0}};
test("by task: a task lane with artifacts has the chip directly left of the fold icon in every layout", async () => {
  for (const layout of ["columns", "swimlanes", "matrix"]) {
    await withStore({"hage.lanes.by": "task", "hage.lanes.layout": layout}, async () => {
      const root = (await lanes({sessions: abc(), tasks: ABC, art: ART})).draw();
      const head = (key) => laneHeadOf(layout === "matrix" ? mheadEl(root, key) : laneIn(root, key));
      assert.deepEqual(headEnd(head("t_a")), ["edit", "new", "chip", "fold"], layout);
      const chip = chipOf(head("t_a"));
      assert.equal(chip.textContent, "2+3");
      assert.equal(find(chip, cls("nw"))[0].textContent, "+3");
      assert.ok(cls("has-new")(chip) && cls("tone-info")(chip));
      assert.equal(chip.attrs.title, "artifacts of t_a");
      assert.equal(chip.attrs.draggable, "false");
      assert.equal(chipOf(head("t_b")), undefined);
      assert.equal(chipOf(head("unassigned")), undefined);
    });
  }
});

test("a chip with no new artifacts has the kept count only and no tone colour", async () => {
  await withStore({"hage.lanes.by": "task"}, async () => {
    const root = (await lanes({sessions: abc(), tasks: ABC, art: ART})).draw();
    const chip = chipOf(laneHeadOf(laneIn(root, "t_c")));
    assert.equal(chip.textContent, "4");
    assert.ok(!cls("has-new")(chip));
  });
});

test("a press on the chip opens the task's artifacts and starts no lane drag", async () => {
  await withStore({"hage.lanes.by": "task"}, async () => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC, art: ART});
    const head = laneHeadOf(laneIn(draw(), "t_a"));
    let stopped = false, prevented = false;
    chipOf(head).on.click({stopPropagation: () => { stopped = true; }, currentTarget: chipOf(head)});
    assert.ok(stopped);
    assert.deepEqual(s.did.filter((d) => d[0] === "artifacts"), [["artifacts", "t_a"]]);
    head.on.dragstart({target: {closest: (q) => (q.includes(".art-chip") ? {} : null)},
      preventDefault: () => { prevented = true; }, dataTransfer: {setData() {}}});
    assert.ok(prevented);
    assert.equal(s.did.filter((d) => d[0] === "hold").length, 0);
  });
});

test("the chip follows the badge: it shows, changes and goes at the next draw", async () => {
  await withStore({"hage.lanes.by": "task"}, async () => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC, art: {}});
    assert.equal(chipOf(laneHeadOf(laneIn(draw(), "t_a"))), undefined);
    s.art = {t_a: {kept: 1, new: 0}};
    assert.equal(chipOf(laneHeadOf(laneIn(draw(), "t_a"))).textContent, "1");
    s.art = {};
    assert.equal(chipOf(laneHeadOf(laneIn(draw(), "t_a"))), undefined);
  });
});

test("by loose end: a task group header with artifacts has the chip at its right end, before the count", async () => {
  const root = (await lanes({sessions: abc(), tasks: ABC, art: ART})).draw();
  const head = find(groupIn(root, "run", "t_a"), (n) => n.tag === "h3")[0];
  const chip = chipOf(head);
  assert.equal(chip.textContent, "2+3");
  assert.deepEqual(head.kids.slice(-2), [chip, find(head, cls("cnt"))[0]]);
  assert.equal(chipOf(groupIn(root, "run", "t_b")), undefined);
  assert.equal(chipOf(groupIn(root, "run", "unassigned")), undefined);
  assert.equal(chipOf(laneHeadOf(laneIn(root, "run"))), undefined);
});

test("by loose end: a Matrix row head and a folded Swimlanes strip have the chip too; a press opens the artifacts", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const {draw, s} = await lanes({sessions: abc(), tasks: ABC, art: ART});
    const chip = chipOf(mrow(draw(), "t_a"));
    assert.equal(chip.textContent, "2+3");
    let stopped = false;
    chip.on.click({stopPropagation: () => { stopped = true; }, currentTarget: chip});
    assert.ok(stopped);
    assert.deepEqual(s.did.filter((d) => d[0] === "artifacts"), [["artifacts", "t_a"]]);
    assert.equal(chipOf(mrow(draw(), "t_b")), undefined);
  });
  await withStore({"hage.lanes.layout": "swimlanes", "hage.lanes.collapsed.kind": JSON.stringify(["run|t_a"])}, async () => {
    const box = groupIn((await lanes({sessions: abc(), tasks: ABC, art: ART})).draw(), "run", "t_a");
    assert.ok(cls("strip")(box));
    assert.equal(chipOf(box).textContent, "2+3");
  });
});

// ---------------------------------------------------------------- message wires over the lanes, level 86

const at = (left, top, width = 200, height = 60) => () => ({left, top, width, height, right: left + width, bottom: top + height});
const wiresOf = (root) => find(root, cls("xwire")).map((w) => [w.dataset.from, w.dataset.to, find(w, cls("xwire-bead"))[0].textContent]);
// Where the page put each card: `{sid: [rect of its 1st card, of its 2nd, …]}`.
const placeCards = (root, places) => {
  for (const [sid, rects] of Object.entries(places)) {
    cardsOf(root).filter((x) => x.dataset.session === sid).forEach((x, i) => { x.getBoundingClientRect = rects[i]; });
  }
};

test("message wires: a session's box is its first card shown; no wire to a session with no card, as in a collapsed group", async () => {
  await withStore({"hage.lanes.multi": "each"}, async () => {
    const sessions = [form("a", {...ended, looseEnds: ["decision", "offer"]}), form("b"), form("c", {taskId: "t_a"})];
    const wires = [{from: "a", to: "b", count: 2}, {from: "a", to: "c", count: 1}, {from: "b", to: "gone", count: 5}];
    const {draw} = await lanes({sessions, tasks: ABC, wires});
    const root = draw();
    find(groupIn(root, "run", "t_a"), cls("chev"))[0].on.click({});
    root.getBoundingClientRect = at(0, 0, 1000, 800);
    find(root, cls("columns"))[0].getBoundingClientRect = at(0, 0, 1000, 800);
    placeCards(root, {a: [at(0, 0), at(0, 500)], b: [at(400, 0)]});
    assert.equal(cardsOf(root).filter((x) => x.dataset.session === "c").length, 0, "c's group is collapsed");
    find(root, cls("columns"))[0].on.scroll({});
    assert.deepEqual(wiresOf(root), [["a", "b", "2"]]);
    // From the right side of a's first card to the left side of b's.
    assert.match(find(root, cls("xwire-path"))[0].attrs.d, /^M200 30 Q.* 400 30$/);
  });
});

test("Columns: a card scrolled out of its lanes has no box, so no wire; a scroll back draws it", async () => {
  await withStore({"hage.lanes.multi": "each"}, async () => {
    const sessions = [form("a", {...ended, looseEnds: ["decision", "offer"]}), form("b")];
    const {draw} = await lanes({sessions, wires: [{from: "a", to: "b", count: 2}]});
    const root = draw();
    const lanesBox = find(root, cls("columns"))[0];
    root.getBoundingClientRect = at(0, 0, 1000, 800);
    lanesBox.getBoundingClientRect = at(0, 0, 700, 800);
    // b's middle (900) is right of the lanes' edge (700); a's second card is in view but is not its first.
    placeCards(root, {a: [at(-300, 0), at(0, 200)], b: [at(800, 0)]});
    lanesBox.on.scroll({});
    assert.deepEqual(wiresOf(root), [], "a's first card and b are out of view");
    placeCards(root, {a: [at(0, 0), at(0, 200)], b: [at(400, 0)]});
    lanesBox.on.scroll({});
    assert.deepEqual(wiresOf(root), [["a", "b", "2"]]);
  });
});

test("Swimlanes: each row is its own scroller; a card scrolled out of its row has no wire, and a scroll of that row draws it", async () => {
  await withStore({"hage.lanes.layout": "swimlanes"}, async () => {
    const sessions = [form("a", {...ended, looseEnds: ["decision"]}), form("b")];
    const {draw} = await lanes({sessions, wires: [{from: "a", to: "b", count: 4}]});
    const root = draw();
    const rowOf = (lane) => find(laneEls(root).find((l) => l.dataset.lane === lane), cls("row"))[0];
    root.getBoundingClientRect = at(0, 0, 1000, 800);
    rowOf("decide").getBoundingClientRect = at(0, 0, 1000, 200);
    rowOf("run").getBoundingClientRect = at(0, 300, 1000, 200);
    // b's middle (1200) is right of its row's edge (1000).
    placeCards(root, {a: [at(100, 50)], b: [at(1100, 350)]});
    rowOf("run").on.scroll({});
    assert.deepEqual(wiresOf(root), []);
    placeCards(root, {a: [at(100, 50)], b: [at(300, 350)]});
    rowOf("run").on.scroll({});
    assert.deepEqual(wiresOf(root), [["a", "b", "4"]]);
  });
});

test("Matrix: a card under the sticky row names has no wire; a scroll of the Matrix draws it when it comes out", async () => {
  await withStore({"hage.lanes.layout": "matrix"}, async () => {
    const sessions = [form("a"), form("b", {taskId: "t_a"})];
    const {draw} = await lanes({sessions, tasks: ABC, wires: [{from: "a", to: "b", count: 3}]});
    const root = draw();
    const grid = find(root, cls("matrix"))[0];
    root.getBoundingClientRect = at(0, 0, 1000, 800);
    grid.getBoundingClientRect = at(0, 0, 1000, 800);
    find(root, cls("rowh")).forEach((th, i) => { th.getBoundingClientRect = at(0, 100 + i * 200, 230, 200); });
    // a's middle (200) is under the row names, which end at 230.
    placeCards(root, {a: [at(100, 300)], b: [at(500, 100)]});
    grid.on.scroll({});
    assert.deepEqual(wiresOf(root), []);
    placeCards(root, {a: [at(240, 300)], b: [at(500, 100)]});
    grid.on.scroll({});
    assert.deepEqual(wiresOf(root), [["a", "b", "3"]]);
  });
});

test("Message wires: Hide draws no wire layer and places nothing on a scroll; Show draws them; kept as hage.lanes.wires", async () => {
  await withStore({}, async (store) => {
    const {draw} = await lanes({sessions: [form("a"), form("b")], wires: [{from: "a", to: "b", count: 2}]});
    const root = draw();
    const placed = () => {
      root.getBoundingClientRect = at(0, 0, 1000, 800);
      find(root, cls("columns"))[0].getBoundingClientRect = at(0, 0, 1000, 800);
      placeCards(root, {a: [at(0, 0)], b: [at(0, 200)]});
      find(root, cls("columns"))[0].on.scroll?.({});
    };
    placed();
    assert.deepEqual(wiresOf(root), [["a", "b", "2"]]);
    selectOf(root, "wires").on.change({target: {value: "hide"}});
    assert.equal(store.m.get("hage.lanes.wires"), "hide");
    placed();
    assert.equal(find(root, cls("lwires")).length, 0);
    assert.equal(find(root, cls("columns"))[0].on.scroll, undefined, "no wire work on a scroll");
    selectOf(root, "wires").on.change({target: {value: "show"}});
    placed();
    assert.deepEqual(wiresOf(root), [["a", "b", "2"]]);
  });
});

test("the lanes have one wire layer; with no wire to draw it is empty", async () => {
  const {draw} = await lanes({sessions: [form("a"), form("b")], wires: []});
  const root = draw();
  assert.equal(find(root, cls("lwires")).length, 1);
  assert.equal(find(root, cls("xwire")).length, 0);
});

// A forgotten parent: the child's form keeps its saved label (#331).
const GONE = {sessionId: "s_gone1234", name: "planner", description: "plans the sprint", agent: "claude", cwd: "/src/hage"};
const ghostsOf = (node) => find(node, cls("lghost"));

test("children of a forgotten parent share one ghost card before their blocks in a group; it cannot be picked or dragged (#331)", async () => {
  const sessions = [form("g1", {...ended, parentId: "s_gone1234", missingParent: GONE, createdAt: 1}),
    form("g2", {...ended, parentId: "s_gone1234", missingParent: GONE, createdAt: 2}),
    form("g3", {parentId: "s_gone1234", missingParent: GONE, createdAt: 3}),
    form("g4", {...ended, parentId: "s_lost5678", missingParent: {sessionId: "s_lost5678"}}), form("g5", ended)];
  const root = (await lanes({sessions})).draw();
  const done = groupIn(root, "done", "unassigned");
  const shape = (k) => {
    const c = k.attrs.class.split(" ")[0];
    return c + ":" + (c === "lghostrun" ? k.kids.map(shape).join(",") : k.dataset.fam || "");
  };
  assert.deepEqual(done.kids.slice(1).map(shape),
    ["lghostrun:lghost:,fam:g1,fam:g2", "lghostrun:lghost:,fam:g4", "fam:g5"]);
  const ghost = ghostsOf(done)[0];
  assert.match(ghost.textContent, /planner.*forgotten parent · gone1234/s);
  assert.equal(ghost.dataset.session, undefined);
  assert.equal(ghost.attrs.onclick, undefined);
  assert.equal(ghost.attrs.draggable, undefined);
  assert.match(ghostsOf(done)[1].textContent, /lost5678/, "a legacy label says its id");
  assert.equal(ghostsOf(groupIn(root, "run", "unassigned")).length, 1, "a child in another lane has the ghost there too");
  assert.equal(cardsOf(done).length, 4, "a ghost is not a card");
});

test("every child block of a forgotten parent hangs from its ghost, not only the first", async () => {
  const kid = (id, at) => form(id, {...ended, parentId: "s_gone1234", missingParent: GONE, createdAt: at});
  const root = (await lanes({sessions: [kid("k1", 1), kid("k2", 2), kid("k3", 3)]})).draw();
  const run = find(groupIn(root, "done", "unassigned"), cls("lghostrun"));
  assert.equal(run.length, 1);
  assert.ok(cls("lghost")(run[0].kids[0]));
  assert.deepEqual(run[0].kids.slice(1).map((k) => cls("fam")(k) && k.dataset.fam), ["k1", "k2", "k3"]);
});

test("a child of a forgotten parent is its own root: a drop in another task's group offers to assign it (#331)", async () => {
  await withStore({}, async () => {
    const tasks = [{id: "t_b", name: "beta", colour: "var(--task-2)"}];
    const {draw} = await lanes({sessions: [form("g1", {parentId: "s_gone1234", missingParent: GONE}), form("b1", {taskId: "t_b"})], tasks});
    const root = draw();
    assert.deepEqual(dragCard(famIn(root, "run", "unassigned", "g1"), groupIn(root, "run", "t_b")), ["assign"]);
  });
});

// ---------------------------------------------------------------- a redraw holds still (#831)

const cardOf = (root, sid) => cardsOf(root).find((c) => c.dataset.session === sid);
const holdable = (root) => [...laneEls(root), ...find(root, cls("tgrp")), ...find(root, cls("fam")), ...cardsOf(root), ...find(root, cls("lwires"))];

test("a redraw keeps every lane, group, block, card and wire layer in the page: the same elements stay, so a card under the pointer is not replaced", async () => {
  const {draw} = await lanes({sessions: [form("a"), form("b", ended), form("c", {...ended, taskId: "t_a"})], tasks: ABC});
  const root = draw();
  const before = holdable(root);
  draw();
  const after = holdable(root);
  assert.equal(after.length, before.length);
  assert.ok(after.every((n, i) => n === before[i]), "every part is the element it was");
});

test("a redraw that changes one card's text shows the new text; the other cards in its group stay", async () => {
  const {draw, s} = await lanes({sessions: [form("a"), form("b")], nodes: false});
  const root = draw();
  const a = cardOf(root, "a");
  s.sessions = [form("a"), form("b", {line: "name b, changed"})];
  draw();
  assert.equal(cardOf(root, "a"), a, "the unchanged card is kept");
  assert.match(cardOf(root, "b").textContent, /name b, changed/);
});

test("a drag that spans a redraw still drops: the card is offered to its new task", async () => {
  await withStore({}, async () => {
    const tasks = [{id: "t_b", name: "beta", colour: "var(--task-2)"}];
    const {draw} = await lanes({sessions: [form("g1"), form("b1", {taskId: "t_b"})], tasks});
    const root = draw();
    const fam = famIn(root, "run", "unassigned", "g1");
    fam.on.dragstart({target: fam, dataTransfer: {setData() {}, setDragImage() {}}, preventDefault() {}, stopPropagation() {}});
    draw();
    const to = groupIn(root, "run", "t_b");
    to.getBoundingClientRect = () => ({top: 0, height: 100, left: 0, width: 100});
    const ev = {preventDefault() {}, stopPropagation() {}, clientX: 10, clientY: 10, dataTransfer: {}};
    to.on.dragover(ev);
    to.on.drop(ev);
    assert.match(find(root, cls("ltoast"))[0].textContent, /Assign “name g1” to task beta\?/);
  });
});

test("the wire layer stays in the page across a redraw", async () => {
  const {draw} = await lanes({sessions: [form("a")]});
  const root = draw();
  const [wires] = find(root, cls("lwires"));
  draw();
  assert.equal(find(root, cls("lwires"))[0], wires);
});

test("Collapse all, kept from an earlier draw, folds the groups the latest draw shows", async () => {
  const {draw, s} = await lanes({sessions: [form("a")], tasks: ABC});
  const root = draw();
  s.sessions = [form("a"), form("b", {...ended, taskId: "t_a"})];
  draw();
  find(root, (n) => n.dataset.all === "collapse")[0].on.click({});
  const groups = find(root, cls("tgrp"));
  assert.equal(groups.length, 2);
  assert.ok(groups.every(cls("shut")));
});

test("a press on a card kept from an earlier draw picks the session it shows", async () => {
  const {draw, s} = await lanes({sessions: [form("a"), form("b")]});
  const root = draw();
  const a = cardOf(root, "a");
  draw();
  a.on.click({});
  assert.deepEqual(s.did.at(-1), ["pick", "a"]);
});
