"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

// ---------------------------------------------------------------- a small fake page

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], isConnected: false, text: "", style: {},
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      remove: (...cs) => { node.attrs.class = (node.attrs.class || "").split(" ").filter((c) => c && !cs.includes(c)).join(" "); },
    },
    append: (...ks) => {
      const added = ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
      for (const k of added) {
        if (typeof k !== "object") continue;
        k.parent = k.parentNode = node;
        if (node.isConnected) for (const n of find(k, () => true)) n.isConnected = true;
      }
      node.kids.push(...added);
    },
    remove: () => {
      if (node.parent) node.parent.kids = node.parent.kids.filter((k) => k !== node);
      node.parent = null;
      for (const n of find(node, () => true)) n.isConnected = false;
    },
    setAttribute: (k, v) => { node.attrs[k] = v; },
    getScreenCTM: () => ({a: 1, b: 0, c: 0, d: 1, e: 0, f: 0}),
    getBoundingClientRect: () => ({left: 0, top: 0, right: 12, bottom: 12, width: 12, height: 12}),
    focus: () => { focused.at = node; },
    replaceChildren: (...ks) => { node.kids = []; node.append(ks); },
    contains: (other) => other === node || node.kids.some((k) => typeof k === "object" && k.contains(other)),
    get textContent() { return node.text + node.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); },
  };
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.text = String(v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node.attrs[k] = v;
    else node.attrs[k] = v;
  }
  node.append(kids);
  return node;
}
const h = (tag, props, ...kids) => el(tag, props, kids);
// The element that has the focus, as `document.activeElement`.
const focused = {at: null};
const find = (node, pred, out = []) => {
  if (node && typeof node === "object") {
    if (pred(node)) out.push(node);
    node.kids.forEach((k) => find(k, pred, out));
  }
  return out;
};
const cls = (c) => (n) => (n.attrs.class || "").split(" ").includes(c);

function row(id, more = {}) {
  return {id, name: id, description: `the ${id} extension`, status: "loaded", source: "local",
    version: 1, oldestVersion: 1, halves: ["page"], page: {file: "page.js", style: null}, needs: {},
    settings: [], public: {methods: [], events: []}, ...more};
}

const SESSIONS = [
  {id: "s_1", agent: "claude", line: "fix tests", said: "running pytest", state: "running", attention: null},
  {id: "s_2", agent: "omp", name: "docs", said: "", state: "waiting on you", attention: "you"},
];

// A page: modules by URL, a daemon by method, and what the host did.
function page({rows = [], modules = {}, daemon = {}, settings = {}, core = {}, herdr = false, sessionOf, sessions = SESSIONS, tasks = [{id: "t_1", name: "web", description: null, archived: false}],
  text = {width: (t) => String(t).length * 6, fit: (t) => t, wrap: (t) => [t]}} = {}) {
  const did = {rpc: [], styles: [], imports: [], redraws: 0, reloads: 0, warnings: [], core: [], follows: [], hints: []};
  let push = null;
  const body = h("body", {});
  body.isConnected = true;
  const deps = {
    tabId: "tab-1",
    pageCore: ["session.subagents", "terminal.focus", "session.journal"],
    rpc: async (method, params) => {
      did.rpc.push([method, params]);
      if (method === "extensions.list") return {apiLevel: 1, extensions: rows};
      const fn = daemon[method];
      if (!fn) throw Object.assign(new Error(`unknown ${method}`), {kind: "daemon-error"});
      return fn(params);
    },
    importModule: async (url) => {
      did.imports.push(url);
      const m = modules[url];
      if (m instanceof Error) throw m;
      if (!m) throw new Error(`Failed to fetch dynamically imported module: ${url}`);
      return m;
    },
    addStyle: (url) => did.styles.push(url),
    stream: (onEvent) => new Promise((resolve) => { push = onEvent; did.stream = resolve; }),
    redraw: () => { did.redraws++; },
    reload: () => { did.reloads++; },
    changed: () => { did.changes = (did.changes || 0) + 1; },
    sessionsChanged: (hint) => did.hints.push(hint),
    streamReady: () => { did.ready = (did.ready || 0) + 1; },
    warn: (text) => did.warnings.push(text),
    later: (fn) => { did.later = fn; },
    core: {
      call: async (name, params) => {
        did.core.push([name, params]);
        const fn = core[name];
        if (!fn) throw Object.assign(new Error(`no ${name}`), {kind: "daemon-error"});
        return fn(params);
      },
      follow: (name, params, onLine) => {
        const f = {name, params, onLine, stopped: false};
        did.follows.push(f);
        return () => { f.stopped = true; };
      },
      sessions: () => sessions,
      session: sessionOf,
      herdr: () => herdr,
      tasks: () => tasks,
      setting: (key) => settings[key],
      open: (id, e, opts) => { did.opened = id; did.openedWith = opts; },
      nodeClass: (item) => (item.attention ? "plate-sig" : "plate-obs"),
      agentIcon: (agent) => ({href: `/static/agents/${agent}.svg`, color: "#888", glyph: "●"}),
    },
    html: h, svg: h,
    body: () => body,
    focused: () => focused.at,
    isElement: (v) => Boolean(v && v.tag && v.classList),
    text,
  };
  const host = ExtHost.create(deps);
  const send = async (event, data = null) => { push({event, data}); await settle(); };
  return {host, did, send, body};
}
const settle = () => new Promise((r) => setTimeout(r, 0));
const mod = (register) => ({default: register});

// ---------------------------------------------------------------- boot and load

test("page halves register in the daemon's load order before the first render, each with its own style", async () => {
  const order = [];
  const {host, did} = page({
    rows: [row("base", {page: {file: "page.js", style: "page.css"}}), row("user", {needs: {base: 1}}),
      row("daemon-only", {halves: ["daemon"], page: null})],
    modules: {"/ext/base/page.js": mod(() => order.push("base")), "/ext/user/page.js": mod(() => order.push("user"))},
  });
  await host.boot();
  assert.deepEqual(order, ["base", "user"]);
  assert.deepEqual(did.styles, ["/ext/base/page.css"]);
  assert.deepEqual(did.imports, ["/ext/base/page.js", "/ext/user/page.js"]);
  assert.deepEqual(host.status().map((e) => [e.id, e.page]), [["base", "loaded"], ["user", "loaded"], ["daemon-only", null]]);
});

test("a page half that fails to import or register drops itself and what needs it, and is reported", async () => {
  const {host, did} = page({
    rows: [row("gone"), row("thrower"), row("needy", {needs: {thrower: 1}}), row("deeper", {needs: {needy: 1}}),
      row("fine"), row("async")],
    modules: {"/ext/thrower/page.js": mod(() => { throw new Error("boom"); }),
      "/ext/needy/page.js": mod(() => {}), "/ext/deeper/page.js": mod(() => {}),
      "/ext/fine/page.js": mod(() => {}), "/ext/async/page.js": mod(async () => {})},
  });
  await host.boot();
  const pageOf = Object.fromEntries(host.status().map((e) => [e.id, [e.page, e.error]]));
  assert.match(pageOf.gone[1], /^import: .*Failed to fetch/);
  assert.deepEqual(pageOf.thrower, ["failed", "register: Error: boom"]);
  assert.deepEqual(pageOf.needy, ["failed", "needs thrower, whose page half failed"]);
  assert.deepEqual(pageOf.deeper, ["failed", "needs needy, whose page half failed"]);
  assert.deepEqual(pageOf.fine, ["loaded", null]);
  assert.match(pageOf.async[1], /register\(hage\) is sync/);
  const reported = did.rpc.filter(([m]) => m === "extensions.pageFailed").map(([, p]) => p.id);
  assert.deepEqual(reported, ["gone", "thrower", "needy", "deeper", "async"]);
  assert.deepEqual(host.notices().map((n) => n.text),
    ["gone: its page half failed to load", "thrower: its page half failed to load", "needy: its page half failed to load",
      "deeper: its page half failed to load", "async: its page half failed to load"]);
});

test("with the daemon down the page boots with no extensions", async () => {
  const {host} = page();
  host.deps.rpc = async () => { throw Object.assign(new Error("the daemon is not running"), {kind: "daemon-unreachable"}); };
  await host.boot();
  assert.deepEqual(host.status(), []);
  assert.deepEqual(host.views(), []);
});

test("register only records: a daemon call inside it throws, and a registration after it throws", async () => {
  let kept = null, inside = null;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    kept = hage;
    try { hage.call("list"); } catch (e) { inside = e.message; }
  })}});
  await host.boot();
  assert.match(inside, /register\(hage\) only records/);
  assert.throws(() => kept.ledger.column({key: "k", title: "K", cell: () => "x"}), /only inside register\(hage\)/);
});

test("extensions.get and list give the meta of loaded extensions; a version out of range gives null", async () => {
  let seen = null;
  const {host} = page({rows: [row("base", {version: 3, oldestVersion: 2}), row("user", {needs: {base: 2}})],
    modules: {"/ext/base/page.js": mod(() => {}), "/ext/user/page.js": mod((hage) => {
      seen = [hage.extensions.get("base", {version: 3}), hage.extensions.get("base", {version: 1}),
        hage.extensions.get("nobody"), hage.extensions.list().map((m) => m.id)];
    })}});
  await host.boot();
  assert.deepEqual(seen[0], {id: "base", name: "base", version: 3, oldestVersion: 2, source: "local"});
  assert.deepEqual(seen.slice(1), [null, null, ["base", "user"]]);
});

// ---------------------------------------------------------------- calls, events and watches

test("hage.call reaches its own daemon half; another extension's method only when it is public", async () => {
  let me = null;
  const {host, did} = page({
    rows: [row("projects", {public: {methods: ["tree"], events: ["changed"]}}), row("user", {needs: {projects: 1}})],
    modules: {"/ext/projects/page.js": mod(() => {}), "/ext/user/page.js": mod((hage) => { me = hage; })},
    daemon: {"ext.user.mine": () => ({mine: 1}), "ext.projects.tree": () => ({tree: []})},
  });
  await host.boot();
  assert.deepEqual(await me.call("mine", {a: 1}), {mine: 1});
  assert.deepEqual(await me.ext("projects").call("tree"), {tree: []});
  await assert.rejects(me.ext("projects").call("secret"), /ext\.projects\.secret is not public/);
  assert.deepEqual(did.rpc.filter(([m]) => m.startsWith("ext.")), [["ext.user.mine", {a: 1}], ["ext.projects.tree", {}]]);
});

test("a watch fetches at each connection and after its events; handlers get their events", async () => {
  const got = [], heard = [];
  let n = 0;
  const {host, did, send} = page({
    rows: [row("projects", {public: {methods: ["tree"], events: ["changed"]}}), row("user", {needs: {projects: 1}})],
    modules: {
      "/ext/projects/page.js": mod((hage) => {
        hage.watch("tree", {deep: true}, (tree) => got.push(["own", tree.n]), {on: ["changed"]});
        hage.on("changed", (data) => heard.push(data));
      }),
      "/ext/user/page.js": mod((hage) => {
        hage.ext("projects").on("changed", (data) => heard.push(["user", data]));
        assert.throws(() => hage.ext("projects").on("private", () => {}), /projects\.private is not public/);
      }),
    },
    daemon: {"ext.projects.tree": () => ({n: ++n})},
  });
  await host.boot();
  await send("extensions.ready");
  await send("projects.changed", {what: "tree"});
  await send("projects.unknown", {});
  await send("extensions.ready");
  assert.deepEqual(got, [["own", 1], ["own", 2], ["own", 3]]);
  assert.deepEqual(heard, [{what: "tree"}, ["user", {what: "tree"}]]);
  assert.deepEqual(did.rpc.filter(([m]) => m === "ext.projects.tree")[0], ["ext.projects.tree", {deep: true}]);
});

test("events while a watch's call is out send one more call after it, not one each", async () => {
  const got = [], waiting = [];
  let n = 0;
  const {host, did, send} = page({
    rows: [row("mail")],
    modules: {"/ext/mail/page.js": mod((hage) => hage.watch("list", {}, (list) => got.push(list.n), {on: ["changed"]}))},
    daemon: {"ext.mail.list": () => new Promise((resolve) => waiting.push(() => resolve({n: ++n})))},
  });
  await host.boot();
  await send("extensions.ready");
  for (let i = 0; i < 10; i++) await send("mail.changed", {i});
  const calls = () => did.rpc.filter(([m]) => m === "ext.mail.list").length;
  assert.equal(calls(), 1);
  waiting.shift()();
  await settle();
  assert.equal(calls(), 2);
  waiting.shift()();
  await settle();
  assert.equal(calls(), 2);
  assert.deepEqual(got, [1, 2]);
});

test("a fault in a handler or a watch stays in its extension; the others still run", async () => {
  const heard = [];
  const {host, did, send} = page({
    rows: [row("bad", {public: {methods: [], events: ["ping"]}}), row("good")],
    modules: {
      "/ext/bad/page.js": mod((hage) => {
        hage.on("ping", () => { throw new Error("handler broke"); });
        hage.watch("tree", {}, () => { throw new Error("onChange broke"); });
      }),
      "/ext/good/page.js": mod((hage) => hage.ext("bad").on("ping", (d) => heard.push(d))),
    },
    daemon: {"ext.bad.tree": () => ({})},
  });
  await host.boot();
  await send("extensions.ready");
  await send("bad.ping", 7);
  assert.deepEqual(heard, [7]);
  assert.deepEqual(host.status().find((e) => e.id === "bad").faults,
    ["watch bad.tree: onChange broke", "on bad.ping: handler broke"]);
  assert.deepEqual(host.status().find((e) => e.id === "good").faults, []);
  assert.ok(did.warnings.some((w) => w === "extension bad: on bad.ping: handler broke"));
});

test("hage.on('sessions') runs after each poll with the fixed session form", async () => {
  const seen = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => hage.on("sessions", (xs) => seen.push(xs.map((x) => x.id))))}});
  await host.boot();
  host.polled();
  assert.deepEqual(seen, [["s_1", "s_2"]]);
});

test("a poll that ends before boot does is not lost: each sessions handler hears it once when boot is done", async () => {
  const seen = [];
  const late = {};
  const hears = (hage) => hage.on("sessions", (xs) => { hage.call("read"); seen.push([hage.id, xs.map((x) => x.id)]); });
  const {host} = page({rows: [row("a"), row("b")], daemon: {"ext.a.read": () => 1, "ext.b.read": () => 1},
    modules: {"/ext/a/page.js": mod(hears), "/ext/b/page.js": new Promise((done) => { late.load = () => done(mod(hears)); })}});
  const booted = host.boot();
  await new Promise((r) => setTimeout(r));
  host.polled();
  assert.deepEqual(seen, []);
  late.load();
  await booted;
  assert.deepEqual(seen, [["a", ["s_1", "s_2"]], ["b", ["s_1", "s_2"]]]);
  assert.deepEqual(host.status().flatMap((e) => e.faults), []);
});

test("boot with no poll before it calls no sessions handler", async () => {
  const seen = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => hage.on("sessions", () => seen.push(1)))}});
  await host.boot();
  assert.deepEqual(seen, []);
});

test("hage.redraw draws the page again, and register cannot call it (level 145)", async () => {
  let api;
  const {host, did} = page({rows: [row("a"), row("b")], modules: {"/ext/a/page.js": mod((hage) => { api = hage; }),
    "/ext/b/page.js": mod((hage) => hage.redraw())}});
  await host.boot();
  assert.equal(host.status().find((e) => e.id === "b").page, "failed");
  const before = did.redraws;
  api.redraw();
  assert.equal(did.redraws, before + 1);
});

test("the stream connects again after it ends, and stops when the daemon is gone", async () => {
  const {host, did} = page({rows: []});
  let streams = 0;
  host.deps.later = (fn) => fn();
  host.deps.stream = async (onEvent) => {
    streams++;
    if (streams === 2) onEvent({error: "daemon-unreachable", message: "the daemon went away"});
  };
  await host.boot();
  await settle();
  assert.equal(streams, 2);
  void did;
});

// ---------------------------------------------------------------- slots, badges and lines

const item = SESSIONS[0], waiter = SESSIONS[1];
const texts = (g) => find(g, (n) => n.tag === "text").map((n) => n.textContent);

test("with no session-node, the host draws a bare node, and the node keeps the drag contract", async () => {
  const {host} = page();
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  assert.equal(L.h, 58);
  assert.equal(L.room, 0);
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: 58}, {sc: 1, measured: L, picked: true});
  assert.ok(cls("xbare")(g) && cls("leafg")(g) && cls("drag")(g) && cls("plate-obs")(g) && cls("plate-picked")(g));
  assert.equal(g.dataset.key, "s_1");
  assert.deepEqual(texts(g), ["fix tests", "running"]);
  assert.equal(find(g, (n) => n.tag === "image")[0].attrs.href, "/static/agents/claude.svg");
});

// ---------------------------------------------------------------- the node edge (P5), level 25

test("an edge draws on the node's border from the face box, and adds no height when it has no measure", async () => {
  const seen = [];
  const {host} = page({rows: [row("subs")], modules: {"/ext/subs/page.js": mod((hage) => {
    hage.session.edge("beads", {draw: (x, at, ctx) => {
      seen.push([x.id, at, typeof ctx.part]);
      return ctx.svg("g", {class: "beads"}, ctx.part(ctx.svg("circle", {dataset: {sub: "a1"}})));
    }});
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 2, width: 540});
  assert.deepEqual([L.h, L.room], [116, 0]);
  const g = host.drawNode(item, {x: 10, y: 4, w: 540, h: L.h}, {sc: 2, measured: L});
  assert.deepEqual(seen, [["s_1", {l: 10, t: 4, r: 550, b: 120, w: 540, rx: 20, sc: 2}, "function"]]);
  const [edge] = find(g, cls("xedge"));
  assert.ok(cls("ext-subs")(edge));
  assert.deepEqual([edge.dataset.ext, edge.dataset.key, edge.dataset.sid], ["subs", "beads", "s_1"]);
  assert.ok(cls("xpart")(find(edge, (n) => n.tag === "circle")[0]));
});

test("an edge's measure makes space under the face, above the strip; edges stack in registration order", async () => {
  const at = [];
  const {host} = page({rows: [row("a"), row("b"), row("cost")], modules: {
    "/ext/a/page.js": mod((hage) => {
      hage.session.edge("rail", {measure: (x, ctx) => (x.id === "s_1" ? 30 * ctx.sc : 0),
        draw: (x, face, ctx) => { at.push(["a", ctx.room]); return ctx.svg("g", {}); }});
    }),
    "/ext/b/page.js": mod((hage) => {
      hage.session.edge("more", {measure: () => 5, draw: (x, face, ctx) => { at.push(["b", ctx.room]); return null; }});
    }),
    "/ext/cost/page.js": mod((hage) => {
      hage.session.line("focus", (x) => (x.id === "s_1" ? "fixing the parser" : null));
    })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 2, width: 540});
  assert.equal(L.h, 116 + 60 + 5 + (4 + 13) * 2);
  assert.equal(L.room, 60 + 5 + (4 + 13) * 2);
  const g = host.drawNode(item, {x: 10, y: 0, w: 540, h: L.h}, {sc: 2, measured: L});
  assert.deepEqual(at, [["a", {t: 116, h: 60}], ["b", {t: 176, h: 5}]]);
  assert.equal(find(g, cls("xstrip-bg"))[0].attrs.y, 116 + 65 + 2);
  assert.equal(host.measureNode(waiter, {sc: 1, width: 270}).room, 5);
});

test("a right edge takes room on the node's right: the box widens, the face keeps its width", async () => {
  const seen = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.edge("rail", {side: "right", measure: (x, ctx) => (x.id === "s_1" ? {w: 40 * ctx.sc, h: 150 * ctx.sc} : 0),
      draw: (x, face, ctx) => { seen.push([face, ctx.room]); return ctx.svg("g", {}); }});
  })}});
  await host.boot();
  const plain = host.measureNode(waiter, {sc: 2, width: 540});
  assert.equal(plain.side || 0, 0);
  const L = host.measureNode(item, {sc: 2, width: 540});
  assert.deepEqual([L.w, L.side, L.h], [540 + 80, 80, 300]);
  assert.equal(L.room, 300 - 116);
  const g = host.drawNode(item, {x: 10, y: 4, w: L.w, h: L.h}, {sc: 2, measured: L});
  const [face, room] = seen[0];
  assert.deepEqual([face.l, face.r, face.w, face.b], [10, 550, 540, 120]);
  assert.deepEqual(room, {l: 550, t: 4, w: 80, b: 4 + 300});
  assert.equal(find(g, cls("xedge")).length, 1);
});

test("a right edge that is shorter than the face adds no height; a bad measure counts as 0", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.edge("short", {side: "right", measure: () => ({w: 30, h: 10}), draw: () => null});
    hage.session.edge("odd", {side: "right", measure: () => "wide", draw: () => null});
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  assert.deepEqual([L.w, L.side, L.h, L.room], [300, 30, 58, 0]);
});

test("a right edge is not stacked under the face with the others", async () => {
  const {host} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => { hage.session.edge("r", {side: "right", measure: () => ({w: 20, h: 0}), draw: () => null}); }),
    "/ext/b/page.js": mod((hage) => { hage.session.edge("u", {measure: () => 5, draw: () => null}); })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  assert.deepEqual([L.w, L.room], [290, 5]);
});

test("session.edge side is under or right; anything else is an error", async () => {
  const errors = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    try { hage.session.edge("k", {side: "left", draw: () => null}); } catch (e) { errors.push(e.message); }
  })}});
  await host.boot();
  assert.deepEqual(errors, ["session.edge k: side is not under or right"]);
});

test("an edge that throws is a fault and draws nothing; a bad measure counts as 0", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.edge("bad", {measure: () => { throw new Error("no subs"); }, draw: () => { throw new Error("no draw"); }});
    hage.session.edge("odd", {measure: () => "tall", draw: () => "text"});
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  assert.equal(L.room, 0);
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L});
  assert.equal(find(g, cls("xedge")).length, 0);
  assert.deepEqual(host.status()[0].faults, ["session.edge bad measure: no subs", "session.edge bad draw: no draw",
    "session.edge odd draw: it returned no SVG element"]);
});

test("the host routes a pointer on an edge part to the edge: press and the hover card, not a plate drag", async () => {
  const pressed = [];
  const {host} = page({rows: [row("subs")], modules: {"/ext/subs/page.js": mod((hage) => {
    hage.session.edge("beads", {
      draw: (x, at, ctx) => ctx.svg("g", {}, ctx.part(ctx.svg("g", {dataset: {sub: "a1"}}, ctx.svg("circle", {}))), ctx.svg("rect", {})),
      press: (x, el, e, ctx) => pressed.push([x.id, el.dataset.sub, e.n, typeof ctx.open]),
      card: (x, el, ctx) => [ctx.html("b", {text: `${x.id}/${el.dataset.sub}`})],
    });
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L});
  const circle = find(g, (n) => n.tag === "circle")[0];
  const part = host.edgePart(circle);
  assert.ok(part);
  part.press({n: 7});
  assert.deepEqual(pressed, [["s_1", "a1", 7, "function"]]);
  assert.deepEqual(part.card().map((n) => n.text), ["s_1/a1"]);
  // Not a part: the edge's own drawing, the face, or nothing of an edge.
  assert.equal(host.edgePart(find(g, (n) => n.tag === "rect" && !n.attrs.class)[0]), null);
  assert.equal(host.edgePart(find(g, cls("plate"))[0]), null);
  assert.equal(host.edgePart(null), null);
});

test("an edge part with no press or card gives nothing; one that throws is a fault", async () => {
  const {host} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => { hage.session.edge("still", {draw: (x, at, ctx) => ctx.part(ctx.svg("g", {}))}); }),
    "/ext/b/page.js": mod((hage) => {
      hage.session.edge("bad", {draw: (x, at, ctx) => ctx.part(ctx.svg("g", {})),
        press: () => { throw new Error("no list"); }, card: () => { throw new Error("no card"); }});
    })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L});
  const [still, bad] = find(g, cls("xpart"));
  assert.equal(host.edgePart(still).press({}), false);
  assert.equal(host.edgePart(still).card(), null);
  assert.equal(host.edgePart(bad).press({}), true);
  assert.equal(host.edgePart(bad).card(), null);
  assert.deepEqual(host.status()[1].faults, ["session.edge bad press: no list", "session.edge bad card: no card"]);
});

// A spring that comes to rest at once, with the Spring API; `to` records each target.
function restingSpring(targets = []) {
  return {make: (value, onFrame) => ({value, onFrame}), set: (sp, v) => { sp.value = v; sp.onFrame(v); },
    to: (sp, v, opts) => { targets.push([v, opts?.response]); sp.value = v; sp.onFrame(v); opts?.onRest?.(); }};
}

