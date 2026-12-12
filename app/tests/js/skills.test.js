"use strict";
// The built-in skills page half, through the real page host. The module keeps its reads and its card
// state per session across tests, so each test uses its own session id.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/skills/page.js");
const NOW = 1760000000;

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", style: {},
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
    },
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
const fieldOf = (sessions, settings = {}) => ({sessions, settings: {skillsTree: "all", skillNodes: "rail", ...settings},
  picked: null, opened: [], body: h("body", {})});
const use = (short, at, more = {}) => ({name: short, short, origin: "model", at, turn: null, subagentId: null, subagentLabel: null, ...more});
const session = (more = {}) => ({id: "s_1", agent: "claude", name: "fix tests", liveness: "alive", ...more});

async function page({sid, replies = [], field = null, status = "loaded"}) {
  const calls = [];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.skills"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [{id: "skills", name: "Skills", status, source: "built-in", version: 1,
          oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}}]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/skills/page.js" ? import(PAGE) : null),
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
    reveal: () => {},
  });
  await host.boot();
  const draw = (x = session({id: sid})) => {
    const [dt, dd] = host.panelSections(x, "activity").flat();
    return {dt, dd, mount: dd.kids[0]};
  };
  return {host, calls, draw};
}
const node = (host, x, sc = 1) => {
  const L = host.measureNode(x, {sc, width: 270 * sc});
  return Object.assign(host.drawNode(x, {x: 0, y: 0, w: L.w, h: L.h}, {sc, measured: L}), {L});
};
const many = (n, more = {}) => Array.from({length: n}, (_, i) => use(`skill-${i}`, 100 + i * 10, more));

test("the Rail takes room on the node's right; the face keeps its width; one pill per skill at its first use", async () => {
  const x = session({id: "k_1", skills: [use("tdd", 30), use("grilling", 10), use("tdd", 50, {origin: "human"})]});
  const f = fieldOf([x]);
  const g = node((await page({sid: "k_1", field: f})).host, x, 2);
  assert.equal(g.L.side > 0, true);
  assert.equal(g.L.w, 540 + g.L.side);
  assert.equal(g.L.h, 116);
  const pills = find(g, cls("skn"));
  assert.deepEqual(pills.map((p) => p.dataset.part), ["grilling", "tdd"]);
  assert.deepEqual(find(g, cls("sk-name")).map((t) => t.text), ["grilling", "tdd"]);
  assert.deepEqual(find(g, cls("sk-count")).map((t) => t.text), ["×1", "×2"]);
  assert.ok(cls("xpart")(pills[0]));
  const [bar] = find(g, cls("sk-pill"));
  assert.equal(bar.attrs.x > 540, true);
});

test("a pill of a skill used by a person and the model has both marks; one used in a subagent has the elbow", async () => {
  const x = session({id: "k_2", skills: [use("tdd", 30, {origin: "human"}), use("tdd", 50, {subagentId: "a1", subagentLabel: "Reviewer"}),
    use("loop", 60, {origin: "scheduled"})]});
  const g = node((await page({sid: "k_2", field: fieldOf([x])})).host, x);
  const [tdd, loop] = find(g, cls("skn"));
  assert.deepEqual(find(tdd, cls("og")).map((n) => n.attrs.class), ["og og-human", "og og-model", "og og-sub"]);
  assert.deepEqual(find(loop, cls("og")).map((n) => n.attrs.class), ["og og-scheduled"]);
});

test("the Rail folds into +N more after four pills; a fold of one shows it", async () => {
  const f5 = session({id: "k_3", skills: many(5)}), f6 = session({id: "k_3b", skills: many(6)});
  const a = node((await page({sid: "k_3", field: fieldOf([f5])})).host, f5);
  assert.equal(find(a, cls("skn")).length, 5);
  assert.equal(find(a, cls("skx")).length, 0);
  const b = node((await page({sid: "k_3b", field: fieldOf([f6])})).host, f6);
  assert.equal(find(b, cls("skn")).length, 4);
  assert.match(find(b, cls("sk-more"))[0].text, /^\+2 more/);
});

