"use strict";
// The built-in subagents page half, through the real page host. The module keeps its reads per
// session across tests, so each test uses its own session id.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/subagents/page.js");
const NOW = 1760000000;

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", style: {},
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      remove: (...cs) => { node.attrs.class = (node.attrs.class || "").split(" ").filter((c) => c && !cs.includes(c)).join(" "); },
    },
    setAttribute: (k, v) => { node.attrs[k] = v; },
    append: (...ks) => {
      const added = ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
      for (const k of added) if (typeof k === "object") k.parentNode = node;
      node.kids.push(...added);
    },
    remove: () => { if (node.parentNode) node.parentNode.kids = node.parentNode.kids.filter((k) => k !== node); node.parentNode = null; },
    contains: (other) => other === node || node.kids.some((k) => typeof k === "object" && k.contains(other)),
    getBoundingClientRect: () => ({left: 0, top: 0, right: 10, bottom: 10, width: 10, height: 10}),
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
const settle = () => new Promise((r) => setTimeout(r, 0));

// The page around the Constellation: session forms, core settings, the pick and the body.
const fieldOf = (sessions, settings = {}) => ({sessions, settings: {subagentsTree: "all", subagentNodes: "beads", ...settings},
  picked: null, opened: [], body: h("body", {})});
const node = (host, x, sc = 1) => {
  const L = host.measureNode(x, {sc, width: 270 * sc});
  return Object.assign(host.drawNode(x, {x: 0, y: 0, w: 270 * sc, h: L.h}, {sc, measured: L}), {L});
};
const session = (more = {}) => ({id: "s_1", agent: "claude", name: "fix tests", liveness: "alive", ...more});

async function panel({sid, replies = [], field = null, revealed = [], status = "loaded"}) {
  const calls = [];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.subagents"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [{id: "subagents", name: "Subagents", status, source: "built-in", version: 1,
          oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}}]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/subagents/page.js" ? import(PAGE) : null),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        const r = replies.shift();
        if (r instanceof Error) throw r;
        return r;
      },
      sessions: () => field?.sessions || [], tasks: () => [], setting: (key) => field?.settings[key] ?? null,
      picked: () => field?.picked ?? null,
      open: (id, e, opts) => { if (field) { field.opened.push([id, opts]); field.picked = id; } },
      nodeClass: () => "plate-obs",
      agentIcon: () => ({href: "", color: "#888", glyph: "●"}),
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag),
    text: {width: (t) => String(t).length * 6, fit: (t, px, size, em = 0.5) => {
      const n = Math.max(4, Math.floor(px / (size * em)));
      return typeof t === "string" && t.length > n ? t.slice(0, n - 1) + "…" : t;
    }},
    body: () => field?.body || h("body", {}),
    reveal: (li) => revealed.push(li),
  });
  await host.boot();
  const draw = (x = session({id: sid})) => {
    const [dt, dd] = host.panelSections(x, "activity").flat();
    return {dt, dd, mount: dd.kids[0]};
  };
  return {host, calls, draw};
}

test("the section is at the activity anchor, empty until the read gives subagents, then one row each", async () => {
  const {calls, draw} = await panel({sid: "s_1", replies: [{readable: true, subagents: [
    {id: "a1", description: "Probe", type: "general-purpose", state: "running", lastStep: "Bash(pytest -q)", background: true}]}]});
  const first = draw();
  assert.equal(first.dt.attrs.class, "xsection-dt");
  assert.deepEqual(first.mount.kids, []);
  assert.deepEqual(calls, [["session.subagents", {sessionId: "s_1"}]]);
  await settle();
  const rows = find(first.mount, cls("sub-l"));
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /Probe.*running.*general-purpose.*bg.*Bash\(pytest -q\)/);
  assert.equal(draw().dt.text, "subagents (1)");
});

test("a live session is read again after 5 s, and an ended one only once", async () => {
  const reply = {readable: true, subagents: [{id: "a1", state: "done"}]};
  const {calls, draw} = await panel({sid: "s_2", replies: [reply, reply, reply]});
  draw();
  await settle();
  draw();
  assert.equal(calls.length, 1);
  const realNow = Date.now;
  Date.now = () => realNow() + 6000;
  try { draw(); } finally { Date.now = realNow; }
  assert.equal(calls.length, 2);
  await settle();
  draw(session({id: "s_2", liveness: "exited"}));
  await settle();
  draw(session({id: "s_2", liveness: "exited"}));
  assert.equal(calls.length, 3);
});