test("a part drawn again under the pointer after a press starts at its grown size, not at 1", async () => {
  const starts = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.edge("beads", {draw: (x, at, ctx) => ctx.part(ctx.svg("g", {dataset: {id: "b"}}, ctx.svg("circle", {}))), press: () => {}});
  })}});
  await host.boot();
  const spring = restingSpring();
  Object.assign(host.deps, {spring: {...spring, make: (value, onFrame) => { starts.push(value); return spring.make(value, onFrame); }}, reduced: () => false});
  const L = host.measureNode(item, {sc: 1, width: 270});
  const draw = () => host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L});
  host.hover(find(draw(), cls("xpart"))[0].kids[0], true);
  host.hover(find(draw(), cls("xpart"))[0].kids[0], true);
  assert.deepEqual(starts, [1, 1.15]);
});

test("each pressable part on a node grows 1.15x from its centre on hover, with a spring; reduced motion stops it", async () => {
  const targets = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.edge("beads", {draw: (x, at, ctx) => ctx.part(ctx.svg("g", {}, ctx.svg("circle", {}))), press: () => {}});
    hage.session.badge("go", () => ({text: "go"}), {press: () => {}});
    hage.session.badge("still", () => ({text: "still"}));
  })}});
  await host.boot();
  let reduced = false;
  Object.assign(host.deps, {spring: restingSpring(targets), reduced: () => reduced});
  const L = host.measureNode(item, {sc: 1, width: 270});
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L});
  const part = find(g, cls("xpart"))[0], circle = part.kids[0];
  host.hover(circle, true);
  assert.equal(part.style.transform, "scale(1.15)");
  // From one child of the part to another is no leave.
  host.hover(circle, false, part);
  assert.equal(part.style.transform, "scale(1.15)");
  host.hover(circle, false, null);
  assert.equal(part.style.transform, "");
  const [go, still] = find(g, cls("xbadge"));
  host.hover(go.kids[1], true);
  assert.equal(go.style.transform, "scale(1.15)");
  host.hover(still.kids[1], true);
  assert.equal(still.style.transform, undefined);
  assert.deepEqual(targets.map(([v]) => v), [1.15, 1, 1.15]);
  reduced = true;
  host.hover(go.kids[1], false, null);
  const other = find(host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L}), cls("xpart"))[0];
  host.hover(other, true);
  assert.equal(other.style.transform, undefined);
});

test("session.edge needs a draw function; press, card and measure are functions when given", async () => {
  const errors = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    for (const def of [{}, {draw: 1}, {draw: () => null, press: 2}, {draw: () => null, card: "x"}, {draw: () => null, measure: 3}]) {
      try { hage.session.edge("k", def); } catch (e) { errors.push(e.message); }
    }
  })}});
  await host.boot();
  assert.deepEqual(errors, ["session.edge k: draw is not a function", "session.edge k: draw is not a function",
    "session.edge k: press is not a function", "session.edge k: card is not a function", "session.edge k: measure is not a function"]);
});

// ---------------------------------------------------------------- the corner anchor (P10), level 143

const FACE = {l: 10, t: 4, r: 550, b: 120, w: 540};
const round2 = (v) => Math.round(v * 100) / 100;
const seatsOf = (layout) => layout.seats.map(({mark, cx, cy}) => [mark, cx, round2(cy)]);
const names = (n) => Array.from({length: n}, (_, i) => `m${i}`);

test("cornerLayout seats the marks from the corner inwards along the top border, or the bottom one", () => {
  const layout = (corner, more = {}) => ExtHost.cornerLayout({at: FACE, sc: 1, corner, marks: ["a", "b", "c"], ...more});
  // A seat is 6.5 in radius and straddles the border, a third of it inside: its centre is r/3 outside the border.
  assert.deepEqual(seatsOf(layout("top-left")), [["a", 22, 1.83], ["b", 38, 1.83], ["c", 54, 1.83]]);
  assert.deepEqual(seatsOf(layout("top-right")), [["a", 538, 1.83], ["b", 522, 1.83], ["c", 506, 1.83]]);
  assert.deepEqual(seatsOf(layout("bottom-left")), [["a", 22, 122.17], ["b", 38, 122.17], ["c", 54, 122.17]]);
  assert.deepEqual(seatsOf(layout("bottom-right")), [["a", 538, 122.17], ["b", 522, 122.17], ["c", 506, 122.17]]);
  assert.equal(layout("top-left").more, null);
  // The seats scale: twice the pitch, the first seat's distance and the offset from the border.
  assert.deepEqual(seatsOf(layout("top-left", {sc: 2})).map(([, cx, cy]) => [cx, cy]), [[34, -0.33], [66, -0.33], [98, -0.33]]);
  // Only about a third of the disc is inside the card, so it clears the card's text below the border.
  for (const sc of [1, 1.14]) {
    const [top] = ExtHost.cornerLayout({at: FACE, sc, corner: "top-left", marks: ["a"]}).seats;
    const [bottom] = ExtHost.cornerLayout({at: FACE, sc, corner: "bottom-left", marks: ["a"]}).seats;
    assert.ok(top.cy + 6.5 * sc - FACE.t < 2.5 * 6.5 * sc / 3 && top.cy + 6.5 * sc - FACE.t > 0);
    assert.ok(Math.abs((FACE.b - (bottom.cy - 6.5 * sc)) - (top.cy + 6.5 * sc - FACE.t)) < 1e-9, "a bottom seat mirrors a top one");
  }
  assert.deepEqual(ExtHost.CORNERS, ["top-left", "top-right", "bottom-left", "bottom-right"]);
});

test("cornerLayout takes half the border at most, and the last seat that fits is +N", () => {
  const closed = (n, more = {}) => ExtHost.cornerLayout({at: FACE, sc: 1, corner: "top-left", marks: names(n), ...more});
  // A 540 wide face has 16 seats in its first half (the last one ends at 268.5 of 270).
  assert.equal(closed(16).seats.length, 16);
  assert.equal(closed(16).more, null);
  const over = closed(20);
  assert.equal(over.seats.length, 15);
  assert.deepEqual([over.more.n, over.more.cx, round2(over.more.cy)], [5, 262, 1.83]);
  assert.equal(closed(17).more.n, 2);
  // A face too narrow for one seat still has one: +N alone.
  const narrow = ExtHost.cornerLayout({at: {...FACE, w: 20}, sc: 1, corner: "top-right", marks: names(3)});
  assert.deepEqual([narrow.seats.length, narrow.more.n, narrow.more.cx], [0, 3, 538]);
  assert.equal(ExtHost.cornerLayout({at: {...FACE, w: 20}, sc: 1, corner: "top-right", marks: names(1)}).seats.length, 1);
  assert.deepEqual(closed(0).seats, []);
});

test("an expanded corner shows every mark at the collapsed pitch, so a seat does not move or change size", () => {
  const at = (expanded) => ExtHost.cornerLayout({at: FACE, sc: 1.5, corner: "bottom-right", marks: names(20), expanded});
  const closed = at(false), full = at(true);
  assert.equal(full.seats.length, 20);
  assert.equal(full.more, null);
  assert.deepEqual(seatsOf(full).slice(0, closed.seats.length), seatsOf(closed));
  const pitch = full.seats[0].cx - full.seats[1].cx;
  assert.ok(full.seats.every((p, i) => Math.abs(p.cx - (550 - 18 - i * pitch)) < 1e-9));
  assert.equal(pitch, 24);
  assert.deepEqual([full.pin.cx, round2(full.pin.cy)], [550 - 18 - 20 * 24, round2(full.seats[0].cy)]);
  assert.equal(closed.pin, null);
});

test("an expanded row wraps at the face width, away from the card, and the first line keeps the collapsed seats", () => {
  const face = {l: 10, t: 4, r: 280, b: 62, w: 270};
  const lay = (corner, n, more = {}) => ExtHost.cornerLayout({at: face, sc: 1, corner, marks: names(n), expanded: true, ...more});
  const closed = ExtHost.cornerLayout({at: face, sc: 1, corner: "top-left", marks: names(40)});
  assert.equal(closed.seats.length, 7);
  // 270 wide: seats at 22 + 16i up to the edge (i <= 15), 16 to a line.
  const top = lay("top-left", 40), cys = new Set(top.seats.map((p) => round2(p.cy)));
  assert.deepEqual([...cys], [1.83, -14.17, -30.17], "a top corner wraps upward, a pitch a line");
  assert.deepEqual(seatsOf(top).slice(0, 7), seatsOf(closed), "the collapsed seats do not move");
  assert.deepEqual([closed.more.cx, round2(closed.more.cy)], [top.seats[7].cx, 1.83], "+N stood where the eighth mark is");
  assert.equal(top.seats.filter((p) => round2(p.cy) === 1.83).length, 16);
  assert.deepEqual(top.seats.slice(16, 18).map((p) => [p.cx, round2(p.cy)]), [[22, -14.17], [38, -14.17]]);
  assert.ok(top.seats.every((p) => p.cx >= 10 && p.cx <= 280), "no seat leaves the face width");
  const bottom = lay("bottom-right", 40);
  assert.deepEqual([...new Set(bottom.seats.map((p) => round2(p.cy)))], [64.17, 80.17, 96.17], "a bottom corner wraps downward");
  assert.deepEqual([bottom.seats[0].cx, bottom.seats[16].cx], [268, 268]);
  // 40 marks and the pin: the pin is the 41st seat, on the third line after the 8 marks there.
  assert.deepEqual([top.pin.cx, round2(top.pin.cy)], [22 + 16 * 8, -30.17]);
  // 100 marks reach the same corner at the same pitch.
  assert.equal(new Set(lay("top-left", 100).seats.map((p) => round2(p.cy))).size, 7);
  // A face narrower than the collapsed half keeps the collapsed count a line.
  const narrow = ExtHost.cornerLayout({at: {...face, w: 60}, sc: 1, corner: "top-left", marks: names(9), expanded: true});
  assert.equal(narrow.seats.filter((p) => round2(p.cy) === 1.83).length, 3);
});

test("the backing pill reaches past the seats everywhere but toward the card, and covers every line", () => {
  const face = {l: 10, t: 4, r: 280, b: 62, w: 270}, r = 6.5, room = 9.5;
  for (const [corner, n] of [["top-left", 5], ["top-left", 40], ["top-right", 40], ["bottom-left", 40], ["bottom-right", 5]]) {
    const layout = ExtHost.cornerLayout({at: face, sc: 1, corner, marks: names(n), expanded: true});
    const {pts, box} = ExtHost.cornerShape({layout, corner, sc: 1});
    const seats = [...layout.seats, layout.pin];
    const ys = seats.map((p) => p.cy), top = corner.startsWith("top");
    // Toward the card: the seats' own inner edge, no further.
    const inner = top ? Math.max(...ys) + r : Math.min(...ys) - r;
    assert.equal(round2(top ? box.y + box.h : box.y), round2(inner), `${corner} ${n}: the card's side`);
    // Outward and sideways: a pad past the outermost seat.
    assert.equal(round2(top ? box.y : box.y + box.h), round2(top ? Math.min(...ys) - room : Math.max(...ys) + room));
    assert.equal(round2(box.x), round2(Math.min(...seats.map((p) => p.cx)) - room));
    assert.equal(round2(box.x + box.w), round2(Math.max(...seats.map((p) => p.cx)) + room));
    for (const p of seats) {
      assert.ok(p.cx - r >= box.x && p.cx + r <= box.x + box.w && (top ? p.cy + r <= box.y + box.h : p.cy - r >= box.y), "the pill holds the seat");
    }
    assert.equal(pts.length, n === 5 ? 4 : 6, "a short last line is a step");
  }
});

const SEAT = (m) => ({key: m, icon: m.toUpperCase(), title: `the ${m} mark`});
const cornerPage = (regs) => page({rows: Object.keys(regs).map((id) => row(id)), modules: Object.fromEntries(
  Object.entries(regs).map(([id, register]) => [`/ext/${id}/page.js`, mod(register)]))});
async function cornerNode({regs, w = 270, ctx = {}}) {
  const made = cornerPage(regs);
  await made.host.boot();
  const L = made.host.measureNode(item, {sc: 1, width: w});
  const draw = (more = {}) => made.host.drawNode(item, {x: 10, y: 4, w, h: L.h}, {sc: 1, measured: L, ...ctx, ...more});
  return {...made, draw};
}
const marksIn = (g, row) => find(find(g, cls(row))[0], cls("xmark"));
const BOX = () => ({left: 10, top: 4, right: 22, bottom: 16, width: 12, height: 12});
const liveTree = (g, on = true) => { for (const n of find(g, () => true)) Object.assign(n, {isConnected: on, getBoundingClientRect: BOX}); return g; };
// The whole row of a corner: drawn over the page, in the host's layer, while the corner is open, and only then.
const rowOf = (body, corner) => find(body, cls("xover")).find((r) => r.dataset.sid === corner.dataset.sid && r.dataset.corner === corner.dataset.corner) ?? null;
// The bounds of a rounded path: its straight sides reach them, so its end points do.
const pathBounds = (d) => {
  const pts = [...d.matchAll(/([MLA])([^MLAZ]*)/g)].map(([, c, args]) => {
    const n = args.trim().split(/[ ,]+/).map(Number);
    return c === "A" ? {x: n[5], y: n[6]} : {x: n[0], y: n[1]};
  });
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  return {x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys)};
};
const near = (a, b, msg) => assert.ok(Math.abs(a - b) < 0.11, `${msg}: ${a} is not ${b}`);
const cxOf = (m) => Number(find(m, (n) => n.tag === "circle")[0].attrs.cx);

test("corner marks of every registration are ordered by order, and equal orders by load order", async () => {
  const {draw} = await cornerNode({regs: {
    a: (hage) => hage.session.corner("x", {corner: "top-left", order: 20, marks: () => [SEAT("a1")]}),
    b: (hage) => {
      hage.session.corner("y", {corner: "top-left", order: 10, marks: () => [SEAT("b1")]});
      hage.session.corner("z", {corner: "top-left", order: 20, marks: () => [SEAT("b2")]});
      hage.session.corner("r", {corner: "top-right", order: 0, marks: () => [SEAT("r1")]});
    },
  }});
  const g = draw();
  const [left, right] = find(g, cls("xcorner"));
  assert.deepEqual([left.dataset.corner, right.dataset.corner], ["top-left", "top-right"]);
  const row = marksIn(left, "xcol");
  assert.deepEqual(row.map((m) => m.dataset.mark), ["b1", "a1", "b2"]);
  assert.deepEqual(row.map((m) => [m.dataset.ext, m.dataset.reg]), [["b", "y"], ["a", "x"], ["b", "z"]]);
  assert.deepEqual(row.map(cxOf), [22, 38, 54]);
  assert.ok(cxOf(marksIn(right, "xcol")[0]) > row.map(cxOf).at(-1), "the right corner is seated from the right edge");
  // A character is SVG text in the host's seat; no row overflows, so no second row.
  assert.deepEqual(find(row[0], cls("xmark-glyph")).map((n) => n.text), ["B"]);
  assert.equal(find(g, cls("xexp")).length, 0);
});

test("a corner with nothing to show draws no group; a function icon is drawn in a 12-unit box", async () => {
  const {draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("none", {corner: "bottom-left", order: 0, marks: () => []});
    hage.session.corner("fn", {corner: "bottom-right", order: 0, marks: () => [
      {key: "f", title: "f", icon: (svg) => [svg("path", {d: "M1 1L5 5"}), svg("circle", {cx: 6, cy: 6, r: 2})]}]});
  }}});
  const g = draw();
  assert.deepEqual(find(g, cls("xcorner")).map((n) => n.dataset.corner), ["bottom-right"]);
  const [icon] = find(g, cls("xmark-icon"));
  assert.equal(icon.kids.length, 2);
  assert.match(icon.attrs.transform, /^translate\(.+\) scale\(0\.82\)$/);
});

test("a corner that overflows has the collapsed row with +N and the whole row at the same seats", async () => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  const closed = marksIn(corner, "xcol");
  assert.equal(find(corner, cls("xexp")).length, 0, "the node holds the collapsed row; the whole row is not drawn while it is closed");
  assert.equal(rowOf(body, corner), null);
  host.hover(closed[0], true);
  const row = rowOf(body, corner), full = marksIn(row, "xexp");
  // 270 wide: eight seats in the first half, seven marks and +N.
  assert.deepEqual(closed.map((m) => m.dataset.mark ?? `+${m.dataset.more}`), [...names(7), "+3"]);
  assert.deepEqual(full.map((m) => m.dataset.mark), names(10));
  assert.deepEqual(full.slice(0, 7).map(cxOf), closed.slice(0, 7).map(cxOf));
  assert.equal(cxOf(closed[7]), cxOf(full[7]));
  const radius = (m) => find(m, (n) => n.tag === "circle")[0].attrs.r;
  assert.deepEqual(new Set([...full, ...closed].map(radius)).size, 1);
  // The whole row's backing starts where the hit area does and reaches past it, and is one path.
  const [hit] = find(corner, cls("xhit")), [pill] = find(row, cls("xpill"));
  assert.equal(pill.tag, "path");
  // By hand: 11 seats (10 marks and the pin) from x = 22 at a pitch of 16 end at 182; a seat is 6.5 wide and the
  // backing 3 more past it. The face's top is 4 and a seat's centre a third of 6.5 above it: 1.83.
  const box = pathBounds(pill.attrs.d);
  near(box.x0, 22 - 9.5, "the backing starts a pad before the first seat");
  near(box.x1, 182 + 9.5, "and ends a pad after the pin");
  near(box.y0, 1.83 - 9.5, "a pad outward");
  near(box.y1, 1.83 + 6.5, "and the seats' own inner edge toward the card");
  near(Number(hit.attrs.x), box.x0, "the hit area starts where the backing does");
  assert.ok(box.x1 - box.x0 > Number(hit.attrs.width));
  assert.equal(find(row, cls("xmore")).length, 0);
  assert.equal(corner.attrs.class, "xcorner open");
  assert.equal(row.attrs.class, "xcorner xover open");
});

test("the +N label stops at +99 and the hover card keeps the real count", async () => {
  const label = async (n) => {
    const {host, draw} = await cornerNode({regs: {a: (hage) => hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(n).map(SEAT)})}});
    const [more] = find(draw(), cls("xmore"));
    return [find(more, (x) => x.tag === "text")[0].text, more.dataset.more, host.edgePart(more).card()[0].textContent];
  };
  assert.deepEqual(await label(30), ["+23", "23", "+23 more"]);
  assert.deepEqual(await label(106), ["+99", "99", "+99 more"]);
  assert.deepEqual(await label(150), ["+99", "143", "+143 more"]);
});

test("a pointer on a corner opens its row, off it closes the row, and a redraw keeps the row open", async (t) => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  const [first] = marksIn(corner, "xcol");
  assert.equal(rowOf(body, corner), null, "closed: no row over the page");
  host.hover(first, true);
  assert.ok(cls("open")(corner));
  const row = rowOf(body, corner), [other] = marksIn(row, "xexp");
  assert.ok(row.isConnected, "open: the row is drawn over the page");
  // From the collapsed corner into the row over it (the rows swap under the pointer): one corner, still open.
  host.hover(first, false, other);
  assert.ok(cls("open")(corner));
  assert.equal(rowOf(body, corner), row, "the same row stays");
  const [again] = find(liveTree(draw()), cls("xcorner"));
  assert.ok(cls("open")(again), "a redraw under the pointer keeps the row open");
  // A pointer at rest keeps it open past the next polls: only a pointerout closes it.
  const later = Date.now() + 6000;
  t.mock.method(Date, "now", () => later);
  const [rested] = find(liveTree(draw()), cls("xcorner"));
  assert.ok(cls("open")(rested), "a redraw after the pointer has rested a while keeps it open");
  host.sweep();
  assert.ok(cls("open")(rowOf(body, corner)));
  assert.notEqual(rowOf(body, corner), row, "the page's sweep draws the row again from the new node");
  host.hover(other, false, null);
  assert.ok(!cls("open")(rested));
  assert.equal(rowOf(body, corner), null, "closed: the row leaves the page");
  assert.ok(!cls("open")(find(draw(), cls("xcorner"))[0]));
});

test("a press on +N pins the row until Esc or a press outside it; a press in it keeps it", async () => {
  const {host, did, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  // A poll: the page draws the node and sweeps.
  const pinned = () => { const [g] = find(liveTree(draw()), cls("xcorner")); host.sweep(); return g; };
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  const [more] = marksIn(corner, "xcol").slice(-1);
  assert.match(host.edgePart(more).card().map((n) => n.textContent).join(" "), /\+3 more.*opens when the pointer is on it.*Press to keep it open/);
  assert.equal(host.edgePart(more).press({}), true);
  assert.equal(pinned().attrs.class, "xcorner open pinned");
  host.hover(more, false, null);
  assert.ok(cls("pinned")(pinned()));
  const inside = marksIn(rowOf(body, corner), "xexp")[0], plate = find(draw(), cls("plate"))[0];
  host.pressed({target: inside});
  assert.ok(cls("pinned")(pinned()));
  assert.equal(did.redraws, 0);
  const drawn = pinned();
  host.pressed({target: plate});
  assert.equal(pinned().attrs.class, "xcorner");
  assert.equal(drawn.attrs.class, "xcorner", "the drawn group is unpinned in place");
  assert.equal(rowOf(body, corner), null, "and its row leaves the page");
  assert.equal(did.redraws, 0, "a press that unpins does not redraw ahead of core's drag of the same press");
  host.edgePart(more).press({});
  assert.ok(cls("pinned")(pinned()));
  const esc = {key: "Escape", prevented: false, preventDefault() { this.prevented = true; }};
  assert.equal(host.escape(esc), true);
  assert.equal(esc.prevented, true);
  assert.equal(pinned().attrs.class, "xcorner");
  // Nothing pinned: Esc is not this host's.
  assert.equal(host.escape({key: "Escape"}), false);
});

const textOf = (card) => card.map((n) => n.textContent).join(" ");

test("an open row ends with a pin seat at the mark pitch and size; the collapsed row has none", async () => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  const [col] = find(corner, cls("xcol"));
  host.hover(marksIn(corner, "xcol")[0], true);
  const [exp] = find(rowOf(body, corner), cls("xexp"));
  assert.equal(find(col, cls("xpin")).length, 0);
  const [pin] = find(exp, cls("xpin")), seats = find(exp, cls("xmark"));
  assert.equal(seats.length, 10, "the pin is no mark");
  const circle = (n) => find(n, (x) => x.tag === "circle")[0].attrs;
  assert.equal(circle(pin).cx - cxOf(seats.at(-1)), 16, "one pitch after the last mark");
  assert.equal(circle(pin).r, circle(seats[0]).r);
  assert.deepEqual(seats.map(cxOf), seats.map((_, i) => 22 + 16 * i), "no mark moved");
  const box = ExtHost.cornerShape({layout: ExtHost.cornerLayout({at: {l: 10, t: 4, r: 280, b: 62, w: 270}, sc: 1, corner: "top-left", marks: names(10), expanded: true}), corner: "top-left", sc: 1}).box;
  assert.ok(box.x + box.w > Number(circle(pin).cx) + 6.5, "the backing reaches the pin");
  const fits = await cornerNode({regs: {a: (hage) => hage.session.corner("few", {corner: "top-left", order: 0, marks: () => names(3).map(SEAT)})}});
  assert.equal(find(fits.draw(), cls("xpin")).length, 0);
});

test("a press on the pin seat keeps the row open and a second press lets it go; its card says which", async () => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const corner = () => { const [g] = find(liveTree(draw()), cls("xcorner")); host.sweep(); return g; };
  const [first] = find(liveTree(draw()), cls("xcorner"));
  host.hover(marksIn(first, "xcol")[0], true);
  const pin = () => find(rowOf(body, first), cls("xpin"))[0];
  assert.match(textOf(host.edgePart(pin()).card()), /^Keep the row open /);
  host.hover(pin(), true);
  assert.equal(host.edgePart(pin()).press({}), true);
  assert.equal(corner().attrs.class, "xcorner open pinned");
  assert.match(textOf(host.edgePart(pin()).card()), /^Unpin the row /);
  // The row stays when the pointer leaves, and a press inside it keeps it.
  host.hover(pin(), false, null);
  assert.ok(cls("pinned")(corner()));
  host.pressed({target: pin()});
  assert.ok(cls("pinned")(corner()));
  host.hover(pin(), true);
  assert.equal(host.edgePart(pin()).press({}), true);
  assert.equal(corner().attrs.class, "xcorner open", "unpinned: open while the pointer is on it");
  host.hover(pin(), false, null);
  assert.equal(corner().attrs.class, "xcorner");
  assert.equal(rowOf(body, first), null, "closed: the pin seat is not on the page");
  host.hover(marksIn(corner(), "xcol")[0], true);
  host.edgePart(pin()).press({});
  assert.equal(host.escape({key: "Escape"}), true);
  assert.ok(!cls("pinned")(corner()));
  assert.ok(!cls("pinned")(rowOf(body, first)), "unpinned in place; the pointer is still on the corner, so the row stays");
});

