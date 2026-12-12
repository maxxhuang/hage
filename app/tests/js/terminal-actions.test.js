"use strict";
// The built-in terminal-actions page half, through the real page host.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const PAGE = path.join(__dirname, "../../src/hage/extensions/terminal-actions/page.js");

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "",
    classList: {contains: (c) => (node.attrs.class || "").split(" ").includes(c)},
    append: (...ks) => node.kids.push(...ks.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false)),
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
const settle = () => new Promise((r) => setTimeout(r, 0));

const RESUME = {command: "claude --resume a1", warning: null, live: false};
const session = (more = {}) => ExtHost.sessionFacts({drives: false, terminal: null, ...more});
const form = (more) => ({id: "s_1", agent: "claude", name: "fix tests", liveness: "exited", ...session(more)});

async function panel({herdr = true, view = "toad", replies = {}} = {}) {
  const calls = [];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["terminal.focus", "terminal.open", "terminal.watch"],
    rpc: async (method) => {
      if (method === "extensions.list") {
        return {extensions: [{id: "terminal-actions", name: "Terminal actions", status: "loaded", source: "built-in",
          version: 1, oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}}]};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => (url === "/ext/terminal-actions/page.js" ? import(PAGE) : null),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        const r = replies[name];
        if (r instanceof Error) throw r;
        return r;
      },
      sessions: () => [], tasks: () => [], herdr: () => herdr,
      setting: (key) => (key === "terminalView" ? view : null),
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  const draw = (x) => {
    const [section] = host.panelSections(x, "actions");
    return {section, mount: section.kids[1]};
  };
  const buttons = (node) => find(node, (n) => n.tag === "button").map((b) => b.text);
  return {calls, draw, buttons};
}

test("it offers what the session's terminal allows", async () => {
  const {offers} = await import(PAGE);
  assert.equal(offers(form(), true), null);
  assert.equal(offers(form({drives: true}), true), null);
  assert.deepEqual(offers(form({drives: true, terminal: {}}), true), {focus: null, watch: true, resume: null});
  assert.deepEqual(offers(form({terminal: {pane: "w1:p2", resume: null}}), false), {focus: "w1:p2", watch: false, resume: null});
  assert.deepEqual(offers(form({terminal: {resume: RESUME}}), true).resume, {command: RESUME.command, warning: null, open: true});
  assert.equal(offers(form({terminal: {resume: {...RESUME, live: true}}}), true).resume.open, false);
  assert.equal(offers(form({terminal: {resume: RESUME}}), false).resume.open, false);
});

test("the section is at the actions anchor with no heading, and empty when there is nothing to offer", async () => {
  const {draw, buttons} = await panel();
  const none = draw(form());
  assert.equal(none.section.kids[0].tag, "h4");
  assert.equal(none.section.kids[0].text, "");
  assert.deepEqual(none.mount.kids, []);
  const {mount} = draw(form({drives: true, terminal: {pane: "w1:p2", resume: RESUME}}));
  assert.deepEqual(buttons(mount), ["Focus in Herdr", "Watch in Herdr", "Copy command", "Open in Herdr"]);
  assert.ok(find(mount, (n) => n.tag === "code" && n.text === RESUME.command).length);
});

test("with no Herdr on PATH there is no Watch and no Open", async () => {
  const {draw, buttons} = await panel({herdr: false});
  assert.deepEqual(buttons(draw(form({drives: true, terminal: {resume: RESUME}})).mount), ["Copy command"]);
});

test("Watch says which view the Terminal view setting opens", async () => {
  const {draw} = await panel({view: "watch"});
  const [watch] = find(draw(form({drives: true, terminal: {}})).mount, (n) => n.text === "Watch in Herdr");
  assert.match(watch.attrs.title, /^open hage watch/);
});

test("a press calls the terminal route and the button carries the answer", async () => {
  const {draw, calls} = await panel({replies: {"terminal.open": {pane: "w3:p1", raised: true},
    "terminal.focus": {pane: "w1:p2", viewMoves: false, herdrVersion: "0.8.0"}}});
  const x = form({terminal: {pane: "w1:p2", resume: RESUME}});
  let {mount} = draw(x);
  find(mount, (n) => n.text === "Open in Herdr")[0].attrs.onclick();
  assert.equal(find(mount, (n) => n.tag === "button" && n.attrs.disabled).length, 3);
  await settle();
  assert.deepEqual(calls, [["terminal.open", {sessionId: "s_1"}]]);
  const [open] = find(mount, (n) => n.text === "Opened ✓");
  assert.match(open.attrs.class, /ack-done/);
  assert.match(mount.textContent, /the command runs in Herdr pane w3:p1, and its window is in front/);
  find(mount, (n) => n.text === "Focus in Herdr")[0].attrs.onclick();
  await settle();
  ({mount} = draw(x));
  assert.match(find(mount, (n) => n.text === "Herdr too old")[0].attrs.class, /ack-warn/);
  assert.match(mount.textContent, /Herdr 0.8.0 does not move your view/);
});

test("a refused press says why", async () => {
  const {draw} = await panel({replies: {"terminal.watch": Object.assign(new Error("hage does not drive it"), {kind: "no-terminal"})}});
  const {mount} = draw(form({drives: true, terminal: {}}));
  find(mount, (n) => n.text === "Watch in Herdr")[0].attrs.onclick();
  await settle();
  assert.match(find(mount, (n) => n.text === "Failed")[0].attrs.class, /ack-failed/);
  assert.match(mount.textContent, /hage does not drive it/);
});

test("Copy puts the command on the clipboard", async () => {
  const copied = [];
  Object.defineProperty(globalThis, "navigator", {configurable: true,
    value: {clipboard: {writeText: async (t) => { copied.push(t); }}}});
  const {draw} = await panel();
  const {mount} = draw(form({terminal: {resume: RESUME}}));
  find(mount, (n) => n.text === "Copy command")[0].attrs.onclick();
  await settle();
  assert.deepEqual(copied, [RESUME.command]);
  assert.match(mount.textContent, /the command is on the clipboard/);
});