test("a failed read says so; the row a press on a subagent node went to is lit and revealed", async () => {
  const failed = await panel({sid: "s_3", replies: [new Error("daemon gone")]});
  const {mount} = failed.draw();
  await settle();
  assert.equal(mount.textContent, "not read: daemon gone");

  const revealed = [];
  const subs = [{id: "a1", state: "running", startedAt: 1}, {id: "a2", state: "done", startedAt: 2}];
  const f = fieldOf([session({id: "s_4", subagents: subs})], {subagentNodes: "beads"});
  const lit = await panel({sid: "s_4", replies: [{readable: true, subagents: subs}], field: f, revealed});
  lit.draw();
  await settle();
  const g = node(lit.host, f.sessions[0]);
  const a2 = find(g, cls("xmark")).find((p) => p.dataset.mark === "a2");
  lit.host.edgePart(a2).press({});
  assert.deepEqual(f.opened, [["s_4", {tab: "activity"}]]);
  const {mount: m} = lit.draw();
  const focused = find(m, cls("sub-focus"));
  assert.deepEqual(focused.map((li) => li.textContent.startsWith("a2")), [true]);
  assert.equal(revealed.at(-1), focused[0]);
});

test("rows: start order, nesting, age and step words; no transcript says so", async () => {
  const {view} = await import(PAGE);
  assert.equal(view({readable: true, subagents: []}, NOW), null);
  assert.equal(view(null, NOW), null);
  const v = view({readable: true, subagents: [
    {id: "a1", type: "general-purpose", description: "Probe", background: true, state: "running",
      lastStep: "Bash(pytest -q)", startedAt: NOW - 125},
    {id: "a2", type: "Explore", description: null, background: false, state: "done",
      lastStep: "Read(/a.py)", startedAt: NOW - 600, endedAt: NOW - 360}]}, NOW);
  assert.equal(v.heading, "subagents (2)");
  assert.deepEqual(v.rows, [
    {id: "a2", level: 0, name: "Explore", type: "Explore", bg: false, state: "done", age: "ran 4 m", step: "Read(/a.py)"},
    {id: "a1", level: 0, name: "Probe", type: "general-purpose", bg: true, state: "running", age: "2 m", step: "Bash(pytest -q)"}]);
  const bare = view({readable: true, subagents: [{id: "a1", state: "running"}, {id: "a2", state: "ended"}]}, NOW).rows;
  assert.deepEqual(bare.map((r) => [r.name, r.step, r.age]), [["a1", "starting…", ""], ["a2", "—", ""]]);
  const nest = view({readable: true, subagents: [
    {id: "in", parentId: "out", state: "done", startedAt: NOW - 50}, {id: "out", state: "done", startedAt: NOW - 60}]}, NOW);
  assert.deepEqual(nest.rows.map((r) => [r.id, r.level]), [["out", 0], ["in", 1]]);
  assert.deepEqual(view({readable: false, subagents: []}, NOW),
    {heading: "subagents", note: "no transcript yet: subagents not readable", rows: []});
});

// ---------------------------------------------------------------- the node edge (#341)

const kid = (id, state, startedAt, more = {}) => ({id, state, startedAt, description: `do ${id}`, lastStep: `step ${id}`, ...more});

const marksOf = (g) => find(g, cls("xmark")).filter((m) => !m.dataset.more);

test("beads are corner marks on the bottom-left corner, one per top subagent, running first, and take no height", async () => {
  const x = session({id: "e_1", subagents: [kid("a1", "done", 1), kid("a2", "running", 2), kid("a3", "done", 3, {parentId: "a1"})]});
  const f = fieldOf([x]);
  const {host} = await panel({sid: "e_1", field: f});
  const g = node(host, x);
  assert.equal(g.L.room, 0);
  assert.deepEqual(find(g, cls("xedge")), []);
  const [corner] = find(g, cls("xcorner"));
  assert.equal(corner.dataset.corner, "bottom-left");
  const beads = marksOf(g);
  assert.deepEqual(beads.map((b) => [b.dataset.ext, b.dataset.mark]), [["subagents", "a2"], ["subagents", "a1"]]);
  // On the bottom border (58 high), so a seat straddles it.
  assert.ok(beads.every((b) => find(b, cls("xmark-seat"))[0].attrs.cy > 58));
});