test("a pinned row that fits again is let go at the redraw, so Esc reaches the view", async () => {
  let count = 10, viewEsc = 0;
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(count).map(SEAT)});
    hage.view({key: "v", title: "V", mount: () => ({escape: () => { viewEsc++; return true; }})});
  }}});
  host.view("a.v").isConnected = true;
  const corner = () => find(draw(), cls("xcorner"))[0];
  host.edgePart(marksIn(corner(), "xcol").at(-1)).press({});
  assert.ok(cls("pinned")(corner()));
  count = 5;
  assert.equal(corner().attrs.class, "xcorner", "it fits now: one row, nothing pinned");
  assert.equal(host.escape({key: "Escape"}), true);
  assert.equal(viewEsc, 1, "the key went to the view, not to a pin that is gone");
  // A hover on the corner goes the same way: a row that grows again does not come back open.
  count = 10;
  host.hover(marksIn(corner(), "xcol")[0], true);
  count = 5;
  corner();
  count = 10;
  assert.equal(corner().attrs.class, "xcorner");
});

test("a pin or a hover on a session that leaves is let go: Esc is free, and the row is closed when it comes back", async () => {
  let viewEsc = 0;
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
    hage.session.corner("many2", {corner: "top-right", order: 0, marks: () => names(10).map(SEAT)});
    hage.view({key: "v", title: "V", mount: () => ({escape: () => { viewEsc++; return true; }})});
  }}});
  host.view("a.v").isConnected = true;
  const [left, right] = find(liveTree(draw()), cls("xcorner"));
  host.edgePart(marksIn(left, "xcol").at(-1)).press({});
  host.hover(marksIn(right, "xcol")[0], true);
  // The same session still drawn: a poll's sweep keeps both.
  host.sweep();
  assert.ok(cls("pinned")(find(liveTree(draw()), cls("xcorner"))[0]));
  assert.ok(cls("open")(find(draw(), cls("xcorner"))[1]));
  liveTree(left, false);
  liveTree(right, false);
  for (const g of find(draw(), cls("xcorner"))) liveTree(g, false);
  host.sweep();
  assert.equal(host.escape({key: "Escape"}), true);
  assert.equal(viewEsc, 1);
  const [again, other] = find(liveTree(draw()), cls("xcorner"));
  assert.deepEqual([again.attrs.class, other.attrs.class], ["xcorner", "xcorner"]);
});

test("a pointer that moves to another corner closes the corner whose pointerout never came, at once", async () => {
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
    hage.session.corner("many2", {corner: "top-right", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [left, right] = find(draw(), cls("xcorner"));
  host.hover(marksIn(left, "xcol")[0], true);
  assert.ok(cls("open")(left));
  host.hover(marksIn(right, "xcol")[0], true);
  assert.equal(left.attrs.class, "xcorner");
  assert.ok(cls("open")(right));
  host.edgePart(marksIn(right, "xcol").at(-1)).press({});
  host.hover(marksIn(left, "xcol")[0], true);
  assert.ok(cls("open")(right));
});

test("a pinned card on a mark that sits only past the fold keeps its row open until the card closes", async () => {
  let handle;
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    handle = hage.layer({key: "card", kind: "popover", mount: () => ({})});
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT),
      press: (x, key, ev, ctx) => handle.open({key}, {anchor: () => ctx.mark(key)})});
  }}});
  // A poll: the page draws the node and sweeps.
  const corner = () => { const [g] = find(liveTree(draw()), cls("xcorner")); host.sweep(); return g; };
  const lastOf = (g) => marksIn(rowOf(body, g), "xexp").at(-1);
  const plate = find(draw(), cls("plate"))[0], first = corner();
  assert.equal(marksIn(first, "xcol").some((m) => m.dataset.mark === "m9"), false, "m9 is past the fold");
  host.hover(marksIn(first, "xcol")[0], true);
  const last = lastOf(first);
  host.edgePart(last).press({});
  assert.equal(handle.isOpen(), true);
  // The pointer leaves: the row stays open, so the card's anchor stays on the screen.
  host.hover(last, false, null);
  assert.ok(cls("open")(first));
  assert.ok(rowOf(body, first), "the row is still over the page");
  const again = corner();
  assert.ok(cls("open")(again), "a redraw draws it open");
  assert.equal(handle.isOpen(), true);
  // The card closes (here by its own close; Esc and a press outside close it the same way).
  handle.close();
  assert.equal(again.attrs.class, "xcorner");
  assert.equal(rowOf(body, again), null);
  host.hover(marksIn(again, "xcol")[0], true);
  host.edgePart(lastOf(again)).press({});
  host.hover(marksIn(again, "xcol")[0], false, null);
  assert.ok(cls("open")(again));
  host.pressed({target: plate});
  assert.equal(handle.isOpen(), false);
  assert.equal(again.attrs.class, "xcorner");
  host.hover(marksIn(again, "xcol")[0], true);
  host.edgePart(lastOf(again)).press({});
  host.hover(marksIn(again, "xcol")[0], false, null);
  assert.equal(host.escape({key: "Escape"}), true);
  assert.equal(handle.isOpen(), false);
  assert.equal(again.attrs.class, "xcorner");
  assert.equal(rowOf(body, again), null);
});

test("a pinned card on a mark of a row that fits does not touch the row", async () => {
  let handle;
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    handle = hage.layer({key: "card", kind: "popover", mount: () => ({})});
    hage.session.corner("few", {corner: "top-left", order: 0, marks: () => names(3).map(SEAT),
      press: (x, key, ev, ctx) => handle.open({key}, {anchor: () => ctx.mark(key)})});
  }}});
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  host.edgePart(marksIn(corner, "xcol")[0]).press({});
  assert.equal(handle.isOpen(), true);
  assert.equal(corner.attrs.class, "xcorner");
  handle.close();
  assert.equal(marksIn(corner, "xcol").length, 3);
  assert.equal(corner.attrs.class, "xcorner");
});

test("a press on a mark with no press action pins an overflowing row, and does nothing on a row that fits", async () => {
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
    hage.session.corner("few", {corner: "top-right", order: 0, marks: () => names(2).map(SEAT)});
  }}});
  const [left, right] = find(draw(), cls("xcorner"));
  assert.equal(host.edgePart(marksIn(right, "xcol")[0]).press({}), false);
  assert.equal(host.edgePart(marksIn(left, "xcol")[0]).press({}), true);
  assert.ok(cls("pinned")(find(draw(), cls("xcorner"))[0]));
  assert.ok(!cls("pinned")(find(draw(), cls("xcorner"))[1]));
});

test("ctx.mark gives a mark's element on the page: the pressed one while it stays in the row that is shown, else the page's own", async () => {
  const seen = {};
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT),
      press: (x, key, ev, ctx) => { seen.press = ctx; }, card: (x, key, ctx) => { seen.card = ctx; return null; }});
  }}});
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  const [first] = marksIn(corner, "xcol");
  host.edgePart(first).press({});
  assert.equal(seen.press.mark("m0"), first);
  host.hover(first, true);
  const row = rowOf(body, corner), whole = marksIn(row, "xexp");
  assert.equal(seen.press.mark("m0"), whole[0], "open: the copy in the row over the page, not the collapsed one under it");
  assert.ok(row.isConnected && whole[0].isConnected);
  host.edgePart(whole[0]).press({});
  assert.equal(seen.press.mark("m0"), whole[0], "pressed in the open row: that copy");
  host.edgePart(whole.at(-1)).card();
  assert.equal(seen.card.mark("m9"), whole.at(-1), "a mark past the fold has only the whole row's copy");
  assert.equal(seen.press.mark("m1"), whole[1], "another mark: the row that is shown");
  // The row closes and leaves the page: the mark is the collapsed one.
  host.hover(first, false, null);
  assert.equal(seen.press.mark("m0"), first);
  assert.equal(seen.press.mark("m1"), marksIn(corner, "xcol")[1]);
  assert.equal(seen.press.mark("m9"), null, "a mark past the fold has no element while the row is closed");
  host.hover(first, true);
  const [again] = find(liveTree(draw()), cls("xcorner"));
  host.sweep();
  assert.equal(seen.press.mark("m0"), marksIn(rowOf(body, again), "xexp")[0], "a redraw: the row drawn from the new node");
  host.hover(first, false, null);
  assert.equal(seen.press.mark("m0"), marksIn(again, "xcol")[0]);
  for (const n of find(find(again, cls("xcol"))[0], () => true)) n.isConnected = false;
  assert.equal(seen.press.mark("m0"), null);
});

test("a redraw that the page drops for the node it kept leaves ctx.mark on the page's element, and the popover stays", async () => {
  let handle, seen;
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    handle = hage.layer({key: "card", kind: "popover", mount: () => ({})});
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT),
      press: (x, key, ev, ctx) => { seen = ctx; handle.open({key}, {anchor: () => ctx.mark(key)}); }});
  }}});
  // The page: the nodes it keeps, found by their data like `querySelector` does.
  const page = {kept: null};
  const query = (root) => (sel) => {
    const want = [...sel.matchAll(/\[data-(\w+)="([^"]*)"\]/g)].map(([, k, v]) => [k, v]);
    const inRow = /\.(xcol|xexp) /.exec(sel)?.[1];
    const pool = inRow ? find(find(root, cls(inRow))[0], cls("xmark")) : find(root, cls("xcorner"));
    return pool.find((n) => want.every(([k, v]) => n.dataset[k] === v)) ?? null;
  };
  body.querySelector = (sel) => query(page.kept)(sel);
  const poll = (keep) => {
    const [g] = find(liveTree(draw()), cls("xcorner"));
    if (keep === "new") { if (page.kept) liveTree(page.kept, false); page.kept = g; g.querySelector = query(g); } else liveTree(g, false);
    return g;
  };
  poll("new");
  const [group] = find(page.kept, cls("xcorner"));
  host.hover(marksIn(group, "xcol")[0], true);
  host.edgePart(marksIn(rowOf(body, group), "xexp").at(-1)).press({});
  assert.equal(handle.isOpen(), true);
  host.hover(marksIn(group, "xcol")[0], false, null);
  // Poll 1 changed the node: the page has it. Poll 2 did not: the page keeps poll 1's, and drops poll 2's.
  const one = poll("new");
  host.sweep();
  const two = poll("keep");
  assert.notEqual(two, one);
  host.sweep();
  assert.equal(handle.isOpen(), true, "the card stays on the node the page has");
  assert.ok(cls("open")(one), "and so does the row it is on");
  host.follow();
  assert.equal(handle.isOpen(), true);
  assert.equal(seen.mark("m9"), marksIn(rowOf(body, one), "xexp").at(-1), "the row is drawn from the node the page has");
  assert.equal(seen.mark("m0"), marksIn(rowOf(body, one), "xexp")[0]);
  handle.close();
  assert.equal(one.attrs.class, "xcorner", "closing the card closes the row the page has");
  assert.equal(rowOf(body, one), null);
});

test("a corner that fits is never open: its marks stay drawn and pressable under the pointer", async () => {
  const pressed = [];
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("lone", {corner: "top-right", order: 0, marks: () => [SEAT("a1")], press: (x, key) => pressed.push(key)});
    hage.session.corner("start", {corner: "top-left", order: 0, marks: () => [SEAT("s1")]});
  }}});
  const [left, right] = find(draw(), cls("xcorner"));
  assert.equal(right.dataset.corner, "top-right");
  for (const corner of [left, right]) {
    const [mark] = marksIn(corner, "xcol");
    host.hover(mark, true);
    assert.equal(corner.attrs.class, "xcorner");
    assert.equal("over" in corner.dataset, false, "a corner that fits carries no overflow flag");
    host.hover(mark, false, null);
  }
  const [mark] = marksIn(right, "xcol");
  host.hover(mark, true);
  assert.equal(find(find(draw(), cls("xcorner"))[0], cls("xcol")).length, 1);
  assert.equal(find(draw(), cls("xcorner"))[0].attrs.class, "xcorner");
  assert.equal(host.edgePart(mark).press({}), true);
  assert.deepEqual(pressed, ["a1"]);
  // A press on a mark with no action of its own pins nothing when the corner fits.
  assert.equal(host.edgePart(marksIn(left, "xcol")[0]).press({}), false);
  assert.ok(!cls("pinned")(find(draw(), cls("xcorner"))[0]));
});

test("a pointer that went to another part of the node views clears a row held open by a pointerout that never came", async () => {
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [corner] = find(draw(), cls("xcorner"));
  host.hover(marksIn(corner, "xcol")[0], true);
  assert.ok(cls("open")(find(draw(), cls("xcorner"))[0]));
  host.hover(find(draw(), cls("plate"))[0], true);
  assert.ok(!cls("open")(find(draw(), cls("xcorner"))[0]));
});

// An element of the page outside the views (the panel, the header): no views handler sees a pointer on it.
const outside = (...classes) => ({classList: {contains: (c) => classes.includes(c)}, parentNode: null, style: {}});

test("a pointer that reaches the panel or the header closes a row that a redraw replaced under the pointer", async () => {
  const {host, draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const spring = [];
  Object.assign(host.deps, {spring: restingSpring(spring), reduced: () => false});
  const [first] = find(draw(), cls("xcorner"));
  host.hover(marksIn(first, "xcol")[0], true);
  spring.length = 0;
  // The press redraws the node: the new row gets no pointerover, and the old one no pointerout.
  const [redrawn] = find(draw(), cls("xcorner"));
  assert.notEqual(redrawn, first);
  assert.ok(cls("open")(redrawn));
  // On the corner itself the page-level handler changes nothing.
  host.cornerPointer(marksIn(redrawn, "xcol")[0]);
  assert.ok(cls("open")(redrawn));
  host.cornerPointer(outside("panel"));
  assert.ok(!cls("open")(redrawn), "the panel is not the corner: the row closes");
  assert.ok(!cls("open")(find(draw(), cls("xcorner"))[0]), "and stays closed on the next draw");
  // A pinned row stays; a badge that grows on hover does not start the spring from here.
  host.edgePart(marksIn(redrawn, "xcol").at(-1)).press({});
  host.cornerPointer(outside("xbadge", "xpress"));
  assert.ok(cls("pinned")(find(draw(), cls("xcorner"))[0]));
  assert.deepEqual(spring, []);
});

test("a press on the backing of the open row pins it; a press on a mark of an overflowing corner with no action pins it too", async () => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const poll = () => { const [g] = find(liveTree(draw()), cls("xcorner")); host.sweep(); return g; };
  const plate = find(draw(), cls("plate"))[0], corner = poll();
  const [hit] = find(corner, cls("xhit"));
  host.hover(marksIn(corner, "xcol")[0], true);
  const [pill] = find(rowOf(body, corner), cls("xpill"));
  const part = host.edgePart(pill);
  assert.match(part.card().map((n) => n.textContent).join(" "), /Keep the row open.*Press here/, "a card, so the plate's hover preview does not open over the row");
  assert.equal(part.press({}), true);
  assert.equal(poll().attrs.class, "xcorner open pinned");
  // A press inside the pinned corner keeps it; one outside lets it go.
  host.pressed({target: pill});
  assert.ok(cls("pinned")(poll()));
  host.pressed({target: plate});
  assert.ok(!cls("pinned")(poll()));
  host.hover(marksIn(corner, "xcol")[0], false, null);
  assert.equal(rowOf(body, corner), null);
  assert.equal(host.edgePart(hit).press({}), true, "the collapsed row's hit area is the backing for a pointer that does not hover");
  host.pressed({target: plate});
  host.hover(marksIn(poll(), "xcol")[0], true);
  assert.equal(host.edgePart(marksIn(rowOf(body, corner), "xexp")[0]).press({}), true);
  assert.ok(cls("pinned")(poll()));
});

test("a mark the extension flags as a signal has the signal class", async () => {
  const {draw} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("x", {corner: "top-left", order: 0, marks: () => [{...SEAT("a1"), signal: true}, SEAT("a2"), {...SEAT("a3"), signal: "yes"}]});
  }}});
  assert.deepEqual(marksIn(find(draw(), cls("xcorner"))[0], "xcol").map((m) => cls("sig")(m)), [true, false, false]);
});

test("a corner mark's press and card go to its registration, with a card of its title as the default", async () => {
  const pressed = [];
  const {host, draw} = await cornerNode({regs: {
    a: (hage) => hage.session.corner("x", {corner: "top-right", order: 0, marks: () => [SEAT("a1")],
      press: (x, key, e, ctx) => pressed.push([x.id, key, e.n, typeof ctx.open]),
      card: (x, key, ctx) => [ctx.html("b", {text: `${x.id}/${key}`}), null]}),
    b: (hage) => hage.session.corner("y", {corner: "top-right", order: 5, marks: () => [SEAT("b1")]}),
  }});
  const [a1, b1] = marksIn(find(draw(), cls("xcorner"))[0], "xcol");
  const part = host.edgePart(find(a1, (n) => n.tag === "circle")[0]);
  assert.equal(part.press({n: 3}), true);
  assert.deepEqual(pressed, [["s_1", "a1", 3, "function"]]);
  assert.deepEqual(part.card().map((n) => n.text), ["s_1/a1"]);
  const plain = host.edgePart(b1);
  assert.equal(plain.press({}), false);
  assert.deepEqual(plain.card().map((n) => n.text), ["the b1 mark"]);
  assert.equal(host.edgePart(find(find(draw(), cls("xcorner"))[0], cls("xcol"))[0]), null, "the corner's own drawing is no part");
});

test("a corner mark grows on hover like an edge part: its key is the corner and the mark", async () => {
  const springs = [];
  const {host, draw} = await cornerNode({regs: {a: (hage) => hage.session.corner("x", {corner: "top-left", order: 0, marks: () => [SEAT("a1")]})}});
  host.deps.spring = {make: (start, on) => { const sp = {start, on}; springs.push(sp); return sp; }, to: (sp, to) => { sp.to = to; }};
  const [a1] = marksIn(draw(), "xcol");
  host.hover(find(a1, (n) => n.tag === "circle")[0], true);
  assert.deepEqual([springs.length, springs[0].to], [1, 1.15]);
  host.hover(a1, false, null);
  assert.equal(springs[0].to, 1);
});

test("a corner with a bad mark is a fault; the good marks still draw; a registration is checked", async () => {
  const errors = [];
  const {host, draw} = await cornerNode({regs: {
    a: (hage) => {
      hage.session.corner("bad", {corner: "top-left", order: 0, marks: () => [SEAT("ok"), {key: "k", icon: 7, title: "t"}, {key: "k2", icon: "X"}, {icon: "X", title: "t"}]});
      hage.session.corner("throws", {corner: "top-left", order: 1, marks: () => { throw new Error("no marks"); }});
      hage.session.corner("text", {corner: "top-left", order: 2, marks: () => "mark"});
      for (const [def, say] of [[{corner: "middle", order: 0, marks: () => []}, "corner"], [{corner: "top-left", order: "0", marks: () => []}, "order"],
        [{corner: "top-left", order: 0}, "marks"], [{corner: "top-left", order: 0, marks: () => [], press: 1}, "press"],
        [{corner: "top-left", order: 0, marks: () => [], card: "c"}, "card"]]) {
        try { hage.session.corner(`k-${say}`, def); } catch (e) { errors.push(e.message); }
      }
    },
  }});
  assert.deepEqual(marksIn(draw(), "xcol").map((m) => m.dataset.mark), ["ok"]);
  assert.deepEqual(errors, ["session.corner k-corner: corner is not one of top-left, top-right, bottom-left, bottom-right",
    "session.corner k-order: order is not a number", "session.corner k-marks: marks is not a function",
    "session.corner k-press: press is not a function", "session.corner k-card: card is not a function"]);
  assert.deepEqual(host.status()[0].faults, ["session.corner bad marks: mark k: icon is not a character or a function",
    "session.corner bad marks: mark k2: title is not a string", "session.corner bad marks: a mark has no key",
    "session.corner throws marks: no marks", "session.corner text marks: it returned no list"]);
});

test("a plain node has no corner marks", async () => {
  const {draw} = await cornerNode({regs: {a: (hage) => hage.session.corner("x", {corner: "top-left", order: 0, marks: () => [SEAT("a1")]})}});
  assert.equal(find(draw(), cls("xcorner")).length, 1);
  assert.equal(find(draw({plain: true}), cls("xcorner")).length, 0);
});

test("an open row is drawn in a layer over the page, at its node's place, and follows it", async () => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [corner] = find(liveTree(draw()), cls("xcorner"));
  const layer = () => find(body, cls("xrows"))[0];
  assert.equal(layer(), undefined, "nothing is added to the page until a row opens");
  host.hover(marksIn(corner, "xcol")[0], true);
  const row = rowOf(body, corner);
  assert.equal(row.parentNode, layer());
  assert.equal(layer().parentNode, body, "on body, outside every view");
  assert.equal(row.attrs.transform, "matrix(1 0 0 1 0 0)", "the node's screen matrix, so the row is drawn in the node's own coordinates");
  assert.equal(find(corner, cls("xexp")).length, 0, "the node does not hold it");
  // The node moves and scales (a scroll, a zoom): the row goes with it.
  corner.getScreenCTM = () => ({a: 2, b: 0, c: 0, d: 2, e: 30, f: -7.5});
  host.follow();
  assert.equal(rowOf(body, corner), row);
  assert.equal(row.attrs.transform, "matrix(2 0 0 2 30 -7.5)");
  // A node that is not rendered has no matrix: no row.
  corner.getScreenCTM = () => null;
  host.follow();
  assert.equal(rowOf(body, corner), null);
  corner.getScreenCTM = () => ({a: 1, b: 0, c: 0, d: 1, e: 0, f: 0});
  host.follow();
  assert.ok(rowOf(body, corner), "it comes back with the node");
  // The node leaves the page: the row and the hover are let go.
  liveTree(corner, false);
  host.sweep();
  assert.equal(rowOf(body, corner), null);
  assert.equal(host.escape({key: "Escape"}), false);
});

test("two open rows of different corners are each in the layer; closing one leaves the other", async () => {
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("l", {corner: "top-left", order: 0, marks: () => names(10).map(SEAT)});
    hage.session.corner("r", {corner: "bottom-right", order: 0, marks: () => names(10).map(SEAT)});
  }}});
  const [left, right] = find(liveTree(draw()), cls("xcorner"));
  host.edgePart(marksIn(left, "xcol").at(-1)).press({});
  host.hover(marksIn(right, "xcol")[0], true);
  assert.deepEqual(find(body, cls("xover")).map((r) => r.dataset.corner).sort(), ["bottom-right", "top-left"]);
  host.hover(marksIn(right, "xcol")[0], false, null);
  assert.deepEqual(find(body, cls("xover")).map((r) => r.dataset.corner), ["top-left"]);
});

test("a corner is drawn after the badge strip, so its seats are not under the badges", async () => {
  const regs = {
    a: (hage) => {
      hage.session.corner("many", {corner: "bottom-left", order: 0, marks: () => names(10).map(SEAT)});
      hage.session.badge("tokens", (x) => (x.id === "s_1" ? {text: "12k", tone: "quiet"} : null));
    },
  };
  const {host, draw} = await cornerNode({regs});
  const g = draw();
  const order = g.kids.map((k) => (cls("xstrip")(k) ? "strip" : cls("xcorner")(k) ? "corner" : null)).filter(Boolean);
  assert.deepEqual(order, ["strip", "corner"]);
  assert.equal(host.measureNode(item, {sc: 1, width: 270}).h > 58, true);
});

test("a bottom corner with marks starts the strip below its seats; a top corner or a node with no strip does not", async () => {
  const strip = async (corner, badge = true) => {
    const {host} = cornerPage({a: (hage) => {
      hage.session.corner("some", {corner, order: 0, marks: () => names(3).map(SEAT)});
      if (badge) hage.session.badge("tokens", (x) => (x.id === "s_1" ? {text: "12k", tone: "quiet"} : null));
    }});
    await host.boot();
    return host.measureNode(item, {sc: 1, width: 270}).h - 58;
  };
  const seatOut = 6.5 * 4 / 3 + 1;
  assert.equal(await strip("top-left"), 4 + 17, "the strip keeps its padding");
  near(await strip("bottom-left"), seatOut + 17, "a seat reaches 8.67 below the face: the first badge starts under it");
  assert.equal(await strip("bottom-right"), await strip("bottom-left"));
  assert.equal(await strip("bottom-left", false), 0, "no strip, nothing to start below");
});

test("hage.session.corner records only inside register", async () => {
  let me = null;
  const {host} = cornerPage({a: (hage) => { me = hage; }});
  await host.boot();
  assert.throws(() => me.session.corner("late", {corner: "top-left", order: 0, marks: () => []}), /register only inside register/);
});

