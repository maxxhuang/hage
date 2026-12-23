"use strict";
// The built-in background-jobs page half, through the real page host, beside the subagents half.
// The modules keep their reads per session across tests, so each test uses its own session id.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/background-jobs/page.js");
const SUBAGENTS = path.join(__dirname, "../../src/hage/extensions/subagents/page.js");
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

const session = (more = {}) => ({id: "s_1", agent: "claude", name: "fix tests", liveness: "alive", ...more});
const manifest = (id, name, status = "loaded") => ({id, name, status, source: "built-in", version: 1, oldestVersion: 1,
  page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}});

// The page around the Constellation: session forms, core settings, the pick and what opened.
const fieldOf = (sessions, settings = {}) => ({sessions, settings: {subagentsTree: "all", subagentNodes: "rail", ...settings},
  picked: null, opened: []});

async function panel({sid, jobs = [], subagents = [], field = null, status = "loaded"}) {
  const calls = [];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.subagents", "session.backgroundJobs"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [manifest("background-jobs", "Background jobs", status), manifest("subagents", "Subagents")]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/background-jobs/page.js" ? import(PAGE)
      : url === "/ext/subagents/page.js" ? import(SUBAGENTS) : null),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        const r = (name === "session.backgroundJobs" ? jobs : subagents).shift();
        if (r instanceof Error) throw r;
        return r;
      },
      focus: () => null,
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
    body: () => h("body", {}),
  });
  await host.boot();
  const draw = (x = session({id: sid})) => host.panelSections(x, "activity")
    .map(([dt, dd]) => ({dt, dd, mount: dd.kids[0]}));
  const jobsOf = (x) => draw(x).find((s) => s.dt.dataset.ext === "background-jobs");
  return {host, calls, draw, jobsOf};
}

test("the section comes after the subagents section, empty until the read gives a job, then one row each", async () => {
  const {calls, draw, jobsOf} = await panel({sid: "s_1",
    jobs: [{readable: true, backgroundJobs: [{id: "bq1", label: "Run the tests", how: "asked", state: "failed",
      exitCode: 2, output: "/tmp/t/bq1.output", startedAt: NOW, endedAt: NOW + 60}]}],
    subagents: [{readable: true, subagents: []}]});
  const first = draw();
  assert.deepEqual(first.map((s) => s.dt.dataset.ext), ["subagents", "background-jobs"]);
  const mine = jobsOf();
  assert.deepEqual(mine.mount.kids, []);
  assert.deepEqual(calls.filter(([n]) => n === "session.backgroundJobs"), [["session.backgroundJobs", {sessionId: "s_1"}]]);
  await settle();
  const after = draw();
  assert.equal(after.at(-1).dt.text, "background jobs (1)");
  const rows = find(after.at(-1).mount, cls("job-l"));
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /Run the tests.*failed.*exit 2.*ran 1 m.*\/tmp\/t\/bq1\.output/);
});

test("a session with no jobs, or no transcript, shows no section", async () => {
  const none = await panel({sid: "s_2", jobs: [{readable: true, backgroundJobs: []}]});
  none.draw();
  await settle();
  assert.deepEqual(none.jobsOf().mount.kids, []);
  const unread = await panel({sid: "s_3", jobs: [{readable: false, backgroundJobs: []}]});
  unread.draw();
  await settle();
  assert.deepEqual(unread.jobsOf().mount.kids, []);
});

test("a live session is read again after 5 s, and an ended one only once", async () => {
  const reply = {readable: true, backgroundJobs: [{id: "bq1", state: "done"}]};
  const {calls, draw} = await panel({sid: "s_4", jobs: [reply, reply, reply]});
  const reads = () => calls.filter(([n]) => n === "session.backgroundJobs").length;
  draw();
  await settle();
  draw();
  assert.equal(reads(), 1);
  const realNow = Date.now;
  Date.now = () => realNow() + 6000;
  try { draw(); } finally { Date.now = realNow; }
  assert.equal(reads(), 2);
  await settle();
  draw(session({id: "s_4", liveness: "exited"}));
  await settle();
  draw(session({id: "s_4", liveness: "exited"}));
  assert.equal(reads(), 3);
});