test("a bead shows its state's shape, a ring when it runs in the background, and a stroke when the panel is open at it", async () => {
  const x = session({id: "e_1b", subagents: [kid("a1", "running", 1, {background: true}), kid("a2", "failed", 2), kid("a3", "stopped", 3)]});
  const f = fieldOf([x]);
  const {host} = await panel({sid: "e_1b", field: f});
  const shapes = (m) => find(m, cls("sm")).map((n) => n.attrs.class.split(" ").filter((c) => c.startsWith("sm-") && c !== "sm-cut"));
  const bead = (g, id) => marksOf(g).find((m) => m.dataset.mark === id);
  let g = node(host, x);
  assert.equal(find(bead(g, "a1"), cls("bead-bg")).length, 1);
  assert.equal(find(bead(g, "a2"), cls("bead-bg")).length, 0);
  assert.deepEqual(shapes(bead(g, "a1")), [["sm-running"]]);
  assert.deepEqual(find(bead(g, "a2"), (n) => n.tag === "path").map((n) => n.attrs.class), ["sm-cut"]);
  assert.deepEqual(find(bead(g, "a3"), (n) => n.tag === "rect").length, 1);
  assert.deepEqual(marksOf(g).flatMap((m) => find(m, cls("sm-lit"))), []);
  host.edgePart(bead(g, "a3")).press({});
  f.picked = "e_1b";
  g = node(host, x);
  assert.deepEqual(marksOf(g).filter((m) => find(m, cls("sm-lit")).length).map((m) => m.dataset.mark), ["a3"]);
});

test("a bead that outruns the corner's room is folded into the host's +N with the running ones kept, and the list is not drawn by the extension", async () => {
  const subs = [...Array.from({length: 29}, (_, i) => kid(`d${i}`, "done", i + 1)), kid("run", "running", 100)];
  const x = session({id: "e_6", subagents: subs});
  const field = fieldOf([x]);
  const {host} = await panel({sid: "e_6", field});
  const g = node(host, x);
  const [corner] = find(g, cls("xcorner"));
  assert.ok(corner.dataset.over);
  const collapsed = find(find(corner, cls("xcol"))[0], cls("xmark")).filter((m) => !m.dataset.more);
  assert.ok(collapsed.length < 30);
  assert.equal(collapsed[0].dataset.mark, "run");
  const [more] = find(corner, cls("xmore"));
  assert.equal(more.dataset.more, String(30 - collapsed.length));
  assert.equal(find(g, cls("subx")).length, 0);
  // The whole row, drawn over the page while the corner is open, has every bead.
  assert.equal(find(corner, cls("xexp")).length, 0);
  Object.assign(corner, {isConnected: true, getScreenCTM: () => ({a: 1, b: 0, c: 0, d: 1, e: 0, f: 0})});
  host.hover(more, true);
  const [row] = find(field.body, cls("xover"));
  assert.equal(find(row, cls("xmark")).filter((m) => !m.dataset.more && !m.dataset.pin).length, 30);
});

test("a running bead keeps its seat while its subagent steps; running first, in start order, then the latest end", async () => {
  const mk = (a, b, c) => [kid("r1", "running", 1, {lastAt: a}), kid("r2", "running", 2, {lastAt: b}), kid("old", "done", 0, {endedAt: 5}),
    kid("new", "failed", 3, {endedAt: c})];
  const x = session({id: "e_7", subagents: mk(10, 20, 30)});
  const f = fieldOf([x]);
  const {host} = await panel({sid: "e_7", field: f});
  const order = (y) => marksOf(node(host, y)).map((m) => m.dataset.mark);
  assert.deepEqual(order(x), ["r1", "r2", "new", "old"]);
  assert.deepEqual(order({...x, subagents: mk(99, 20, 30)}), ["r1", "r2", "new", "old"], "r1 stepped last: it still stands first");
  assert.deepEqual(order({...x, subagents: mk(10, 99, 30)}), ["r1", "r2", "new", "old"]);
});