test("badges and lines go in a strip under the node, which makes room for them; tones have no crimson", async () => {
  const {host} = page({rows: [row("cost")], modules: {"/ext/cost/page.js": mod((hage) => {
    hage.session.badge("tokens", (x) => (x.id === "s_1" ? {text: "12k", tone: "crimson", icon: "coin.svg"} : null));
    hage.session.line("focus", (x) => (x.id === "s_1" ? "fixing the parser" : null));
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1, width: 270});
  assert.equal(L.h, 58 + 4 + 17 + 13);
  assert.equal(L.room, 4 + 17 + 13);
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: L.h}, {sc: 1, measured: L});
  const face = find(g, cls("plate"))[0];
  assert.deepEqual([face.attrs.y, face.attrs.height], [0, 58]);
  const badge = find(g, cls("xbadge"))[0];
  assert.ok(cls("tone-quiet")(badge));
  assert.equal(find(badge, (n) => n.tag === "image")[0].attrs.href, "/ext/cost/coin.svg");
  assert.deepEqual(texts(find(g, cls("xstrip"))[0]), ["12k", "fixing the parser"]);
  assert.equal(host.measureNode(waiter, {sc: 1}).h, 58);
});

test("the daemon halves' badges and lines come from the snapshot and show beside the page's", async () => {
  const {host, send} = page({rows: [row("ping", {halves: ["daemon"], page: null})],
    daemon: {"extensions.ui": () => ({
      badges: [{ext: "ping", sessionId: "s_1", key: "p", text: "pong", tone: "ok", icon: "p.svg", title: null}],
      lines: [{ext: "ping", sessionId: "s_2", key: "l", text: "from the daemon"}],
      status: [{ext: "ping", key: "s", text: "3 behind", tone: "caution", icon: null, title: null}]})}});
  await host.boot();
  await send("extensions.ready");
  const flags = host.flags(item);
  assert.equal(flags.length, 1);
  assert.equal(flags[0].textContent, "pong");
  assert.equal(find(flags[0], (n) => n.tag === "img")[0].attrs.src, "/ext/ping/p.svg");
  assert.deepEqual(host.facts(waiter)[1].textContent, "from the daemon");
  assert.equal(host.facts({id: "s_9"}), null);
  assert.deepEqual(host.headerStatus().map((s) => [s.text, s.tone]), [["3 behind", "caution"]]);
});

test("a wrap gets the drawing it wraps and may use it for some items", async () => {
  const {host} = page({rows: [row("compact")], modules: {"/ext/compact/page.js": mod((hage) => {
    hage.session.wrap((prev) => ({
      measure: (x, ctx) => (x.attention ? prev.measure(x, ctx) : {w: 120, h: 24}),
      draw: (x, box, ctx) => (x.attention ? prev.draw(x, box, ctx) : ctx.svg("g", {class: "pill"})),
    }));
  })}});
  await host.boot();
  const small = host.measureNode(item, {sc: 1});
  assert.deepEqual([small.w, small.h], [120, 24]);
  assert.ok(cls("pill")(host.drawNode(item, {x: 0, y: 0, w: 120, h: 24}, {sc: 1, measured: small})));
  const full = host.measureNode(waiter, {sc: 1});
  assert.equal(full.h, 58);
  const g = host.drawNode(waiter, {x: 0, y: 0, w: 270, h: 58}, {sc: 1, measured: full});
  assert.ok(cls("xbare")(g) && cls("plate-sig")(g));
});

test("a wrap that throws is drawn as what it wraps, and the fault is its own", async () => {
  const {host} = page({rows: [row("broken")], modules: {"/ext/broken/page.js": mod((hage) => {
    hage.session.wrap(() => ({measure: () => ({w: 10, h: 10}), draw: () => { throw new Error("no draw"); }}));
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1});
  const g = host.drawNode(item, {x: 0, y: 0, w: 10, h: 10}, {sc: 1, measured: L});
  assert.ok(cls("xbare")(g));
  assert.deepEqual(host.status()[0].faults, ["session-node.node draw: no draw"]);
});

test("an extension makes a slot; others add to it only when it is public and they need its maker", async () => {
  let node = null;
  const errors = [];
  const {host} = page({
    rows: [row("projects"), row("focus", {needs: {projects: 1}}), row("stranger")],
    modules: {
      "/ext/projects/page.js": mod((hage) => {
        node = hage.slot("task", {measure: (t) => ({w: 100, h: 20, anchors: {badges: {x: 100, y: 0}}}),
          draw: (t, box, ctx) => ctx.svg("g", {class: "task-node", dataset: {n: String(ctx.decorations.badges)}})},
        {public: true});
        hage.slot("private", {measure: () => ({w: 1, h: 1}), draw: (t, b, ctx) => ctx.svg("g", {})});
      }),
      "/ext/focus/page.js": mod((hage) => {
        hage.ext("projects").slot("task").badge("open", (t) => ({text: `${t.open} open`, tone: "info"}));
        try { hage.ext("projects").slot("private").line("x", () => "x"); } catch (e) { errors.push(e.message); }
      }),
      "/ext/stranger/page.js": mod((hage) => {
        try { hage.ext("projects").slot("task").badge("y", () => null); } catch (e) { errors.push(e.message); }
      }),
    },
  });
  await host.boot();
  assert.deepEqual(errors, ["slot projects.private is not public",
    'a badge, line or wrap on slot projects.task needs projects in "needs"']);
  const L = node.measure({open: 3}, {sc: 1});
  assert.equal(L.h, 20);
  const g = node.draw({open: 3}, {x: 0, y: 0, w: 100, h: 20}, {sc: 1, measured: L});
  assert.equal(g.dataset.n, "1");
  assert.deepEqual(texts(find(g, cls("xbadges"))[0]), ["3 open"]);
});

test("an extension makes a marks point; one that needs or wants it adds marks; the owner draws them", async () => {
  let turn = null;
  const errors = [], pressed = [];
  const {host} = page({
    rows: [row("history"), row("mail", {wants: ["history"]}), row("notes", {needs: {history: 1}}), row("stranger")],
    modules: {
      "/ext/history/page.js": mod((hage) => {
        turn = hage.marks("turn", {public: true});
        hage.marks("private");
      }),
      "/ext/mail/page.js": mod((hage) => {
        hage.ext("history").marks("turn").add("from", (t, session) => (t.from
          ? {text: `from ${t.from}`, tone: "info", title: session.line, press: (el) => pressed.push([t.from, el])} : null));
        hage.ext("history").marks("private").add("x", () => ({text: "x"}));
      }),
      "/ext/notes/page.js": mod((hage) => {
        hage.ext("history").marks("turn").add("note", () => ({text: "noted", tone: "crimson"}));
        hage.ext("history").marks("turn").add("bad", () => { throw new Error("bad mark"); });
      }),
      "/ext/stranger/page.js": mod((hage) => {
        try { hage.ext("history").marks("turn").add("y", () => null); } catch (e) { errors.push(e.message); }
      }),
    },
  });
  await host.boot();
  assert.deepEqual(errors, ['marks history.turn: add needs history in "needs" or "wants"']);
  const marks = turn.marks({from: "s_2"}, SESSIONS[0]);
  assert.deepEqual(marks.map(({ext, key, text, tone, title}) => ({ext, key, text, tone, title})), [
    {ext: "mail", key: "from", text: "from s_2", tone: "info", title: "fix tests"},
    {ext: "notes", key: "note", text: "noted", tone: "quiet", title: null}]);
  marks[0].press("el");
  assert.deepEqual(pressed, [["s_2", "el"]]);
  assert.equal(marks[1].press, null);
  assert.deepEqual(turn.marks({}, SESSIONS[0]).map((m) => m.key), ["note"]);
  const faults = Object.fromEntries(host.status().map((e) => [e.id, e.faults]));
  assert.deepEqual(faults.mail, ["marks history.private: it is not public"]);
  assert.deepEqual(faults.notes, ["mark bad: bad mark", "mark bad: bad mark"]);
});

test("a mark on a marks point of an extension that is not there does nothing", async () => {
  const {host} = page({
    rows: [row("mail", {wants: ["history"]})],
    modules: {"/ext/mail/page.js": mod((hage) => {
      hage.ext("history").marks("turn").add("from", () => ({text: "from"}));
    })},
  });
  await host.boot();
  assert.deepEqual(host.status(), [{id: "mail", page: "loaded", error: null, faults: []}]);
});

test("a mark's href is kept only for an http(s) address; another is dropped and is a fault", async () => {
  let point = null;
  const {host} = page({
    rows: [row("artifacts"), row("sharer", {wants: ["artifacts"]})],
    modules: {
      "/ext/artifacts/page.js": mod((hage) => { point = hage.marks("item", {public: true}); }),
      "/ext/sharer/page.js": mod((hage) => {
        hage.ext("artifacts").marks("item").add("web", () => ({text: "open", href: "https://example.com/artifact/1"}));
        hage.ext("artifacts").marks("item").add("js", () => ({text: "bad", href: "javascript:alert(1)"}));
        hage.ext("artifacts").marks("item").add("none", () => ({text: "plain"}));
      }),
    },
  });
  await host.boot();
  const marks = point.marks({id: 1}, null);
  assert.deepEqual(marks.map((m) => [m.key, m.href]), [["web", "https://example.com/artifact/1"], ["js", null], ["none", null]]);
  assert.deepEqual(host.status().find((e) => e.id === "sharer").faults, ["mark js: href is not an http(s) address"]);
});

test("a marks point's onChange runs after a watch of an extension with marks on it delivers", async () => {
  const heard = [];
  const {host, send} = page({
    rows: [row("artifacts"), row("sharer", {wants: ["artifacts"]}), row("other")],
    modules: {
      "/ext/artifacts/page.js": mod((hage) => {
        hage.marks("item", {public: true}).onChange(() => heard.push("item"));
        hage.marks("quiet", {public: true}).onChange(() => heard.push("quiet"));
        assert.throws(() => hage.marks("bad").onChange(null), /onChange needs a function/);
      }),
      "/ext/sharer/page.js": mod((hage) => {
        hage.ext("artifacts").marks("item").add("share", () => null);
        hage.watch("list", {}, () => heard.push("sharer list"));
      }),
      "/ext/other/page.js": mod((hage) => hage.watch("list", {}, () => heard.push("other list"))),
    },
    daemon: {"ext.sharer.list": () => ({}), "ext.other.list": () => ({})},
  });
  await host.boot();
  await send("extensions.ready");
  assert.deepEqual(heard.sort(), ["item", "other list", "sharer list"]);
});

test("a badge function that throws loses only its own badge", async () => {
  const {host} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => hage.session.badge("x", () => { throw new Error("bad badge"); })),
    "/ext/b/page.js": mod((hage) => hage.session.badge("y", () => ({text: "ok"}))),
  }});
  await host.boot();
  assert.deepEqual(host.flags(item).map((f) => f.textContent), ["ok"]);
  assert.deepEqual(host.status()[0].faults, ["badge x: bad badge"]);
});

// ---------------------------------------------------------------- list mount points

test("a Ledger column has a title and a cell per session; a view draws them through ctx.columns", async () => {
  let ctx = null;
  const {host} = page({rows: [row("cost")], modules: {"/ext/cost/page.js": mod((hage) => {
    hage.ledger.column({key: "tokens", title: "tokens", cell: (x) => (x.id === "s_1" ? "12k" : h("b", {text: "–"}))});
    hage.ledger.column({key: "broken", title: "broken", cell: () => { throw new Error("no cell"); }});
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  host.view("cost.v");
  assert.deepEqual(ctx.columns().map((c) => c.title), ["tokens", "broken"]);
  assert.deepEqual(ctx.columns("s_1").map((td) => td.textContent), ["12k", ""]);
  assert.equal(ctx.columns("s_2")[0].kids[0].tag, "b");
});

test("session rows go under a session in a list view, in registration order; a view draws them through ctx.rows", async () => {
  let ctx = null, seen = null;
  const {host, did} = page({rows: [row("subs"), row("more")], settings: {subagentNodes: "tab"}, modules: {
    "/ext/subs/page.js": mod((hage) => {
      hage.session.rows("list", (x, c) => {
        seen = {x, style: c.settings("subagentNodes"), focus: c.focus};
        if (x.id !== "s_1") return [];
        return [{key: "a1", level: 1, mark: h("svg", {}), kind: "Explore", state: h("span", {text: "running"}), flags: ["subagent", "bg"],
          age: "5 s", title: "probe", line: "Bash(ls)", lit: true, press: (e) => { did.pressed = e; c.redraw(); }},
        {key: "count", title: "2 running", open: false, flags: "one flag", stray: "kept out"}];
      });
    }),
    "/ext/more/page.js": mod((hage) => {
      hage.session.rows("broken", () => { throw new Error("no rows"); });
      hage.session.rows("odd", () => [{title: "no key"}, {key: "k", title: {not: "an element"}, press: () => { throw new Error("bad press"); }}]);
      hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
    })}});
  await host.boot();
  host.view("more.v");
  const rows = ctx.rows("s_1");
  assert.equal(seen.style, "tab");
  assert.equal(seen.x.id, "s_1");
  assert.deepEqual(rows.map((r) => [r.ext, r.key, r.level]), [["subs", "a1", 1], ["subs", "count", 0], ["more", "k", 0]]);
  const [a1, count, k] = rows;
  assert.equal(a1.mark.tag, "svg");
  assert.deepEqual([a1.kind, a1.state.tag, a1.flags, a1.age, a1.title, a1.line, a1.lit, a1.open], ["Explore", "span", ["subagent", "bg"], "5 s", "probe", "Bash(ls)", true, null]);
  assert.deepEqual([count.flags, count.open, count.press, count.lit, "stray" in count], [["one flag"], false, null, false, false]);
  assert.equal(k.title, null);
  // A press goes to the extension; its redraw is the page's.
  const before = did.redraws;
  a1.press("ev");
  assert.equal(did.pressed, "ev");
  assert.equal(did.redraws, before + 1);
  k.press("ev");
  assert.deepEqual(host.status().find((s) => s.id === "more").faults,
    ["session.rows broken: no rows", "session.rows odd: a row has no key", "session.rows odd k press: bad press"]);
  assert.deepEqual(ctx.rows("s_2").map((r) => r.key), ["k"]);
});

test("session.rows needs a function", async () => {
  let error = null;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    try { hage.session.rows("x", null); } catch (e) { error = e.message; }
  })}});
  await host.boot();
  assert.equal(error, "session.rows x: fn is not a function");
});

test("a panel section mounts once, updates on each draw, and is disposed when its element leaves the page", async () => {
  const life = [];
  const {host} = page({rows: [row("proj")], modules: {"/ext/proj/page.js": mod((hage) => {
    hage.panel.section({key: "where", title: "Project", order: 5, mount: (el, ctx) => {
      life.push(["mount", ctx.session.id]);
      el.append(h("p", {text: ctx.session.line}));
      return {update: (c) => life.push(["update", c.session.id]), dispose: () => life.push(["dispose"])};
    }});
  })}});
  await host.boot();
  const [first] = host.panelSections(item);
  const el = first.kids[1];
  assert.equal(first.kids[0].textContent, "Project");
  el.isConnected = true;
  host.sweep();
  const [again] = host.panelSections(item);
  assert.equal(again.kids[1], el);
  el.isConnected = false;
  host.sweep();
  host.panelSections(waiter);
  assert.deepEqual(life, [["mount", "s_1"], ["update", "s_1"], ["dispose"], ["mount", "s_2"]]);
});

test("a panel section goes at its anchor, after core's rows there; at one anchor by order, extension id, key", async () => {
  const section = (key, more = {}) => ({key, title: key.toUpperCase(), mount: (el) => { el.append(h("p", {text: key})); }, ...more});
  const {host} = page({rows: [row("b"), row("a")], modules: {
    "/ext/b/page.js": mod((hage) => {
      hage.panel.section(section("late"));
      hage.panel.section(section("first", {at: "actions", order: 1}));
      hage.panel.section(section("same", {at: "activity", order: 5}));
    }),
    "/ext/a/page.js": mod((hage) => {
      hage.panel.section(section("same", {at: "activity", order: 5}));
      hage.panel.section(section("kid", {at: "activity", order: 5}));
      hage.panel.section(section("early", {at: "end", order: 1}));
    }),
  }});
  await host.boot();
  const at = (anchor) => host.panelSections(item, anchor).flat().map((n) => [n.tag, n.dataset.ext, n.tag === "dd" ? n.textContent : n.text || n.kids[0].text]);
  assert.deepEqual(at("actions"), [["section", "b", "FIRST"]]);
  assert.deepEqual(at("end"), [["section", "a", "EARLY"], ["section", "b", "LATE"]]);
  assert.deepEqual(at("activity"), [["dt", "a", "KID"], ["dd", "a", "kid"], ["dt", "a", "SAME"], ["dd", "a", "same"],
    ["dt", "b", "SAME"], ["dd", "b", "same"]]);
  assert.deepEqual(host.panelSections(item).map((n) => n.attrs.class), ["xsection", "xsection"]);
});

test("a section with toggle is marked for the Conversation tab, and panelToggles gives its label and a whole-number count", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    const mount = () => {};
    hage.panel.section({key: "list", title: "", mount, toggle: {label: "things", count: (x) => (x.id === "s_1" ? 3 : 0)}});
    hage.panel.section({key: "plain", title: "", mount});
    hage.panel.section({key: "act", title: "", at: "actions", mount, toggle: {label: "no", count: () => 9}});
    hage.panel.section({key: "boom", title: "", mount, toggle: {label: "boom", count: () => { throw new Error("no"); }}});
  })}});
  await host.boot();
  const marks = host.panelSections(item).map((n) => [n.dataset.key, n.dataset.toggle ?? null]);
  assert.deepEqual(marks, [["boom", "1"], ["list", "1"], ["plain", null]]);
  assert.deepEqual(host.panelSections(item, "actions").map((n) => n.dataset.toggle ?? null), [null]);
  assert.deepEqual(host.panelToggles(item), [{id: "a.boom", label: "boom", count: 0}, {id: "a.list", label: "things", count: 3}]);
  assert.equal(host.panelToggles(waiter)[1].count, 0);
});

test("a panel tab comes after core's tabs, by order then extension id; its key is <id>.<key>, its title may be a function", async () => {
  const tab = (key, more = {}) => ({key, title: key, mount: () => {}, ...more});
  const {host} = page({rows: [row("b"), row("a")], modules: {
    "/ext/b/page.js": mod((hage) => {
      hage.panel.tab(tab("messages", {order: 5, title: (x) => `Messages ${x.line}`}));
      hage.panel.tab(tab("late"));
    }),
    "/ext/a/page.js": mod((hage) => { hage.panel.tab(tab("notes", {order: 5})); }),
  }});
  await host.boot();
  assert.deepEqual(host.panelTabHeads(item).map((t) => [t.key, t.title, t.ext]),
    [["a.notes", "notes", "a"], ["b.messages", "Messages fix tests", "b"], ["b.late", "late", "b"]]);
});

test("a panel tab's when is read at each draw, and a tab whose owner went off is not shown", async () => {
  let wanted = true;
  const rows = [row("b"), row("a")];
  const {host, send} = page({rows, modules: {
    "/ext/b/page.js": mod((hage) => { hage.panel.tab({key: "m", title: "M", mount: () => {}, when: (x) => wanted && x.id === "s_1"}); }),
    "/ext/a/page.js": mod((hage) => { hage.panel.tab({key: "n", title: "N", mount: () => {}}); }),
  }});
  await host.boot();
  assert.deepEqual(host.panelTabHeads(item).map((t) => t.key), ["a.n", "b.m"]);
  assert.deepEqual(host.panelTabHeads(waiter).map((t) => t.key), ["a.n"]);
  wanted = false;
  assert.deepEqual(host.panelTabHeads(item).map((t) => t.key), ["a.n"]);
  rows[1] = row("a", {status: "off"});
  await send("extensions.changed", {pageChanged: true});
  assert.deepEqual(host.panelTabHeads(item), []);
});

test("a panel tab's when that throws hides the tab and is a fault of its extension", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.panel.tab({key: "m", title: "M", mount: () => {}, when: () => { throw new Error("boom"); }});
  })}});
  await host.boot();
  assert.deepEqual(host.panelTabHeads(item), []);
  assert.match(host.status()[0].faults[0], /panel.tab m when: boom/);
});

test("a panel tab's body mounts once with the section ctx, updates on each draw, and is null when the tab is not shown", async () => {
  const life = [];
  let wanted = true;
  const {host} = page({rows: [row("msg")], modules: {"/ext/msg/page.js": mod((hage) => {
    hage.panel.tab({key: "messages", title: "Messages", when: () => wanted, mount: (el, ctx) => {
      life.push(["mount", ctx.session.id, ctx.tab]);
      el.append(h("p", {text: ctx.session.line}));
      return {update: (c) => life.push(["update", c.session.id])};
    }});
  })}});
  await host.boot();
  const el = host.panelTabBody(item, "msg.messages");
  assert.equal(el.textContent, "fix tests");
  assert.equal(el.dataset.ext, "msg");
  assert.equal(host.panelTabBody(item, "msg.messages"), el);
  assert.equal(host.panelTabBody(item, "msg.other"), null);
  wanted = false;
  assert.equal(host.panelTabBody(item, "msg.messages"), null);
  assert.deepEqual(life, [["mount", "s_1", "msg.messages"], ["update", "s_1"]]);
});

test("hage.panel.open opens a session's panel at a tab, after register; ctx.open passes the tab on", async () => {
  let me = null, inside = null, ctx = null;
  const {host, did} = page({rows: [row("msg")], modules: {"/ext/msg/page.js": mod((hage) => {
    me = hage;
    try { hage.panel.open("s_1", {tab: "msg.messages"}); } catch (e) { inside = e.message; }
    hage.panel.section({key: "k", title: "K", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  assert.match(inside, /register\(hage\) only records/);
  me.panel.open("s_2", {tab: "msg.messages"});
  assert.deepEqual([did.opened, did.openedWith], ["s_2", {tab: "msg.messages"}]);
  host.panelSections(item);
  ctx.open("s_1", null, {tab: "msg.messages"});
  assert.deepEqual([did.opened, did.openedWith], ["s_1", {tab: "msg.messages"}]);
});

test("a panel tab needs key, title and mount", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { hage.panel.tab({key: "m", title: "M"}); })}});
  await host.boot();
  assert.match(host.status()[0].error, /panel.tab needs mount/);
});

test("an unknown anchor fails the page half's registration", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.panel.section({key: "k", title: "K", mount: () => {}, at: "top"});
  })}});
  await host.boot();
  const [a] = host.status();
  assert.equal(a.page, "failed");
  assert.match(a.error, /no anchor top; the anchors are actions, activity, end/);
});

test("a task section goes under the task's session count; its ctx has the task form and the task's sessions", async () => {
  const life = [];
  const task = {id: "t_1", name: "web", description: null, archived: false, colour: "#c84"};
  const {host} = page({rows: [row("b"), row("a")], modules: {
    "/ext/b/page.js": mod((hage) => {
      hage.task.section({key: "late", title: (t) => `of ${t.name}`, mount: (el, ctx) => {
        life.push(["mount", ctx.task.id, ctx.sessions().map((x) => x.id)]);
        el.append(h("p", {text: "b"}));
        return {update: (c) => life.push(["update", c.task.name]), dispose: () => life.push(["dispose"])};
      }});
    }),
    "/ext/a/page.js": mod((hage) => {
      hage.task.section({key: "early", title: "A", order: 1, at: "sessions", mount: (el) => { el.append(h("p", {text: "a"})); }});
    }),
  }});
  await host.boot();
  SESSIONS[0].taskId = "t_1";
  try {
    const [first, second] = host.taskSections(task);
    assert.deepEqual([first.dataset.ext, second.dataset.ext], ["a", "b"]);
    assert.deepEqual([first.attrs.class, second.kids[0].text], ["xsection", "of web"]);
    const el = second.kids[1];
    el.isConnected = true;
    host.sweep();
    assert.equal(host.taskSections({...task, name: "web2"})[1].kids[1], el);
    el.isConnected = false;
    host.sweep();
    assert.deepEqual(life, [["mount", "t_1", ["s_1"]], ["update", "web2"], ["dispose"]]);
  } finally {
    delete SESSIONS[0].taskId;
  }
});

test("a task badge's press reads the task as it is at the press, not as it was drawn", async () => {
  const pressed = [], tasks = [{id: "t_1", name: "web", description: null, archived: false}];
  const {host} = page({rows: [row("a")], tasks, modules: {"/ext/a/page.js": mod((hage) => {
    hage.task.badge("n", () => ({text: "2/3"}), {press: (t) => pressed.push(t.name)});
  })}});
  await host.boot();
  const [pill] = find(host.hubBadges({id: "t_1", name: "web", description: null, archived: false}, {x: 0, y: 0, sc: 1}), cls("xbadge"));
  tasks[0].name = "web 2";
  pill.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(pressed, ["web 2"]);
});

test("a task badge is a pill on the task hub; a press opens what the extension says and starts no drag", async () => {
  const pressed = [];
  const task = {id: "t_1", name: "web", description: null, archived: false, colour: "#c84"};
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.task.badge("n", (t) => (t.id === "t_1" ? {text: "2/3", tone: "info", title: "two"} : null),
      {press: (t, at) => pressed.push([t.id, at.tag])});
    hage.task.badge("still", () => ({text: "s"}));
  })}});
  await host.boot();
  const g = host.hubBadges(task, {x: 10, y: 20, sc: 1});
  const [pill, plain] = find(g, cls("xbadge"));
  assert.ok(cls("xpress")(pill) && pill.attrs.role === "button" && cls("tone-info")(pill));
  assert.equal(find(pill, (n) => n.tag === "text")[0].text, "2/3");
  assert.match(find(pill, (n) => n.tag === "title")[0].text, /two\nfrom a/);
  assert.ok(!cls("xpress")(plain));
  const stop = {stopPropagation() { this.stopped = true; }};
  pill.attrs.onclick(stop);
  assert.equal(stop.stopped, true);
  assert.deepEqual(pressed, [["t_1", "g"]]);
  assert.equal(find(host.hubBadges({...task, id: "t_2"}, {x: 0, y: 0, sc: 1}), cls("xbadge")).length, 1);
});

