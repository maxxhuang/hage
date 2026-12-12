"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const DIR = path.join(__dirname, "../../src/hage/extensions/search");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

// A minimal DOM: enough for the host to mount the Palette and to find its parts.
function node(tag, props = {}, kids = []) {
  const n = {tag, attrs: {}, dataset: {}, kids: [], text: "", listeners: {}, isConnected: true, style: {},
    classList: {
      contains: (c) => (n.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { n.attrs.class = [...new Set([...(n.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      remove: (...cs) => { n.attrs.class = (n.attrs.class || "").split(" ").filter((c) => !cs.includes(c)).join(" "); },
    },
    append: (...ks) => {
      const added = ks.filter((k) => k !== null && k !== undefined && k !== false).map((k) => (typeof k === "object" ? k : String(k)));
      added.forEach((k) => { if (typeof k === "object") k.parent = n; });
      n.kids.push(...added);
    },
    replaceChildren: (...ks) => { n.kids = []; n.append(...ks); },
    remove: () => { if (n.parent) n.parent.kids = n.parent.kids.filter((k) => k !== n); },
    addEventListener: (type, fn) => { n.listeners[type] = fn; },
    setPointerCapture: () => {},
    focus: () => {},
    get textContent() { return n.text + n.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); },
  };
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") n.text = String(v);
    else if (k === "dataset") Object.assign(n.dataset, v);
    else if (k.startsWith("on")) n.listeners[k.slice(2)] = v;
    else n.attrs[k] = v;
  }
  n.append(...kids.flat(Infinity));
  return n;
}
const dom = (tag, props, ...kids) => node(tag, props, kids);
const all = (root, pred, out = []) => {
  if (root && typeof root === "object") {
    if (pred(root)) out.push(root);
    root.kids.forEach((k) => all(k, pred, out));
  }
  return out;
};
const hasClass = (c) => (n) => (n.attrs.class || "").split(" ").includes(c);

const DISK = {snapshot: {inventoryId: "inv1", at: 1.7e9, scanning: false}, indexSet: [], groups: [], agents: []};
const REPLY = {
  disk: () => DISK,
  search: () => ({sessions: {count: 0, hits: []}, tasks: {count: 0, hits: []}, messages: {count: 0, hits: [], progress: {done: 1, total: 1}},
    artifacts: {count: 0, hits: []}}),
};

// The session forms the fleet has, for the Palette's pick.
let FORMS = [];

// `caller`, when given, is a second page half (its module) that the test drives.
async function booted(layout = "popover", chipsSide = "left", tasks = [], caller = null) {
  const body = dom("body", {});
  const calls = [];
  const row = {id: "search", name: "Search", status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
    page: {file: "page.js", style: "page.css"}, needs: {}, settings: [{key: "filtersLayout", kind: "choice", options: [["popover", "Popover"], ["inline", "Row"], ["fold", "Fold"], ["button", "Button"], ["band", "Band"]]},
      {key: "chipsSide", kind: "choice", options: [["left", "Left"], ["right", "Right"]]}], public: {}};
  const callerRow = {id: "caller", name: "Caller", status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
    page: {file: "page.js", style: null}, needs: {}, settings: [], public: {}};
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.forgotten", "session.unforget", "session.inventoryAdopt", "session.archive", "session.resume", "agent.models"],
    rpc: async (method, params) => {
      if (method === "extensions.list") return {extensions: caller ? [row, callerRow] : [row]};
      if (method.startsWith("ext.search.")) {
        const name = method.slice("ext.search.".length);
        calls.push([name, params]);
        if (!REPLY[name]) throw new Error(`no reply for ${name}`);
        return REPLY[name](params);
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url.startsWith("/ext/caller/") ? caller : import(path.join(DIR, "page.js"))),
    addStyle: () => {}, stream: () => new Promise(() => {}), redraw: () => {}, reload: () => {}, warn: (t) => { throw new Error(t); },
    later: () => {},
    core: {
      call: async () => ({}), follow: () => () => {},
      sessions: () => FORMS, session: (sid) => FORMS.find((f) => f.id === sid) ?? null, tasks: () => tasks, setting: () => null, picked: () => null,
      open: () => {}, go: async () => {}, agentIcon: () => ({href: "", color: "", glyph: "●"}),
    },
    html: dom, svg: dom, body: () => body, focused: () => null, isElement: (v) => Boolean(v && v.tag && v.classList), text: {},
  });
  await host.boot();
  // A refresh after a store change is planned 180 ms later; a slow machine must not run it.
  (await import(path.join(DIR, "timers.js"))).timers.later = () => {};
  host.settingsValues({search: {filtersLayout: layout, chipsSide}});
  return {host, body, calls};
}

const palette = (body) => all(body, hasClass("pal-box"))[0] ?? null;
const event = (over = {}) => ({key: "k", metaKey: true, ctrlKey: false, altKey: false, shiftKey: false, preventDefault() { this.prevented = true; }, ...over});

test("the page half adds a Search header button, the Undo status, and the panel's actions", async () => {
  const {host} = await booted();
  const status = host.headerStatus().find((x) => x.ext === "search");
  assert.equal(status.text, "Search ⌘K");
  assert.equal(host.headerStatus().find((x) => x.ext === "search" && x.text.startsWith("Closed")), undefined);
  assert.equal(host.status().find((e) => e.id === "search").faults.length, 0);
});

test("the Search button opens the Palette as a modal over the page, with the disk scan read on open", async () => {
  const {host, body, calls} = await booted();
  assert.equal(palette(body), null);
  host.headerStatus().find((x) => x.ext === "search").press({});
  assert.ok(palette(body), "the Palette is mounted");
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(calls.map(([n]) => n).sort(), ["disk", "search"], "the scan and the empty query's search run on open");
});

test("⌘K toggles the Palette; a plain k or a Shift+⌘K does nothing", async () => {
  const {host, body} = await booted();
  assert.equal(host.shortcut(event({metaKey: false, ctrlKey: false})), false, "a plain k does nothing");
  assert.equal(host.shortcut(event({shiftKey: true})), false);
  const e = event();
  assert.equal(host.shortcut(e), true);
  assert.equal(e.prevented, true, "⌘K is kept from the browser");
  assert.ok(palette(body));
  assert.equal(host.shortcut(event({ctrlKey: true, metaKey: false})), true, "Ctrl+K works too");
  assert.equal(palette(body), null, "a second ⌘K closes it");
});

test("the Palette draws its parts: the field, the kinds, the Filters popover, the footer with the scan line", async () => {
  const {host, body} = await booted();
  host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  const box = palette(body);
  assert.ok(all(box, hasClass("pal-q")).length >= 1);
  const kinds = all(all(box, hasClass("pal-seg"))[0], (n) => n.tag === "button").map((n) => n.attrs.role);
  assert.equal(kinds.length, 5);
  assert.equal(all(box, hasClass("pal-gl")).length, 0, "the popover is closed");
  all(box, hasClass("pal-fbtn"))[0].listeners.click();
  const groups = all(palette(body), hasClass("pal-gl")).map((n) => n.textContent);
  assert.deepEqual(groups, ["Statenone ticked: all of them", "Last activity", "Tasknone ticked: any task", "Scope"]);
  assert.match(all(box, hasClass("pal-foot"))[0].textContent, /Labels from the scan of/);
  assert.ok(all(box, (n) => n.tag === "button" && n.textContent === "Index sessions on disk…").length === 1);
});

test("the Filters layout setting moves the filters: a row under the field, or the button first", async () => {
  const inline = await booted("inline");
  inline.host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  let box = palette(inline.body);
  assert.equal(all(box, hasClass("pal-fbtn")).length, 0, "no button");
  assert.equal(all(box, hasClass("pal-inline")).length, 1, "the row shows");
  const first = await booted("button");
  first.host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  box = palette(first.body);
  assert.ok(all(box, hasClass("pal-bar"))[0].kids[0].attrs.class.includes("pal-fbtn"), "the button comes first");
});

test("the folding row folds to one line and opens again; the chips go right of the text when set", async () => {
  globalThis.localStorage = {store: {}, getItem(k) { return this.store[k] ?? null; }, setItem(k, v) { this.store[k] = v; }};
  const run = await booted("fold", "right");
  run.host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  let box = palette(run.body);
  assert.equal(all(box, hasClass("pal-inline")).length, 1, "open at first");
  all(box, hasClass("pal-fold"))[0].listeners.click();
  box = palette(run.body);
  assert.equal(all(box, hasClass("pal-inline")).length, 0, "folded");
  assert.equal(all(box, hasClass("pal-folded")).length, 1);
  const field = all(box, hasClass("pal-field"))[0];
  assert.deepEqual(field.kids.map((k) => k.attrs.class.split(" ")[0]), ["pal-glass", "pal-q", "pal-toks", "pal-run", "pal-esc"]);
  delete globalThis.localStorage;
});

test("the inline row: each group carries its class, and Show all lets the Task list wrap", async () => {
  const names = ["billing", "search-polish", "ledger-export", "fleet-lanes", "artifact-viewer", "model-picker", "toad-cards",
    "scheduler-runs", "doctor-rows"];
  const {host, body} = await booted("inline", "left", names.map((name, i) => ({id: `t${i}`, name, archived: false})));
  host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  const row = all(palette(body), hasClass("pal-inline"))[0];
  for (const c of ["state", "since", "task", "scope"]) assert.equal(all(row, hasClass(c)).length, 1, `the ${c} group`);
  const list = () => all(palette(body), hasClass("pal-tasks"))[0];
  assert.equal(hasClass("all")(list()), false, "one line at first");
  all(palette(body), hasClass("pal-more"))[0].listeners.click();
  assert.equal(hasClass("all")(list()), true, "Show all wraps the list");
});

test("Enter on new words searches them; while the search runs, the field shows its time, the glass turns, Esc stops it", async () => {
  const {host, body, calls} = await booted();
  host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  const q = all(palette(body), hasClass("pal-q"))[0];
  q.listeners.input({target: {value: "retry"}});
  const run = () => all(palette(body), hasClass("pal-run"))[0];
  assert.equal(run().textContent, "Search ↵", "new words offer Search");
  const before = calls.filter(([n]) => n === "search").length;
  let release;
  REPLY.search = () => new Promise((r) => { release = r; });
  const enter = event({key: "Enter", metaKey: false});
  q.listeners.keydown(enter);
  assert.equal(enter.prevented, true);
  await new Promise((r) => setImmediate(r));
  assert.equal(calls.filter(([n]) => n === "search").length, before + 1);
  assert.equal(calls.at(-1)[1].query, "retry");
  assert.match(run().textContent, /^Searching… \d+ ms$/);
  const hint = () => all(palette(body), hasClass("pal-footrow"))[0].kids.find(hasClass("pal-hint"))?.textContent;
  assert.equal(hint(), "↵ Wait", "the footer says Enter waits");
  assert.ok(hasClass("spin")(all(palette(body), hasClass("pal-glass"))[0]));
  assert.ok(hasClass("on")(all(palette(body), hasClass("pal-track"))[0]));
  q.listeners.keydown(event({key: "Enter", metaKey: false}));
  assert.equal(calls.filter(([n]) => n === "search").length, before + 1, "Enter waits for the running search");
  assert.equal(host.escape(event({key: "Escape", metaKey: false})), true);
  assert.ok(palette(body), "Esc stops the search and keeps the Palette open");
  assert.equal(hasClass("spin")(all(palette(body), hasClass("pal-glass"))[0]), false);
  assert.equal(hint(), "↵ Search", "the stopped words wait for Enter again");
  host.escape(event({key: "Escape", metaKey: false}));
  assert.equal(palette(body), null, "a second Esc closes the Palette");
  release({sessions: {count: 0, hits: []}});
  REPLY.search = () => ({sessions: {count: 0, hits: []}, tasks: {count: 0, hits: []}, messages: {count: 0, hits: []}, artifacts: {count: 0, hits: []}});
});

test("a done search names its words and its time; with no words, only the count", async () => {
  const {host, body} = await booted();
  host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  const run = () => all(palette(body), hasClass("pal-run"))[0];
  await new Promise((r) => setImmediate(r));
  assert.match(run().textContent, /^0 hits · \d+ ms$/);
  const q = all(palette(body), hasClass("pal-q"))[0];
  q.listeners.input({target: {value: "retry"}});
  q.listeners.keydown(event({key: "Enter", metaKey: false}));
  await new Promise((r) => setImmediate(r));
  assert.match(run().textContent, /^0 hits for "retry" · \d+ ms$/);
});

// ---------------------------------------------------------------- the pick, through the real host

const PICK_FORMS = [
  {id: "s_driven", name: "nightly", agent: "claude", drives: true, resumable: false, notResumableReason: null, state: "running", line: "", said: "", cwd: "/x"},
  {id: "s_old", name: "old", agent: "claude", drives: false, resumable: false, notResumableReason: "has nothing to resume: claude saved no conversation", state: "exited", line: "", said: "", cwd: "/x"},
];
const pickHit = (sid, key) => ({kind: "sessions", key, title: sid, place: "live", sessionId: sid, binding: null, highlights: [], snippet: "", lastActivityAt: 1, cwd: "/x"});

async function pickingHost() {
  let me, form;
  const caller = {default: (hage) => {
    me = hage;
    form = hage.layer({key: "form", kind: "modal", mount: () => ({})});
  }};
  FORMS = PICK_FORMS;
  REPLY.search = () => ({sessions: {count: 2, hits: [pickHit("s_driven", "a"), pickHit("s_old", "b")]},
    tasks: {count: 0, hits: []}, messages: {count: 0, hits: []}, artifacts: {count: 0, hits: []}});
  const booted_ = await booted("popover", "left", [], caller);
  await new Promise((r) => setImmediate(r));
  form.open();
  return {me, form, ...booted_};
}

test("a caller's pickSession opens the Palette in pick state over its modal; Enter picks the promptable row and the modal is back", async () => {
  const {me, form, body} = await pickingHost();
  const picked = me.pickSession({title: "Pick a session for a schedule"});
  await new Promise((r) => setImmediate(r));
  const pal = palette(body);
  assert.ok(pal, "the Palette is open");
  assert.equal(body.kids.filter((k) => hasClass("xlayer")(k)).length, 2);
  const formLayer = body.kids.find((k) => k.dataset?.ext === "caller");
  assert.equal(formLayer.style.display, "none");
  assert.ok(pal.attrs.class.includes("pal-picking"));
  const q = all(pal, hasClass("pal-q"))[0];
  q.listeners.keydown(event({key: "Enter", metaKey: false}));
  const session = await picked;
  assert.equal(session.id, "s_driven");
  assert.equal(palette(body), null, "the Palette closes on the pick");
  assert.equal(form.isOpen(), true);
  assert.equal(formLayer.style.display, "");
});

test("⌘K while a pick is open cancels it: the pick gives null and the modal under it stays open", async () => {
  const {me, form, host, body} = await pickingHost();
  const picked = me.pickSession({title: "Pick"});
  await new Promise((r) => setImmediate(r));
  host.shortcut(event());
  assert.equal(await picked, null);
  assert.equal(palette(body), null);
  assert.equal(form.isOpen(), true);
});

test("Esc while a pick is open gives nothing back at once, even with words typed", async () => {
  const {me, form, host, body} = await pickingHost();
  const picked = me.pickSession({title: "Pick"});
  await new Promise((r) => setImmediate(r));
  const q = all(palette(body), hasClass("pal-q"))[0];
  q.listeners.input({target: {value: "nightly"}});
  host.escape(event({key: "Escape", metaKey: false}));
  assert.equal(await picked, null);
  assert.equal(palette(body), null);
  assert.equal(form.isOpen(), true);
});

test("a pick of a row that cannot take a prompt is refused with its reason and the Palette stays open", async () => {
  const {me, body, host} = await pickingHost();
  const picked = me.pickSession({title: "Pick"});
  await new Promise((r) => setImmediate(r));
  assert.equal(all(palette(body), hasClass("pal-hit")).length, 1, "the row that cannot take a prompt is hidden until Show all");
  const showAll = all(palette(body), hasClass("pal-pickall"))[0];
  showAll.listeners.click();
  const rows = all(palette(body), hasClass("pal-hit"));
  assert.equal(rows.length, 2);
  rows[1].listeners.dblclick();
  await new Promise((r) => setImmediate(r));
  assert.match(all(palette(body), hasClass("pal-said"))[0].textContent, /transcript gone/);
  assert.ok(palette(body), "still open");
  host.escape(event({key: "Escape", metaKey: false}));
  assert.equal(await picked, null);
});

test("a click on a promptable row picks it: a click selects in the Palette, but in a pick a click picks", async () => {
  const {me, body} = await pickingHost();
  const picked = me.pickSession({title: "Pick"});
  await new Promise((r) => setImmediate(r));
  const driven = all(palette(body), hasClass("pal-hit"))[0];
  driven.listeners.click();
  await new Promise((r) => setImmediate(r));
  assert.equal((await picked).id, "s_driven");
  assert.equal(palette(body), null);
});

// ---------------------------------------------------------------- Sort and pages (#905)

const sessionHit = (key, more = {}) => ({kind: "sessions", key, title: key, place: "live", sessionId: `s_${key}`, binding: null,
  highlights: [], snippet: "", lastActivityAt: 1, cwd: "/x", ...more});
const messageHit = (key) => ({kind: "messages", key, title: key, place: "live", sessionId: "s_m", binding: "fake/m", highlights: [],
  snippet: "", lastActivityAt: 1, cwd: "/x", role: "user", turn: 1, offset: 0});
const emptyKinds = {tasks: {count: 0, hits: []}, artifacts: {count: 0, hits: []}};

async function opened(reply) {
  REPLY.search = reply;
  const run = await booted();
  run.host.shortcut(event());
  await new Promise((r) => setImmediate(r));
  return run;
}

const searches = (calls) => calls.filter(([n]) => n === "search").map(([, p]) => p);

test("the Sort control ends the kinds row; Most recent searches again from the first page", async () => {
  const {body, calls} = await opened(() => ({sessions: {count: 1, offset: 0, hits: [sessionHit("a")]}, ...emptyKinds,
    messages: {count: 0, hits: []}}));
  const bar = all(palette(body), hasClass("pal-bar"))[0];
  const sort = bar.kids.at(-1);
  assert.ok(hasClass("pal-sort")(sort), "the Sort control is the last item of the kinds row");
  const buttons = all(sort, (n) => n.tag === "button");
  assert.deepEqual(buttons.map((b) => [b.textContent, b.attrs.title, b.attrs["aria-checked"]]), [
    ["Best match", "Closest matches first: your exact words, then the closest topic.", "true"],
    ["Most recent", "Latest activity first. Word and meaning matches are mixed.", "false"],
  ]);
  assert.equal(searches(calls).at(-1).sort, "best");
  buttons[1].listeners.click();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual([searches(calls).at(-1).sort, searches(calls).at(-1).offset], ["recent", 0]);
  const now = all(all(palette(body), hasClass("pal-sort"))[0], (n) => n.tag === "button");
  assert.equal(now[1].attrs["aria-checked"], "true");
});

test("Best match draws a separator per level with its total, and each hit's match tag", async () => {
  const {body} = await opened(() => ({sessions: {count: 2, offset: 0, exactTotal: 1, relatedTotal: 1,
    hits: [sessionHit("a", {level: "exact", score: 0.62}), sessionHit("b", {level: "meaning", score: 0.55, match: "meaning"})]},
  ...emptyKinds, messages: {count: 0, hits: []}}));
  assert.deepEqual(all(palette(body), hasClass("pal-subsep")).map((n) => n.textContent), ["Exact words · 1", "Related · 1"]);
  assert.deepEqual(all(palette(body), hasClass("pal-mt")).map((n) => n.textContent), ["exact · 62%", "meaning · 55%"]);
});

test("a kind with more than a page has a pager; a page press replaces that kind's hits only", async () => {
  const page = (offset) => Array.from({length: Math.min(20, 45 - offset)}, (_, i) => sessionHit(`s${offset + i}`));
  const {body, calls} = await opened((p) => ({sessions: {count: 45, offset: p.offset, hits: page(p.offset)}, ...emptyKinds,
    messages: {count: 1, offset: p.offset, hits: p.offset ? [] : [messageHit("m0")]}}));
  const pagers = () => all(palette(body), hasClass("pal-pager"));
  assert.equal(pagers().length, 1, "only the sessions have more than one page");
  const buttons = () => all(pagers()[0], (n) => n.tag === "button");
  assert.deepEqual(buttons().map((b) => b.textContent), ["‹", "1", "2", "3", "›"]);
  assert.equal(all(pagers()[0], hasClass("of"))[0].textContent, "1–20 of 45");
  buttons().find((b) => b.textContent === "2").listeners.click();
  await new Promise((r) => setImmediate(r));
  const sent = searches(calls).at(-1);
  assert.deepEqual([sent.offset, sent.sort, sent.query], [20, "best", ""]);
  const keys = all(palette(body), hasClass("pal-hit")).map((n) => n.dataset.key);
  assert.equal(keys[0], "sessions:s20", "the page replaces the sessions' hits");
  assert.equal(keys.length, 21, "20 sessions and the message, which stays");
  assert.ok(keys.includes("messages:m0"));
  assert.equal(all(pagers()[0], hasClass("of"))[0].textContent, "21–40 of 45");
  assert.ok(hasClass("sel")(all(palette(body), hasClass("pal-hit"))[0]), "the page's first hit is selected");
});

test("a page keeps its search's Last activity border, however late it is pressed", async () => {
  const page = (offset) => Array.from({length: Math.min(20, 45 - offset)}, (_, i) => sessionHit(`s${offset + i}`));
  const {body, calls} = await opened((p) => ({sessions: {count: 45, offset: p.offset, hits: page(p.offset)}, ...emptyKinds,
    messages: {count: 0, hits: []}}));
  all(palette(body), hasClass("pal-q"))[0].listeners.input({target: {value: "since:7d "}});
  await new Promise((r) => setImmediate(r));
  const first = searches(calls).at(-1);
  assert.equal(first.filters.lastActivity, 7 * 86400);
  const realNow = Date.now;
  Date.now = () => realNow() + 3600_000;
  try {
    all(all(palette(body), hasClass("pal-pager"))[0], (n) => n.tag === "button").find((b) => b.textContent === "2").listeners.click();
    await new Promise((r) => setImmediate(r));
  } finally {
    Date.now = realNow;
  }
  const paged = searches(calls).at(-1);
  const border = (req) => req.filters.asOf - req.filters.lastActivity;
  assert.equal(paged.offset, 20);
  assert.ok(Number.isFinite(border(first)), "the search sends its time with the Last activity filter");
  assert.equal(border(paged), border(first));
});

test("a page that a newer search overtakes still frees the pager", async () => {
  const page = (offset) => Array.from({length: Math.min(20, 45 - offset)}, (_, i) => sessionHit(`s${offset + i}`));
  const answer = (offset) => ({sessions: {count: 45, offset, hits: page(offset)}, ...emptyKinds, messages: {count: 0, hits: []}});
  const {body} = await opened(() => answer(0));
  const waiting = [];
  REPLY.search = (p) => new Promise((resolve) => waiting.push(() => resolve(answer(p.offset))));
  const pageButton = () => all(all(palette(body), hasClass("pal-pager"))[0], (n) => n.tag === "button").find((b) => b.textContent === "2");
  pageButton().listeners.click();
  const q = all(palette(body), hasClass("pal-q"))[0];
  q.listeners.input({target: {value: "retry"}});
  q.listeners.keydown(event({key: "Enter", metaKey: false}));
  assert.equal(waiting.length, 2, "the page and the newer search are both asked");
  waiting[1]();
  await new Promise((r) => setImmediate(r));
  waiting[0]();
  await new Promise((r) => setImmediate(r));
  assert.ok(!pageButton().attrs.disabled, "the pager takes a press again");
  assert.equal(all(palette(body), hasClass("pal-hit"))[0].dataset.key, "sessions:s0", "the newer search's hits stay");
});

test("Settings ▸ Search: the Meaning match score row says its tip with the range once, and steps by 5", () => {
  const fs = require("node:fs");
  const vm = require("node:vm");
  const file = path.join(__dirname, "../../src/hage/web/static/ext-host.js");
  const page = vm.createContext({h: dom, require: require("node:module").createRequire(file), module: {exports: {}}});
  vm.runInContext(fs.readFileSync(file, "utf8"), page, {filename: file});
  const decl = JSON.parse(fs.readFileSync(path.join(DIR, "extension.json"), "utf8")).settings.find((s) => s.key === "meaningCut");
  const row = page.extSettingRow({}, {ext: "search", decl, value: 50});
  assert.equal(all(row, hasClass("says"))[0].textContent, "A meaning match must be at least this similar to your words. "
    + "45–70 %. Lower finds more, with more unrelated hits; higher finds fewer. Word matches are not affected.");
  const input = all(row, (n) => n.tag === "input")[0];
  assert.deepEqual([input.attrs.min, input.attrs.max, input.attrs.step], [45, 70, 5]);
});