test("the seats that fit are the running ones in start order, whatever steps", async () => {
  const mk = (lastAt) => [...Array.from({length: 25}, (_, i) => kid(`d${i}`, "done", i, {endedAt: 50 + i})),
    ...["r1", "r2", "r3"].map((id, i) => kid(id, "running", 100 + i, {lastAt: lastAt[i]}))];
  const x = session({id: "e_8", subagents: mk([1, 2, 3])});
  const {host} = await panel({sid: "e_8", field: fieldOf([x])});
  const seats = (y) => find(find(find(node(host, y), cls("xcorner"))[0], cls("xcol"))[0], cls("xmark")).filter((m) => !m.dataset.more).map((m) => m.dataset.mark);
  const first = seats(x);
  assert.deepEqual(first.slice(0, 3), ["r1", "r2", "r3"]);
  assert.ok(first.length < 28);
  assert.deepEqual(seats({...x, subagents: mk([9, 3, 5])}), first);
  assert.deepEqual(seats({...x, subagents: mk([3, 9, 1])}), first);
});

test("a subagent id that is not a string still has a bead, a card and a press", async () => {
  const x = session({id: "e_9", subagents: [kid(7, "running", 1), kid(8, "done", 2)]});
  const f = fieldOf([x]);
  const {host} = await panel({sid: "e_9", field: f});
  const beads = marksOf(node(host, x));
  assert.deepEqual(beads.map((b) => b.dataset.mark), ["7", "8"]);
  const card = host.edgePart(beads[0]).card();
  assert.match(card.map((n) => n.textContent).join(" | "), /do 7 \| running/);
  host.edgePart(beads[1]).press({});
  assert.equal(f.opened.at(-1)[0], "e_9");
  assert.deepEqual(marksOf(node(host, x)).filter((m) => find(m, cls("sm-lit")).length).map((m) => m.dataset.mark), ["8"]);
});

test("a running bead moves up only when an earlier running subagent ends, not when a step happens", async () => {
  const mk = (first, step = 0) => [kid("r1", first, 1, {endedAt: 50}), kid("r2", "running", 2, {lastAt: step}), kid("r3", "running", 3)];
  const x = session({id: "e_10", subagents: mk("running")});
  const {host} = await panel({sid: "e_10", field: fieldOf([x])});
  const order = (y) => marksOf(node(host, y)).map((m) => m.dataset.mark);
  assert.deepEqual(order(x), ["r1", "r2", "r3"]);
  assert.deepEqual(order({...x, subagents: mk("running", 99)}), ["r1", "r2", "r3"], "a step of r2 moves nothing");
  assert.deepEqual(order({...x, subagents: mk("done")}), ["r2", "r3", "r1"], "r1 ended: the running ones before it are gone, so r2 and r3 move up and r1 takes the ended ones' place");
});

test("a numeric subagent id is lit in the Rail node and in the list once the panel is opened at it", async () => {
  const subs = [{id: 7, state: "running", startedAt: 1, description: "do 7", lastStep: "step 7"}, {id: 8, state: "done", startedAt: 2, description: "do 8"}];
  const x = session({id: "e_11", subagents: subs});
  const f = fieldOf([x], {subagentNodes: "rail"});
  const made = await panel({sid: "e_11", field: f, replies: [{readable: true, subagents: subs}]});
  made.draw();
  await settle();
  const pills = (y) => find(node(made.host, y), cls("subn"));
  assert.deepEqual(pills(x).map((p) => cls("subn-focus")(p)), [false, false]);
  made.host.edgePart(pills(x)[1]).press({});
  assert.deepEqual(pills(x).map((p) => cls("subn-focus")(p)), [false, true], "the focus carries the id as a string");
  assert.deepEqual(find(made.draw().mount, cls("sub-focus")).map((li) => li.textContent.startsWith("do 8")), [true]);
});