test("level 85: a view's ctx.taskBadges gives a task's badges as data, with the badge's data and press", async () => {
  let ctx = null;
  const pressed = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.task.badge("n", () => ({text: "2/3", tone: "info", title: "two", data: {kept: 2, new: 3}}),
      {press: (t, at) => pressed.push([t.id, at])});
    hage.task.badge("none", () => null);
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  host.view("a.v");
  const [b, ...more] = ctx.taskBadges("t_1");
  assert.equal(more.length, 0);
  assert.deepEqual({...b, press: typeof b.press},
    {ext: "a", key: "n", text: "2/3", tone: "info", icon: null, title: "two", data: {kept: 2, new: 3}, press: "function"});
  b.press("chip");
  assert.deepEqual(pressed, [["t_1", "chip"]]);
  assert.deepEqual(ctx.taskBadges("t_none"), []);
});

test("no task badge draws nothing; a task badge that throws is a fault; a press must be a function", async () => {
  const errors = [];
  const task = {id: "t_1", name: "web"};
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    try { hage.task.badge("bad", () => null, {press: "open"}); } catch (e) { errors.push(e.message); }
    hage.task.badge("n", () => { throw new Error("broke"); });
  })}});
  await host.boot();
  assert.equal(host.hubBadges(task, {x: 0, y: 0, sc: 1}), null);
  assert.deepEqual(errors, ["task.badge bad: press is not a function"]);
  assert.deepEqual(host.status()[0].faults, ["task.badge n: broke"]);
});

test("an unknown task anchor fails the page half's registration", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.task.section({key: "k", title: "K", mount: () => {}, at: "top"});
  })}});
  await host.boot();
  assert.match(host.status()[0].error, /task.section k: no anchor top; the anchors are sessions/);
});

test("a section's title may be a function of the session; its mount gets the panel's focus", async () => {
  let seen = null;
  const {host} = page({rows: [row("a")], modules: {
    "/ext/a/page.js": mod((hage) => {
      hage.panel.section({key: "k", at: "activity", title: (x) => `for ${x.line}`, mount: (el, ctx) => { seen = ctx.focus; }});
      hage.view({key: "v", title: "V", mount: (el, ctx) => { ctx.open("s_1", null, {subagent: "a1"}); }});
    })}});
  await host.boot();
  host.deps.core.picked = () => "s_1";
  host.view("a.v");
  const [dt] = host.panelSections(item, "activity").flat();
  assert.equal(dt.text, "for fix tests");
  assert.equal(seen.subagent, "a1");
});

test("open with {subagent} opens the panel on Activity and holds the focus while that session is picked", async () => {
  const revealed = [];
  let ctx = null;
  const {host, did} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  let picked = null;
  Object.assign(host.deps, {reveal: (el) => revealed.push(el)});
  host.deps.core.picked = () => picked;
  host.view("a.v");
  ctx.open("s_1", null, {subagent: "a1"});
  assert.deepEqual([did.opened, did.openedWith], ["s_1", {tab: "activity"}]);
  assert.equal(host.focus("s_1"), null);
  picked = "s_1";
  const f = host.focus("s_1");
  assert.equal(f.subagent, "a1");
  assert.equal(host.focus("s_2"), null);
  // The row scrolls into view one time, not at each draw.
  f.reveal("row");
  host.focus("s_1").reveal("row");
  assert.deepEqual(revealed, ["row"]);
  // A pick of another session ends it: it does not come back with the first.
  picked = "s_2";
  host.sweep();
  picked = "s_1";
  assert.equal(host.focus("s_1"), null);
});

test("hage.core calls only the core methods open to extensions, and only after register", async () => {
  let me = null, inside = null;
  const {host, did} = page({rows: [row("a")], core: {"session.subagents": ({sessionId}) => ({sessionId, subagents: []}),
    "terminal.focus": () => { throw Object.assign(new Error("this session is in no Herdr pane"), {kind: "no-terminal"}); }},
  modules: {"/ext/a/page.js": mod((hage) => {
    me = hage;
    try { hage.core.call("session.subagents", {}); } catch (e) { inside = e.message; }
  })}});
  await host.boot();
  assert.equal(me.apiLevel, ExtHost.API_LEVEL);
  assert.match(inside, /register\(hage\) only records/);
  assert.deepEqual(await me.core.call("session.subagents", {sessionId: "s_1"}), {sessionId: "s_1", subagents: []});
  await assert.rejects(me.core.call("terminal.focus", {sessionId: "s_1"}), (e) => e.kind === "no-terminal");
  await assert.rejects(me.core.call("session.prompt", {sessionId: "s_1"}), /session.prompt is not open to extensions/);
  assert.throws(() => me.core.follow("session.watch", {}, () => {}), /session.watch is not open to extensions/);
  assert.deepEqual(did.core.map(([m]) => m), ["session.subagents", "terminal.focus"]);
});

test("a follow sends each line until stop; a page-half change or a fault in onLine stops it", async () => {
  let me = null;
  const lines = [];
  const {host, did, send} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  const stop = me.core.follow("session.journal", {sessionId: "s_1", lastTurn: true}, (l) => lines.push(l));
  const [f] = did.follows;
  assert.deepEqual([f.name, f.params], ["session.journal", {sessionId: "s_1", lastTurn: true}]);
  f.onLine({seq: 1});
  stop();
  f.onLine({seq: 2});
  assert.equal(f.stopped, true);
  assert.deepEqual(lines, [{seq: 1}]);

  me.core.follow("session.journal", {sessionId: "s_1"}, () => { throw new Error("bad line"); });
  did.follows[1].onLine({seq: 1});
  assert.equal(did.follows[1].stopped, true);
  assert.match(host.status()[0].faults.at(-1), /follow session.journal: bad line/);

  me.core.follow("session.journal", {sessionId: "s_1"}, () => {});
  await send("extensions.changed", {pageChanged: false});
  assert.equal(did.follows[2].stopped, false);
  await send("extensions.changed", {pageChanged: true});
  assert.equal(did.follows[2].stopped, true);
});

test("the page's journal follow: a stream that closes with no end or error line ends in bridge-gone", async () => {
  const follow = async (body) => {
    const lines = [], urls = [];
    let done;
    const finished = new Promise((r) => { done = r; });
    ExtHost.followJournal(async (url) => { urls.push(url); return new Response(body); },
      {sessionId: "s 1", since: 7}, (l) => { lines.push(l); if (l.end || l.error) done(); });
    await Promise.race([finished, new Promise((r) => setTimeout(r, 200))]);
    await new Promise((r) => setTimeout(r, 10));
    return {lines, urls};
  };
  const cut = await follow('{"seq":8}\n{"seq":9}\n');
  assert.deepEqual(cut.urls, ["/api/sessions/s%201/journal?since=7"]);
  assert.deepEqual(cut.lines, [{seq: 8}, {seq: 9}, {error: "bridge-gone", message: "the stream ended"}]);
  const ended = await follow('{"seq":8}\n{"end":{"ended":true}}\n');
  assert.deepEqual(ended.lines, [{seq: 8}, {end: {ended: true}}]);
});

test("a view and a settings tab are named by their extension, and a mount that throws leaves an empty element", async () => {
  const {host} = page({rows: [row("proj")], modules: {"/ext/proj/page.js": mod((hage) => {
    hage.view({key: "tree", title: "Projects", mount: (el, ctx) => { el.append(h("p", {text: `${ctx.tasks().length} tasks`})); }});
    hage.settings.tab({key: "opts", title: "Projects", mount: () => { throw new Error("no tab"); }});
  })}});
  await host.boot();
  assert.deepEqual(host.views(), [["proj.tree", "Projects"]]);
  assert.equal(host.view("proj.tree").textContent, "1 tasks");
  assert.equal(host.view("gone.view"), null);
  const [tab] = host.settingsTabPages();
  assert.deepEqual([tab.key, tab.name], ["exttab:proj.opts", "Projects"]);
  assert.equal(tab.draw().textContent, "");
  assert.deepEqual(host.status()[0].faults, ["tab opts mount: no tab"]);
});

// ---------------------------------------------------------------- a view's ctx, level 9

test("views sort by order, then by extension id", async () => {
  const {host} = page({rows: [row("b"), row("a")], modules: {
    "/ext/b/page.js": mod((hage) => { hage.view({key: "late", title: "Late", mount: () => {}}); hage.view({key: "first", title: "First", order: 10, mount: () => {}}); }),
    "/ext/a/page.js": mod((hage) => { hage.view({key: "mid", title: "Mid", mount: () => {}}); })}});
  await host.boot();
  assert.deepEqual(host.views().map(([k]) => k), ["b.first", "a.mid", "b.late"]);
});

test("a view's ctx has the window, the view state, the panel places and the task actions of core", async () => {
  let ctx = null;
  const did = [];
  const {host, did: pg} = page({rows: [row("led")], modules: {"/ext/led/page.js": mod((hage) => {
    hage.session.badge("n", (x) => (x.id === "s_1" ? {text: "3"} : null));
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; return {update: (u) => { ctx = u; }}; }});
  })}});
  Object.assign(host.deps.core, {
    picked: () => "s_1", pick: (sid) => did.push(["pick", sid]),
    shown: () => [SESSIONS[1]], pulled: (sid) => (sid === "s_2" ? "archived" : null), halo: (sid) => `--h:${sid}`,
    glow: (sid) => (sid === "s_1" ? {state: "running", style: "--g"} : null),
    panelHere: (el) => { el.append(h("div", {class: "ctx-inline"})); return true; }, taskPanelHere: () => false,
    pickedTask: () => "t_1", taskOrder: () => ["t_1"], setTaskOrder: (keys) => did.push(["order", keys]),
    hold: (on) => did.push(["hold", on]), editTask: (t) => did.push(["edit", t]), newSession: (t) => did.push(["new", t]),
  });
  await host.boot();
  host.view("led.v");
  ctx.open("s_1", null, {subagent: "a1"});
  host.view("led.v");
  assert.equal(ctx.picked, "s_1");
  assert.equal(ctx.focus.subagent, "a1");
  assert.equal(ctx.pickedTask, "t_1");
  assert.deepEqual(ctx.shown().map((x) => x.id), ["s_2"]);
  assert.equal(ctx.pulled("s_2"), "archived");
  assert.equal(ctx.pulled("s_1"), null);
  assert.equal(ctx.halo("s_1"), "--h:s_1");
  assert.deepEqual(ctx.glow("s_1"), {state: "running", style: "--g"});
  assert.equal(ctx.glow("s_2"), null);
  const td = h("td", {});
  assert.equal(ctx.panelHere(td), true);
  assert.equal(td.kids.length, 1);
  assert.equal(ctx.taskPanelHere(h("div", {}), "t_1"), false);
  assert.deepEqual(ctx.taskOrder(), ["t_1"]);
  assert.deepEqual(ctx.badges("s_1").map((b) => b.textContent), ["3"]);
  assert.deepEqual(ctx.badges("s_2"), []);
  ctx.pick("s_2"); ctx.setTaskOrder(["t_2", "t_1"]); ctx.hold(1); ctx.hold(0); ctx.editTask("t_1"); ctx.newSession(undefined);
  assert.deepEqual(did, [["pick", "s_2"], ["order", ["t_2", "t_1"]], ["hold", true], ["hold", false], ["edit", "t_1"], ["new", null]]);
  const before = pg.redraws;
  ctx.redraw();
  assert.equal(pg.redraws, before + 1);
});

test("a view's ctx.node gives core the view's options; level 67: glow false asks for no status glow", async () => {
  let ctx = null;
  const asked = [];
  const {host} = page({rows: [row("led")], modules: {"/ext/led/page.js": mod((hage) => {
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; return {update: (u) => { ctx = u; }}; }});
  })}});
  host.deps.core.node = (sid, opts) => { asked.push([sid, opts]); return h("svg", {}); };
  await host.boot();
  host.view("led.v");
  ctx.node("s_1", {under: true, view: "lanes"});
  ctx.node("s_2", {glow: false});
  ctx.node("s_3", {plain: false});
  ctx.node("s_4", {width: 240});
  assert.deepEqual(asked, [["s_1", {under: true, folded: undefined, view: "lanes", glow: true, plain: true, width: null}],
    ["s_2", {under: false, folded: undefined, view: null, glow: false, plain: true, width: null}],
    ["s_3", {under: false, folded: undefined, view: null, glow: true, plain: false, width: null}],
    ["s_4", {under: false, folded: undefined, view: null, glow: true, plain: true, width: 240}]]);
});

const viewNodeWith = (deps) => new Function(...Object.keys(deps), `${require("node:fs").readFileSync(
  require("node:path").join(__dirname, "../../src/hage/web/static/fleet.js"), "utf8")
  .match(/\nfunction viewNode\([\s\S]*?\n}\n/)[0]}; return viewNode;`)(...Object.values(deps));

test("level 129: the svg of a view node carries data-plate-h, its height less the room measured under the plate", async () => {
  const nodeOn = async (modules) => {
    const {host} = page({rows: Object.keys(modules).map((url) => row(url.split("/")[2])), modules});
    await host.boot();
    return viewNodeWith({extRow: () => item, extForm: (x) => x, NODE_W: 304, Ext: host, glowOf: () => null, parentOf: () => null,
      wireNodeParts: () => {}, s: (tag, props, ...kids) => el(tag, props, kids)});
  };
  const bare = await nodeOn({});
  const roomy = await nodeOn({"/ext/a/page.js": mod((hage) => {
    hage.session.edge("room", {measure: (x, ctx) => 24 * ctx.sc, draw: () => null});
  })});
  const face = bare("s_1", {plain: false}), svg = roomy("s_1", {plain: false});
  assert.equal(Number(face.dataset.plateH), face.attrs.height);
  assert.ok(svg.attrs.height > face.attrs.height + 24);
  assert.ok(Math.abs(Number(svg.dataset.plateH) - face.attrs.height) < 1e-9, "the plate keeps the bare node's height");
  const plain = roomy("s_1", {plain: true});
  assert.equal(Number(plain.dataset.plateH), plain.attrs.height);
});

test("a view's ctx.node takes a width only when it is a finite number above 0; else the default", async () => {
  let ctx = null;
  const asked = [];
  const {host} = page({rows: [row("led")], modules: {"/ext/led/page.js": mod((hage) => {
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; return {update: (u) => { ctx = u; }}; }});
  })}});
  host.deps.core.node = (sid, opts) => { asked.push(opts.width); return h("svg", {}); };
  await host.boot();
  host.view("led.v");
  for (const width of [0, -5, NaN, Infinity, "240", null, undefined]) ctx.node("s_1", {width});
  ctx.node("s_1", {width: 240.5});
  assert.deepEqual(asked, [null, null, null, null, null, null, null, 240.5]);
});

test("level 116: hage.keep(parent, kids) places a redraw's kids by the keep rule of keep.js", async () => {
  const Keep = require("../../src/hage/web/static/keep.js");
  const placed = [];
  const real = Keep.place;
  Keep.place = (parent, kids) => placed.push([parent, kids]);
  try {
    let keep = null;
    const {host} = page({rows: [row("led")], modules: {"/ext/led/page.js": mod((hage) => { keep = hage.keep; })}});
    await host.boot();
    const parent = h("div", {}), kid = h("p", {});
    keep(parent, [kid, null]);
    assert.equal(placed.length, 1);
    assert.equal(placed[0][0], parent);
    assert.deepEqual(placed[0][1], [kid, null]);
  } finally {
    Keep.place = real;
  }
});

test("level 117: hage.keep(parent, kids, keyOf) passes the key to keep.js, which matches the kids by key", async () => {
  const Keep = require("../../src/hage/web/static/keep.js");
  const placed = [];
  const real = Keep.place;
  Keep.place = (parent, kids, keyOf) => placed.push([parent, kids, keyOf]);
  try {
    let keep = null;
    const {host} = page({rows: [row("led")], modules: {"/ext/led/page.js": mod((hage) => { keep = hage.keep; })}});
    await host.boot();
    const parent = h("tbody", {}), kid = h("tr", {"data-key": "a"});
    const keyOf = (n) => n.attrs?.["data-key"];
    keep(parent, [kid], keyOf);
    assert.equal(placed[0][2], keyOf);
  } finally {
    Keep.place = real;
  }
});

test("the level-9 form fields: kept out, a standing grant, and the subagents, frozen", () => {
  const facts = ExtHost.sessionFacts({taskId: null, taskAssignedBy: "human", standingGrant: {tool: "Bash"}, turnStartedAt: 5,
    subagents: [{id: "a1", type: "Explore", state: "running", background: 1, extra: "dropped"}]});
  assert.equal(facts.keptOut, true);
  assert.equal(facts.standingGrant, true);
  assert.equal(facts.turnStartedAt, 5);
  assert.deepEqual(facts.subagents, [{id: "a1", type: "Explore", description: null, state: "running", background: true,
    parentId: null, lastStep: null, startedAt: null, endedAt: null, lastAt: null}]);
  assert.ok(Object.isFrozen(facts.subagents) && Object.isFrozen(facts.subagents[0]));
});

test("the level-75 form field model is the shown model and its label, frozen; level 79 adds the catalog's name", () => {
  const model = ExtHost.modelFacts({config: {model: "fable", effort: "max"}, configAt: 30,
    reported: {model: "opus", effort: "high", at: 40}}, "claude · Opus 5.5 · high", "Opus 5.5");
  assert.deepEqual(model, {model: "opus", effort: "high", mark: "stated", target: {model: "fable", effort: "max"},
    label: "claude · Opus 5.5 · high", name: "Opus 5.5"});
  assert.ok(Object.isFrozen(model) && Object.isFrozen(model.target));
  assert.deepEqual(ExtHost.modelFacts({config: {}}, null), {model: null, effort: null, mark: null, target: {}, label: null, name: null});
});

test("hage.core.on hears a core event the page stream carries, redraws, and counts a throw as the extension's fault", async () => {
  const heard = [];
  const {host, did, send} = page({rows: [row("closed")], modules: {"/ext/closed/page.js": mod((hage) => {
    hage.core.on("session.forgotten", (d) => heard.push(d));
    hage.core.on("session.archived", () => { throw new Error("boom"); });
  })}});
  await host.boot();
  await send("extensions.ready");
  const before = did.redraws;
  await send("session.forgotten", {sessionId: "s1"});
  assert.deepEqual(heard, [{sessionId: "s1"}]);
  assert.ok(did.redraws > before);
  await send("session.archived", {sessionId: "s1", archived: true});
  assert.match(host.status().find((e) => e.id === "closed").faults.at(-1), /on session.archived: boom/);
});

test("hage.core.on names the core events a page hears, and fails the registration for another", async () => {
  assert.deepEqual(ExtHost.PAGE_CORE_EVENTS, ["session.forgotten", "session.archived"]);
  const {host} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => hage.core.on("turn.ended", () => {})),
    "/ext/b/page.js": mod((hage) => hage.core.on("session.forgotten", 3))}});
  await host.boot();
  const pageOf = Object.fromEntries(host.status().map((e) => [e.id, e.error]));
  assert.match(pageOf.a, /core.on turn.ended: no such core event; the page hears session.forgotten, session.archived/);
  assert.match(pageOf.b, /core.on session.forgotten: fn is not a function/);
});

test("header status comes from the page's functions and the daemon's snapshot", async () => {
  const {host} = page({rows: [row("sync")], modules: {"/ext/sync/page.js": mod((hage) => {
    hage.header.status("lag", () => ({text: "2 behind", tone: "caution", icon: "s.svg"}));
    hage.header.status("none", () => null);
  })}});
  await host.boot();
  assert.deepEqual(host.headerStatus(), [{ext: "sync", key: "lag", text: "2 behind", tone: "caution", icon: "/ext/sync/s.svg", title: null}]);
});

test("a header status with press is a button: the host calls it with the element, and a throw is the extension's fault", async () => {
  const pressed = [];
  const {host} = page({rows: [row("desk")], modules: {"/ext/desk/page.js": mod((hage) => {
    hage.header.status("open", () => ({text: "Desk · 2", press: (el) => pressed.push(el)}));
    hage.header.status("bad", () => ({text: "bad", press: () => { throw new Error("boom"); }}));
  })}});
  await host.boot();
  const [open, bad] = host.headerStatus();
  open.press("el");
  assert.deepEqual(pressed, ["el"]);
  bad.press("el");
  assert.match(host.status().find((e) => e.id === "desk").faults.at(-1), /header.status bad press: boom/);
});

// ---------------------------------------------------------------- notices and reloads

test("a daemon notice is a toast that goes away; hage.notice works only after register", async () => {
  let me = null;
  const {host, did, send} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    me = hage;
    assert.throws(() => hage.notice("too soon"), /only records/);
  })}});
  await host.boot();
  await send("extensions.notice", {ext: "shower", text: "tree rebuilt", tone: "ok"});
  me.notice("saved", {tone: "crimson"});
  assert.deepEqual(host.notices().map((n) => [n.text, n.tone]), [["shower: tree rebuilt", "ok"], ["a: saved", "quiet"]]);
  did.later();
  assert.deepEqual(host.notices().map((n) => n.text), ["shower: tree rebuilt"]);
});

// ---------------------------------------------------------------- Needs you

const ask = (sid) => ({key: `ask:${sid}`, kind: "ask", subject: "session", text: `${sid} waits`, since: 1, action: null, dismissible: false});
const hookProblem = (agent, fingerprint) => ({key: `hook:${agent}`, kind: "problem", subject: "agent", text: `${agent} hook not working`,
  since: null, action: null, dismissible: true, fingerprint});

