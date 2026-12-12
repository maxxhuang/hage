"use strict";
// The built-in artifact-notes page half on the built-in artifacts page, through the real page host.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const ARTIFACTS = path.join(__dirname, "../../src/hage/extensions/artifacts/page.js");
const MANIFEST = require("../../src/hage/extensions/artifacts/extension.json");
const NOTES = path.join(__dirname, "../../src/hage/extensions/artifact-notes/page.js");
const OFF = "model summaries are off (HAGE_INFERENCE=on turns them on)";

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "",
    classList: {contains: (c) => (node.attrs.class || "").split(" ").includes(c), add: () => {}, toggle: () => {}},
    style: {setProperty: () => {}},
    append: (...ks) => {
      const added = ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
      for (const k of added) if (typeof k === "object") k.parent = node;
      node.kids.push(...added);
    },
    replaceChildren: (...ks) => { node.kids = []; node.append(...ks); },
    remove: () => {},
    focus: () => {},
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

const form = (id) => ({id, agent: "claude", line: `live ${id}`, liveness: "alive", taskId: null});
// Each in its own folder: three in one folder would be a group row.
const art = (id, sessionId, more = {}) => ({id, sessionId, extractor: "artifacts.file", value: `/w${id}/${id}.md`,
  body: null, kind: "file", mediaType: "text/markdown", how: "written", title: null, status: "kept",
  firstAt: 1760000000, lastAt: 1760000000, count: 1, ref: null, gone: false, ...more});
const row = (id, more) => ({id, name: id, status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
  page: {file: "page.js", style: null}, needs: {}, settings: [], public: {}, ...more});

// `notes(method, params)` answers the artifact-notes methods; `share` loads a neutral extension with a Share mark too.
async function page(arts, {notes, share = false} = {}) {
  const calls = [];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["artifacts.list", "artifacts.status", "artifacts.delete", "messages.lookBack"],
    rpc: async (method, params) => {
      if (method === "extensions.list") {
        return {extensions: [row("artifacts", {settings: MANIFEST.settings}), row("artifact-notes", {wants: ["artifacts"]}),
          ...(share ? [row("share", {needs: {artifacts: 1}})] : [])]};
      }
      if (method.startsWith("ext.artifact-notes.")) {
        const name = method.slice("ext.artifact-notes.".length);
        if (name !== "status") calls.push([name, params]);
        return notes(name, params);
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => ({"/ext/artifacts/page.js": () => import(ARTIFACTS),
      "/ext/artifact-notes/page.js": () => import(NOTES),
      "/ext/share/page.js": async () => ({default: (hage) => hage.ext("artifacts").marks("item").add("share", () => ({text: "Share", press: () => {}}))})})[url]?.() ?? null,
    addStyle: () => {},
    stream: (onLine) => { onLine({event: "extensions.ready"}); return new Promise(() => {}); },
    redraw: () => {}, reload: () => {}, warn: () => {},
    later: (fn, ms) => setTimeout(fn, ms).unref(),
    core: {
      call: async () => ({artifacts: arts, sessions: {}, gaps: []}),
      sessions: () => [form("n_1")], tasks: () => [], setting: () => null, currentPanelTab: () => "activity",
      open: () => {}, agentIcon: () => null,
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {width: (t) => t.length * 5},
    body: () => h("body", {}), focused: () => null,
  });
  await host.boot();
  host.polled();
  await settle();
  const view = host.view("artifacts.list");
  await settle();
  await settle();
  const rowOf = (id) => find(view, (n) => cls("art-row")(n) && n.dataset.id === String(id))[0];
  const acts = (id) => find(find(rowOf(id), cls("art-c-acts"))[0], (n) => n.tag === "button");
  const describe = (id) => acts(id).find((b) => b.textContent === "Describe");
  return {host, calls, rowOf, acts, describe};
}

const on = (m, p) => (m === "status" ? {queued: 0, running: 0, off: null} : {queued: p.ids.length, off: null});
const press = async (b) => { b.attrs.onclick({stopPropagation: () => {}}); await settle(); };

test("Describe is on every row, of any kind and status, with or without a description", async () => {
  const arts = [art(1, "n_1"), art(2, "n_1", {status: "found"}), art(3, "n_1", {status: "dismissed"}),
    art(4, "n_1", {kind: "url", value: "https://e.com/x", mediaType: null}), art(5, "n_1", {description: "A plan."}),
    art(6, "n_1", {gone: true})];
  const {describe} = await page(arts, {notes: on});
  for (const id of [1, 2, 3, 4, 5, 6]) assert.ok(describe(id), `row ${id}`);
  assert.match(describe(1).attrs.title, /^write one sentence about it with the model; again if it has one/);
  assert.match(describe(1).attrs.class, /\btone-info\b/);
});

test("Describe comes after Open, Keep, Dismiss and Delete, and before a mark of an extension that loads later", async () => {
  const {acts} = await page([art(10, "n_1", {status: "found"})], {notes: on, share: true});
  assert.deepEqual(acts(10).map((b) => b.textContent), ["Open", "Show in folder", "Keep", "Dismiss", "Delete", "Describe", "Share"]);
});

test("a press asks artifact-notes to describe that artifact and says it is describing", async () => {
  const {host, calls, describe} = await page([art(20, "n_1")], {notes: on});
  await press(describe(20));
  assert.deepEqual(calls, [["describe", {ids: [20]}]]);
  assert.equal(host.notices().at(-1).text, "artifact-notes: Describing 1 artifact…");
});

test("with the model off the title says why, and a press is a caution notice", async () => {
  const {host, describe} = await page([art(30, "n_1")], {notes: (m) => (m === "status" ? {queued: 0, running: 0, off: OFF} : {queued: 0, off: OFF})});
  assert.match(describe(30).attrs.title, /^cannot run: model summaries are off/);
  await press(describe(30));
  assert.deepEqual([host.notices().at(-1).text, host.notices().at(-1).tone],
    [`artifact-notes: Describe cannot run: ${OFF}`, "caution"]);
});

test("a failed call is a caution notice", async () => {
  const {host, describe} = await page([art(40, "n_1")], {notes: (m) => {
    if (m === "status") return {queued: 0, running: 0, off: null};
    throw new Error("daemon gone");
  }});
  await press(describe(40));
  assert.deepEqual([host.notices().at(-1).text, host.notices().at(-1).tone], ["artifact-notes: describe: daemon gone", "caution"]);
});