test("the Rail takes room under the face for its pills; the Tab hangs from the bottom-right border", async () => {
  const x = session({id: "e_2", subagents: [kid("a1", "running", 1), kid("a2", "failed", 2)]});
  const rail = fieldOf([x], {subagentNodes: "rail"});
  const g = node((await panel({sid: "e_2", field: rail})).host, x, 2);
  assert.equal(g.L.room, (6 + 2 * 21) * 2);
  assert.deepEqual(find(g, cls("xcorner")), []);
  assert.deepEqual(find(g, cls("subn")).map((p) => p.dataset.sub), ["a1", "a2"]);
  assert.deepEqual(find(g, cls("sub-name")).map((t) => t.text), ["do a1", "do a2"]);

  const tab = fieldOf([x], {subagentNodes: "tab"});
  const t = node((await panel({sid: "e_2", field: tab})).host, x);
  assert.equal(t.L.room, 0);
  const [opener] = find(t, cls("subx"));
  assert.ok(cls("xpart")(opener));
  assert.equal(opener.dataset.list, "all");
  assert.deepEqual(find(opener, cls("tab-n")).map((n) => n.text), ["1", "1"]);
  assert.deepEqual(find(t, cls("xcorner")), [], "the Tab draws no corner mark");
});

test("with subagentsTree off, or no subagent shown, the node has no marks", async () => {
  const x = session({id: "e_3", subagents: [kid("a1", "done", 1)], turnStartedAt: 5});
  for (const [subagentsTree, subagentNodes] of [["off", "beads"], ["running", "beads"], ["off", "rail"], ["running", "tab"]]) {
    const f = fieldOf([x], {subagentsTree, subagentNodes});
    const g = node((await panel({sid: "e_3", field: f})).host, x);
    assert.deepEqual([find(g, cls("xedge")).length, find(g, cls("xcorner")).length], [0, 0], `${subagentsTree} ${subagentNodes}`);
  }
});

test("a press on the Tab opens the list under it, a second press closes it; a row opens the session at that subagent", async () => {
  const x = session({id: "e_4", subagents: [kid("a1", "done", 1), kid("a2", "running", 2), kid("a3", "done", 3, {parentId: "a2"})]});
  const f = fieldOf([x], {subagentNodes: "tab"});
  const {host} = await panel({sid: "e_4", field: f});
  let g = node(host, x);
  host.edgePart(find(g, cls("subx"))[0]).press({});
  const pop = f.body.kids[0];
  assert.ok(cls("xlayer-popover")(pop));
  assert.match(find(pop, cls("subpop-h"))[0].text, /^subagents · 2 running · 1 done|^subagents · 1 running · 2 done/);
  // Running first; a subagent's own subagent under it.
  const rows = find(pop, cls("subpop-row"));
  assert.deepEqual(rows.map((r) => find(r, cls("sub-name"))[0].text), ["do a2", "do a3", "do a1"]);
  // The Tab says it is open, and the list follows the Tab of the next draw.
  g = node(host, x);
  host.sweep();
  assert.equal(f.body.kids.length, 1);
  assert.ok(cls("subx-open")(find(g, cls("subx"))[0]));
  host.edgePart(find(g, cls("subx"))[0]).press({});
  host.sweep();
  assert.equal(f.body.kids.length, 0);
  // A row press: the list closes, and the panel opens at that subagent.
  host.edgePart(find(node(host, x), cls("subx"))[0]).press({});
  find(f.body.kids[0], cls("subpop-row"))[1].attrs.onclick({stopPropagation() {}});
  assert.equal(f.body.kids.length, 0);
  assert.deepEqual(f.opened, [["e_4", {tab: "activity"}]]);
  assert.equal(host.focus("e_4").subagent, "a3");
});

test("the list lights the row of the subagent the panel is open at", async () => {
  const x = session({id: "e_4b", subagents: [kid("a1", "done", 1), kid("a2", "running", 2)]});
  const f = fieldOf([x], {subagentNodes: "tab"});
  const {host} = await panel({sid: "e_4b", field: f});
  const lit = () => find(f.body.kids[0], cls("subpop-row")).filter(cls("sub-lit")).map((r) => find(r, cls("sub-name"))[0].text);
  host.edgePart(find(node(host, x), cls("subx"))[0]).press({});
  assert.deepEqual(lit(), []);
  find(f.body.kids[0], cls("subpop-row"))[1].attrs.onclick({});
  host.edgePart(find(node(host, x), cls("subx"))[0]).press({});
  assert.deepEqual(lit(), ["do a1"]);
  // Another session picked: the focus is gone, and the open list lights nothing at the next draw.
  f.picked = "s_other";
  node(host, x);
  host.sweep();
  assert.deepEqual(lit(), []);
});