test("an extension adds a problem or a notice to Needs you, never an ask; its key is its own", async () => {
  let me = null;
  const {host, did} = page({rows: [row("sync")], modules: {"/ext/sync/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  me.notice("the index is broken", {kind: "problem", key: "index", fingerprint: "v1", title: "rebuild it",
    action: {label: "Rebuild", run: () => {}}});
  me.notice("indexed 40 files");
  assert.throws(() => me.notice("answer me", {kind: "ask"}), /cannot add an ask/);
  const items = host.needs([], {});
  assert.deepEqual(items.map((i) => [i.key, i.kind, i.subject, i.text, i.dismissible]),
    [["ext:sync:index", "problem", "extension", "sync: the index is broken", true],
      [items[1].key, "notice", "extension", "sync: indexed 40 files", true]]);
  assert.equal(items[0].fingerprint, "v1");
  assert.equal(items[0].action.label, "Rebuild");
  assert.equal(typeof items[0].since, "number");
  // A problem stays until it changes: it has no timer, as a notice has.
  did.later();
  assert.deepEqual(host.needs([], {}).map((i) => i.kind), ["problem"]);
  me.notice("", {kind: "problem", key: "index"});
  assert.deepEqual(host.needs([], {}), []);
});

test("a page notice takes a list of actions, each with its own run; a single action still works", async () => {
  let me = null;
  const {host} = page({rows: [row("sync")], modules: {"/ext/sync/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  const ran = [];
  me.notice("the schedule is paused", {kind: "problem", key: "s-1", actions: [
    {label: "Open schedule", run: () => ran.push("open")},
    {label: "no run, so dropped"},
    {label: "Pause", run: () => ran.push("pause")},
  ]});
  me.notice("the index is broken", {kind: "problem", key: "index", action: {label: "Rebuild", run: () => ran.push("rebuild")}});
  const items = host.needs([], {});
  const paused = items.find((i) => i.key === "ext:sync:s-1");
  const rebuild = items.find((i) => i.key === "ext:sync:index");
  assert.deepEqual(paused.actions.map((a) => a.label), ["Open schedule", "Pause"]);
  assert.equal(paused.action.label, "Open schedule");
  paused.actions[1].run();
  assert.deepEqual(ran, ["pause"]);
  assert.deepEqual(rebuild.actions.map((a) => a.label), ["Rebuild"]);
  assert.equal(rebuild.action.label, "Rebuild");
  rebuild.action.run();
  assert.deepEqual(ran, ["pause", "rebuild"]);
});

test("an extension's problem must have a key, so a dismissal holds over a reload", async () => {
  let me = null;
  const {host} = page({rows: [row("sync")], modules: {"/ext/sync/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  assert.throws(() => me.notice("the index is broken", {kind: "problem", fingerprint: "v1"}), /problem needs a key/);
  assert.deepEqual(host.needs([], {}), []);
});

test("the loaded extensions are unknown until the list comes; an empty list is none loaded", async () => {
  const none = page({rows: []}).host;
  assert.equal(none.loadedIds(), null);
  await none.boot();
  assert.deepEqual(none.loadedIds(), []);
  const some = page({rows: [row("sync"), row("off", {status: "disabled"})]}).host;
  await some.boot();
  assert.deepEqual(some.loadedIds(), ["sync"]);
  const dead = page().host;
  dead.deps.rpc = async () => { throw new Error("daemon gone"); };
  await dead.boot();
  assert.equal(dead.loadedIds(), null);
});

test("Needs you lists asks, then problems, then notices; a dismissed problem shows again when its fingerprint changes", async () => {
  let me = null;
  const {host} = page({rows: [row("sync")], modules: {"/ext/sync/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  me.notice("hello", {keep: true});
  me.notice("broken", {kind: "problem", key: "index", fingerprint: "v1"});
  const core = [hookProblem("omp", "omp|not installed"), ask("s_1"), hookProblem("pi", "pi|stale"), ask("s_2")];
  assert.deepEqual(host.needs(core, {}).map((i) => i.key),
    ["ask:s_1", "ask:s_2", "hook:omp", "hook:pi", "ext:sync:index", host.needs(core, {})[5].key]);
  const dismissed = {"hook:omp": "omp|not installed", "ext:sync:index": "v1", "ask:s_1": "x"};
  assert.deepEqual(host.needs(core, dismissed).map((i) => i.kind), ["ask", "ask", "problem", "notice"]);
  me.notice("broken", {kind: "problem", key: "index", fingerprint: "v2"});
  const again = [hookProblem("omp", "omp|not installed,stale"), ask("s_1"), hookProblem("pi", "pi|stale"), ask("s_2")];
  assert.deepEqual(host.needs(again, dismissed).map((i) => i.key).slice(0, 5),
    ["ask:s_1", "ask:s_2", "hook:omp", "hook:pi", "ext:sync:index"]);
  assert.ok(host.needs(again, {}).filter((i) => i.kind === "ask").every((i) => !i.dismissible));
});

test("a notice's × closes it; the host notices of core still list as notices", async () => {
  const {host} = page({rows: [row("gone")]});
  await host.boot();
  const [n] = host.needs([], {});
  assert.equal(n.kind, "notice");
  assert.equal(n.text, "gone: its page half failed to load");
  n.close();
  assert.deepEqual(host.needs([], {}), []);
});

test("Extensions changed: this page reloads itself only when it started the reload", async () => {
  const {host, did, send} = page({rows: []});
  await host.boot();
  await send("extensions.changed", {pageChanged: false, startedBy: "tab-1"});
  assert.equal(did.reloads, 0);
  assert.deepEqual(host.notices(), []);
  await send("extensions.changed", {pageChanged: true, startedBy: "tab-9"});
  await send("extensions.changed", {pageChanged: true, startedBy: null});
  const [n] = host.notices();
  assert.equal(host.notices().length, 1);
  assert.equal(n.text, "Extensions changed");
  n.action.run();
  assert.equal(did.reloads, 1);
  await send("extensions.changed", {pageChanged: true, startedBy: "tab-1"});
  assert.equal(did.reloads, 2);
  assert.equal(did.rpc.filter(([m]) => m === "extensions.list").length, 1 + 3);
  assert.equal(did.changes, 3);
});

test("the switch reloads with this page's id, so a page-half change reloads this page", async () => {
  const {host, did} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod(() => {})},
    daemon: {"extensions.setOn": (p) => ({loaded: [], skipped: [{id: "b", reason: "needs a, which is off"}]})}});
  await host.boot();
  const result = await host.setOn("a", false);
  assert.deepEqual(did.rpc.find(([m]) => m === "extensions.setOn")[1], {id: "a", on: false, startedBy: "tab-1"});
  assert.deepEqual(result.skipped, [{id: "b", reason: "needs a, which is off"}]);
});

// ---------------------------------------------------------------- settings

const DEPTH = {key: "depth", label: "Depth", says: "how deep", kind: "number", min: 1, max: 9, default: 3};
const MODE = {key: "mode", label: "Mode", says: "which", kind: "choice", options: [["fast", "Fast", "quick"], ["slow", "Slow", "careful"]]};

test("hage.settings.get reads its own value or the declared default; core reads only the short list", async () => {
  let me = null;
  const {host} = page({rows: [row("a", {settings: [DEPTH, MODE]})], settings: {theme: "dark", convWidth: "980", historyStyle: "rail", historyCount: 5},
    modules: {"/ext/a/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  assert.deepEqual([me.settings.get("depth"), me.settings.get("mode")], [3, "fast"]);
  host.settingsValues({a: {depth: 7}});
  assert.equal(me.settings.get("depth"), 7);
  assert.throws(() => me.settings.get("other"), /declares no setting other/);
  assert.equal(me.settings.core("theme"), "dark");
  assert.equal(me.settings.core("terminalView"), undefined);
  assert.deepEqual([me.settings.core("historyStyle"), me.settings.core("historyCount")], ["rail", 5]);
  assert.throws(() => me.settings.core("convWidth"), /not a core setting an extension reads/);
});

test("Settings has a tab for each loaded extension that declares settings, and a change goes to the daemon", async () => {
  const {host, did} = page({rows: [row("a", {settings: [DEPTH]}), row("b"), row("c", {status: "off", settings: [MODE]})],
    modules: {"/ext/a/page.js": mod(() => {}), "/ext/b/page.js": mod(() => {})},
    daemon: {"settings.set": (p) => ({extensions: {a: {depth: p.extensions.a.depth}}})}});
  await host.boot();
  const tabs = host.settingTabs();
  assert.deepEqual(tabs.map((t) => [t.id, t.name, t.says]), [["ext:a", "a", "the a extension"]]);
  assert.deepEqual(tabs[0].rows.map((r) => [r.decl.key, r.value]), [["depth", 3]]);
  await host.saveSetting("a", "depth", 5);
  assert.deepEqual(did.rpc.find(([m]) => m === "settings.set")[1], {extensions: {a: {depth: 5}}});
  assert.equal(host.settingTabs()[0].rows[0].value, 5);
});

test("hage.settings.set saves its own setting through settings.set, and the new value reads back (level 143)", async () => {
  let me = null;
  const {host, did} = page({rows: [row("a", {settings: [DEPTH]})], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })},
    daemon: {"settings.set": (p) => ({extensions: {a: {depth: p.extensions.a.depth}}})}});
  await host.boot();
  const done = me.settings.set("depth", 6);
  assert.ok(done instanceof Promise);
  assert.equal(await done, 6);
  assert.deepEqual(did.rpc.find(([m]) => m === "settings.set")[1], {extensions: {a: {depth: 6}}});
  assert.equal(me.settings.get("depth"), 6);
  assert.equal(did.redraws, 1);
  assert.throws(() => me.settings.set("other", 1), /declares no setting other/);
});

test("hage.settings.set passes the daemon's refusal to the caller, and keeps the old value", async () => {
  let me = null;
  const {host} = page({rows: [row("a", {settings: [DEPTH]})], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })},
    daemon: {"settings.set": () => { throw new Error("depth is a whole number from 1 to 9"); }}});
  await host.boot();
  await assert.rejects(me.settings.set("depth", 99), /whole number from 1 to 9/);
  assert.equal(me.settings.get("depth"), 3);
});

test("a hidden setting keeps its value and default, but Settings draws no row for it", async () => {
  let seen = null;
  const {host} = page({rows: [row("a", {settings: [DEPTH, {...MODE, hidden: true}]}), row("b", {settings: [{...MODE, hidden: true}]})],
    modules: {"/ext/a/page.js": mod((hage) => { seen = hage; }), "/ext/b/page.js": mod(() => {})}});
  await host.boot();
  assert.deepEqual(host.settingTabs().map((t) => [t.id, t.rows.map((r) => r.decl.key)]), [["ext:a", ["depth"]]]);
  assert.equal(seen.settings.get("mode"), "fast");
});

// The page's own globals in ext-host.js (extSettingRow and the rest), drawn with the fake `h`.
function pageGlobals() {
  const fs = require("node:fs");
  const path = require("node:path");
  const vm = require("node:vm");
  const file = path.join(__dirname, "../../src/hage/web/static/ext-host.js");
  const context = vm.createContext({h, require: require("node:module").createRequire(file), module: {exports: {}}});
  vm.runInContext(fs.readFileSync(file, "utf8"), context, {filename: file});
  return context;
}

test("a number setting with a step draws it on the input and says it after the range", () => {
  const {extSettingRow} = pageGlobals();
  const draw = (decl) => {
    const g = extSettingRow({}, {ext: "a", decl: {...decl, label: "Cut", says: "how close"}, value: decl.default});
    return [find(g, (n) => n.tag === "input")[0].attrs.step, find(g, cls("says"))[0].text];
  };
  assert.deepEqual(draw({...DEPTH, unit: "%", min: 45, max: 70, step: 5, default: 50}),
    [5, "how close (%, 45 to 70, in steps of 5)"]);
  assert.deepEqual(draw({...DEPTH, unit: "MB"}), [undefined, "how close (MB, 1 to 9)"]);
});

test("an adapter extension's tab holds core's rows for its agent at the top, even with no settings of its own", async () => {
  const {host} = page({rows: [row("tortoise", {agents: ["tortoise"]}), row("hare", {agents: ["hare"]}), row("plain")],
    modules: {"/ext/tortoise/page.js": mod(() => {}), "/ext/hare/page.js": mod(() => {}), "/ext/plain/page.js": mod(() => {})}});
  await host.boot();
  const core = (agents) => agents.flatMap((a) => (a === "tortoise" ? [`asks:${a}`, `deadline:${a}`] : []));
  const tabs = host.settingTabs(core);
  assert.deepEqual(tabs.map((t) => [t.id, t.agentRows]), [["ext:tortoise", ["asks:tortoise", "deadline:tortoise"]]]);
  assert.deepEqual(host.agentsWithTabs(), ["tortoise", "hare"]);
});

// ---------------------------------------------------------------- what the review found

test("hage.ext(id).on for an extension that is not loaded is kept, and register does not fail", async () => {
  const {host} = page({rows: [row("listener")], modules: {"/ext/listener/page.js": mod((hage) => {
    hage.ext("optional").on("changed", () => {});
  })}});
  await host.boot();
  assert.deepEqual(host.status().map((e) => [e.id, e.page]), [["listener", "loaded"]]);
});

test("an import that never settles fails after its time, and the boot still ends", async () => {
  const {host} = page({rows: [row("hangs"), row("fine")], modules: {"/ext/fine/page.js": mod(() => {})}});
  host.deps.importMs = 20;
  const real = host.deps.importModule;
  host.deps.importModule = (url) => (url.includes("hangs") ? new Promise(() => {}) : real(url));
  await host.boot();
  assert.deepEqual(host.status().map((e) => [e.id, e.page, e.error]),
    [["hangs", "failed", "import: it did not load in 20 ms"], ["fine", "loaded", null]]);
});

test("a slot draw that returns no element is a fault, and the drawing it wraps is used", async () => {
  const {host} = page({rows: [row("odd")], modules: {"/ext/odd/page.js": mod((hage) => {
    hage.session.wrap((prev) => ({measure: prev.measure, draw: () => ({tag: "text-node"})}));
  })}});
  await host.boot();
  const L = host.measureNode(item, {sc: 1});
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: 58}, {sc: 1, measured: L});
  assert.ok(cls("xbare")(g));
  assert.deepEqual(host.status()[0].faults, ["session-node.node draw: it returned no SVG element"]);
});

test("a drawer with a badge anchor only still gets its lines, in a strip", async () => {
  let node = null;
  const {host} = page({rows: [row("p"), row("q", {needs: {p: 1}})], modules: {
    "/ext/p/page.js": mod((hage) => {
      node = hage.slot("n", {measure: () => ({w: 100, h: 20, anchors: {badges: {x: 100, y: 0}}}),
        draw: (t, b, ctx) => ctx.svg("g", {class: "n"})}, {public: true});
    }),
    "/ext/q/page.js": mod((hage) => {
      hage.ext("p").slot("n").badge("b", () => ({text: "B"}));
      hage.ext("p").slot("n").line("l", () => "a line");
    }),
  }});
  await host.boot();
  const L = node.measure({}, {sc: 1});
  assert.equal(L.h, 20 + 4 + 13);
  const g = node.draw({}, {x: 0, y: 0, w: 100, h: L.h}, {sc: 1, measured: L});
  assert.deepEqual(texts(find(g, cls("xbadges"))[0]), ["B"]);
  assert.deepEqual(texts(find(g, cls("xstrip"))[0]), ["a line"]);
});

test("after the daemon went away, the next good poll connects the event stream again", async () => {
  const {host} = page({rows: []});
  let streams = 0;
  host.deps.stream = async (onEvent) => {
    streams++;
    onEvent({error: "daemon-unreachable", message: "the daemon went away"});
  };
  await host.boot();
  await settle();
  assert.equal(streams, 1);
  host.polled();
  await settle();
  assert.equal(streams, 2);
});

test("a snapshot reply that comes after a newer one is dropped", async () => {
  const replies = [];
  const {host, send} = page({rows: [row("ping", {halves: ["daemon"], page: null})],
    daemon: {"extensions.ui": () => new Promise((r) => replies.push(r))}});
  await host.boot();
  await send("extensions.ui");
  await send("extensions.ui");
  const snap = (text) => ({badges: [], lines: [], status: [{ext: "ping", key: "k", text, tone: "ok"}]});
  replies[1](snap("new"));
  await settle();
  replies[0](snap("old"));
  await settle();
  assert.deepEqual(host.headerStatus().map((s) => s.text), ["new"]);
});

test("a badge icon that leaves the extension's folder is not drawn", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.badge("x", () => ({text: "x", icon: "../other/i.svg"}));
  })}});
  await host.boot();
  assert.equal(find(host.flags(item)[0], (n) => n.tag === "img").length, 0);
});

// ---------------------------------------------------------------- the session form, level 3

test("the level-3 form fields keep core's names, and terminal keeps only the pane and the reopen command", () => {
  const facts = ExtHost.sessionFacts({drives: 1, description: "", taskAssignedBy: "rule",
    terminal: {pane: "w1:p2", tty: "ttys004", waiting: true, resume: {command: "claude --resume a", live: 0}}});
  assert.deepEqual(facts, {name: null, drives: true, archived: false, description: null, taskAssignedBy: "rule",
    terminal: {pane: "w1:p2", resume: {command: "claude --resume a", warning: null, live: false}},
    retained: null, missingParent: null, missingTask: null, resumable: false, notResumableReason: null,
    keptOut: false, standingGrant: false, subagents: [], skills: [], turnStartedAt: null, branch: null, youWroteAt: null, startedBy: null, looseEnd: null, looseEnds: []});
  assert.ok(Object.isFrozen(facts.terminal) && Object.isFrozen(facts.terminal.resume));
  assert.deepEqual(ExtHost.sessionFacts({}), {name: null, drives: false, archived: false, terminal: null, description: null, taskAssignedBy: null,
    retained: null, missingParent: null, missingTask: null, resumable: false, notResumableReason: null,
    keptOut: false, standingGrant: false, subagents: [], skills: [], turnStartedAt: null, branch: null, youWroteAt: null, startedBy: null, looseEnd: null, looseEnds: []});
  assert.deepEqual(ExtHost.sessionFacts({terminal: {tty: "ttys004", resume: null}}).terminal, {pane: null, resume: null});
  assert.equal(ExtHost.sessionFacts({archived: 1}).archived, true);
});

test("the level-91 form field startedBy: the creating extension and its label, else null", () => {
  const facts = ExtHost.sessionFacts({startedBy: {extension: "scheduler", label: "schedule nightly"}});
  assert.deepEqual(facts.startedBy, {extension: "scheduler", label: "schedule nightly"});
  assert.ok(Object.isFrozen(facts.startedBy));
  assert.equal(ExtHost.sessionFacts({}).startedBy, null);
});

test("the level-61 form fields: the git branch and when you last wrote, else null", () => {
  const facts = ExtHost.sessionFacts({branch: "feat/retry", youWroteAt: 1700000000});
  assert.deepEqual([facts.branch, facts.youWroteAt], ["feat/retry", 1700000000]);
  assert.deepEqual([ExtHost.sessionFacts({branch: ""}).branch, ExtHost.sessionFacts({}).youWroteAt], [null, null]);
});

test("the level-81 form field looseEnd: the kind of the Assistant's open loose end, else null", () => {
  assert.equal(ExtHost.sessionFacts({ext: {assistant: {looseEnd: "error"}}}).looseEnd, "error");
  assert.equal(ExtHost.sessionFacts({ext: {inferred: {subject: "x"}}}).looseEnd, null);
});

test("the level-83 form field looseEnds: each kind of the Assistant's open loose ends, by tier, else empty", () => {
  const facts = ExtHost.sessionFacts({ext: {assistant: {looseEnds: ["decision", "offer"]}}});
  assert.deepEqual(facts.looseEnds, ["decision", "offer"]);
  assert.ok(Object.isFrozen(facts.looseEnds));
  assert.deepEqual(ExtHost.sessionFacts({ext: {assistant: {looseEnds: null}}}).looseEnds, []);
});

test("the level-20 form field name is the session name, else null", () => {
  assert.equal(ExtHost.sessionFacts({name: "docs-refresh", description: "Refresh the docs"}).name, "docs-refresh");
  assert.equal(ExtHost.sessionFacts({description: "Refresh the docs"}).name, null);
});

test("a page half of level 19 sees the form it knows: name is the line, with nameFrom and nameHint", async () => {
  const named = {...item, name: "fixer", lineFrom: "description", lineHint: "the hint"};
  const seen = {};
  const {host} = page({rows: [row("old", {api: 19}), row("new", {api: 20})], modules: {
    "/ext/old/page.js": mod((hage) => {
      hage.session.badge("b", (x) => { seen.badge = x; return null; });
      hage.panel.tab({key: "t", title: (x) => { seen.title = x; return "T"; }, mount: (el, ctx) => { seen.mount = ctx.session; }});
      hage.on("sessions", (forms) => { seen.forms = forms; });
      hage.session.wrap((prev) => ({measure: (x, ctx) => { seen.wrap = x; return prev.measure(x, ctx); }, draw: (x, box, ctx) => prev.draw(x, box, ctx)}));
    }),
    "/ext/new/page.js": mod((hage) => {
      hage.session.badge("b", (x) => { seen.current = x; return null; });
    }),
  }});
  await host.boot();
  host.panelTabHeads(named);
  host.panelTabBody(named, "old.t");
  host.measureNode(named, {sc: 1, width: 270});
  host.polled();
  const old = {name: "fix tests", nameFrom: "description", nameHint: "the hint"};
  for (const k of ["badge", "title", "mount", "wrap"]) {
    assert.deepEqual([seen[k].name, seen[k].nameFrom, seen[k].nameHint, "line" in seen[k]], [...Object.values(old), false], k);
  }
  assert.equal(seen.forms[0].name, "fix tests");
  assert.equal(seen.current, named);
});

test("a mount's ctx says whether Herdr is on PATH", async () => {
  const seen = [];
  const {host} = page({rows: [row("a")], herdr: true, modules: {"/ext/a/page.js": mod((hage) => {
    hage.panel.section({key: "k", title: "", at: "actions", mount: (el, ctx) => { seen.push(ctx.herdr()); }});
  })}});
  await host.boot();
  host.panelSections(SESSIONS[0], "actions");
  assert.deepEqual(seen, [true]);
});

test("ctx.markdown (level 35) makes page elements with the page's builder; raw HTML stays text", async () => {
  let handle;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "md", kind: "modal", mount: (el, ctx) => {
      el.append(ctx.markdown("# Notes\n\n<b>x</b> [doc](d.md) ![shot](s.png)", {
        link: (url) => `/doc/${url}`, image: (url) => `/img/${url}`}));
    }});
  })}});
  await host.boot();
  handle.open({});
  const mount = find(body, cls("ext-a"))[0];
  assert.deepEqual(mount.kids.map((k) => k.tag), ["h1", "p"]);
  assert.equal(mount.kids[0].textContent, "Notes");
  const p = mount.kids[1];
  assert.equal(p.kids[0], "<b>x</b> ");
  assert.equal(find(p, (n) => n.tag === "a")[0].attrs.href, "/doc/d.md");
  assert.equal(find(p, (n) => n.tag === "img")[0].attrs.src, "/img/s.png");
});

// A "W" measures 9 px and any other glyph 5 px at 10 px; at 20 px all twice that.
const glyphs = {width: (t, font) => [...String(t)].reduce((a, c) => a + (c === "W" ? 9 : 5), 0) * (font === "400 20px" ? 2 : 1),
  fit: (t) => t, wrap: (t) => [t]};

test("ctx.text.clip (level 127) cuts by the measured width in the given font, and gives \"\" when not even … fits", async () => {
  let handle, ctx;
  const {host} = page({text: glyphs, rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "m", kind: "modal", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  handle.open({});
  const f = "400 10px";
  assert.equal(ctx.text.clip("abc", 15, f), "abc");
  assert.equal(ctx.text.clip("WWWWWWWW", 40, f), "WWW…");
  assert.equal(ctx.text.clip("abcdefgh", 40, f), "abcdefgh");
  assert.equal(ctx.text.clip("abcdefgh", 40, "400 20px"), "abc…");
  assert.equal(ctx.text.clip("abc", 10, f), "a…");
  assert.equal(ctx.text.clip("abc", 5, f), "…");
  assert.equal(ctx.text.clip("abc", 4, f), "");
  assert.equal(ctx.text.clip("abc", -3, f), "");
});

// ---------------------------------------------------------------- layers and the badge press, level 6

const key = (k) => ({key: k, stopImmediatePropagation() { this.stopped = true; }});

test("a modal layer mounts on the body at open with its args, and goes at close with a dispose", async () => {
  let handle, seen = [], disposed = 0;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "win", kind: "modal", mount: (el, ctx) => {
      seen.push(ctx.args);
      el.append(ctx.html("p", {text: `for ${ctx.args.sessionId}`}));
      return {dispose: () => { disposed++; }};
    }});
  })}});
  await host.boot();
  assert.equal(handle.isOpen(), false);
  assert.equal(body.kids.length, 0);
  handle.open({sessionId: "s_1"});
  assert.equal(handle.isOpen(), true);
  assert.deepEqual(seen, [{sessionId: "s_1"}]);
  const layer = body.kids[0];
  assert.ok(cls("xlayer-modal")(layer));
  const box = find(layer, (n) => n.attrs.role === "dialog")[0];
  assert.equal(box.attrs["aria-modal"], "true");
  assert.ok(find(box, cls("ext-a")).length);
  assert.equal(box.textContent, "for s_1");
  handle.close();
  assert.equal(handle.isOpen(), false);
  assert.equal(body.kids.length, 0);
  assert.equal(disposed, 1);
});

test("modal and popover are built: the other kinds throw not yet, an unknown kind names the kinds", async () => {
  const errors = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    for (const kind of ["popover", "bar", "float", "sheet"]) {
      try { hage.layer({key: kind, kind, mount: () => {}}); } catch (e) { errors.push(e.message); }
    }
    try { hage.layer({key: "x", kind: "modal"}); } catch (e) { errors.push(e.message); }
  })}});
  await host.boot();
  assert.deepEqual(errors.slice(0, 2), ["layer bar: kind bar is not yet built; only modal and popover are",
    "layer float: kind float is not yet built; only modal and popover are"]);
  assert.equal(errors[2], "layer sheet: no kind sheet; the kinds are modal, popover, bar, float");
  assert.equal(errors[3], "layer needs mount");
});

test("hage.shortcut: only ⌘K, a press runs and keeps the key, Ctrl+K too, a plain key is not taken", async () => {
  const presses = [];
  const {host} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => {
      hage.shortcut({key: "k", press: () => presses.push("a")});
    }),
    "/ext/b/page.js": mod((hage) => {
      try { hage.shortcut({key: "j", press: () => {}}); } catch (e) { presses.push(e.message); }
    }),
  }});
  await host.boot();
  const ev = (over) => ({key: "k", metaKey: true, ctrlKey: false, altKey: false, shiftKey: false,
    preventDefault() { this.prevented = true; }, ...over});
  assert.equal(host.shortcut(ev({metaKey: false})), false);
  assert.equal(host.shortcut(ev({shiftKey: true})), false);
  const e = ev({});
  assert.equal(host.shortcut(e), true);
  assert.equal(e.prevented, true);
  assert.equal(host.shortcut(ev({metaKey: false, ctrlKey: true})), true);
  assert.deepEqual(presses, ['shortcut j: only "k" (⌘K) is built', "a", "a"]);
});

test("a layer opens only after register; open in register throws", async () => {
  const errors = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    const l = hage.layer({key: "w", kind: "modal", mount: () => {}});
    try { l.open(); } catch (e) { errors.push(e.message); }
  })}});
  await host.boot();
  assert.equal(errors.length, 1);
  assert.match(errors[0], /register\(hage\) only records/);
});

