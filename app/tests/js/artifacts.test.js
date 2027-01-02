"use strict";
// The built-in artifacts page half, through the real page host. The module keeps its reads
// across tests, so each test uses its own session ids.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/artifacts/page.js");
const MANIFEST = require("../../src/hage/extensions/artifacts/extension.json");

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "",
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      toggle: (c, on) => {
        const now = (node.attrs.class || "").split(" ").filter((x) => x && x !== c);
        node.attrs.class = (on ? [...now, c] : now).join(" ");
      },
    },
    style: {setProperty: (k, v) => { node.styleProps = {...node.styleProps, [k]: v}; }},
    append: (...ks) => {
      const added = ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
      for (const k of added) if (typeof k === "object") k.parent = node;
      node.kids.push(...added);
    },
    replaceChildren: (...ks) => { node.kids = []; node.append(...ks); },
    remove: () => { if (node.parent) node.parent.kids = node.parent.kids.filter((k) => k !== node); node.parent = null; },
    focus: () => {},
    addEventListener: (type, fn, capture) => { node.listeners = [...(node.listeners || []), {type, fn, capture}]; },
    replaceWith: (...ks) => {
      const at = node.parent.kids.indexOf(node);
      node.parent.kids.splice(at, 1, ...ks);
      node.parent = null;
    },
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
// The panel's Open, which opens the artifacts window; a row's Open opens the artifact.
const windowOpen = (node) => find(node, cls("art-window-open"));
const button = (node, text) => find(node, (n) => n.tag === "button" && n.textContent === text);
const settle = () => new Promise((r) => setTimeout(r, 0));

const form = (id, more = {}) => ({id, agent: "claude", line: `live ${id}`, liveness: "alive", taskId: null, ...more});
const art = (id, sessionId, more = {}) => ({id, sessionId, extractor: "artifacts.file", value: `/w/${id}.md`,
  body: null, kind: "file", mediaType: "text/markdown", how: "written", title: null, status: "found",
  firstAt: 1760000000, lastAt: 1760000000, count: 1, ref: null, gone: false, ...more});
const label = (more = {}) => ({name: null, agent: "claude", cwd: "/w", taskId: null, task: null, forgottenAt: null, ...more});

// `answer(method, params)` gives the core reply; every call is kept in `calls`.
// `notes`: the daemon half of `artifact-notes` is loaded, and answers its methods.
// `marker`: a page half `marker` (wants artifacts) whose register gets its hage; its `list` method answers `marked()`.
// `polledFirst`: the first poll ends before boot, on a fresh module, as at a page load.
// `own(method, params)` answers the artifacts daemon half (`open`, `opener`); `values` are its settings.
async function page({sessions = [], tasks = [], answer, notes = null, marker = null, marked = () => ({}),
  own = (method) => (method === "opener" ? {reveal: "Show in Finder"} : {opened: "x", refused: null}), values = {},
  redraw = () => {}, polledFirst = false}) {
  const calls = [], notices = [];
  let forms = sessions, emit = null, tab = "activity";
  const body = h("body", {});
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["artifacts.list", "artifacts.status", "artifacts.delete", "artifacts.file", "messages.lookBack"],
    rpc: async (method, params) => {
      if (method === "extensions.list") {
        return {extensions: [{id: "artifacts", name: "Artifacts", status: "loaded", source: "built-in", version: 1,
          oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, settings: MANIFEST.settings, public: {}},
        ...(notes ? [{id: "artifact-notes", name: "Artifact notes", status: "loaded", source: "built-in", version: 1,
          oldestVersion: 1, page: null, needs: {}, settings: [], public: {methods: ["describe", "status"], events: []}}] : []),
        ...(marker ? [{id: "marker", name: "Marker", status: "loaded", source: "local", version: 1, oldestVersion: 1,
          page: {file: "page.js", style: null}, needs: {}, wants: ["artifacts"], settings: [], public: {}}] : [])]};
      }
      if (method === "ext.marker.list") return marked();
      if (method.startsWith("ext.artifacts.")) {
        if (method !== "ext.artifacts.opener") calls.push([method, params]);
        return own(method.slice("ext.artifacts.".length), params);
      }
      if (notes && method.startsWith("ext.artifact-notes.")) {
        calls.push([method, params]);
        return notes(method.slice("ext.artifact-notes.".length), params);
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/artifacts/page.js" ? import(polledFirst ? `${PAGE}?load=${Date.now()}` : PAGE) : url === "/ext/marker/page.js" ? {default: marker} : null),
    addStyle: () => {},
    stream: (onLine) => { emit = onLine; return new Promise(() => {}); },
    redraw, reload: () => {}, warn: (w) => notices.push(w),
    later: (fn, ms) => setTimeout(fn, ms).unref(),
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        return answer(name, params || {});
      },
      sessions: () => forms, tasks: () => tasks, setting: () => null, currentPanelTab: () => tab,
      open: () => {}, agentIcon: () => null,
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {width: (t) => t.length * 5},
    body: () => body, focused: () => null,
  });
  if (polledFirst) host.polled();
  await host.boot();
  host.settingsValues({artifacts: values});
  const polled = async (next = forms) => { forms = next; host.polled(); await settle(); };
  // The daemon's page hint after a feed write, a status change or a delete.
  const changed = async (sessionId) => {
    if (!emit) await polled();
    emit({event: "artifacts.changed", data: {sessionId}});
    await settle();
  };
  // A core event as the page gets it, for example `messages.lookedBack`.
  const hint = async (event, data) => {
    if (!emit) await polled();
    emit({event, data});
    await settle();
  };
  // The open artifacts window, or undefined.
  const win = () => body.kids[0];
  // The tab the session panel shows, as conversation.js says it.
  const onTab = (next) => { tab = next; };
  return {host, calls, notices, polled, changed, hint, win, onTab};
}

test("the badge counts each session's kept / new artifacts, from one list call per poll", async () => {
  const {host, calls, polled} = await page({
    sessions: [form("b_1"), form("b_2"), form("b_4")],
    answer: (m, p) => ({artifacts: [art(1, "b_1"), art(2, "b_1"), art(4, "b_1", {status: "kept"}), art(3, "b_2", {status: "found"}),
      art(5, "b_4", {status: "kept"})], sessions: {}, gaps: []}),
  });
  await polled();
  assert.deepEqual(calls, [["artifacts.list", {status: ["found", "kept"], forgotten: true}]]);
  const badge = (sid) => host.measureNode(form(sid), {sc: 1, width: 270}).host.d.badges.find((b) => b.ext === "artifacts");
  assert.deepEqual([badge("b_1").text, badge("b_1").tone], ["1/2", "info"]);
  assert.match(badge("b_1").title, /^1 kept \/ 2 new artifacts/);
  assert.equal(badge("b_2").text, "0/1");
  assert.deepEqual([badge("b_4").text, badge("b_4").tone], ["1/0", "quiet"]);
  assert.equal(badge("b_3"), undefined);
});

test("a page load whose first poll ends before the page halves load draws both badges, with no later poll", async () => {
  const drawn = [];
  let count, loaded = false;
  const counted = new Promise((done) => { count = done; });
  const {host} = await page({
    sessions: [form("l_1", {taskId: "t_1"})], tasks: [{id: "t_1", name: "web"}], polledFirst: true,
    answer: () => counted, redraw: () => { if (loaded) drawn.push(texts()); },
  });
  function texts() {
    const hub = host.hubBadges({id: "t_1", name: "web"}, {x: 0, y: 0});
    return {node: host.measureNode(form("l_1", {taskId: "t_1"}), {sc: 1, width: 270}).host.d.badges.map((b) => b.text),
      hub: find(hub, (n) => n.tag === "text").map((n) => n.text)};
  }
  loaded = true;
  count({artifacts: [art(80, "l_1"), art(81, "l_1", {status: "kept"})], sessions: {}, gaps: []});
  await settle();
  assert.deepEqual(drawn, [{node: ["1/1"], hub: ["1/1"]}]);
});

test("a count read that fails is read again with no later poll, and the badge comes", async (t) => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  const flush = () => new Promise((r) => setImmediate(r));
  let down = true;
  const {host, calls} = await page({
    sessions: [form("f_1")], polledFirst: true,
    answer: () => { if (down) throw new Error("timeout"); return {artifacts: [art(90, "f_1")], sessions: {}, gaps: []}; },
  });
  const texts = () => host.measureNode(form("f_1"), {sc: 1, width: 270}).host.d.badges.map((b) => b.text);
  await flush();
  assert.deepEqual([calls.length, texts()], [1, []]);
  down = false;
  t.mock.timers.tick(30000);
  await flush();
  assert.deepEqual([calls.length, texts()], [2, ["0/1"]]);
});

test("a poll inside the 30 s limit is counted when the limit ends, so a lost hint does not hide the badge", async (t) => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  const flush = () => new Promise((r) => setImmediate(r));
  let found = [];
  const {host, calls} = await page({sessions: [form("g_1")], polledFirst: true,
    answer: () => ({artifacts: found, sessions: {}, gaps: []})});
  const texts = () => host.measureNode(form("g_1"), {sc: 1, width: 270}).host.d.badges.map((b) => b.text);
  await flush();
  found = [art(91, "g_1")];
  host.polled();
  host.polled();
  await flush();
  assert.deepEqual([calls.length, texts()], [1, []]);
  t.mock.timers.tick(30000);
  await flush();
  assert.deepEqual([calls.length, texts()], [2, ["0/1"]]);
});

test("the artifacts.changed hint counts the badge again at once, and reads the open view and panel again", async () => {
  let found = [art(70, "h_1")];
  const {host, calls, polled, changed} = await page({
    sessions: [form("h_1")],
    answer: (m, p) => ({artifacts: found.filter((a) => !p.sessionId || a.sessionId === p.sessionId), sessions: {}, gaps: []}),
  });
  await polled();
  const badge = () => host.measureNode(form("h_1"), {sc: 1, width: 270}).host.d.badges.find((b) => b.ext === "artifacts");
  const view = host.view("artifacts.list");
  host.panelSections(form("h_1"), "end");
  await settle();
  const before = calls.length;
  found = [art(70, "h_1"), art(71, "h_1")];
  await changed("h_1");
  const asked = (list) => list.map((c) => JSON.stringify(c)).sort();
  assert.deepEqual(asked(calls.slice(before)), asked([
    ["artifacts.list", {}], ["artifacts.list", {sessionId: "h_1"}], ["artifacts.list", {status: ["found", "kept"], forgotten: true}]]));
  assert.equal(badge().text, "0/2");
  assert.equal(rows(view).length, 2);
  assert.equal(rows(host.panelSections(form("h_1"), "end")[0]).length, 2);
});

const rows = (node) => find(node, cls("art-row"));
const group = (node, sid) => find(node, (n) => cls("art-session")(n) && n.dataset.session === sid)[0];