// The test host measures 6 px a glyph, wider than the 5 px a glyph that `ctx.text.fit` counts.
test("a Rail pill cuts a long name by measured width: it ends before the count, at each scale", async () => {
  const x = session({id: "k_long", skills: [use("superpowers-writing-implementation-plans", 30)]});
  const {host} = await page({sid: "k_long", field: fieldOf([x])});
  for (const sc of [1, 2]) {
    const g = node(host, x, sc);
    const [name] = find(g, cls("sk-name")), [count] = find(g, cls("sk-count"));
    const countStart = count.attrs.x - count.text.length * 6;
    assert.match(name.text, /^superpowers.*…$/);
    assert.ok(name.attrs.x + name.text.length * 6 < countStart, `at ${sc}: name ends at ${name.attrs.x + name.text.length * 6}, count starts at ${countStart}`);
  }
});

test("the Tab takes no room: one tab that counts the skills", async () => {
  const x = session({id: "k_4", skills: [use("tdd", 30), use("loop", 40, {origin: "scheduled"})]});
  const f = fieldOf([x], {skillNodes: "tab"});
  const g = node((await page({sid: "k_4", field: f})).host, x);
  assert.equal((g.L.side || 0) + g.L.room, 0);
  const [tab] = find(g, cls("skx"));
  assert.equal(tab.dataset.part, "tab");
  assert.deepEqual(find(tab, cls("sk-tab-n")).map((n) => n.text), ["2"]);
  assert.deepEqual(find(tab, cls("sk-tab-s")).map((n) => n.text), ["skills"]);
});

test("Off draws nothing; Recent keeps the uses from the newest turn's start", async () => {
  const x = session({id: "k_5", skills: [use("old", 10), use("now", 60)], turnStartedAt: 50});
  const off = node((await page({sid: "k_5", field: fieldOf([x], {skillsTree: "off"})})).host, x);
  assert.deepEqual([find(off, cls("xedge")).length, off.L.side || 0], [0, 0]);
  const recent = node((await page({sid: "k_5", field: fieldOf([x], {skillsTree: "recent"})})).host, x);
  assert.deepEqual(find(recent, cls("sk-name")).map((t) => t.text), ["now"]);
  const none = session({id: "k_5b", skills: []});
  assert.equal(find(node((await page({sid: "k_5b", field: fieldOf([none])})).host, none), cls("xedge")).length, 0);
});

test("a press on a pill or the tab opens the timeline card, a second press closes it", async () => {
  for (const style of ["rail", "tab"]) {
    const x = session({id: `k_6${style}`, skills: [use("tdd", 30, {name: "mk:tdd"}), use("loop", 40, {origin: "scheduled"}), use("tdd", 50, {name: "mk:tdd", origin: "human"})]});
    const f = fieldOf([x], {skillNodes: style});
    const {host} = await page({sid: x.id, field: f});
    const g = node(host, x);
    host.edgePart(find(g, cls("skn")).concat(find(g, cls("skx")))[0]).press({});
    const pop = f.body.kids[0];
    assert.ok(cls("xlayer-popover")(pop));
    assert.match(find(pop, cls("sk-pophead"))[0].text, /^skills · 2 skills · 3 uses$/);
    const rows = find(pop, cls("tl-row"));
    assert.deepEqual(rows.map((r) => [find(r, cls("tl-name"))[0].text, find(r, cls("tl-full"))[0].text, find(r, cls("sk-n"))[0].text]),
      [["tdd", "mk:tdd", "×2"], ["loop", "", "×1"]]);
    host.edgePart(find(node(host, x), cls("skn")).concat(find(node(host, x), cls("skx")))[0]).press({});
    host.sweep();
    assert.equal(f.body.kids.length, 0);
  }
});

test("the card opens a row to each use: time, origin and the subagent that used it", async () => {
  const x = session({id: "k_7", skills: [use("tdd", 30, {origin: "human"}), use("tdd", 50, {subagentId: "a1", subagentLabel: "Reviewer"})]});
  const f = fieldOf([x]);
  const {host} = await page({sid: "k_7", field: f});
  host.edgePart(find(node(host, x), cls("skn"))[0]).press({});
  // The pressed pill's row is open at once: its uses follow.
  const uses = find(f.body.kids[0], cls("sk-uses"))[0];
  assert.deepEqual(find(uses, (n) => n.tag === "li").map((li) => find(li, cls("sk-o"))[0].text + " " + find(li, cls("sk-in"))[0].text),
    ["human in the session", "model in subagent “Reviewer”"]);
  find(f.body.kids[0], cls("tl-row"))[0].attrs.onclick({});
  assert.equal(find(f.body.kids[0], cls("sk-uses")).length, 0);
});