test("rows: start order, label, state, exit code and age", async () => {
  const {view} = await import(PAGE);
  assert.equal(view(null, NOW), null);
  assert.equal(view({readable: true, backgroundJobs: []}, NOW), null);
  assert.equal(view({readable: false, backgroundJobs: []}, NOW), null);
  const v = view({readable: true, backgroundJobs: [
    {id: "bq1", label: "Run the tests", how: "asked", state: "running", exitCode: null,
      output: "/tmp/bq1.output", startedAt: NOW - 125},
    {id: "bm1", label: "make all", how: "moved", state: "done", exitCode: 0, output: null,
      startedAt: NOW - 600, endedAt: NOW - 360},
    {id: "bq2", state: "weird"}]}, NOW);
  assert.equal(v.heading, "background jobs (3)");
  assert.deepEqual(v.rows, [
    {id: "bq2", label: "bq2", how: "", kind: "", state: "running", exit: "", age: "", output: "", note: "", subagent: ""},
    {id: "bm1", label: "make all", how: "moved", kind: "", state: "done", exit: "exit 0", age: "ran 4 m", output: "", note: "", subagent: ""},
    {id: "bq1", label: "Run the tests", how: "asked", kind: "", state: "running", exit: "", age: "2 m", output: "/tmp/bq1.output", note: "", subagent: ""}]);
});