test("one modal at a time: a second open replaces the first, also of another extension", async () => {
  let one, two;
  const disposed = [];
  const {host, body} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => { one = hage.layer({key: "w", kind: "modal", mount: (el, ctx) => ({dispose: () => disposed.push(`a ${ctx.args.n}`)})}); }),
    "/ext/b/page.js": mod((hage) => { two = hage.layer({key: "w", kind: "modal", mount: () => ({dispose: () => disposed.push("b")})}); }),
  }});
  await host.boot();
  one.open({n: 1});
  one.open({n: 2});
  assert.deepEqual(disposed, ["a 1"]);
  two.open();
  assert.deepEqual(disposed, ["a 1", "a 2"]);
  assert.equal(one.isOpen(), false);
  assert.equal(two.isOpen(), true);
  assert.equal(body.kids.length, 1);
});

test("the focus goes into the layer at open and back at close; Escape and a backdrop press close it", async () => {
  let handle;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: (el, ctx) => { el.append(ctx.html("button", {text: "x"})); }});
  })}});
  await host.boot();
  const before = h("button", {text: "open"});
  before.isConnected = true;
  focused.at = before;
  handle.open();
  const layer = body.kids[0], box = find(layer, (n) => n.attrs.role === "dialog")[0];
  assert.equal(focused.at, box);
  const other = key("k");
  assert.equal(host.escape(other), false);
  const esc = key("Escape");
  assert.equal(host.escape(esc), true);
  assert.equal(esc.stopped, true);
  assert.equal(handle.isOpen(), false);
  assert.equal(focused.at, before);
  assert.equal(host.escape(key("Escape")), false);

  handle.open();
  const again = body.kids[0];
  const inside = find(again, (n) => n.attrs.role === "dialog")[0];
  again.attrs.onmousedown({target: inside});
  again.attrs.onmouseup({target: again});
  assert.equal(handle.isOpen(), true);
  again.attrs.onmousedown({target: again});
  again.attrs.onmouseup({target: again});
  assert.equal(handle.isOpen(), false);
});

test("a backdrop press closes a modal only when the release is on the backdrop too", async () => {
  let handle;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: (el, ctx) => { el.append(ctx.html("input", {})); }});
  })}});
  await host.boot();
  handle.open();
  const layer = body.kids[0];
  const box = find(layer, (n) => n.attrs.role === "dialog")[0];
  layer.attrs.onmousedown({target: box});
  layer.attrs.onmouseup({target: layer});
  assert.equal(handle.isOpen(), true, "a press in the box that ends on the backdrop does not close");
  layer.attrs.onmousedown({target: layer});
  layer.attrs.onmouseup({target: box});
  assert.equal(handle.isOpen(), true, "a press on the backdrop that ends in the box does not close");
  layer.attrs.onmouseup({target: layer});
  assert.equal(handle.isOpen(), true, "a release with no press does not close");
});

test("the open layer's update runs after each draw, with its args, as a section's does", async () => {
  let handle;
  const seen = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: () => ({update: (ctx) => seen.push(ctx.args.n)})});
  })}});
  await host.boot();
  host.sweep();
  handle.open({n: 1});
  host.sweep();
  host.sweep();
  handle.close();
  host.sweep();
  assert.deepEqual(seen, [1, 1]);
});

test("a page-half change (an extension off or reloaded) closes the open layer", async () => {
  let handle, disposed = 0;
  const {host, send} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: () => ({dispose: () => { disposed++; }})});
  })}});
  await host.boot();
  handle.open();
  await send("extensions.changed", {pageChanged: false, startedBy: "tab-9"});
  assert.equal(handle.isOpen(), true);
  await send("extensions.changed", {pageChanged: true, startedBy: "tab-9"});
  assert.equal(handle.isOpen(), false);
  assert.equal(disposed, 1);
});

test("Escape goes to the layer first: what it clears keeps the layer open; with nothing to clear it closes", async () => {
  let handle, clearable = 1;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: () => ({escape: () => (clearable ? (clearable--, true) : false)})});
  })}});
  await host.boot();
  handle.open();
  const first = key("Escape");
  assert.equal(host.escape(first), true);
  assert.equal(first.stopped, true);
  assert.equal(handle.isOpen(), true);
  const second = key("Escape");
  assert.equal(host.escape(second), true);
  assert.equal(second.stopped, true);
  assert.equal(handle.isOpen(), false);
});

test("a mount that throws is a fault and leaves no layer open", async () => {
  let handle;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: () => { throw new Error("no window"); }});
  })}});
  await host.boot();
  handle.open();
  assert.equal(handle.isOpen(), false);
  assert.equal(body.kids.length, 0);
  assert.deepEqual(host.status()[0].faults, ["layer w mount: no window"]);
});

test("a badge with press is pressable on the node pill, the Ledger flag and the panel fact", async () => {
  const pressed = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.badge("n", (x) => ({text: "3", tone: "info"}), {press: (session, at) => pressed.push([session.id, at.tag])});
    hage.session.badge("still", () => ({text: "s"}));
  })}});
  await host.boot();
  const stop = {stopPropagation() { this.stopped = true; }, preventDefault() {}};
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: 80}, {sc: 1, width: 270});
  const [pill, plain] = find(g, cls("xbadge"));
  assert.ok(cls("xpress")(pill) && pill.attrs.role === "button");
  assert.ok(!cls("xpress")(plain) && !plain.attrs.role);
  pill.attrs.onclick(stop);
  assert.equal(stop.stopped, true);
  const [flag, still] = host.flags(item);
  assert.ok(cls("xpress")(flag) && flag.attrs.role === "button" && flag.attrs.tabindex === "0");
  assert.ok(!still.attrs.role);
  flag.attrs.onclick(stop);
  flag.attrs.onkeydown({key: "Enter", ...stop});
  flag.attrs.onkeydown({key: "x", ...stop});
  const fact = find(host.facts(item)[1], cls("xpress"))[0];
  fact.attrs.onkeydown({key: " ", ...stop});
  assert.deepEqual(pressed, [["s_1", "g"], ["s_1", "span"], ["s_1", "span"], ["s_1", "span"]]);
});

test("a node badge's press reads the session as it is at the press, not as it was drawn", async () => {
  const pressed = [];
  let now = SESSIONS[0];
  const {host} = page({rows: [row("a")], sessionOf: (sid) => (sid === "s_1" ? now : null), modules: {"/ext/a/page.js": mod((hage) => {
    hage.session.badge("n", () => ({text: "3"}), {press: (session) => pressed.push(session.line)});
  })}});
  await host.boot();
  const g = host.drawNode(item, {x: 0, y: 0, w: 270, h: 80}, {sc: 1, width: 270});
  const pill = find(g, cls("xbadge"))[0];
  now = {...SESSIONS[0], line: "fix it again"};
  pill.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(pressed, ["fix it again"]);
});

test("a press that is not a function fails the registration; a press that throws is a fault", async () => {
  const errors = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    try { hage.session.badge("bad", () => null, {press: "open"}); } catch (e) { errors.push(e.message); }
    hage.session.badge("n", () => ({text: "1"}), {press: () => { throw new Error("broke"); }});
  })}});
  await host.boot();
  assert.deepEqual(errors, ["badge bad: press is not a function"]);
  host.flags(item)[0].attrs.onclick({stopPropagation() {}});
  assert.deepEqual(host.status()[0].faults, ["badge n press: broke"]);
});

test("a daemon half's badge is not pressable", async () => {
  const {host, send} = page({rows: [row("a")], daemon: {
    "extensions.ui": () => ({badges: [{ext: "a", sessionId: "s_1", key: "p", text: "pong", tone: "ok"}], lines: [], status: []}),
  }, modules: {"/ext/a/page.js": mod(() => {})}});
  await host.boot();
  await send("extensions.ui");
  const [flag] = host.flags(item);
  assert.equal(flag.textContent, "pong");
  assert.ok(!cls("xpress")(flag) && !flag.attrs.role);
});

// ---------------------------------------------------------------- constellation wires and the popover, level 16

// Where the Constellation drew each node: a box by session id, or null when it is not drawn.
const drawn = (boxes) => (id) => boxes[id] || null;
const BOXES = {s_1: {x: 100, y: 100, w: 200, h: 60}, s_2: {x: 500, y: 100, w: 200, h: 60}};

test("a wire draws from node to node with a direction mark and a count bead in the middle", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", (ctx) => [{from: "s_1", to: "s_2", tone: "info", line: "dashed", count: 3,
      title: "3 messages", n: ctx.sessions().length}]);
  })}});
  await host.boot();
  const g = host.wires(drawn(BOXES), {sc: 1});
  const [w] = find(g, cls("xwire"));
  assert.ok(cls("tone-info")(w) && cls("line-dashed")(w));
  assert.deepEqual([w.dataset.ext, w.dataset.key, w.dataset.from, w.dataset.to], ["a", "msgs", "s_1", "s_2"]);
  const path = find(w, cls("xwire-path"))[0];
  // From the right side of s_1 to the left side of s_2: the line starts and ends at the boxes' edges.
  assert.match(path.attrs.d, /^M200 100 Q/);
  assert.match(path.attrs.d, / 400 100$/);
  assert.equal(find(w, cls("xwire-mark")).length, 1);
  const bead = find(w, cls("xwire-bead"))[0];
  assert.equal(bead.textContent, "3");
  assert.equal(find(w, (n) => n.tag === "title")[0].text, "3 messages\nfrom a");
});

test("a wire with an end that is not drawn is not drawn; an unknown line is solid, an unknown tone quiet", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", () => [
      {from: "s_1", to: "s_9"}, {from: "s_9", to: "s_2"}, {from: "s_1", to: "s_1"},
      {from: "s_2", to: "s_1", tone: "crimson", line: "wavy"}, null, "s_1"]);
  })}});
  await host.boot();
  const ws = find(host.wires(drawn(BOXES), {sc: 1}), cls("xwire"));
  assert.deepEqual(ws.map((w) => [w.dataset.from, w.dataset.to]), [["s_2", "s_1"]]);
  assert.ok(cls("tone-quiet")(ws[0]) && cls("line-solid")(ws[0]));
  // With no count, the bead is a dot with no number.
  assert.equal(find(ws[0], cls("xwire-bead"))[0].textContent, "");
});

test("with no wire to draw there is no wires group", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", () => []);
  })}});
  await host.boot();
  assert.equal(host.wires(drawn(BOXES), {sc: 1}), null);
});

test("a wire's press runs the wire as it is at the press, not as it was drawn", async () => {
  const pressed = [];
  let label = "drawn";
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", () => {
      const said = label;
      return [{from: "s_1", to: "s_2", press: () => pressed.push(said)}];
    });
  })}});
  await host.boot();
  const [w] = find(host.wires(drawn(BOXES), {sc: 1}), cls("xwire"));
  label = "now";
  w.attrs.onclick({stopPropagation() {}});
  assert.deepEqual(pressed, ["now"]);
});

test("a wire with press is a button: a press runs press with the wire's element and does not reach the field", async () => {
  const pressed = [];
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", () => [{from: "s_1", to: "s_2", press: (el) => pressed.push(el.dataset.to)},
      {from: "s_2", to: "s_1"}, {from: "s_2", to: "s_1", press: () => { throw new Error("broke"); }}]);
  })}});
  await host.boot();
  const [w, still, bad] = find(host.wires(drawn(BOXES), {sc: 1}), cls("xwire"));
  assert.ok(cls("xpress")(w) && w.attrs.role === "button" && w.attrs.tabindex === "0");
  assert.ok(!cls("xpress")(still) && !still.attrs.role);
  const stop = {stopPropagation() { this.stopped = true; }, preventDefault() {}};
  w.attrs.onclick(stop);
  assert.equal(stop.stopped, true);
  w.attrs.onkeydown({key: "Enter", ...stop});
  assert.deepEqual(pressed, ["s_2", "s_2"]);
  // A wide clear stroke under the line takes a press near it, not only on its hairline.
  assert.equal(find(w, cls("xwire-hit")).length, 1);
  bad.attrs.onclick(stop);
  assert.deepEqual(host.status()[0].faults, ["constellation.wires msgs press: broke"]);
});

test("wires: fn must be a function; a fn that throws is a fault and draws no wire of its own", async () => {
  const errors = [];
  const {host} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => {
      try { hage.constellation.wires("bad", []); } catch (e) { errors.push(e.message); }
      hage.constellation.wires("msgs", () => { throw new Error("no store"); });
    }),
    "/ext/b/page.js": mod((hage) => { hage.constellation.wires("w", () => [{from: "s_1", to: "s_2"}]); }),
  }});
  await host.boot();
  assert.deepEqual(errors, ["constellation.wires bad: fn is not a function"]);
  const ws = find(host.wires(drawn(BOXES), {sc: 1}), cls("xwire"));
  assert.deepEqual(ws.map((w) => w.dataset.ext), ["b"]);
  assert.deepEqual(host.status()[0].faults, ["constellation.wires msgs: no store"]);
});

test("a drag moves the ends of the wires on the nodes it carries, and only those", async () => {
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", () => [{from: "s_1", to: "s_2", count: 2}]);
  })}});
  await host.boot();
  const [w] = find(host.wires(drawn(BOXES), {sc: 1}), cls("xwire"));
  host.moveWires((id) => (id === "s_1" ? [0, 100] : null));
  // s_1 is now at (100, 200): the line leaves its box's right side, a quarter of the way to s_2's centre.
  assert.match(find(w, cls("xwire-path"))[0].attrs.d, /^M200 175 Q/);
  assert.equal(find(w, cls("xwire-bead"))[0].textContent, "2");
  host.moveWires(() => null);
  assert.match(find(w, cls("xwire-path"))[0].attrs.d, /^M200 100 Q/);
});

test("level 86: a view's ctx.wires draws the registered wires on the view's own node boxes", async () => {
  let ctx = null;
  const pressed = [];
  const {host} = page({rows: [row("a"), row("v")], modules: {
    "/ext/a/page.js": mod((hage) => {
      hage.constellation.wires("msgs", () => [{from: "s_1", to: "s_2", tone: "info", count: 4, press: (el) => pressed.push(el.dataset.to)}]);
    }),
    "/ext/v/page.js": mod((hage) => {
      hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
    }),
  }});
  await host.boot();
  host.view("v.v");
  const [w] = find(ctx.wires(drawn(BOXES)), cls("xwire"));
  assert.ok(cls("tone-info")(w) && cls("xpress")(w));
  assert.match(find(w, cls("xwire-path"))[0].attrs.d, /^M200 100 Q.* 400 100$/);
  assert.equal(find(w, cls("xwire-bead"))[0].textContent, "4");
  w.attrs.onclick({stopPropagation() {}, preventDefault() {}});
  assert.deepEqual(pressed, ["s_2"]);
  // A wire with an end the view did not draw is not drawn; with none left there is no group.
  assert.equal(ctx.wires(drawn({s_1: BOXES.s_1})), null);
});

test("a view's wires do not take the Constellation's: a drag still moves the Constellation's wires", async () => {
  let ctx = null;
  const {host} = page({rows: [row("a"), row("v")], modules: {
    "/ext/a/page.js": mod((hage) => { hage.constellation.wires("msgs", () => [{from: "s_1", to: "s_2"}]); }),
    "/ext/v/page.js": mod((hage) => { hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }}); }),
  }});
  await host.boot();
  const [w] = find(host.wires(drawn(BOXES), {sc: 1}), cls("xwire"));
  host.view("v.v");
  const [mine] = find(ctx.wires(drawn(BOXES)), cls("xwire"));
  const before = find(mine, cls("xwire-path"))[0].attrs.d;
  host.moveWires((id) => (id === "s_1" ? [0, 100] : null));
  assert.match(find(w, cls("xwire-path"))[0].attrs.d, /^M200 175 Q/);
  assert.equal(find(mine, cls("xwire-path"))[0].attrs.d, before);
});

// An element of the page at a place on the screen, as a popover's anchor.
const anchorAt = (r) => Object.assign(h("g", {}), {isConnected: true,
  getBoundingClientRect: () => ({...r, right: r.left + r.width, bottom: r.top + r.height})});

test("a popover opens on the body under its anchor, with its args, and is not modal", async () => {
  let handle;
  const seen = [];
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "card", kind: "popover", mount: (el, ctx) => {
      seen.push([ctx.args.n, ctx.args.anchor.tag]);
      el.append(ctx.html("p", {text: "2 messages"}));
    }});
  })}});
  await host.boot();
  handle.open({anchor: anchorAt({left: 100, top: 50, width: 20, height: 14}), n: 1});
  assert.equal(handle.isOpen(), true);
  assert.deepEqual(seen, [[1, "g"]]);
  const pop = body.kids[0];
  assert.ok(cls("xlayer-popover")(pop) && cls("ext-a")(find(pop, cls("xmount"))[0]));
  assert.equal(pop.attrs.role, "dialog");
  assert.equal(pop.attrs["aria-modal"], undefined);
  assert.deepEqual([pop.style.left, pop.style.top], ["100px", "70px"]);
  assert.equal(pop.textContent, "2 messages");
  handle.close();
  assert.equal(body.kids.length, 0);
});

test("a popover with no room under or right of its anchor opens above it or to the left", async () => {
  let handle;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "card", kind: "popover", mount: () => {}});
  })}});
  await host.boot();
  host.deps.viewport = () => ({w: 400, h: 300});
  const append = body.append;
  body.append = (...ks) => { for (const k of ks) Object.assign(k, {offsetWidth: 200, offsetHeight: 100}); append(...ks); };
  handle.open({anchor: anchorAt({left: 300, top: 250, width: 20, height: 14})});
  // Not past the right edge (8 px in), and above the anchor.
  assert.deepEqual([body.kids[0].style.left, body.kids[0].style.top], ["192px", "144px"]);
});

test("a popover needs an anchor element", async () => {
  let handle;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "card", kind: "popover", mount: () => {}});
  })}});
  await host.boot();
  assert.throws(() => handle.open({n: 1}), /popover card: open needs \{anchor\}, an element of the page/);
});

test("one popover at a time; a press outside it closes it, a press in it does not", async () => {
  let one, two;
  const disposed = [];
  const {host, body} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => { one = hage.layer({key: "p", kind: "popover", mount: (el, ctx) => {
      el.append(ctx.html("button", {text: "reply"}));
      return {dispose: () => disposed.push("a")};
    }}); }),
    "/ext/b/page.js": mod((hage) => { two = hage.layer({key: "p", kind: "popover", mount: () => ({dispose: () => disposed.push("b")})}); }),
  }});
  await host.boot();
  const anchor = anchorAt({left: 0, top: 0, width: 10, height: 10});
  one.open({anchor});
  two.open({anchor});
  assert.deepEqual(disposed, ["a"]);
  assert.equal(body.kids.length, 1);
  one.open({anchor});
  const inside = find(body.kids[0], (n) => n.tag === "button")[0];
  host.pressed({target: inside});
  assert.equal(one.isOpen(), true);
  host.pressed({target: h("div", {})});
  assert.equal(one.isOpen(), false);
  assert.equal(body.kids.length, 0);
  assert.deepEqual(disposed, ["a", "b", "a"]);
});

test("a press on the open popover's own anchor leaves it as it is, also when the draw built the anchor again", async () => {
  let card;
  const mounts = [];
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    card = hage.layer({key: "p", kind: "popover", mount: (el, ctx) => { mounts.push(ctx.args.n); }});
  })}});
  await host.boot();
  // A wire as the draw makes it: an element with a bead in it, made again at each draw.
  const wire = (to) => {
    const g = Object.assign(h("g", {dataset: {ext: "a", key: "msgs", from: "s_1", to}}, h("circle", {})),
      {isConnected: true, getBoundingClientRect: () => ({left: 0, top: 0, right: 10, bottom: 10, width: 10, height: 10})});
    return g;
  };
  card.open({anchor: wire("s_2"), n: 1});
  const place = [body.kids[0].style.left, body.kids[0].style.top];
  const again = wire("s_2");
  const bead = again.kids[0];
  host.pressed({target: bead});
  card.open({anchor: again, n: 2});
  assert.equal(card.isOpen(), true);
  assert.deepEqual(mounts, [1]);
  assert.deepEqual([body.kids.length, body.kids[0].style.left, body.kids[0].style.top], [1, ...place]);
  // Another wire is not its anchor: the press closes it, and its own press opens a new card.
  host.pressed({target: wire("s_3").kids[0]});
  assert.equal(card.isOpen(), false);
  // An anchor with no data-ext and data-key is its anchor only as the same element.
  const plain = anchorAt({left: 0, top: 0, width: 10, height: 10});
  card.open({anchor: plain, n: 3});
  host.pressed({target: plain});
  assert.equal(card.isOpen(), true);
  host.pressed({target: anchorAt({left: 0, top: 0, width: 10, height: 10})});
  assert.equal(card.isOpen(), false);
});

test("Escape goes to the popover first, then to the modal under it", async () => {
  let modal, pop, clearable = 1;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    modal = hage.layer({key: "m", kind: "modal", mount: () => {}});
    pop = hage.layer({key: "p", kind: "popover", mount: () => ({escape: () => (clearable ? (clearable--, true) : false)})});
  })}});
  await host.boot();
  modal.open();
  pop.open({anchor: anchorAt({left: 0, top: 0, width: 10, height: 10})});
  assert.equal(host.escape(key("Escape")), true);
  assert.deepEqual([pop.isOpen(), modal.isOpen()], [true, true]);
  assert.equal(host.escape(key("Escape")), true);
  assert.deepEqual([pop.isOpen(), modal.isOpen()], [false, true]);
  assert.equal(host.escape(key("Escape")), true);
  assert.equal(modal.isOpen(), false);
});

test("the draw updates an open popover and does not move it; a page-half change closes it", async () => {
  let handle;
  const seen = [];
  const {host, body, send} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "p", kind: "popover", mount: () => ({update: (ctx) => seen.push(ctx.args.n)})});
  })}});
  await host.boot();
  handle.open({anchor: anchorAt({left: 10, top: 10, width: 10, height: 10}), n: 7});
  const place = [body.kids[0].style.left, body.kids[0].style.top];
  host.sweep();
  assert.deepEqual(seen, [7]);
  assert.deepEqual([body.kids[0].style.left, body.kids[0].style.top], place);
  await send("extensions.changed", {pageChanged: true, startedBy: "tab-9"});
  assert.equal(handle.isOpen(), false);
});

test("when the owner goes off, its wires go before the page reloads", async () => {
  const rows = [row("a")];
  const {host, send} = page({rows, modules: {"/ext/a/page.js": mod((hage) => {
    hage.constellation.wires("msgs", () => [{from: "s_1", to: "s_2"}]);
  })}});
  await host.boot();
  assert.ok(host.wires(drawn(BOXES), {sc: 1}));
  rows[0].status = "off";
  await send("extensions.changed", {pageChanged: true, startedBy: "tab-9"});
  assert.equal(host.wires(drawn(BOXES), {sc: 1}), null);
});

// ---------------------------------------------------------------- the followed popover, level 25

// An anchor the draw makes again: `at` is where the current one is; null when it is not drawn.
function movingAnchor(r) {
  const box = {...r};
  let now = null;
  const make = () => Object.assign(h("g", {}), {isConnected: true,
    getBoundingClientRect: () => ({...box, right: box.left + box.width, bottom: box.top + box.height})});
  return {get: () => now, draw: () => { now = make(); return now; }, gone: () => { now = null; }, box};
}

async function popoverPage() {
  let handle;
  const seen = [];
  const p = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "list", kind: "popover", mount: (el, ctx) => {
      seen.push(["mount", ctx.args]);
      return {update: (c) => seen.push(["update", c.args]), dispose: () => seen.push(["dispose"])};
    }});
  })}});
  await p.host.boot();
  return {...p, seen, handle: () => handle};
}

test("a popover with {anchor} as a function opens under the anchor and follows it after each draw", async () => {
  const {host, body, seen, handle} = await popoverPage();
  const a = movingAnchor({left: 100, top: 50, width: 20, height: 14});
  a.draw();
  handle().open({sid: "s_1"}, {anchor: a.get});
  assert.deepEqual(seen, [["mount", {sid: "s_1"}]]);
  const pop = body.kids[0];
  assert.deepEqual([pop.style.left, pop.style.top], ["100px", "70px"]);
  // The draw built the anchor again at another place: the popover goes with it.
  a.box.top = 150;
  a.draw();
  host.sweep();
  assert.deepEqual([pop.style.left, pop.style.top], ["100px", "170px"]);
  assert.deepEqual(seen.at(-1), ["update", {sid: "s_1"}]);
  // A scroll or a resize moves it too.
  a.box.left = 40;
  host.follow();
  assert.equal(pop.style.left, "40px");
});

test("a followed popover goes over its anchor when there is no space below it", async () => {
  const {host, body, handle} = await popoverPage();
  host.deps.viewport = () => ({w: 800, h: 300});
  const append = body.append;
  body.append = (...ks) => { for (const k of ks) Object.assign(k, {offsetWidth: 200, offsetHeight: 100}); append(...ks); };
  const a = movingAnchor({left: 100, top: 250, width: 20, height: 14});
  a.draw();
  handle().open({}, {anchor: a.get});
  assert.equal(body.kids[0].style.top, "144px");
});