test("a Rail pill with a long name still says +N for the subagents under it", async () => {
  const subs = [kid("a1", "running", 1, {description: "Research agent workflow solutions"})];
  for (let i = 2; i <= 6; i++) subs.push(kid(`b${i}`, "running", i, {parentId: "a1"}));
  for (let i = 7; i <= 12; i++) subs.push(kid(`c${i}`, "running", i, {parentId: "b2"}));
  const x = session({id: "e_long", subagents: subs});
  const rail = fieldOf([x], {subagentNodes: "rail"});
  const g = node((await panel({sid: "e_long", field: rail})).host, x);
  const names = find(g, cls("sub-name")).map((t) => t.text);
  assert.equal(names.length, 1);
  assert.match(names[0], / \+11$/);
});

// The test host measures 6 px a glyph, wider than the 5 px a glyph that `ctx.text.fit` counts.
test("a Rail pill cuts its name and step by measured width: the step ends before bg, or inside the pill, at each scale", async () => {
  const long = {description: "Research agent workflow solutions and frameworks", lastStep: "WebSearch(agent workflow frameworks and more)"};
  const x = session({id: "e_bg", subagents: [kid("a1", "running", 1, {...long, background: true}), kid("a2", "running", 2, long)]});
  const {host} = await panel({sid: "e_bg", field: fieldOf([x], {subagentNodes: "rail"})});
  const end = (t) => t.attrs.x + t.text.length * 6;
  for (const sc of [1, 2]) {
    const g = node(host, x, sc);
    const pill = (id) => find(g, (n) => n.dataset.sub === id)[0];
    const parts = (p) => ({box: find(p, cls("pill"))[0].attrs, name: find(p, cls("sub-name"))[0], step: find(p, cls("sub-step"))[0]});

    const bg = parts(pill("a1")), [label] = find(pill("a1"), cls("pill-bg"));
    const bgStart = label.attrs.x - label.text.length * 6;
    assert.match(bg.name.text, /^Res.*…$/);
    assert.ok(end(bg.name) < bg.step.attrs.x, `at ${sc}: name ends at ${end(bg.name)}, step starts at ${bg.step.attrs.x}`);
    assert.match(bg.step.text, /^WebSe.*…$/);
    assert.ok(end(bg.step) < bgStart, `at ${sc}: step ends at ${end(bg.step)}, bg starts at ${bgStart}`);

    const fg = parts(pill("a2"));
    assert.match(fg.step.text, /^WebSe.*…$/);
    assert.ok(end(fg.step) < fg.box.x + fg.box.width, `at ${sc}: step ends at ${end(fg.step)}, pill at ${fg.box.x + fg.box.width}`);
  }
});

test("with the subagents extension off, a session node has no edge marks and a list view no rows", async () => {
  const x = session({id: "e_off", subagents: [kid("a1", "running", 1), kid("a2", "done", 2)]});
  for (const style of ["beads", "rail", "tab"]) {
    const f = fieldOf([x], {subagentNodes: style});
    const {host} = await panel({sid: "e_off", field: f, status: "off"});
    const g = node(host, x);
    assert.equal(find(g, cls("xedge")).length, 0);
    assert.equal(find(g, cls("xpart")).length, 0);
    assert.equal(find(g, cls("xcorner")).length, 0);
    assert.equal(g.L.room ?? 0, 0);
    assert.equal(f.body.kids.length, 0);
  }
});

test("the hover card of a bead says its name, state and step; the Tab's says the counts", async () => {
  const x = session({id: "e_5", subagents: [kid("a1", "running", 1), kid("a2", "done", 2, {parentId: "a1"})]});
  const f = fieldOf([x]);
  const {host} = await panel({sid: "e_5", field: f});
  const bead = marksOf(node(host, x)).find((m) => m.dataset.mark === "a1");
  const card = host.edgePart(bead).card();
  const text = card.map((n) => n.textContent).join(" | ");
  assert.match(text, /do a1 \| running.* \| step a1 \| 1 subagent of its own · 1 done \| click: open its session at Subagents/);
  f.settings.subagentNodes = "tab";
  const tab = find(node(host, x), cls("subx"))[0];
  assert.match(host.edgePart(tab).card().map((n) => n.textContent).join(" | "), /^1 subagent \| 1 running \| click: list them$/);
});