test("an omp process row says it is a process, and gives the reader's note", async () => {
  const {draw, jobsOf} = await panel({sid: "s_5",
    jobs: [{readable: true, backgroundJobs: [
      {id: "forward", kind: "process", label: "forward", how: "asked", state: "ended", exitCode: null,
        output: null, startedAt: NOW, endedAt: null, note: "omp's daemon keeps no record of it"},
      {id: "bg_1", kind: "bash", label: "make", how: "asked", state: "done", exitCode: 0, startedAt: NOW + 1}]}]});
  draw();
  await settle();
  const rows = find(jobsOf().mount, cls("job-l"));
  assert.match(rows[0].textContent, /forward.*ended.*asked.*process.*omp's daemon keeps no record of it/);
  assert.doesNotMatch(rows[1].textContent, /process/);
});

test("a job that a subagent started names that subagent", async () => {
  const {draw, jobsOf} = await panel({sid: "s_6",
    jobs: [{readable: true, backgroundJobs: [
      {id: "bq1", label: "ls", how: "asked", state: "done", exitCode: 0, startedAt: NOW, subagentId: null},
      {id: "bs1", label: "Sleep then fail", how: "asked", state: "failed", exitCode: 3, startedAt: NOW + 1,
        subagentId: "a1", subagentLabel: "Job probe"}]}]});
  draw();
  await settle();
  const rows = find(jobsOf().mount, cls("job-l"));
  assert.deepEqual(rows.map((r) => find(r, cls("job-sub")).map((n) => n.text)), [[], ["in Job probe"]]);
});

// ---------------------------------------------------------------- the job rail on the node (#586)

const node = (host, x, sc = 1) => {
  const L = host.measureNode(x, {sc, width: 270 * sc});
  return Object.assign(host.drawNode(x, {x: 0, y: 0, w: 270 * sc, h: L.h}, {sc, measured: L}), {L});
};
const secs = () => Date.now() / 1000;
// The session form's `jobs` (level 78): the background-jobs row field `running`, newest first.
const running = (...jobs) => ({count: jobs.length, newest: jobs[0].label, jobs});
const job = (id, label, ago, subagentLabel = null) => ({id, label, startedAt: secs() - ago, subagentLabel});
const jobRail = (g) => find(g, (n) => n.dataset?.ext === "background-jobs" && cls("xedge")(n));

test("running jobs hang on a rail under the face: one pill each, newest first, with its label and age", async () => {
  const x = session({id: "r_1", jobs: running(job("4242", "just check", 125), job("17", "npm run dev", 3600))});
  const {host} = await panel({sid: "r_1", field: fieldOf([x])});
  const g = node(host, x, 2);
  assert.equal(g.L.room, (6 + 2 * 21) * 2);
  const [rail] = jobRail(g);
  assert.equal(rail.dataset.key, "jobs");
  const pills = find(rail, cls("jobn"));
  assert.deepEqual(pills.map((p) => p.dataset.job), ["4242", "17"]);
  assert.ok(pills.every(cls("xpart")));
  assert.deepEqual(find(rail, cls("jn-name")).map((t) => t.text), ["just check", "npm run dev"]);
  assert.deepEqual(find(rail, cls("jn-age")).map((t) => t.text), ["2 m", "1 h"]);
});

// The test host measures 6 px a glyph, wider than the 5 px a glyph that `ctx.text.fit` counts.
test("a job pill cuts a long label by measured width: it ends before the age, at each scale", async () => {
  const x = session({id: "r_long", jobs: running(job("9", "uv run --directory app pytest -q -n 4 -m 'not slow' tests/test_cli.py", 125))});
  const {host} = await panel({sid: "r_long", field: fieldOf([x])});
  for (const sc of [1, 2]) {
    const [rail] = jobRail(node(host, x, sc));
    const [name] = find(rail, cls("jn-name")), [age] = find(rail, cls("jn-age"));
    const ageStart = age.attrs.x - age.text.length * 6;
    assert.match(name.text, /^uv run.*…$/);
    assert.ok(name.attrs.x + name.text.length * 6 < ageStart, `at ${sc}: label ends at ${name.attrs.x + name.text.length * 6}, age starts at ${ageStart}`);
  }
});

test("five jobs all show; six fold to four and a +2 more line", async () => {
  const five = Array.from({length: 5}, (_, i) => job(`j${i}`, `job ${i}`, i));
  const x5 = session({id: "r_2", jobs: running(...five)});
  const g5 = node((await panel({sid: "r_2", field: fieldOf([x5])})).host, x5);
  assert.equal(find(g5, cls("jobn")).length, 5);
  assert.equal(find(g5, cls("jn-more")).length, 0);
  assert.equal(g5.L.room, 6 + 5 * 21);

  const six = Array.from({length: 6}, (_, i) => job(`j${i}`, `job ${i}`, i));
  const x6 = session({id: "r_3", jobs: running(...six)});
  const g6 = node((await panel({sid: "r_3", field: fieldOf([x6])})).host, x6);
  assert.deepEqual(find(g6, cls("jobn")).map((p) => p.dataset.job), ["j0", "j1", "j2", "j3"]);
  assert.deepEqual(find(g6, cls("jn-more")).map((t) => t.text), ["+2 more"]);
  assert.equal(g6.L.room, 6 + 4 * 21 + 16);
});

test("a session with no running job has no rail and takes no room", async () => {
  const x = session({id: "r_4", jobs: null});
  const g = node((await panel({sid: "r_4", field: fieldOf([x])})).host, x);
  assert.equal(jobRail(g).length, 0);
  assert.equal(g.L.room ?? 0, 0);
});

test("with the background-jobs extension off, a node with jobs has no rail", async () => {
  const x = session({id: "r_5", jobs: running(job("1", "sleep 60", 5))});
  const g = node((await panel({sid: "r_5", field: fieldOf([x]), status: "off"})).host, x);
  assert.equal(jobRail(g).length, 0);
  assert.equal(g.L.room ?? 0, 0);
});

test("a job pill is apart from a background subagent's: no bg mark, and the two rails do not overlap", async () => {
  const sub = {id: "a1", state: "running", startedAt: 1, description: "probe", background: true};
  const x = session({id: "r_6", jobs: running(job("1", "sleep 60", 5)), subagents: [sub]});
  const g = node((await panel({sid: "r_6", field: fieldOf([x])})).host, x);
  const [jobs] = jobRail(g);
  assert.equal(find(jobs, cls("pill-bg")).length, 0);
  assert.equal(find(jobs, cls("pill")).length, 0);
  const [subs] = find(g, (n) => n.dataset?.ext === "subagents" && cls("xedge")(n));
  assert.equal(find(subs, cls("pill-bg")).length, 1);
  // Each rail's backing starts where the one before it ends.
  const backs = [jobs, subs].map((e) => find(e, cls("under"))[0].attrs);
  const [first, second] = backs.sort((a, b) => a.y - b.y);
  assert.ok(first.y + first.height <= second.y, `${first.y}+${first.height} > ${second.y}`);
  assert.equal(g.L.room, (6 + 21) * 2);
});

test("a pill's hover card says the label, how long it runs and its subagent; a press opens the panel", async () => {
  const x = session({id: "r_7", jobs: running(job("9", "pytest -x", 125, "Job probe"))});
  const f = fieldOf([x]);
  const {host} = await panel({sid: "r_7", field: f});
  const [pill] = find(node(host, x), cls("jobn"));
  const text = host.edgePart(pill).card().map((n) => n.textContent).join(" | ");
  assert.match(text, /^pytest -x \| running · 2 m · in Job probe \| click: open its session at Activity$/);
  host.edgePart(pill).press({});
  assert.deepEqual(f.opened, [["r_7", {tab: "activity"}]]);
});

test("the +N more line's hover card lists the folded jobs", async () => {
  const six = Array.from({length: 6}, (_, i) => job(`j${i}`, `job ${i}`, i));
  const x = session({id: "r_8", jobs: running(...six)});
  const {host} = await panel({sid: "r_8", field: fieldOf([x])});
  const [more] = find(node(host, x), cls("jobx"));
  const text = host.edgePart(more).card().map((n) => n.textContent).join(" | ");
  assert.match(text, /^2 more jobs \| job 4 · job 5 \| click: open its session at Activity$/);
});

// The box of a path made of M, V, H and Q steps, as the Tab draws it.
function pathBox(d) {
  const xs = [], ys = [];
  for (const [, cmd, args] of d.matchAll(/([MVHQ])([^MVHQ]*)/g)) {
    const n = args.trim().split(/[\s,]+/).map(Number);
    if (cmd === "V") ys.push(...n);
    else if (cmd === "H") xs.push(...n);
    else n.forEach((v, i) => (i % 2 ? ys : xs).push(v));
  }
  return {x: Math.min(...xs), y: Math.min(...ys), r: Math.max(...xs), b: Math.max(...ys)};
}
const rectBox = (a) => ({x: a.x, y: a.y, r: a.x + a.width, b: a.y + a.height});
const meets = (p, q) => p.x < q.r && q.x < p.r && p.y < q.b && q.y < p.b;

test("the subagent Tab covers no job pill and no +N more line, for one job and for six", async () => {
  const sub = {id: "a1", state: "running", startedAt: 1, description: "probe"};
  for (const [sid, n] of [["t_1", 1], ["t_5", 5], ["t_6", 6]]) {
    const jobs = Array.from({length: n}, (_, i) => job(`j${i}`, `a long job label number ${i}`, 300 + i));
    const x = session({id: sid, jobs: running(...jobs), subagents: [sub]});
    const {host} = await panel({sid, field: fieldOf([x], {subagentNodes: "tab"})});
    for (const sc of [1, 2]) {
      const g = node(host, x, sc);
      const [tab] = find(g, cls("tab"));
      assert.ok(tab, `${n} jobs at ${sc}: no Tab`);
      const tb = pathBox(tab.attrs.d);
      const [rail] = jobRail(g);
      const marks = [...find(rail, cls("jpill")), ...find(rail, cls("jn-hit"))].map((r) => rectBox(r.attrs));
      assert.equal(marks.length, n > 5 ? 5 : n);
      for (const m of marks) assert.ok(!meets(tb, m), `${n} jobs at ${sc}: Tab ${JSON.stringify(tb)} covers ${JSON.stringify(m)}`);
    }
  }
});

test("with no job, the subagent Tab still hangs from the face's bottom border", async () => {
  const sub = {id: "a1", state: "running", startedAt: 1, description: "probe"};
  const x = session({id: "t_0", jobs: null, subagents: [sub]});
  const {host} = await panel({sid: "t_0", field: fieldOf([x], {subagentNodes: "tab"})});
  const g = node(host, x);
  assert.equal(g.L.room, 0);
  const faceBottom = g.L.h, tabTop = faceBottom - 1;
  const [tab] = find(g, cls("tab"));
  assert.equal(pathBox(tab.attrs.d).y, tabTop);
});