test("a followed popover closes when its anchor is gone or not in the page", async () => {
  const {host, body, seen, handle} = await popoverPage();
  const a = movingAnchor({left: 0, top: 0, width: 10, height: 10});
  a.draw();
  handle().open({}, {anchor: a.get});
  a.gone();
  host.sweep();
  assert.equal(handle().isOpen(), false);
  assert.equal(body.kids.length, 0);
  assert.deepEqual(seen.at(-1), ["dispose"]);
  a.draw().isConnected = false;
  handle().open({}, {anchor: a.get});
  assert.equal(handle().isOpen(), false);
});

test("a press on the followed anchor leaves the popover; a press outside closes it and draws again", async () => {
  const {host, did, handle} = await popoverPage();
  const a = movingAnchor({left: 0, top: 0, width: 10, height: 10});
  a.draw();
  handle().open({}, {anchor: a.get});
  const again = a.draw();
  again.append(h("circle", {}));
  host.pressed({target: again.kids[0]});
  assert.equal(handle().isOpen(), true);
  const before = did.redraws;
  host.pressed({target: h("div", {})});
  assert.equal(handle().isOpen(), false);
  // The anchor's own drawing may say the list is open: the page draws again.
  assert.equal(did.redraws, before + 1);
});

test("the host grows the popover from its anchor on open and shrinks it back at close", async () => {
  const {host, body, handle} = await popoverPage();
  const targets = [];
  host.deps.spring = restingSpring(targets);
  const a = movingAnchor({left: 100, top: 50, width: 20, height: 14});
  a.draw();
  handle().open({}, {anchor: a.get});
  const pop = body.kids[0];
  assert.deepEqual([pop.style.opacity, pop.style.transform], ["1", ""]);
  assert.equal(pop.style.transformOrigin, "10px 0px");
  handle().close();
  assert.deepEqual(targets.map(([v]) => v), [1, 0]);
  assert.equal(pop.style.opacity, "0");
  assert.equal(body.kids.length, 0);
});

test("a session form carries its skill uses, frozen, with the daemon's names for them", () => {
  const facts = ExtHost.sessionFacts({skills: [{name: "mk:tdd", short: "tdd", origin: "human", at: 5, turn: "t1",
    subagentId: "a1", subagentLabel: "Reviewer", extra: 1}]});
  assert.deepEqual(facts.skills, [{name: "mk:tdd", short: "tdd", origin: "human", at: 5, turn: "t1", subagentId: "a1", subagentLabel: "Reviewer"}]);
  assert.ok(Object.isFrozen(facts.skills) && Object.isFrozen(facts.skills[0]));
});

// ---------------------------------------------------------------- the side column and go to a session, level 47

test("a side column mounts once on the body at boot, sets the page's room for it, and updates after each draw", async () => {
  const widths = [], seen = [];
  let give;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.side({key: "rail", mount: (el, ctx) => {
      give = ctx.width;
      el.append(ctx.html("p", {text: `${ctx.sessions().length} sessions`}));
      return {update: (c) => seen.push(c.sessions().length)};
    }});
  })}});
  host.deps.side = (px) => widths.push(px);
  await host.boot();
  const side = body.kids.find(cls("xside"));
  assert.ok(side && cls("ext-a")(side.kids[0]));
  assert.equal(side.attrs.role, "complementary");
  assert.equal(side.textContent, "2 sessions");
  give(320);
  give(-5);
  assert.deepEqual(widths, [320, 0]);
  host.sweep();
  host.sweep();
  assert.deepEqual(seen, [2, 2]);
});

test("a side column's ctx gives reserved(): the room core keeps beside it, read again at each update (level 138)", async () => {
  const seen = [];
  let room = 916;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.side({key: "rail", mount: (el, ctx) => {
      seen.push(ctx.reserved());
      return {update: (c) => seen.push(c.reserved())};
    }});
  })}});
  host.deps.side = () => {};
  host.deps.core.sideRoom = () => room;
  await host.boot();
  room = 524;
  host.sweep();
  assert.deepEqual(seen, [916, 524]);
  assert.equal(ExtHost.API_LEVEL, 146);
});

test("only one side column: a second extension's is a fault, and a mount that throws gives no room", async () => {
  const widths = [];
  const {host, body} = page({rows: [row("a"), row("b")], modules: {
    "/ext/a/page.js": mod((hage) => { hage.side({key: "x", mount: () => { throw new Error("boom"); }}); }),
    "/ext/b/page.js": mod((hage) => { hage.side({key: "y", mount: () => ({})}); }),
  }});
  host.deps.side = (px) => widths.push(px);
  await host.boot();
  assert.deepEqual(host.status().map((e) => e.faults), [["side x mount: boom"], ["side y: one side column only; a has it"]]);
  assert.equal(body.kids.filter(cls("xside")).length, 0);
  assert.deepEqual(widths, [0]);
});

test("hage.panel.go brings a session's node into view and opens its panel at a tab, through core", async () => {
  let go;
  const {host, did} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { go = hage.panel.go; })}});
  host.deps.core.go = async (sid, opts) => { did.went = [sid, opts]; return "centred"; };
  await host.boot();
  const from = h("li", {});
  assert.equal(await go("s_1", {tab: "conversation", from}), "centred");
  assert.deepEqual(did.went, ["s_1", {tab: "conversation", from, focus: true, panel: true}]);
  assert.equal(await go("s_2"), "centred");
  assert.deepEqual(did.went, ["s_2", {tab: null, from: null, focus: true, panel: true}]);
  await go("s_1", {tab: "conversation", focus: false});
  assert.deepEqual(did.went, ["s_1", {tab: "conversation", from: null, focus: false, panel: true}]);
  // Level 80: `panel: false` centres the node and leaves the panel as it is.
  await go("s_1", {panel: false});
  assert.deepEqual(did.went, ["s_1", {tab: null, from: null, focus: true, panel: false}]);
});

test("a sessions.changed hint reaches the page's hook, and no extension's handler", async () => {
  const heard = [];
  const {host, did, send} = page({rows: [row("x")], modules: {"/ext/x/page.js": mod((hage) => {
    hage.core.on("session.forgotten", (d) => heard.push(d));
  })}});
  await host.boot();
  await send("extensions.ready");
  await send("sessions.changed", {ids: ["s_9"], all: false});
  assert.deepEqual(did.hints, [{ids: ["s_9"], all: false}]);
  assert.deepEqual(heard, []);
});

test("each connection of the event stream tells the page, so it reads the rows whose hints the gap lost", async () => {
  const {host, did, send} = page({rows: [row("x")]});
  await host.boot();
  await send("extensions.ready");
  await send("extensions.ready");
  assert.equal(did.ready, 2);
});

test("ctx.session(id) answers a row the core's list lacks from core.session, and sessions() still has the rest", async () => {
  let ctx = null;
  const asked = [];
  const sessionOf = (sid) => { asked.push(sid); return sid === "s_1" ? {id: "s_1", line: "fix tests"} : null; };
  const {host} = page({rows: [row("view")], sessionOf, modules: {"/ext/view/page.js": mod((hage) => {
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  host.view("view.v");
  assert.equal(ctx.session("s_9"), null);
  assert.equal(ctx.session("s_1").line, "fix tests");
  assert.deepEqual(asked, ["s_9", "s_1"]);
});

test("a dismissed core notice stays hidden while its fingerprint holds", () => {
  const notice = {kind: "notice", key: "update", fingerprint: "0.3.0", dismissible: true, text: "hage 0.3.0 is available"};
  assert.equal(ExtHost.needsList([notice], {update: "0.3.0"}).length, 0);
  assert.equal(ExtHost.needsList([notice], {update: "0.2.0"}).length, 1);
  assert.equal(ExtHost.needsList([notice], {}).length, 1);
});

// ---------------------------------------------------------------- level 108: motion, toasts, view escape

// The core spring's calls, with no frames of its own: a test moves it with `frame` or `settle`.
function handSpring() {
  const calls = [];
  const spring = {calls,
    make: (value, onFrame) => { spring.last = {value, target: value, onFrame, onRest: null}; return spring.last; },
    to: (sp, target, opts) => { calls.push(["to", target, opts.damping, opts.response]); sp.target = target; sp.onRest = opts.onRest; },
    set: (sp, value) => { calls.push(["set", value]); sp.value = sp.target = value; sp.onRest = null; sp.onFrame(value); },
    frame: (v) => { spring.last.value = v; spring.last.onFrame(v); },
    settle: () => {
      const sp = spring.last, done = sp.onRest;
      sp.value = sp.target; sp.onRest = null; sp.onFrame(sp.value); done?.();
    }};
  return spring;
}

test("hage.motion.spring: onFrame gets each frame, to takes damping and response, set jumps and cancels, stop keeps the value", async () => {
  let me;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  const spring = handSpring();
  host.deps.spring = spring;
  host.deps.reduced = () => false;
  const frames = [];
  assert.throws(() => me.motion.spring(null), /onFrame is not a function/);
  const sp = me.motion.spring((v) => frames.push(v), {value: 2});
  assert.equal(sp.value, 2);
  let rests = 0;
  sp.to(5, {damping: 0.5, response: 0.3, onRest: () => rests++});
  assert.deepEqual(spring.calls, [["to", 5, 0.5, 0.3]]);
  spring.frame(3);
  assert.equal(sp.value, 3);
  spring.settle();
  assert.equal(rests, 1);
  sp.to(1);
  sp.set(9);
  sp.to(0, {onRest: () => rests++});
  spring.frame(4);
  sp.stop();
  assert.equal(sp.value, 4);
  assert.deepEqual(spring.calls.slice(-1), [["set", 4]]);
  assert.deepEqual(frames, [3, 5, 9, 4, 4]);
  assert.equal(rests, 1);
});

test("hage.motion under reduced motion: to settles at once and onRest runs; reduced() says so", async () => {
  const Spring = require("../../src/hage/web/static/spring.js");
  let me;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  host.deps.spring = Spring;
  host.deps.reduced = () => Spring.reduced.matches;
  Spring.reduced.matches = true;
  try {
    const seen = [];
    let rested = 0;
    const sp = me.motion.spring((v) => seen.push(v), {value: 1});
    sp.to(4, {onRest: () => rested++});
    assert.deepEqual([sp.value, seen, rested], [4, [4], 1]);
    assert.equal(me.motion.reduced(), true);
  } finally {
    Spring.reduced.matches = false;
  }
  assert.equal(me.motion.reduced(), false);
});

test("a motion's onFrame that throws is the extension's fault, and the spring goes on", async () => {
  let me;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  host.deps.spring = handSpring();
  host.deps.reduced = () => false;
  const sp = me.motion.spring(() => { throw new Error("no frame"); });
  sp.set(1);
  assert.equal(sp.value, 1);
  assert.deepEqual(host.status()[0].faults, ["motion onFrame: no frame"]);
});

test("a modal opened from an element grows from it on a spring, shrinks back at close, then goes and is disposed", async () => {
  let handle, disposed = 0;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: () => ({dispose: () => { disposed++; }})});
  })}});
  await host.boot();
  const spring = handSpring();
  host.deps.spring = spring;
  host.deps.reduced = () => false;
  host.deps.html = (tag, props, ...kids) => Object.assign(h(tag, props, ...kids),
    {getBoundingClientRect: () => ({left: 0, top: 0, width: 400, height: 200})});
  const from = anchorAt({left: 100, top: 50, width: 40, height: 20});
  handle.open({}, {from});
  const layer = body.kids[0], box = find(layer, (n) => n.attrs.role === "dialog")[0];
  assert.equal(box.style.transformOrigin, "0 0");
  assert.equal(box.style.transform, "translate(100px, 50px) scale(0.1, 0.1)");
  assert.equal(layer.style.background, "color-mix(in srgb, var(--scrim) 0%, transparent)");
  spring.frame(0.5);
  assert.equal(box.style.transform, "translate(50px, 25px) scale(0.55, 0.55)");
  assert.equal(layer.style.background, "color-mix(in srgb, var(--scrim) 50%, transparent)");
  spring.settle();
  assert.deepEqual([box.style.transform, layer.style.background], ["", ""]);
  handle.close();
  assert.equal(handle.isOpen(), false);
  assert.equal(body.kids.length, 1);
  assert.equal(layer.style.pointerEvents, "none");
  assert.equal(disposed, 0);
  spring.frame(0.5);
  assert.equal(box.style.transform, "translate(50px, 25px) scale(0.55, 0.55)");
  spring.settle();
  assert.equal(box.style.transform, "translate(100px, 50px) scale(0.1, 0.1)");
  assert.equal(body.kids.length, 0);
  assert.equal(disposed, 1);
});

test("a modal with no element, a missing one, or reduced motion opens and closes at once", async () => {
  let handle, disposed = 0;
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: () => ({dispose: () => { disposed++; }})});
  })}});
  await host.boot();
  const spring = handSpring();
  host.deps.spring = spring;
  host.deps.reduced = () => false;
  host.deps.html = (tag, props, ...kids) => Object.assign(h(tag, props, ...kids),
    {getBoundingClientRect: () => ({left: 0, top: 0, width: 400, height: 200})});
  const r = {left: 100, top: 50, width: 40, height: 20};
  handle.open({});
  handle.close();
  handle.open({}, {from: Object.assign(anchorAt(r), {isConnected: false})});
  handle.close();
  host.deps.reduced = () => true;
  handle.open({}, {from: anchorAt(r)});
  assert.equal(body.kids.length, 1);
  handle.close();
  assert.equal(body.kids.length, 0);
  assert.equal(disposed, 3);
  assert.deepEqual(spring.calls, []);
  assert.throws(() => handle.open({}, {from: {}}), /needs \{from\} to be an element of the page/);
});

test("an open that replaces a modal is instant: the replaced one is disposed at once, and the new one does not grow", async () => {
  let handle;
  const disposed = [];
  const {host, body} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    handle = hage.layer({key: "w", kind: "modal", mount: (el, ctx) => ({dispose: () => disposed.push(ctx.args.n)})});
  })}});
  await host.boot();
  const spring = handSpring();
  host.deps.spring = spring;
  host.deps.reduced = () => false;
  host.deps.html = (tag, props, ...kids) => Object.assign(h(tag, props, ...kids),
    {getBoundingClientRect: () => ({left: 0, top: 0, width: 400, height: 200})});
  const from = anchorAt({left: 100, top: 50, width: 40, height: 20});
  handle.open({n: 1}, {from});
  handle.open({n: 2}, {from});
  assert.deepEqual(disposed, [1]);
  assert.equal(body.kids.length, 1);
  assert.equal(find(body.kids[0], (n) => n.attrs.role === "dialog")[0].style.transform, undefined);
  assert.deepEqual(spring.calls.at(-1), ["set", 0]);
});

test("a shown view's escape gets Escape when no layer is open: true consumes the key; false, absent or a throw leaves it to core", async () => {
  let clearable = 1, throws = false;
  const {host} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.view({key: "v", title: "V", mount: () => ({escape: () => {
      if (throws) throw new Error("bad");
      return clearable ? (clearable--, true) : false;
    }})});
    hage.view({key: "plain", title: "Plain", mount: () => ({})});
  })}});
  await host.boot();
  const el = host.view("a.v");
  assert.equal(host.escape(key("Escape")), false);
  el.isConnected = true;
  const first = key("Escape");
  assert.equal(host.escape(first), true);
  assert.equal(first.stopped, true);
  const second = key("Escape");
  assert.equal(host.escape(second), false);
  assert.equal(second.stopped, undefined);
  assert.equal(host.escape(key("k")), false);
  clearable = 1;
  throws = true;
  const third = key("Escape");
  assert.equal(host.escape(third), false);
  assert.equal(third.stopped, undefined);
  assert.deepEqual(host.status()[0].faults, ["view v escape: bad"]);
  host.view("a.plain").isConnected = true;
  assert.equal(host.escape(key("Escape")), false);
  assert.equal(host.view("a.missing"), null);
  assert.equal(host.escape(key("Escape")), false);
});

test("hage.toast: a status line on body, at most three, the oldest first; 6 s, or 9 s with undo or an error; undo runs and removes it", async () => {
  let me;
  const {host, body, did} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  const timers = [];
  host.deps.later = (fn, ms) => timers.push([fn, ms]);
  const texts = () => find(body.kids[0], cls("xtoast")).map((t) => t.textContent);
  me.toast({text: "one"});
  me.toast({text: "two", kind: "done"});
  me.toast({text: "three", kind: "bogus"});
  assert.deepEqual(texts(), ["one", "two", "three"]);
  me.toast({text: "four", kind: "error"});
  assert.deepEqual(texts(), ["two", "three", "four"]);
  const [two, three, four] = find(body.kids[0], cls("xtoast"));
  assert.deepEqual([two.attrs.class, three.attrs.class, four.attrs.class], ["xtoast kind-done", "xtoast kind-status", "xtoast kind-error"]);
  assert.deepEqual([two.attrs.role, four.attrs.role], ["status", "alert"]);
  assert.deepEqual(timers.map(([, ms]) => ms), [6000, 6000, 6000, 9000]);
  assert.deepEqual(host.notices(), []);
  timers[1][0]();
  assert.deepEqual(texts(), ["three", "four"]);
  let undone = 0;
  me.toast({text: "moved", undo: {label: "Undo", run: () => undone++}});
  assert.deepEqual(timers.at(-1)[1], 9000);
  const button = find(body.kids[0], (n) => n.tag === "button")[0];
  assert.equal(button.text, "Undo");
  button.attrs.onclick();
  assert.equal(undone, 1);
  assert.deepEqual(texts(), ["three", "four"]);
  assert.equal(did.warnings.length, 0);
});

test("open with {turn} opens the panel on Activity and holds the turn focus while that session is picked", async () => {
  let ctx = null;
  const {host, did} = page({rows: [row("a")], modules: {"/ext/a/page.js": mod((hage) => {
    hage.view({key: "v", title: "V", mount: (el, c) => { ctx = c; }});
  })}});
  await host.boot();
  let picked = null;
  host.deps.core.picked = () => picked;
  host.view("a.v");
  ctx.open("s_1", null, {turn: "s_1:120"});
  assert.deepEqual([did.opened, did.openedWith], ["s_1", {tab: "activity"}]);
  picked = "s_1";
  assert.equal(host.focus("s_1").turn, "s_1:120");
  assert.equal(host.focus("s_1").subagent, null);
});

test("hage.panel.open with {turn} opens the session's panel on Activity at that turn", async () => {
  let me = null;
  const {host, did} = page({rows: [row("msg")], modules: {"/ext/msg/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  me.panel.open("s_2", {turn: "s_2:64"});
  assert.deepEqual([did.opened, did.openedWith], ["s_2", {tab: "activity"}]);
});

// ---------------------------------------------------------------- level 118: hage.pickSession

test("level 118: hage.pickSession opens the picker over the open modal; the modal keeps its state and the pick gives the session back", async () => {
  const SESSION = {id: "s_9", name: "nightly", drives: true, resumable: false, notResumableReason: null};
  let form, me, pickCtx;
  const disposed = [];
  const {host, body} = page({rows: [row("form"), row("search")], modules: {
    "/ext/form/page.js": mod((hage) => {
      me = hage;
      form = hage.layer({key: "form", kind: "modal", mount: () => ({dispose: () => disposed.push("form")})});
    }),
    "/ext/search/page.js": mod((hage) => {
      hage.sessionPicker({key: "palette", mount: (el, ctx) => { pickCtx = ctx; return {dispose: () => disposed.push("pick")}; }});
    }),
  }});
  await host.boot();
  form.open();
  const picked = me.pickSession({title: "Pick a session"});
  assert.ok(me.apiLevel >= 118);
  assert.equal(body.kids.length, 2);
  const formLayer = body.kids[0];
  assert.equal(formLayer.style.display, "none");
  assert.equal(pickCtx.args.title, "Pick a session");
  pickCtx.args.done(SESSION);
  pickCtx.close();
  assert.equal(await picked, SESSION);
  assert.deepEqual(disposed, ["pick"]);
  assert.equal(body.kids.length, 1);
  assert.equal(formLayer.style.display, "");
  assert.equal(form.isOpen(), true);
});

test("level 118: a picker closed with no pick resolves null, and the modal under it stays open", async () => {
  let form, me, pickCtx;
  const disposed = [];
  const {host} = page({rows: [row("form"), row("search")], modules: {
    "/ext/form/page.js": mod((hage) => {
      me = hage;
      form = hage.layer({key: "form", kind: "modal", mount: () => ({dispose: () => disposed.push("form")})});
    }),
    "/ext/search/page.js": mod((hage) => {
      hage.sessionPicker({key: "palette", mount: (el, ctx) => { pickCtx = ctx; return {}; }});
    }),
  }});
  await host.boot();
  form.open();
  const picked = me.pickSession({title: "Pick"});
  pickCtx.close();
  assert.equal(await picked, null);
  assert.equal(form.isOpen(), true);
  assert.deepEqual(disposed, []);
});

test("level 118: a modal that does not stack ends the picker (null) and the modal under it", async () => {
  let form, other, me, pickCtx;
  const disposed = [];
  const {host, body} = page({rows: [row("form"), row("other"), row("search")], modules: {
    "/ext/form/page.js": mod((hage) => {
      me = hage;
      form = hage.layer({key: "form", kind: "modal", mount: () => ({dispose: () => disposed.push("form")})});
    }),
    "/ext/other/page.js": mod((hage) => {
      other = hage.layer({key: "other", kind: "modal", mount: () => ({})});
    }),
    "/ext/search/page.js": mod((hage) => {
      hage.sessionPicker({key: "palette", mount: (el, ctx) => { pickCtx = ctx; return {dispose: () => disposed.push("pick")}; }});
    }),
  }});
  await host.boot();
  form.open();
  const picked = me.pickSession({title: "Pick"});
  other.open();
  assert.equal(await picked, null);
  assert.deepEqual(disposed, ["pick", "form"]);
  assert.equal(body.kids.length, 1);
  assert.equal(other.isOpen(), true);
});

test("level 118: with no picker, hage.pickSession shows core's list: the sessions that can take a prompt, the rest behind Show all, and a refusal names the reason", async () => {
  const sessions = [
    {id: "s_1", name: "driven one", drives: true, resumable: false, notResumableReason: null},
    {id: "s_2", name: "dead one", drives: false, resumable: false, notResumableReason: "has nothing to resume: claude saved no conversation"},
  ];
  let me;
  const {host, body} = page({sessions, rows: [row("form")], modules: {"/ext/form/page.js": mod((hage) => { me = hage; })}});
  await host.boot();
  const picked = me.pickSession({title: "Pick a session"});
  assert.equal(body.kids.length, 1);
  const layer = body.kids[0];
  const rowIds = () => find(layer, cls("xpick-row")).map((r) => r.dataset.id);
  assert.deepEqual(rowIds(), ["s_1"]);
  find(layer, cls("xpick-all"))[0].attrs.onclick();
  assert.deepEqual(rowIds(), ["s_1", "s_2"]);
  find(layer, cls("xpick-row"))[1].attrs.onclick();
  assert.match(layer.textContent, /transcript gone/);
  assert.equal(body.kids.length, 1);
  find(layer, cls("xpick-row"))[0].attrs.onclick();
  assert.equal(await picked, sessions[0]);
  assert.equal(body.kids.length, 0);
});

test("a row opened on a node the page kept shows this draw's hidden marks", async () => {
  let tag = "old";
  const {host, draw, body} = await cornerNode({regs: {a: (hage) => {
    hage.session.corner("many", {corner: "top-left", order: 0,
      marks: () => names(10).map((m) => (m === "m9" ? {key: m, icon: tag === "old" ? "O" : "N", title: tag} : SEAT(m)))});
  }}});
  const page = {kept: null};
  const query = (root) => (sel) => {
    const want = [...sel.matchAll(/\[data-(\w+)="([^"]*)"\]/g)].map(([, k, v]) => [k, v]);
    const inRow = /\.(xcol|xexp) /.exec(sel)?.[1];
    const pool = inRow ? find(find(root, cls(inRow))[0], cls("xmark")) : find(root, cls("xcorner"));
    return pool.find((n) => want.every(([k, v]) => n.dataset[k] === v)) ?? null;
  };
  body.querySelector = (sel) => query(page.kept)(sel);
  const poll = (keep) => {
    const [g] = find(liveTree(draw()), cls("xcorner"));
    if (keep === "new") { if (page.kept) liveTree(page.kept, false); page.kept = g; g.querySelector = query(g); } else liveTree(g, false);
    return g;
  };
  const one = poll("new");
  host.sweep();
  tag = "new";          // only a mark past the collapsed seats changes: the page keeps poll 1's node
  poll("keep");
  host.sweep();
  host.hover(marksIn(one, "xcol")[0], true);
  const last = marksIn(rowOf(body, one), "xexp").at(-1);
  const text = JSON.stringify(find(last, () => true).map((n) => n.attrs?.text ?? n.text ?? n.textContent ?? null));
  assert.ok(text.includes("N"), "the open row draws m9 from this draw");
});