test("the view lists kept and found by session: a live session by its form's name, found marked new, a gone file marked", async () => {
  const {host, calls} = await page({
    sessions: [form("v_1", {line: "fix the parser"})],
    answer: () => ({
      artifacts: [art(10, "v_1", {title: "Plan", value: "/w/plan.md"}), art(11, "v_1", {status: "kept", gone: true}),
        art(12, "v_old", {kind: "url", value: "https://example.com/pr/1", mediaType: null, status: "kept"})],
      sessions: {v_1: label({name: "the description"}), v_old: label({name: "old work", forgottenAt: 1760000000})},
      gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.deepEqual(host.views(), [["artifacts.list", "Artifacts"]]);
  assert.deepEqual(calls[0], ["artifacts.list", {}]);
  assert.match(find(group(view, "v_1"), cls("art-who"))[0].textContent, /fix the parser/);
  assert.match(find(group(view, "v_old"), cls("art-who"))[0].textContent, /old work.*forgotten/);
  const [plan, gone] = rows(group(view, "v_1"));
  assert.match(plan.textContent, /plan\.md/);
  assert.match(plan.textContent, /text\/markdown/);
  assert.ok(cls("art-found")(plan));
  assert.match(plan.textContent, /new/);
  assert.ok(cls("art-gone")(gone));
  assert.match(gone.textContent, /gone/);
  assert.match(rows(group(view, "v_old"))[0].textContent, /https:\/\/example.com\/pr\/1/);
});

test("a file shows its name first and its folder after it; the full path is in the hint", async () => {
  const {host} = await page({
    sessions: [form("n_9")],
    answer: () => ({artifacts: [art(13, "n_9", {value: "/w/deep/notes/plan.md"})], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const name = find(rows(view)[0], cls("art-value"))[0];
  assert.equal(name.textContent, "plan.md");
  assert.match(name.attrs.title, /\/w\/deep\/notes\/plan\.md/);
  assert.equal(find(rows(view)[0], cls("art-dir"))[0].textContent, "/w/deep/notes");
});

test("a file goes by its name, not its Markdown heading, which is in the hint; a URL goes by its title", async () => {
  const {host} = await page({
    sessions: [form("h_1")],
    answer: () => ({artifacts: [art(15, "h_1", {value: "/w/KNOWLEDGE.md", title: "Session Updates"}),
      art(16, "h_1", {kind: "url", value: "https://e.com/pr/1", title: "The PR", mediaType: null})], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const [file, url] = rows(view).map((r) => find(r, cls("art-value"))[0]);
  assert.equal(file.textContent, "KNOWLEDGE.md");
  assert.match(file.attrs.title, /^Session Updates\ncopy \/w\/KNOWLEDGE\.md$/);
  assert.equal(url.textContent, "The PR");
});

test("the table keeps its scroll place when the page draws the view again", async () => {
  const {host} = await page({
    sessions: [form("s_9")],
    answer: () => ({artifacts: [art(14, "s_9")], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const frame = find(view, cls("art-list"))[0];
  frame.scrollTop = 300;
  frame.attrs.onscroll();
  frame.scrollTop = 0;  // a move to the new page tree sets it back
  host.view("artifacts.list");
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(frame.scrollTop, 300);
});

const control = (node, c) => find(node, cls(c))[0];
const choose = async (node, c, value) => {
  const n = control(node, c);
  (n.attrs.onchange)({target: {value, checked: value}});
  await settle();
};

test("the filters ask core for one task, session, kind, media type, text, status, and for forgotten sessions", async () => {
  const {host, calls} = await page({
    sessions: [form("f_1", {name: "fix"})], tasks: [{id: "t_1", name: "parser"}],
    answer: () => ({artifacts: [art(20, "f_1")], sessions: {f_1: label()}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.deepEqual(find(control(view, "art-f-task"), (n) => n.tag === "option").map((o) => o.attrs.value), ["", "t_1"]);
  assert.ok(find(control(view, "art-f-session"), (n) => n.tag === "option").some((o) => o.attrs.value === "f_1"));
  assert.deepEqual(find(control(view, "art-f-status"), (n) => n.tag === "option").map((o) => o.attrs.value),
    ["found", "kept", "shown", "all"]);
  assert.equal(find(control(view, "art-f-status"), (n) => n.tag === "option")[0].text, "new");
  assert.equal(control(view, "art-f-forgotten").attrs.checked, undefined);
  await choose(view, "art-f-task", "t_1");
  await choose(view, "art-f-session", "f_1");
  await choose(view, "art-f-kind", "url");
  await choose(view, "art-f-media", "image/png");
  await choose(view, "art-f-text", "report");
  await choose(view, "art-f-status", "all");
  await choose(view, "art-f-forgotten", true);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {task: "t_1", sessionId: "f_1", kind: "url",
    mediaType: "image/png", text: "report", status: "all", forgotten: true}]);
  await choose(view, "art-f-status", "kept");
  assert.equal(calls.at(-1)[1].status, "kept");
  await choose(view, "art-f-status", "found");
  assert.equal(calls.at(-1)[1].status, "found");
  await choose(view, "art-f-status", "shown");
  assert.equal("status" in calls.at(-1)[1], false);
});

const press = async (node) => { await node.attrs.onclick({stopPropagation: () => {}}); await settle(); };

test("Keep, Dismiss and Delete go to core per row, a dismissed row can be kept again, and the list reads again", async () => {
  const {host, calls} = await page({
    sessions: [form("k_1")],
    answer: (m) => (m === "artifacts.list"
      ? {artifacts: [art(30, "k_1", {value: "/a/30.md"}), art(31, "k_1", {value: "/b/31.md", status: "dismissed"}),
        art(32, "k_1", {value: "/c/32.md", status: "kept"})],
        sessions: {k_1: label()}, gaps: []}
      : {changed: [30], deleted: 1}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const [foundRow, dismissed, kept] = rows(view);
  assert.deepEqual([button(foundRow, "Keep").length, button(foundRow, "Dismiss").length], [1, 1]);
  assert.deepEqual([button(dismissed, "Keep").length, button(dismissed, "Dismiss").length], [1, 0]);
  assert.deepEqual([button(kept, "Keep").length, button(kept, "Dismiss").length], [0, 1]);
  await press(button(foundRow, "Keep")[0]);
  assert.deepEqual(calls.slice(-2), [["artifacts.status", {id: 30, status: "kept"}], ["artifacts.list", {}]]);
  await press(button(rows(view)[0], "Dismiss")[0]);
  assert.deepEqual(calls.at(-2), ["artifacts.status", {id: 30, status: "dismissed"}]);
  await press(button(rows(view)[1], "Keep")[0]);
  assert.deepEqual(calls.at(-2), ["artifacts.status", {id: 31, status: "kept"}]);
  await press(button(rows(view)[2], "Delete")[0]);
  assert.deepEqual(calls.at(-2), ["artifacts.delete", {id: 32}]);
});

test("Keep all is per session with found rows; Delete all only for a forgotten session; a gap offers Look back", async () => {
  const {host, calls} = await page({
    sessions: [form("g_1")],
    answer: (m) => (m === "artifacts.list"
      ? {artifacts: [art(40, "g_1"), art(41, "g_old", {status: "kept"})],
        sessions: {g_1: label(), g_old: label({forgottenAt: 1760000000})},
        gaps: [{id: 1, extractor: "artifacts.url", sessionId: "g_1", turnFrom: 2, turnTo: 4, error: "timed out", at: 1760000000}]}
      : {changed: [40], deleted: 1, started: true}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const live = group(view, "g_1"), old = group(view, "g_old");
  assert.deepEqual([button(live, "Keep all").length, button(live, "Delete all").length], [1, 0]);
  assert.deepEqual([button(old, "Keep all").length, button(old, "Delete all").length], [0, 1]);
  assert.match(find(live, cls("art-gap"))[0].textContent, /artifacts\.url.*timed out/);
  assert.equal(find(old, cls("art-gap")).length, 0);
  await press(button(live, "Keep all")[0]);
  assert.deepEqual(calls.at(-2), ["artifacts.status", {sessionId: "g_1", status: "kept"}]);
  await press(button(group(view, "g_old"), "Delete all")[0]);
  assert.deepEqual(calls.at(-2), ["artifacts.delete", {sessionId: "g_old"}]);
  await press(button(group(view, "g_1"), "Look back")[0]);
  assert.deepEqual(calls.at(-1), ["messages.lookBack", {sessionId: "g_1"}]);
});

test("a gap says its range, one place when both ends are one, and no ? or open for an unknown end", async () => {
  const gap = (id, turnFrom, turnTo) => ({id, extractor: `x.e${id}`, sessionId: "r_1", turnFrom, turnTo, error: "failed", at: 1760000000});
  const {host} = await page({
    sessions: [form("r_1")],
    answer: () => ({artifacts: [], sessions: {r_1: label()}, gaps: [gap(1, 2, 4), gap(2, 7, 7), gap(3, null, null)]}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const said = find(group(view, "r_1"), cls("art-gap-text"))[0].textContent;
  assert.match(said, /x\.e1 skipped the turns at 2–4/);
  assert.match(said, /x\.e2 skipped the turn at 7:/);
  assert.match(said, /x\.e3 skipped a batch:/);
  assert.doesNotMatch(said, /\?|open/);
});

test("the panel section's toggle counts only the found artifacts of that session", async () => {
  const {host} = await page({
    sessions: [form("s_1"), form("s_2")],
    answer: (m, p) => ({artifacts: p.sessionId === "s_1" ? [art(60, "s_1"), art(61, "s_1", {status: "kept"}), art(62, "s_1")] : [], sessions: {}, gaps: []}),
  });
  host.panelSections(form("s_1"), "end");
  host.panelSections(form("s_2"), "end");
  await settle();
  const count = (sid) => host.panelToggles(form(sid)).find((t) => t.id === "artifacts.list");
  assert.deepEqual(count("s_1"), {id: "artifacts.list", label: "artifacts", count: 2});
  assert.equal(count("s_2").count, 0);
});

test("the panel section at the end shows the session's artifacts in the view's table, with no session header row, and Look back and Open under it", async () => {
  const {host, calls, win} = await page({
    sessions: [form("s_1"), form("s_2")],
    answer: (m, p) => ({artifacts: !p.sessionId || p.sessionId === "s_1" ? [art(60, "s_1", {title: "Plan"}), art(61, "s_1", {status: "kept"})] : [],
      sessions: {}, gaps: []}),
  });
  const section = (sid) => host.panelSections(form(sid), "end")[0];
  section("s_1");
  section("s_2");
  await settle();
  assert.deepEqual(calls, [["artifacts.list", {sessionId: "s_1"}], ["artifacts.list", {sessionId: "s_2"}]]);
  const one = section("s_1");
  assert.equal(one.kids[0].textContent, "artifacts (1 kept / 1 new)");
  assert.equal(rows(one).length, 2);
  assert.match(rows(one)[0].textContent, /60\.md.*new/);
  assert.equal(find(one, cls("art-group")).length, 0);
  assert.equal(find(one, cls("art-check")).length, 3);
  assert.equal(button(one, "Look back").length, 1);
  assert.equal(windowOpen(one).length, 1);
  assert.equal(windowOpen(one)[0].textContent, "Artifacts…");
  const none = section("s_2");
  assert.equal(rows(none).length, 0);
  assert.match(find(none, cls("art-none"))[0].textContent, /no artifacts/);
  await press(button(none, "Look back")[0]);
  assert.deepEqual(calls.at(-1), ["messages.lookBack", {sessionId: "s_2"}]);
  assert.match(find(section("s_2"), cls("art-looked"))[0].textContent, /Look back done: nothing new/);
  assert.equal(win(), undefined);
  await press(windowOpen(section("s_1"))[0]);
  assert.ok(win());
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "s_1"}]);
  assert.equal(rows(win()).length, 2);
});

test("every group offers Look back; a press shows it is busy at once, then what it found when each extractor is done", async () => {
  let answered = null;
  const {host, calls, hint} = await page({
    sessions: [form("l_1"), form("l_2")],
    answer: (m) => (m === "artifacts.list"
      ? {artifacts: [art(80, "l_1")], sessions: {l_1: label()},
        gaps: [{id: 2, extractor: "artifacts.url", sessionId: "l_2", turnFrom: 1, turnTo: 1, error: "failed", at: 1760000000}]}
      : new Promise((r) => { answered = r; })),
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(button(group(view, "l_1"), "Look back").length, 1);
  assert.equal(button(group(view, "l_2"), "Look back").length, 1);
  assert.match(find(group(view, "l_2"), cls("art-gap"))[0].textContent, /artifacts\.url/);
  button(group(view, "l_1"), "Look back")[0].attrs.onclick();
  const busy = button(group(view, "l_1"), "Looking back…")[0];
  assert.ok(busy.attrs.disabled);
  assert.equal(find(busy, cls("art-spin")).length, 1);
  assert.equal(button(group(view, "l_2"), "Look back").length, 1);
  assert.ok(calls.some(([m, p]) => m === "messages.lookBack" && p.sessionId === "l_1"));
  answered({started: true, sessionId: "l_1", extractors: ["artifacts.file", "artifacts.url"]});
  await settle();
  await hint("messages.lookedBack", {sessionId: "l_1", extractor: "artifacts.file", new: 2});
  assert.equal(button(group(view, "l_1"), "Looking back…").length, 1);
  await hint("messages.lookedBack", {sessionId: "l_1", extractor: "artifacts.url", new: 1});
  assert.equal(button(group(view, "l_1"), "Look back").length, 1);
  assert.equal(find(group(view, "l_1"), cls("art-looked"))[0].textContent, "Look back done: 3 new");
  assert.match(host.notices().at(-1).text, /live l_1: look back done: 3 new/);
  assert.match(find(group(view, "l_2"), cls("art-gap"))[0].textContent, /artifacts\.url/);
});

test("a look-back hint that comes before the answer counts, and a look-back that finds nothing says so", async () => {
  let early = null;
  const {host, hint} = await page({
    sessions: [form("q_1")],
    answer: async (m) => {
      if (m !== "messages.lookBack") return {artifacts: [], sessions: {}, gaps: []};
      await early();
      return {started: true, sessionId: "q_1", extractors: ["artifacts.file"]};
    },
  });
  early = () => hint("messages.lookedBack", {sessionId: "q_1", extractor: "artifacts.file", new: 0});
  const view = host.view("artifacts.list");
  await settle();
  await press(button(group(view, "q_1"), "Look back")[0]);
  await settle();
  assert.equal(find(group(view, "q_1"), cls("art-looked"))[0].textContent, "Look back done: nothing new");
});

test("a failed Look back shows a caution notice and the button again", async () => {
  const {host} = await page({
    sessions: [form("x_1")],
    answer: (m) => {
      if (m === "messages.lookBack") throw new Error("no transcript");
      return {artifacts: [art(90, "x_1")], sessions: {}, gaps: []};
    },
  });
  const view = host.view("artifacts.list");
  await settle();
  await press(button(group(view, "x_1"), "Look back")[0]);
  await settle();
  assert.equal(find(view, cls("art-looked")).length, 0);
  assert.equal(button(group(view, "x_1"), "Look back").length, 1);
  assert.equal(host.notices().at(-1).tone, "caution");
  assert.match(host.notices().at(-1).text, /no transcript/);
});

test("every session in scope has a row with Look back, also with no artifacts, after the ones with artifacts", async () => {
  const {host, calls} = await page({
    sessions: [form("e_1", {line: "fresh"}), form("e_2", {line: "busy"}), form("e_3", {taskId: "t_1"})],
    tasks: [{id: "t_1", name: "parser"}],
    answer: (m, p) => (m === "artifacts.list"
      ? {artifacts: p.task ? [] : [art(70, "e_2")], sessions: {e_2: label()}, gaps: []} : {started: true}),
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.deepEqual(find(view, cls("art-session")).map((g) => g.dataset.session), ["e_2", "e_1", "e_3"]);
  assert.equal(find(view, cls("art-none")).length, 0);
  const one = group(view, "e_1");
  assert.match(find(one, cls("art-who"))[0].textContent, /fresh/);
  await press(button(one, "Look back")[0]);
  assert.ok(calls.some(([m, p]) => m === "messages.lookBack" && p.sessionId === "e_1"));
  await choose(view, "art-f-task", "t_1");
  assert.deepEqual(find(view, cls("art-session")).map((g) => g.dataset.session), ["e_3"]);
  await choose(view, "art-f-session", "e_1");
  assert.deepEqual(find(view, cls("art-session")).map((g) => g.dataset.session), ["e_1"]);
});

test("a filter on the rows shows only sessions with rows; with no session at all the view says how to find more", async () => {
  const {host} = await page({
    sessions: [form("n_1")],
    answer: () => ({artifacts: [], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(find(view, cls("art-session")).length, 1);
  await choose(view, "art-f-kind", "url");
  assert.equal(find(view, cls("art-session")).length, 0);
  assert.equal(find(view, cls("art-none"))[0].textContent, "No artifacts match these filters.");
  const empty = await page({sessions: [], answer: () => ({artifacts: [], sessions: {}, gaps: []})});
  const none = empty.host.view("artifacts.list");
  await settle();
  assert.equal(find(none, cls("art-none"))[0].textContent,
    "Artifacts are found from when the finder is switched on. Use Look back for earlier messages.");
});

test("a press on the text copies the URL or the path; it never opens either", async () => {
  const copied = [];
  Object.defineProperty(globalThis, "navigator", {configurable: true,
    value: {clipboard: {writeText: async (t) => { copied.push(t); }}}});
  const {host} = await page({
    sessions: [form("p_1")],
    answer: () => ({artifacts: [art(50, "p_1", {kind: "url", value: "https://example.com/x"}), art(51, "p_1", {value: "/w/a b.md"})],
      sessions: {p_1: label()}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const [url, file] = rows(view).map((r) => find(r, cls("art-value"))[0]);
  assert.equal(url.tag, "button");
  await press(url);
  await press(file);
  assert.deepEqual(copied, ["https://example.com/x", "/w/a b.md"]);
});

const openRows = (sessionId, extra = {}) => ({
  sessions: [form(sessionId)],
  answer: () => ({artifacts: [art(70, sessionId, {kind: "url", value: "https://example.com/pr/1"}), art(71, sessionId),
    art(72, sessionId, {gone: true})], sessions: {[sessionId]: label()}, gaps: []}),
  ...extra,
});

test("Open on a file and Show in Finder send only the artifact id to the daemon half", async () => {
  const {host, calls} = await page(openRows("o_1"));
  const view = host.view("artifacts.list");
  await settle();
  const file = rows(view)[1];
  await press(button(file, "Open")[0]);
  await press(button(file, "Show in Finder")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "ext.artifacts.open"),
    [["ext.artifacts.open", {id: 71}], ["ext.artifacts.open", {id: 71, reveal: true}]]);
});

test("Open on a URL sends only its id to the daemon half, with or without a URL command", async () => {
  for (const [sid, values] of [["o_2", {}], ["o_3", {urlCommand: "firefox -P work"}]]) {
    const {host, calls} = await page(openRows(sid, {values}));
    const view = host.view("artifacts.list");
    await settle();
    assert.equal(find(rows(view)[0], (n) => n.tag === "a").length, 0);
    assert.equal(button(rows(view)[0], "Show in Finder").length, 0);
    await press(button(rows(view)[0], "Open")[0]);
    assert.deepEqual(calls.filter(([m]) => m === "ext.artifacts.open"), [["ext.artifacts.open", {id: 70}]]);
  }
});

test("a gone file's Open and Show in Finder are off and say the file is gone", async () => {
  const {host} = await page(openRows("o_4"));
  const view = host.view("artifacts.list");
  await settle();
  const gone = rows(view)[2];
  for (const b of [button(gone, "Open")[0], button(gone, "Show in Finder")[0]]) {
    assert.equal(b.attrs.disabled, true);
    assert.equal(b.attrs.title, "file is gone");
  }
});

test("a refused Open says why in a caution notice", async () => {
  const {host} = await page(openRows("o_5", {own: (m) => (m === "opener" ? {reveal: "Show in folder"}
    : {opened: null, refused: "subl did not start: set Editor command in Settings → Artifacts"})}));
  const view = host.view("artifacts.list");
  await settle();
  await press(button(rows(view)[1], "Open")[0]);
  assert.equal(host.notices().at(-1).tone, "caution");
  assert.match(host.notices().at(-1).text, /subl did not start/);
});

test("the view is one table: column headers, a header row per session, and rows that sort by a header and take a pick", async () => {
  const {host} = await page({
    sessions: [form("t_1", {line: "fix"}), form("t_2")],
    answer: () => ({
      artifacts: [art(100, "t_1", {value: "/w/b.md", title: "z", count: 3, lastAt: 1760000100}), art(101, "t_1", {value: "/w/a.md", count: 1, status: "kept"}),
        art(102, "t_1", {title: "c", count: 2, kind: "url", value: "https://e.com", mediaType: null}), art(103, "t_2", {value: "/w/z.md"})],
      sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const grids = find(view, (n) => n.tag === "table");
  assert.equal(grids.length, 1);
  assert.deepEqual(find(grids[0], (n) => n.tag === "th").map((t) => t.textContent),
    ["", "Name", "Kind", "Media type", "Last seen", "Count", "Status", ""]);
  const one = group(view, "t_1");
  assert.equal(one.tag, "tbody");
  const headRow = find(one, cls("art-group"))[0];
  assert.match(headRow.textContent, /fix/);
  assert.equal(button(headRow, "Look back").length, 1);
  const names = (sid) => rows(group(view, sid)).map((r) => find(r, cls("art-value"))[0].textContent);
  assert.deepEqual(names("t_1"), ["b.md", "a.md", "c"]);
  const sortBy = (text) => press(find(view, (n) => cls("art-sort")(n) && n.textContent === text)[0]);
  await sortBy("Count");
  assert.deepEqual(names("t_1"), ["a.md", "c", "b.md"]);
  assert.equal(find(view, (n) => n.tag === "th" && n.attrs["aria-sort"] === "ascending")[0].textContent, "Count");
  await sortBy("Count");
  assert.deepEqual(names("t_1"), ["b.md", "c", "a.md"]);
  await sortBy("Name");
  assert.deepEqual(names("t_1"), ["a.md", "b.md", "c"]);
  const [first] = rows(group(view, "t_1"));
  assert.match(first.textContent, /kept/);
  first.attrs.onclick({target: first, metaKey: true});
  await settle();
  assert.ok(cls("art-picked")(rows(group(view, "t_1"))[0]));
  assert.equal(rows(view).filter(cls("art-picked")).length, 1);
});

// -- select many and act

const checkbox = (node) => find(node, cls("art-check"))[0];
const tick = async (node) => { checkbox(node).attrs.onclick({stopPropagation: () => {}}); await settle(); };
const picked = (view) => rows(view).filter(cls("art-picked")).map((r) => Number(r.dataset.id));
const bar = (view) => find(view, cls("art-bar"))[0];
const key = async (view, k, more = {}) => {
  const frame = find(view, cls("art-list"))[0];
  frame.attrs.onkeydown({key: k, target: frame, preventDefault: () => {}, ...more});
  await settle();
};
// Each in its own folder, so that no rows group.
const lone = (id, sid, more = {}) => art(id, sid, {value: `/w${id}/${id}.md`, ...more});

function store(arts) {
  const now = {arts};
  return {now, answer: (m, p) => {
    if (m === "artifacts.list") return {artifacts: now.arts, sessions: {}, gaps: []};
    if (m === "artifacts.status") {
      now.arts = now.arts.map((a) => (p.ids.includes(a.id) ? {...a, status: p.status} : a));
      return {changed: p.ids};
    }
    if (m === "artifacts.delete") {
      now.arts = now.arts.filter((a) => !p.ids.includes(a.id));
      return {deleted: p.ids.length};
    }
    return {started: true, extractors: []};
  }};
}

test("a Cmd-click picks a row, Shift-click a range, Cmd-click one more; the bar keeps them, and Undo puts the statuses back", async () => {
  const s = store([lone(200, "m_1"), lone(201, "m_1"), lone(202, "m_1", {status: "dismissed"}), lone(203, "m_1")]);
  const {host, calls} = await page({sessions: [form("m_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(bar(view), undefined);
  rows(view)[0].attrs.onclick({target: rows(view)[0], metaKey: true});
  assert.deepEqual(picked(view), [200]);
  rows(view)[2].attrs.onclick({target: rows(view)[2], shiftKey: true});
  assert.deepEqual(picked(view), [200, 201, 202]);
  rows(view)[1].attrs.onclick({target: rows(view)[1], metaKey: true});
  assert.deepEqual(picked(view), [200, 202]);
  assert.deepEqual(find(bar(view), (n) => n.tag === "button").map((b) => b.textContent),
    ["Keep 2", "Dismiss 2", "Delete 2", "Keep selected, dismiss the rest", "Invert selection", "Clear"]);
  await press(button(bar(view), "Keep 2")[0]);
  assert.deepEqual(calls.find(([m]) => m === "artifacts.status"), ["artifacts.status", {ids: [200, 202], status: "kept"}]);
  assert.deepEqual(s.now.arts.map((a) => a.status), ["kept", "found", "kept", "found"]);
  assert.deepEqual(picked(view), [200, 202]);
  assert.match(find(bar(view), cls("art-toast"))[0].textContent, /Kept 2/);
  await press(button(bar(view), "Undo")[0]);
  await settle();
  assert.deepEqual(s.now.arts.map((a) => a.status), ["found", "found", "dismissed", "found"]);
});

test("checkboxes: one per row, one per session for its rows, one in the header for all shown; Invert and Clear", async () => {
  const s = store([lone(210, "c_1"), lone(211, "c_1"), lone(212, "c_2")]);
  const {host} = await page({sessions: [form("c_1"), form("c_2")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await tick(rows(view)[2]);
  assert.deepEqual(picked(view), [212]);
  await tick(find(group(view, "c_1"), cls("art-group"))[0]);
  assert.deepEqual(picked(view), [210, 211, 212]);
  assert.equal(checkbox(find(view, (n) => n.tag === "thead")[0]).attrs.checked, true);
  await tick(find(group(view, "c_1"), cls("art-group"))[0]);
  assert.deepEqual(picked(view), [212]);
  await press(button(bar(view), "Invert selection")[0]);
  assert.deepEqual(picked(view), [210, 211]);
  await press(button(bar(view), "Clear")[0]);
  assert.deepEqual(picked(view), []);
  await tick(find(view, (n) => n.tag === "thead")[0]);
  assert.deepEqual(picked(view), [210, 211, 212]);
});

test("keys in the table: Cmd-A, arrows and Space, K keeps, D dismisses, Delete asks first", async () => {
  const s = store([lone(220, "y_1"), lone(221, "y_1"), lone(222, "y_1")]);
  const {host, calls} = await page({sessions: [form("y_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await key(view, "a", {metaKey: true});
  assert.deepEqual(picked(view), [220, 221, 222]);
  await key(view, "Escape");
  assert.deepEqual(picked(view), []);
  await key(view, "ArrowDown");
  await key(view, "ArrowDown");
  assert.ok(cls("art-focus")(rows(view)[1]));
  await key(view, " ");
  assert.deepEqual(picked(view), [221]);
  await key(view, "ArrowUp", {shiftKey: true});
  assert.deepEqual(picked(view), [220, 221]);
  await key(view, "k");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [220, 221], status: "kept"});
  await key(view, "d");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [220, 221], status: "dismissed"});
  await key(view, "Backspace");
  assert.equal(calls.some(([m]) => m === "artifacts.delete"), false);
  assert.match(bar(view).textContent, /Delete 2 artifacts\? This cannot be undone/);
  await key(view, "Enter");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.delete").at(-1)[1], {ids: [220, 221]});
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [222]);
  assert.deepEqual(picked(view), []);
});

test("Keep selected, dismiss the rest: the new rows shown that are not selected are dismissed", async () => {
  const s = store([lone(230, "z_1"), lone(231, "z_1"), lone(232, "z_1", {status: "kept"}), lone(233, "z_2")]);
  const {host, calls} = await page({sessions: [form("z_1"), form("z_2")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  rows(view)[0].attrs.onclick({target: rows(view)[0], metaKey: true});
  await press(button(bar(view), "Keep selected, dismiss the rest")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").map(([, p]) => p),
    [{ids: [230], status: "kept"}, {ids: [231, 233], status: "dismissed"}]);
  assert.match(find(bar(view), cls("art-toast"))[0].textContent, /Kept 1, dismissed 2/);
});

test("the selection outlives a read again, without the rows that are gone", async () => {
  const s = store([lone(240, "w_1"), lone(241, "w_1")]);
  const {host, changed} = await page({sessions: [form("w_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await tick(find(group(view, "w_1"), cls("art-group"))[0]);
  s.now.arts = [lone(241, "w_1"), lone(242, "w_1")];
  await changed("w_1");
  assert.deepEqual(picked(view), [241]);
  assert.match(button(bar(view), "Keep 1")[0].textContent, /Keep 1/);
});

// -- rows of one kind

test("three or more rows of one repo's issues, one host, or one folder show as one group row that opens", async () => {
  const gh = (id, n, more = {}) => art(id, "u_1", {kind: "url", mediaType: null, value: `https://github.com/acme/w/issues/${n}`, ...more});
  const s = store([
    gh(250, 1), art(251, "u_1", {value: "/w/a/a.md"}), gh(252, 2), gh(253, 3, {status: "kept"}),
    art(254, "u_1", {kind: "url", mediaType: null, value: "https://github.com/acme/w/pull/9"}),
    art(255, "u_1", {value: "/w/a/b.md"}), art(256, "u_1", {value: "/w/a/c.md"})]);
  const {host, calls, changed} = await page({sessions: [form("u_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  const bunches = () => find(view, cls("art-bunch"));
  assert.deepEqual(bunches().map((b) => find(b, cls("art-bunch-label"))[0].textContent), ["acme/w issues", "/w/a"]);
  assert.match(bunches()[0].textContent, /×3.*2 new/);
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [254]);
  await press(find(bunches()[0], cls("art-disclose"))[0]);
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [250, 252, 253, 254]);
  await changed("u_1");
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [250, 252, 253, 254]);
  await tick(bunches()[1]);
  await press(button(bar(view), "Dismiss 3")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [251, 255, 256], status: "dismissed"});
  await press(button(bar(view), "Clear")[0]);
  await press(find(view, (n) => cls("art-sort")(n) && n.textContent === "Name")[0]);
  assert.deepEqual(bunches().map((b) => find(b, cls("art-bunch-label"))[0].textContent), ["/w/a", "acme/w issues"]);
  await press(find(view, (n) => cls("art-sort")(n) && n.textContent === "Name")[0]);
  assert.deepEqual(bunches().map((b) => find(b, cls("art-bunch-label"))[0].textContent), ["acme/w issues", "/w/a"]);
});

test("the panel's row shows the file name with its folder after it", async () => {
  const {host} = await page({
    sessions: [form("o_1")],
    answer: () => ({artifacts: [art(260, "o_1", {value: "/w/x/notes.md"})], sessions: {}, gaps: []}),
  });
  host.panelSections(form("o_1"), "end");
  await settle();
  const one = rows(host.panelSections(form("o_1"), "end")[0])[0];
  assert.equal(find(one, cls("art-value"))[0].textContent, "notes.md");
  assert.equal(find(one, cls("art-dir"))[0].textContent, "/w/x");
});

test("a row shows its context dim under its name, in full in the hint, in the view and in the panel", async () => {
  const words = "the plan for the release, as the agent said it";
  const {host} = await page({
    sessions: [form("x_9")],
    answer: () => ({artifacts: [art(270, "x_9", {value: "/w/p/plan.md", title: "Plan", context: words}),
      art(271, "x_9", {value: "/w/q/q.md"})], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  host.panelSections(form("x_9"), "end");
  await settle();
  const [one, two] = rows(view);
  const said = find(one, cls("art-context"))[0];
  assert.deepEqual([said.textContent, said.attrs.title], [words, words]);
  assert.equal(find(one, cls("art-value"))[0].textContent, "plan.md");
  assert.equal(find(two, cls("art-context")).length, 0);
  const inPanel = rows(host.panelSections(form("x_9"), "end")[0]);
  assert.equal(find(inPanel[0], cls("art-context"))[0].textContent, words);
});

test("a session's header takes its task's colour; an unassigned one keeps the default", async () => {
  const {host} = await page({
    sessions: [form("c_1", {taskId: "t_7"}), form("c_2")],
    tasks: [{id: "t_7", name: "parser", colour: "var(--task-3)"}],
    answer: () => ({artifacts: [art(80, "c_1"), art(81, "c_2")], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(find(group(view, "c_1"), cls("art-who"))[0].attrs.style, "--art-task:var(--task-3)");
  assert.equal(find(group(view, "c_2"), cls("art-who"))[0].attrs.style, undefined);
});

test("a row shows its description under its name, before its context", async () => {
  const {host} = await page({
    sessions: [form("d_1")],
    answer: () => ({artifacts: [art(300, "d_1", {value: "/w/d/plan.md", description: "The release plan for v2.",
      context: "as the agent said"})], sessions: {}, gaps: []}),
  });
  const view = host.view("artifacts.list");
  await settle();
  const [one] = rows(view);
  const said = find(one, cls("art-desc"))[0];
  assert.deepEqual([said.textContent, said.attrs.title], ["The release plan for v2.", "The release plan for v2."]);
  const cell = find(one, cls("art-c-name"))[0];
  assert.ok(cell.kids.indexOf(said) < cell.kids.indexOf(find(one, cls("art-context"))[0]));
});

test("with no artifact-notes there is no Describe", async () => {
  const s = store([lone(310, "n_1")]);
  const {host} = await page({sessions: [form("n_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(button(rows(view)[0], "Describe").length, 0);
  rows(view)[0].attrs.onclick({target: rows(view)[0], metaKey: true});
  assert.equal(find(bar(view), (n) => n.tag === "button" && /^Describe/.test(n.textContent)).length, 0);
});

test("Describe on the selection asks artifact-notes for those ids; a row's Describe is not drawn here", async () => {
  const s = store([lone(320, "q_1"), lone(321, "q_1"), lone(322, "q_1")]);
  const {host, calls} = await page({sessions: [form("q_1")], answer: s.answer,
    notes: (m, p) => (m === "status" ? {queued: 0, running: 0, off: null} : {queued: p.ids.length, off: null})});
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(button(rows(view)[1], "Describe").length, 0);
  rows(view)[0].attrs.onclick({target: rows(view)[0], metaKey: true});
  rows(view)[2].attrs.onclick({target: rows(view)[2], metaKey: true});
  const head = find(view, (n) => n.tag === "thead")[0];
  assert.equal(button(head, "Describe 2").length, 1);
  await press(button(bar(view), "Describe 2")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "ext.artifact-notes.describe").at(-1),
    ["ext.artifact-notes.describe", {ids: [320, 322]}]);
  assert.match(find(bar(view), cls("art-toast"))[0].textContent, /Describing 2/);
});

test("Describe N says why it cannot run when the model is off", async () => {
  const off = "model summaries are off (HAGE_INFERENCE=on turns them on)";
  const s = store([lone(330, "o_1")]);
  const {host} = await page({sessions: [form("o_1")], answer: s.answer,
    notes: (m) => (m === "status" ? {queued: 0, running: 0, off} : {queued: 0, off})});
  const view = host.view("artifacts.list");
  await settle();
  rows(view)[0].attrs.onclick({target: rows(view)[0], metaKey: true});
  const describe = button(bar(view), "Describe 1")[0];
  assert.match(describe.attrs.title, /HAGE_INFERENCE=on/);
  await press(describe);
  assert.equal(host.notices().at(-1).tone, "caution");
  assert.match(host.notices().at(-1).text, /Describe cannot run: model summaries are off/);
});

// ---------------------------------------------------------------- the artifacts window

test("a press on the badge opens the window on kept: the view's table for that session alone, with its name and Close", async () => {
  const {host, calls, changed, win} = await page({
    sessions: [form("w_1", {line: "fix the parser"}), form("w_2")],
    answer: (m, p) => (m === "artifacts.list"
      ? {artifacts: [art(300, "w_1"), art(301, "w_1", {status: "kept"}), art(302, "w_2", {status: "kept"})]
        .filter((a) => !p.sessionId || a.sessionId === p.sessionId)
        .filter((a) => p.status !== "kept" || a.status === "kept"), sessions: {w_1: label()}, gaps: []}
      : {changed: [300]}),
  });
  await changed("w_1");
  const [flag] = host.flags(form("w_1"));
  assert.ok(cls("xpress")(flag));
  await press(flag);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "w_1", status: "kept"}]);
  assert.deepEqual(rows(win()).map((r) => r.dataset.id), ["301"]);
  await find(win(), cls("art-f-status"))[0].attrs.onchange({target: {value: "shown"}});
  await settle();
  const w = win();
  assert.ok(find(w, cls("art-window")).length);
  assert.match(find(w, cls("art-window-title"))[0].textContent, /fix the parser/);
  assert.equal(find(w, cls("art-f-session")).length, 0);
  assert.equal(find(w, cls("art-f-task")).length, 0);
  assert.ok(find(w, cls("art-f-status")).length);
  assert.deepEqual(rows(w).map((r) => r.dataset.id), ["300", "301"]);
  assert.equal(find(w, cls("art-grid")).length, 1);
  assert.equal(button(group(w, "w_1"), "Keep all").length, 1);
  await press(button(rows(w)[0], "Keep")[0]);
  assert.deepEqual(calls.slice(-2).map(([m]) => m), ["artifacts.status", "artifacts.list"]);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "w_1"}]);
  await press(button(w, "Close")[0]);
  assert.equal(win(), undefined);
});

test("the open window reads again at each artifacts.changed hint, and a status filter keeps its session", async () => {
  let found = [art(310, "y_1")];
  const {host, calls, changed, win} = await page({
    sessions: [form("y_1")],
    answer: (m, p) => ({artifacts: found.filter((a) => !p.sessionId || a.sessionId === p.sessionId), sessions: {}, gaps: []}),
  });
  await changed("y_1");
  await press(host.flags(form("y_1"))[0]);
  assert.equal(rows(win()).length, 1);
  found = [art(310, "y_1"), art(311, "y_1")];
  await changed("y_1");
  assert.equal(rows(win()).length, 2);
  const status = find(win(), cls("art-f-status"))[0];
  await status.attrs.onchange({target: {value: "all"}});
  await settle();
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "y_1", status: "all"}]);
});

test("Esc in the window clears the Delete confirm, then the selection, and only then closes it", async () => {
  const s = store([lone(330, "e_1"), lone(331, "e_1")]);
  const {host, changed, win} = await page({sessions: [form("e_1")], answer: s.answer});
  await changed("e_1");
  await press(host.flags(form("e_1"))[0]);
  const esc = async () => { host.escape({key: "Escape", stopImmediatePropagation() {}, preventDefault() {}}); await settle(); };
  await tick(rows(win())[0]);
  await key(win(), "Delete");
  assert.ok(button(win(), "Cancel").length);
  await esc();
  assert.equal(button(win(), "Cancel").length, 0);
  assert.deepEqual(picked(win()), [330]);
  await esc();
  assert.deepEqual(picked(win()), []);
  assert.ok(win());
  await esc();
  assert.equal(win(), undefined);
});

test("a press on another session's badge shows that session in the window", async () => {
  const {host, calls, changed, win} = await page({
    sessions: [form("z_1"), form("z_2")],
    answer: (m, p) => ({artifacts: [art(320, "z_1", {status: "kept"}), art(321, "z_2", {status: "kept"})].filter((a) => !p.sessionId || a.sessionId === p.sessionId),
      sessions: {}, gaps: []}),
  });
  await changed("z_1");
  await press(host.flags(form("z_1"))[0]);
  await press(host.flags(form("z_2"))[0]);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "z_2", status: "kept"}]);
  assert.deepEqual(rows(win()).map((r) => r.dataset.id), ["321"]);
});

test("the window shows each row's description", async () => {
  const {host, changed, win} = await page({
    sessions: [form("v_1")],
    answer: (m, p) => ({artifacts: [art(340, "v_1", {description: "The parser's grammar."})], sessions: {}, gaps: []}),
  });
  await changed("v_1");
  await press(host.flags(form("v_1"))[0]);
  const [one] = rows(win());
  assert.equal(find(one, cls("art-desc"))[0].textContent, "The parser's grammar.");
});

test("with rows selected, the table header holds their actions in place of the column names", async () => {
  const s = store([lone(280, "y_1"), lone(281, "y_1")]);
  const {host, calls} = await page({sessions: [form("y_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  const head = () => find(view, (n) => n.tag === "thead")[0];
  assert.equal(find(head(), cls("art-head-bar")).length, 0);
  assert.equal(find(head(), cls("art-sort")).length, 6);
  await tick(rows(view)[0]);
  assert.equal(find(head(), cls("art-sort")).length, 0);
  assert.match(find(head(), cls("art-head-bar"))[0].textContent, /^1 selected/);
  await press(button(head(), "Keep 1")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [280], status: "kept"});
  await press(button(head(), "Clear")[0]);
  assert.equal(find(head(), cls("art-sort")).length, 6);
});

test("the panel selects many and acts on them as the view does", async () => {
  const s = store([lone(290, "z_1"), lone(291, "z_1"), lone(292, "z_1")]);
  const {host, calls} = await page({sessions: [form("z_1")], answer: s.answer});
  const section = () => host.panelSections(form("z_1"), "end")[0];
  section();
  await settle();
  await tick(find(section(), (n) => n.tag === "thead")[0]);
  assert.equal(rows(section()).filter(cls("art-picked")).length, 3);
  await press(button(bar(section()), "Dismiss 3")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [290, 291, 292], status: "dismissed"});
  assert.equal(button(bar(section()), "Undo").length, 1);
});

test("the bar rises only when it first shows: a later draw puts it back with no animation", async () => {
  const s = store([lone(300, "r_1"), lone(301, "r_1")]);
  const {host} = await page({sessions: [form("r_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await tick(rows(view)[0]);
  assert.ok(cls("art-rise")(bar(view)));
  await new Promise((r) => setTimeout(r, 1000));
  assert.ok(bar(view));
  assert.equal(cls("art-rise")(bar(view)), false);
  await tick(rows(view)[1]);
  assert.equal(cls("art-rise")(bar(view)), false);
});

test("on the Conversation tab the panel shows only the new artifacts, and nothing when there are none", async () => {
  const s = store([lone(310, "v_1"), lone(311, "v_1", {status: "kept"}), lone(312, "v_1")]);
  const {host, onTab} = await page({sessions: [form("v_1")], answer: s.answer});
  const section = () => host.panelSections(form("v_1"), "end")[0];
  const mountOf = (sec) => find(sec, cls("xmount"))[0];
  section();
  await settle();
  assert.equal(rows(section()).length, 3);
  assert.equal(section().kids[0].textContent, "artifacts (1 kept / 2 new)");
  assert.equal(button(section(), "Look back").length, 1);
  onTab("conversation");
  assert.equal(section().kids[0].textContent, "new artifacts (2)");
  assert.deepEqual(rows(section()).map((r) => Number(r.dataset.id)), [310, 312]);
  assert.equal(button(section(), "Look back").length, 0);
  assert.equal(windowOpen(section()).length, 1);
  await tick(find(section(), (n) => n.tag === "thead")[0]);
  await press(button(bar(section()), "Keep 2")[0]);
  assert.equal(rows(section()).length, 0);
  assert.ok(button(bar(section()), "Undo")[0], "Undo stays while it can be pressed");
  await new Promise((r) => setTimeout(r, 8100));
  assert.equal(mountOf(section()).kids.length, 0);
  onTab("activity");
  assert.equal(rows(section()).length, 3);
  assert.equal(section().kids[0].textContent, "artifacts (3 kept / 0 new)");
});

test("a selection on the Activity tab is not carried to the Conversation tab", async () => {
  const s = store([lone(320, "w_1", {status: "kept"}), lone(321, "w_1")]);
  const {host, onTab} = await page({sessions: [form("w_1")], answer: s.answer});
  const section = () => host.panelSections(form("w_1"), "end")[0];
  section();
  await settle();
  await tick(find(section(), (n) => n.tag === "thead")[0]);
  assert.match(bar(section()).textContent, /2 selected/);
  onTab("conversation");
  assert.equal(bar(section()), undefined);
});

test("a delete of every new artifact on the Conversation tab hides the section at once: a delete has no Undo", async () => {
  const s = store([lone(340, "e_1"), lone(341, "e_1")]);
  const {host, onTab} = await page({sessions: [form("e_1")], answer: s.answer});
  const section = () => host.panelSections(form("e_1"), "end")[0];
  const mountOf = (sec) => find(sec, cls("xmount"))[0];
  onTab("conversation");
  section();
  await settle();
  await tick(find(section(), (n) => n.tag === "thead")[0]);
  await press(button(bar(section()), "Delete 2")[0]);
  assert.match(bar(section()).textContent, /Delete 2 artifacts\?/);
  await press(button(bar(section()), "Delete")[0]);
  assert.equal(mountOf(section()).kids.length, 0);
});

test("the panel's Open opens the window on the section's status: new on the Conversation tab, else kept + new", async () => {
  const s = store([lone(350, "o_1"), lone(351, "o_1", {status: "kept"})]);
  const {host, calls, onTab, win} = await page({sessions: [form("o_1")], answer: s.answer});
  const section = () => host.panelSections(form("o_1"), "end")[0];
  section();
  await settle();
  await press(windowOpen(section())[0]);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "o_1"}]);
  const status = () => find(control(win(), "art-f-status"), (n) => n.tag === "option" && n.attrs.selected)[0];
  assert.equal(status().attrs.value, "shown");
  onTab("conversation");
  await press(windowOpen(section())[0]);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {sessionId: "o_1", status: "found"}]);
  assert.equal(status().text, "new");
});

// ---------------------------------------------------------------- the artifacts of a task

const TASK = {id: "t_9", name: "parser", description: null, archived: false, colour: "#c84"};

test("the task section says kept / new of the task's sessions and forgotten ones, and is empty at 0 / 0", async () => {
  let arts = [lone(400, "k_1"), lone(401, "k_1", {status: "kept"}), lone(402, "k_2"), lone(403, "k_9"),
    lone(404, "k_gone", {status: "kept"}), lone(405, "k_other", {status: "kept"})];
  const {host, changed} = await page({
    sessions: [form("k_1", {taskId: "t_9"}), form("k_2", {taskId: "t_9"}), form("k_9", {taskId: "t_8"})],
    tasks: [TASK],
    answer: () => ({artifacts: arts, gaps: [], sessions: {
      k_gone: label({taskId: "t_9", forgottenAt: 1760000000}), k_other: label({taskId: "t_8", forgottenAt: 1760000000})}}),
  });
  const section = () => host.taskSections(TASK, "sessions")[0];
  await changed("k_1");
  assert.equal(section().kids[0].textContent, "artifacts");
  assert.equal(find(section(), cls("art-task-line"))[0].textContent, "2 kept / 2 new · Open");
  arts = [lone(403, "k_9")];
  await changed("k_9");
  assert.equal(find(section(), cls("xmount"))[0].kids.length, 0);
});

test("the task hub badge says kept/new of the task's sessions and forgotten ones; its press opens the task window on kept", async () => {
  let arts = [lone(420, "u_1"), lone(421, "u_1", {status: "kept"}), lone(422, "u_2"), lone(423, "u_9"),
    lone(424, "u_gone", {status: "kept"})];
  const {host, calls, changed, win} = await page({
    sessions: [form("u_1", {taskId: "t_9"}), form("u_2", {taskId: "t_9"}), form("u_9", {taskId: "t_8"})],
    tasks: [TASK],
    answer: () => ({artifacts: arts, gaps: [], sessions: {u_gone: label({taskId: "t_9", forgottenAt: 1760000000})}}),
  });
  const badge = () => find(host.hubBadges(TASK, {x: 0, y: 0, sc: 1}), cls("xbadge"))[0];
  await changed("u_1");
  assert.equal(find(badge(), (n) => n.tag === "text")[0].text, "2/2");
  assert.ok(cls("tone-info")(badge()));
  assert.match(find(badge(), (n) => n.tag === "title")[0].text, /^2 kept \/ 2 new artifacts in this task/);
  badge().attrs.onclick({stopPropagation() {}});
  await settle();
  assert.deepEqual(calls.at(-1), ["artifacts.list", {task: "t_9", status: "kept", forgotten: true}]);
  assert.match(find(win(), cls("art-window-title"))[0].textContent, /Artifacts · task parser/);
  arts = [lone(423, "u_9")];
  await changed("u_9");
  assert.equal(host.hubBadges(TASK, {x: 0, y: 0, sc: 1}), null);
});

test("the task badge gives a view its kept and new counts as data", async () => {
  let view = null;
  const arts = [lone(430, "v_1"), lone(431, "v_1", {status: "kept"}), lone(432, "v_1", {status: "kept"})];
  const {host, changed} = await page({
    sessions: [form("v_1", {taskId: "t_9"})], tasks: [TASK],
    answer: () => ({artifacts: arts, gaps: [], sessions: {}}),
    marker: (hage) => hage.view({key: "v", title: "V", mount: (el, c) => { view = c; }}),
  });
  await changed("v_1");
  host.view("marker.v");
  const b = view.taskBadges("t_9").find((x) => x.ext === "artifacts" && x.key === "found");
  assert.deepEqual(b.data, {kept: 2, new: 1});
});

test("the task section's Open shows the task's sessions grouped, with forgotten ones on and no task picker", async () => {
  const arts = [lone(410, "q_1"), lone(411, "q_2", {status: "kept"}), lone(412, "q_gone", {status: "kept"})];
  const {host, calls, changed, win} = await page({
    sessions: [form("q_1", {taskId: "t_9", name: "one"}), form("q_2", {taskId: "t_9", name: "two"}), form("q_3")],
    tasks: [TASK],
    answer: (m, p) => ({artifacts: arts.filter((a) => !p.sessionId || a.sessionId === p.sessionId), gaps: [],
      sessions: {q_1: label({taskId: "t_9"}), q_2: label({taskId: "t_9"}), q_gone: label({name: "old", taskId: "t_9", forgottenAt: 1760000000})}}),
  });
  await changed("q_1");
  await press(button(host.taskSections(TASK, "sessions")[0], "Open")[0]);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {task: "t_9", forgotten: true}]);
  const w = win();
  assert.match(find(w, cls("art-window-title"))[0].textContent, /Artifacts · task parser/);
  assert.equal(find(w, cls("art-f-task")).length, 0);
  assert.equal(control(w, "art-f-forgotten").attrs.checked, true);
  assert.deepEqual(find(w, cls("art-session")).map((g) => g.dataset.session), ["q_1", "q_2", "q_gone"]);
  assert.equal(button(group(w, "q_1"), "Keep all").length, 1);
  assert.equal(button(group(w, "q_2"), "Look back").length, 1);
  assert.match(group(w, "q_gone").textContent, /old · forgotten/);
  const sessions = () => find(control(w, "art-f-session"), (n) => n.tag === "option").map((o) => o.attrs.value);
  assert.deepEqual(sessions(), ["", "q_1", "q_2", "q_gone"]);
  await choose(w, "art-f-session", "q_2");
  assert.deepEqual(calls.at(-1), ["artifacts.list", {task: "t_9", sessionId: "q_2", forgotten: true}]);
  assert.deepEqual(sessions(), ["", "q_1", "q_2", "q_gone"]);
});

// -- files hidden by the human's earlier marks

// The daemon's list: found and kept unless asked, and `hidden` counts the hidden rows of the scope.
function marked(arts) {
  const now = {arts};
  return {now, answer: (m, p) => {
    if (m === "artifacts.list") {
      const asked = p.status === "all" ? null : [].concat(p.status || ["found", "kept"]);
      return {artifacts: now.arts.filter((a) => !asked || asked.includes(a.status)),
        hidden: now.arts.filter((a) => a.status === "hidden").length, sessions: {}, gaps: []};
    }
    if (m === "artifacts.status") {
      now.arts = now.arts.map((a) => (p.ids?.includes(a.id) || a.id === p.id ? {...a, status: p.status} : a));
      return {changed: p.ids || [p.id]};
    }
    return {};
  }};
}
const hiddenLine = (view) => find(view, cls("art-hid"))[0];
const likeDismissed = (id) => lone(id, "x_1", {status: "hidden", how: `like dismissed /old/${id}.md`});

test("the view says how many files earlier marks hid, lists none of them, and counts none in its rows", async () => {
  const s = marked([lone(400, "x_1"), likeDismissed(401), likeDismissed(402)]);
  const {host, calls} = await page({sessions: [form("x_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [400]);
  assert.equal(find(hiddenLine(view), cls("art-hid-text"))[0].textContent, "2 hidden by earlier marks or Jev");
  assert.deepEqual(calls[0], ["artifacts.list", {}]);
});

test("a view with no hidden file has no line, and with status all the rows show hidden ones with no line", async () => {
  const s = marked([lone(410, "x_1")]);
  const {host} = await page({sessions: [form("x_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(hiddenLine(view), undefined);
  s.now.arts = [lone(410, "x_1"), likeDismissed(411)];
  await choose(view, "art-f-status", "all");
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [410, 411]);
  assert.equal(hiddenLine(view), undefined);
});

test("Show lists the hidden files with their reason, and Keep puts one among the offered files", async () => {
  const s = marked([lone(420, "x_1"), likeDismissed(421), likeDismissed(422)]);
  const {host, calls} = await page({sessions: [form("x_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await press(button(hiddenLine(view), "Show")[0]);
  assert.deepEqual(calls.at(-1), ["artifacts.list", {status: ["kept", "found", "hidden"]}]);
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [420, 421, 422]);
  const hid = rows(view)[1];
  assert.ok(cls("art-hidden")(hid));
  assert.equal(find(hid, cls("art-why"))[0].textContent, "like dismissed /old/421.md");
  assert.match(hid.textContent, /hidden/);
  await press(button(rows(view)[1], "Keep")[0]);
  assert.deepEqual(calls.find(([m]) => m === "artifacts.status"), ["artifacts.status", {id: 421, status: "kept"}]);
  assert.equal(find(rows(view)[1], cls("art-why"))[0], undefined);
  assert.equal(find(hiddenLine(view), cls("art-hid-text"))[0].textContent, "1 hidden by earlier marks or Jev");
  await press(button(hiddenLine(view), "Hide")[0]);
  assert.deepEqual(rows(view).map((r) => Number(r.dataset.id)), [420, 421]);
  assert.equal("status" in calls.at(-1)[1], false);
});

test("Undo after Keep on a hidden file puts it back among the hidden", async () => {
  const s = marked([likeDismissed(430)]);
  const {host} = await page({sessions: [form("x_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await press(button(hiddenLine(view), "Show")[0]);
  rows(view)[0].attrs.onclick({target: rows(view)[0], metaKey: true});
  await press(button(bar(view), "Keep 1")[0]);
  assert.equal(s.now.arts[0].status, "kept");
  await press(button(bar(view), "Undo")[0]);
  assert.equal(s.now.arts[0].status, "hidden");
});

test("the badge asks for kept and new only, so hidden files add nothing to it", async () => {
  const s = marked([lone(440, "x_2"), likeDismissed(441), {...likeDismissed(442), sessionId: "x_2"}]);
  const {host, calls, polled} = await page({sessions: [form("x_2")], answer: s.answer});
  await polled();
  assert.deepEqual(calls[0], ["artifacts.list", {status: ["found", "kept"], forgotten: true}]);
  const badge = host.measureNode(form("x_2"), {sc: 1, width: 270}).host.d.badges.find((b) => b.ext === "artifacts");
  assert.equal(badge.text, "0/1");
});

test("on the Conversation tab the panel offers no hidden line: it is there to review the new ones", async () => {
  const s = marked([lone(450, "x_3"), {...likeDismissed(451), sessionId: "x_3"}]);
  const {host, onTab} = await page({sessions: [form("x_3")], answer: s.answer});
  const section = () => host.panelSections(form("x_3"), "end")[0];
  section();
  await settle();
  assert.ok(hiddenLine(section()));
  onTab("conversation");
  assert.equal(hiddenLine(section()), undefined);
});

test("another extension's item marks are chips in the row's actions cell: a link or a button", async () => {
  const pressed = [];
  const {host} = await page({
    sessions: [form("m_1")],
    answer: () => ({artifacts: [art(80, "m_1"), art(81, "m_1", {value: "/w/b.txt"})], sessions: {}, gaps: []}),
    marker: (hage) => {
      hage.ext("artifacts").marks("item").add("share", (a, session) => (a.value.endsWith(".md")
        ? {text: "Share", tone: "info", title: `share ${session.id}`, press: (el) => pressed.push([a.id, el])} : null));
      hage.ext("artifacts").marks("item").add("open", (a) => (a.value.endsWith(".md") ? {text: "open", href: "https://b.example/artifact/1"} : null));
    },
  });
  const view = host.view("artifacts.list");
  await settle();
  const [md, txt] = rows(view);
  const chips = find(find(md, cls("art-c-acts"))[0], cls("art-mark"));
  assert.deepEqual(chips.map((c) => [c.tag, c.textContent]), [["button", "Share"], ["a", "open"]]);
  assert.equal(chips[0].attrs.title, "share m_1\nfrom marker");
  assert.deepEqual([chips[1].attrs.href, chips[1].attrs.target, chips[1].attrs.rel], ["https://b.example/artifact/1", "_blank", "noopener"]);
  let stopped = false;
  chips[0].attrs.onclick({stopPropagation: () => { stopped = true; }});
  assert.deepEqual([pressed, stopped], [[[80, chips[0]]], true]);
  assert.equal(find(txt, cls("art-mark")).length, 0);
});

test("itemRows marks are a nested row under the item, one per extension, also inside an opened group", async () => {
  const shared = new Set(["/w/s1.md"]);
  const arts = [art(90, "r_1", {value: "/w/s1.md"}), art(91, "r_1", {value: "/w/s2.md"}),
    art(92, "r_1", {value: "/g/a.md"}), art(93, "r_1", {value: "/g/b.md"}), art(94, "r_1", {value: "/g/c.md"})];
  const {host} = await page({
    sessions: [form("r_1")],
    answer: () => ({artifacts: arts, sessions: {}, gaps: []}),
    marker: (hage) => {
      hage.ext("artifacts").marks("itemRows").add("url", (a) => (shared.has(a.value) ? {text: "https://b.example/artifact/9", href: "https://b.example/artifact/9"} : null));
      hage.ext("artifacts").marks("itemRows").add("remove", (a) => (shared.has(a.value) ? {text: "Remove", press: () => {}} : null));
    },
  });
  const view = host.view("artifacts.list");
  await settle();
  const shape = () => find(view, (n) => n.tag === "tr" && (cls("art-row")(n) || cls("art-sub")(n)))
    .map((n) => (cls("art-sub")(n) ? `sub ${n.dataset.id}` : n.dataset.id));
  assert.deepEqual(shape().slice(0, 2), ["90", "sub 90"]);
  const sub = find(view, cls("art-sub"))[0];
  assert.equal(sub.kids[1].attrs.colspan, "7");
  assert.deepEqual(find(sub, cls("art-mark")).map((c) => c.tag), ["a", "button"]);
  shared.add("/g/b.md");
  const disclose = find(view, cls("art-disclose"))[0];
  disclose.attrs.onclick({stopPropagation: () => {}});
  assert.ok(shape().includes("sub 93"));
  assert.equal(shape()[shape().indexOf("93") + 1], "sub 93");
});

test("a watch of the marking extension draws the open view again", async () => {
  let on = false;
  const {host, hint} = await page({
    sessions: [form("w_1")],
    answer: () => ({artifacts: [art(95, "w_1")], sessions: {}, gaps: []}),
    marked: () => { on = true; return {}; },
    marker: (hage) => {
      hage.watch("list", {}, () => {});
      hage.ext("artifacts").marks("itemRows").add("url", () => (on ? {text: "shared"} : null));
    },
  });
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(find(view, cls("art-sub")).length, 0);
  await hint("extensions.ready", null);
  assert.equal(find(view, cls("art-sub")).length, 1);
});

// -- the viewer pane (#468)

const MB = 1024 * 1024;
const pane = (node) => find(node, cls("art-pane"))[0];
const split = (node) => find(node, cls("art-split"))[0];
const viewing = (node) => cls("art-viewing")(split(node));
const click = async (row, more = {}) => { row.attrs.onclick({target: row, ...more}); await settle(); };
// `files`: id → the reply of `artifacts.file` (without `id`); a missing id is a gone file.
function viewStore(arts, files = {}) {
  const s = store(arts);
  return {...s, answer: (m, p) => {
    if (m !== "artifacts.file") return s.answer(m, p);
    const f = files[p.id] || {exists: false, viewer: null, size: null};
    const out = {id: p.id, path: `/w/${p.id}`, mediaType: null, modifiedAt: 1760000000, ...f};
    if (["markdown", "html", "text"].includes(out.viewer) && p.read !== undefined) {
      if (out.size > p.read) { out.tooLarge = true; delete out.text; }
    } else delete out.text;
    if (["image", "pdf"].includes(out.viewer)) out.url = `/artifact/${p.id}/k`;
    if (out.viewer === "markdown") out.base = `/artifact/${p.id}/k/`;
    return out;
  }};
}
const fileCalls = (calls) => calls.filter(([m]) => m === "artifacts.file").map(([, p]) => p);

test("a click on a file row views it in the pane and selects nothing; Markdown shows as page elements", async () => {
  const s = viewStore([lone(500, "p_1", {value: "/w/docs/plan.md", status: "kept"}), lone(501, "p_1")],
    {500: {viewer: "markdown", exists: true, size: 2048, mediaType: "text/markdown", text: "# Plan\n\n<b>raw</b> step"}});
  const {host, calls} = await page({sessions: [form("p_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  assert.equal(viewing(view), false);
  await click(rows(view)[0]);
  assert.deepEqual(picked(view), []);
  assert.equal(viewing(view), true);
  assert.deepEqual(fileCalls(calls), [{id: 500, read: 2 * MB}]);
  const p = pane(view);
  assert.equal(find(p, cls("art-pane-name"))[0].textContent, "plan.md");
  assert.match(find(p, cls("art-pane-status"))[0].textContent, /kept/);
  assert.equal(find(p, cls("art-pane-path"))[0].textContent.replace(/‎/g, ""), "/w/docs/");
  assert.match(find(p, cls("art-pane-meta"))[0].textContent, /2\.0 KB · text\/markdown · read /);
  assert.equal(find(p, (n) => n.tag === "h1")[0].textContent, "Plan");
  assert.equal(find(p, (n) => n.tag === "b").length, 0);
  assert.match(find(p, cls("art-md"))[0].textContent, /<b>raw<\/b> step/);
  assert.deepEqual(find(find(p, cls("art-pane-acts"))[0], (n) => n.tag === "button").map((b) => b.textContent),
    ["Open", "Show in Finder", "Reload", "Dismiss", "×"]);
  await press(button(find(p, cls("art-pane-acts"))[0], "Open")[0]);
  assert.deepEqual(calls.filter(([m]) => m === "ext.artifacts.open").at(-1), ["ext.artifacts.open", {id: 500}]);
});

test("text and HTML show as source text, an image as an <img>, a PDF in a frame, each at the route with its limit", async () => {
  const s = viewStore([lone(510, "q_1", {value: "/w/a/run.py"}), lone(511, "q_1", {value: "/w/b/page.html"}),
    lone(512, "q_1", {value: "/w/c/shot.png"}), lone(513, "q_1", {value: "/w/d/doc.pdf"})], {
    510: {viewer: "text", exists: true, size: 10, text: "print(1)\n"},
    511: {viewer: "html", exists: true, size: 30, text: "<script>alert(1)</script>"},
    512: {viewer: "image", exists: true, size: 5000, mediaType: "image/png"},
    513: {viewer: "pdf", exists: true, size: 9000, mediaType: "application/pdf"},
  });
  const {host} = await page({sessions: [form("q_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "print(1)\n");
  await click(rows(view)[1]);
  const src = find(pane(view), cls("art-pane-text"))[0];
  assert.equal(src.tag, "pre");
  assert.equal(src.textContent, "<script>alert(1)</script>");
  assert.equal(find(pane(view), (n) => n.tag === "script").length, 0);
  await click(rows(view)[2]);
  const [img] = find(pane(view), (n) => n.tag === "img");
  assert.match(img.attrs.src, new RegExp(`^/artifact/512/k\\?max=${20 * MB}&r=\\d+$`));
  assert.equal(img.attrs.alt, "shot.png");
  await click(rows(view)[3]);
  const [frame] = find(pane(view), (n) => n.tag === "iframe");
  assert.match(frame.attrs.src, new RegExp(`^/artifact/513/k\\?max=${20 * MB}&r=\\d+$`));
});

// -- Markdown images and relative links (#505)

test("a Markdown image in the file's folder shows from its base; one out of the folder or elsewhere shows its alt text", async () => {
  const md = ["![a](img/x.png)", "![b](./my%20shot.png#top)", "![c](<sub dir/y.svg>)", "![d](../up.png)",
    "![e](img/../../up.png)", "![f](/etc/z.png)", "![g](https://example.com/w.png)", "![h](%2e%2e/up.png)",
    "![i](img%2f..%2f..%2fup.png)", "![j](a\\b.png)"].join("\n\n");
  const s = viewStore([lone(520, "r_1", {value: "/w/docs/plan.md"})],
    {520: {viewer: "markdown", exists: true, size: 200, mediaType: "text/markdown", text: md}});
  const {host} = await page({sessions: [form("r_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  const imgs = find(pane(view), (n) => n.tag === "img");
  assert.deepEqual(imgs.map((i) => i.attrs.alt), ["a", "b", "c"]);
  const srcs = imgs.map((i) => i.attrs.src.replace(new RegExp(`\\?max=${20 * MB}&r=\\d+$`), ""));
  assert.deepEqual(srcs, ["/artifact/520/k/img/x.png", "/artifact/520/k/my%20shot.png", "/artifact/520/k/sub%20dir/y.svg"]);
  assert.match(find(pane(view), cls("art-md"))[0].textContent, /d\s*e\s*f\s*g\s*h\s*i\s*j$/);
});

test("an image hage web refuses (a symlink out of the folder) shows only its alt text", async () => {
  const s = viewStore([lone(525, "r_2", {value: "/w/docs/plan.md"})],
    {525: {viewer: "markdown", exists: true, size: 20, mediaType: "text/markdown", text: "see ![out](link-out.png) here"}});
  const {host} = await page({sessions: [form("r_2")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  const body = find(pane(view), cls("art-md"))[0];
  const [img] = find(body, (n) => n.tag === "img");
  const [onError] = (body.listeners || []).filter((l) => l.type === "error" && l.capture);
  assert.ok(onError, "the body hears an image's error, which does not bubble");
  onError.fn({target: {tagName: "IMG", alt: img.attrs.alt, replaceWith: img.replaceWith}});
  assert.equal(find(body, (n) => n.tag === "img").length, 0);
  assert.equal(body.textContent, "see out here");
});

test("a relative link to a file artifact of the same session views it in the pane; an absolute or any other link is text", async () => {
  const md = ["[spec](spec.md)", "[notes](../notes/n%20b.md#top)", "[abs](/w/docs/spec.md)", "[same](./spec.md?x=1)",
    "[missing](missing.md)", "[self](plan.md)", "[here](#intro)", "[up](../../../../w/docs/spec.md)",
    "[web](https://example.com/a)"].join("\n\n");
  const spec = lone(531, "s_1", {value: "/w/docs/spec.md"}), notes = lone(532, "s_1", {value: "/w/notes/n b.md", status: "dismissed"});
  const s = viewStore([lone(530, "s_1", {value: "/w/docs/plan.md"})], {
    530: {viewer: "markdown", exists: true, size: 200, mediaType: "text/markdown", text: md, sessionFiles: [spec, notes]},
    531: {viewer: "markdown", exists: true, size: 9, mediaType: "text/markdown", text: "# Spec"},
  });
  const {host, calls} = await page({sessions: [form("s_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  const body = find(pane(view), cls("art-md"))[0];
  const links = find(body, (n) => n.tag === "a");
  assert.deepEqual(links.map((a) => [a.textContent, a.attrs.href]), [
    ["spec", "#artifact-531"], ["notes", "#artifact-532"], ["same", "#artifact-531"],
    ["up", "#artifact-531"], ["web", "https://example.com/a"]]);
  assert.match(body.textContent, /abs\s*same\s*missing\s*self\s*here/);
  let prevented = false;
  const linkEl = links[1];
  body.attrs.onclick({target: {closest: (sel) => (sel === "a" ? {getAttribute: () => linkEl.attrs.href} : null)},
    preventDefault: () => { prevented = true; }});
  await settle();
  assert.equal(prevented, true);
  assert.equal(find(pane(view), cls("art-pane-name"))[0].textContent, "n b.md");
  assert.match(find(pane(view), cls("art-pane-status"))[0].textContent, /dismissed/);
  assert.equal(fileCalls(calls).at(-1).id, 532);
  body.attrs.onclick({target: {closest: () => ({getAttribute: () => "https://example.com/a"})}, preventDefault: () => assert.fail("an outside link is the browser's")});
});

test("over the limit, a gone file or a type with no viewer shows a line and no content", async () => {
  const s = viewStore([lone(520, "r_1", {value: "/w/a/big.log"}), lone(521, "r_1", {value: "/w/b/huge.png"}),
    lone(522, "r_1", {value: "/w/c/blob.bin"}), lone(523, "r_1", {value: "/w/d/gone.md", gone: true})], {
    520: {viewer: "text", exists: true, size: 3 * MB, text: "x"},
    521: {viewer: "image", exists: true, size: 21 * MB},
    522: {viewer: null, exists: true, size: 4},
  });
  const {host, calls} = await page({sessions: [form("r_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  const said = () => find(pane(view), cls("art-pane-empty"))[0]?.textContent || "";
  await click(rows(view)[0]);
  assert.match(said(), /Too large to show.*3\.0 MB.*limit 2 MB/);
  assert.equal(button(find(pane(view), cls("art-pane-empty"))[0], "Open").length, 1);
  assert.equal(find(pane(view), cls("art-pane-text")).length, 0);
  await click(rows(view)[1]);
  assert.match(said(), /Too large to show.*21\.0 MB.*limit 20 MB/);
  assert.equal(find(pane(view), (n) => n.tag === "img").length, 0);
  await click(rows(view)[2]);
  assert.match(said(), /No viewer for this type/);
  await click(rows(view)[3]);
  assert.match(said(), /No viewer for this type/, "a gone file does not open the pane");
  assert.deepEqual(fileCalls(calls).map((p) => p.id), [520, 521, 522]);
});

test("a file that was there when listed and is not when read says so", async () => {
  const s = viewStore([lone(525, "r_2", {value: "/w/a/moved.md"})]);
  const {host} = await page({sessions: [form("r_2")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  assert.match(find(pane(view), cls("art-pane-empty"))[0].textContent, /not there now/);
});

test("a gone file row does not open the pane: a click selects it, and Enter does nothing", async () => {
  const s = viewStore([lone(526, "r_3", {gone: true})]);
  const {host, calls} = await page({sessions: [form("r_3")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  assert.equal(viewing(view), false);
  assert.deepEqual(picked(view), [526]);
  await key(view, "Enter");
  assert.equal(viewing(view), false);
  assert.deepEqual(fileCalls(calls), []);
});

test("the limits come from the extension's settings, in MB", async () => {
  const s = viewStore([lone(530, "u_1", {value: "/w/a/n.txt"}), lone(531, "u_1", {value: "/w/b/i.gif"})],
    {530: {viewer: "text", exists: true, size: 1, text: "n"}, 531: {viewer: "image", exists: true, size: 1}});
  const {host, calls} = await page({sessions: [form("u_1")], answer: s.answer});
  host.settingsValues({artifacts: {textLimit: 5, fileLimit: 1}});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  assert.deepEqual(fileCalls(calls), [{id: 530, read: 5 * MB}]);
  await click(rows(view)[1]);
  assert.match(find(pane(view), (n) => n.tag === "img")[0].attrs.src, new RegExp(`max=${MB}&`));
});

test("Reload and a second click on the row read the file again; the pane shows the latest read", async () => {
  const files = {540: {viewer: "text", exists: true, size: 3, text: "one"}};
  const s = viewStore([lone(540, "v_9")], files);
  const {host, calls} = await page({sessions: [form("v_9")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  files[540] = {...files[540], text: "two"};
  await press(button(pane(view), "Reload")[0]);
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "two");
  files[540] = {...files[540], text: "three"};
  await click(rows(view)[0]);
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "three");
  assert.equal(fileCalls(calls).length, 3);
});

test("Enter opens the pane on the focused row, the arrows move it at once, and K and D act on the row in view", async () => {
  const s = viewStore([lone(550, "k_1"), lone(551, "k_1"), lone(552, "k_1", {kind: "url", value: "https://e.com/x", mediaType: null})],
    {550: {viewer: "text", exists: true, size: 1, text: "a"}, 551: {viewer: "text", exists: true, size: 1, text: "b"}});
  const {host, calls} = await page({sessions: [form("k_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await key(view, "ArrowDown");
  assert.equal(viewing(view), false);
  await key(view, "Enter");
  assert.equal(viewing(view), true);
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "a");
  await key(view, "ArrowDown");
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "b");
  assert.deepEqual(fileCalls(calls).map((p) => p.id), [550, 551]);
  await key(view, "k");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [551], status: "kept"});
  await key(view, "ArrowDown");
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "b", "a link row does not open in the pane");
  assert.deepEqual(fileCalls(calls).map((p) => p.id), [550, 551]);
});

test("with rows selected, K and D on the list act on the row in view, not on the selection", async () => {
  const s = viewStore([lone(555, "k_2"), lone(556, "k_2"), lone(557, "k_2")],
    {557: {viewer: "text", exists: true, size: 1, text: "c"}});
  const {host, calls} = await page({sessions: [form("k_2")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0], {metaKey: true});
  await click(rows(view)[1], {metaKey: true});
  assert.deepEqual(picked(view), [555, 556]);
  await click(rows(view)[2]);
  assert.equal(viewing(view), true);
  await key(view, "k");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [557], status: "kept"});
  await key(view, "d");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [557], status: "dismissed"});
  await key(view, "Escape");
  await key(view, "k");
  assert.deepEqual(calls.filter(([m]) => m === "artifacts.status").at(-1)[1], {ids: [555, 556], status: "kept"});
});

test("a link row does not open the pane; an inline row shows its text there with no read", async () => {
  const s = viewStore([lone(560, "l_1", {kind: "url", value: "https://e.com/pr/1", mediaType: null}),
    lone(561, "l_1", {kind: "inline", value: "the answer is 42", mediaType: null})]);
  const {host, calls} = await page({sessions: [form("l_1")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[0]);
  assert.equal(viewing(view), false);
  assert.deepEqual(picked(view), [560]);
  await click(rows(view)[1]);
  assert.equal(viewing(view), true);
  assert.equal(find(pane(view), cls("art-pane-text"))[0].textContent, "the answer is 42");
  assert.deepEqual(fileCalls(calls), []);
});

test("Cmd-click selects a file row and does not open the pane", async () => {
  const s = viewStore([lone(570, "c_9"), lone(571, "c_9")]);
  const {host, calls} = await page({sessions: [form("c_9")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  await click(rows(view)[1], {metaKey: true});
  assert.deepEqual(picked(view), [571]);
  assert.equal(viewing(view), false);
  assert.deepEqual(fileCalls(calls), []);
});

test("Esc in the window: the Delete confirm, then the pane, then the selection, then the window; × closes the pane", async () => {
  const s = viewStore([lone(580, "e_9"), lone(581, "e_9")], {581: {viewer: "text", exists: true, size: 1, text: "z"}});
  const {host, changed, win} = await page({sessions: [form("e_9")], answer: s.answer});
  await changed("e_9");
  await press(host.flags(form("e_9"))[0]);
  const esc = async () => { host.escape({key: "Escape", stopImmediatePropagation() {}, preventDefault() {}}); await settle(); };
  await tick(rows(win())[0]);
  await click(rows(win())[1]);
  await key(win(), "Delete");
  assert.ok(button(win(), "Cancel").length);
  await esc();
  assert.equal(button(win(), "Cancel").length, 0);
  assert.equal(viewing(win()), true);
  await esc();
  assert.equal(viewing(win()), false);
  assert.deepEqual(picked(win()), [580]);
  await esc();
  assert.deepEqual(picked(win()), []);
  await esc();
  assert.equal(win(), undefined);
  await press(host.flags(form("e_9"))[0]);
  await click(rows(win())[1]);
  await press(button(pane(win()), "×")[0]);
  assert.equal(viewing(win()), false);
});

test("the panel has no pane: a file row's View opens the window with that file in view", async () => {
  const s = viewStore([lone(590, "w_9", {value: "/w/x/notes.md"}), lone(591, "w_9", {kind: "url", value: "https://e.com", mediaType: null})],
    {590: {viewer: "markdown", exists: true, size: 5, text: "# Notes"}});
  const {host, calls, win} = await page({sessions: [form("w_9")], answer: s.answer});
  const section = () => host.panelSections(form("w_9"), "end")[0];
  section();
  await settle();
  assert.equal(find(section(), cls("art-split")).length, 0);
  assert.equal(button(rows(section())[1], "View").length, 0);
  await press(button(rows(section())[0], "View")[0]);
  await settle();
  assert.ok(win());
  assert.equal(viewing(win()), true);
  assert.equal(find(pane(win()), (n) => n.tag === "h1")[0].textContent, "Notes");
  assert.deepEqual(fileCalls(calls), [{id: 590, read: 2 * MB}]);
});

test("the Viewer layout setting: Split by default, Reader folds the list to a rail of names", async () => {
  const s = viewStore([lone(600, "g_9")], {600: {viewer: "text", exists: true, size: 1, text: "t"}});
  const {host} = await page({sessions: [form("g_9")], answer: s.answer});
  const view = host.view("artifacts.list");
  await settle();
  assert.ok(cls("art-layout-split")(split(view)));
  await click(rows(view)[0]);
  assert.ok(find(view, cls("art-handle")).length);
  host.settingsValues({artifacts: {layout: "reader"}});
  await click(rows(view)[0]);
  assert.ok(cls("art-layout-reader")(split(view)));
  assert.equal(cls("art-layout-split")(split(view)), false);
  assert.equal(viewing(view), true);
});