test("a long timeline folds at six and shows the rest on +N more", async () => {
  const x = session({id: "k_8", skills: many(9)});
  const f = fieldOf([x], {skillNodes: "tab"});
  const {host} = await page({sid: "k_8", field: f});
  host.edgePart(find(node(host, x), cls("skx"))[0]).press({});
  assert.equal(find(f.body.kids[0], cls("tl-row")).length, 6);
  const [more] = find(f.body.kids[0], cls("tl-more"));
  assert.match(more.textContent, /^\+3 more · skill-6, skill-7, skill-8/);
  more.attrs.onclick({});
  assert.equal(find(f.body.kids[0], cls("tl-row")).length, 9);
});

test("the hover card of a pill says its names and counts; the tab's lists the skills", async () => {
  const x = session({id: "k_9", skills: [use("tdd", 30, {name: "mk:tdd", origin: "human"}), use("tdd", 50, {name: "mk:tdd"})]});
  const f = fieldOf([x]);
  const {host} = await page({sid: "k_9", field: f});
  const pill = find(node(host, x), cls("skn"))[0];
  assert.match(host.edgePart(pill).card().map((n) => n.textContent).join(" | "), /mk:tdd.*×2 \| first used .* · 1 human · 1 model \| click: the timeline/);
  f.settings.skillNodes = "tab";
  const tab = find(node(host, x), cls("skx"))[0];
  assert.equal(host.edgePart(tab).card().map((n) => n.textContent).join(" | "), "1 skill · 2 uses | tdd ×2 | click: the timeline");
});

test("with the skills extension off, a session node has no right room and no edge", async () => {
  const x = session({id: "k_off", skills: many(3)});
  const {host} = await page({sid: "k_off", field: fieldOf([x]), status: "off"});
  const g = node(host, x);
  assert.deepEqual([find(g, cls("xedge")).length, g.L.side || 0], [0, 0]);
});

test("the panel section is empty until the read gives uses; one row each in time order, then the count heading", async () => {
  const {calls, draw} = await page({sid: "k_10", replies: [{readable: true, skills: [
    use("loop", 60, {origin: "scheduled"}),
    use("tdd", 30, {name: "mk:tdd", origin: "human"}),
    use("review", 70, {subagentId: "a1", subagentLabel: "Reviewer"})]}]});
  const first = draw();
  assert.equal(first.dt.attrs.class, "xsection-dt");
  assert.deepEqual(first.mount.kids, []);
  assert.deepEqual(calls, [["session.skills", {sessionId: "k_10"}]]);
  await settle();
  const rows = find(first.mount, cls("sku-l"));
  assert.equal(rows.length, 3);
  assert.match(rows[0].textContent, /tdd.*human.*mk:tdd/);
  assert.match(rows[1].textContent, /loop.*scheduled/);
  assert.match(rows[2].textContent, /review.*model.*in Reviewer/);
  assert.equal(draw().dt.text, "skills (3)");
});

test("a session with no skill use, or no transcript, has no panel rows; a failed read says so", async () => {
  const none = await page({sid: "k_11", replies: [{readable: true, skills: []}]});
  none.draw();
  await settle();
  assert.deepEqual(find(none.draw().mount, cls("sku-l")), []);
  const unread = await page({sid: "k_12", replies: [{readable: false, skills: []}]});
  unread.draw();
  await settle();
  assert.deepEqual(unread.draw().mount.kids, []);
  const failed = await page({sid: "k_13", replies: [new Error("daemon gone")]});
  failed.draw();
  await settle();
  assert.deepEqual(failed.draw().mount.kids, []);
});

test("a live session is read again after 5 s, and an ended one only once", async () => {
  const reply = {readable: true, skills: [use("tdd", 5)]};
  const {calls, draw} = await page({sid: "k_14", replies: [reply, reply, reply]});
  draw();
  await settle();
  draw();
  assert.equal(calls.length, 1);
  const realNow = Date.now;
  Date.now = () => realNow() + 6000;
  try { draw(); } finally { Date.now = realNow; }
  assert.equal(calls.length, 2);
  await settle();
  draw(session({id: "k_14", liveness: "exited"}));
  await settle();
  draw(session({id: "k_14", liveness: "exited"}));
  assert.equal(calls.length, 3);
});
