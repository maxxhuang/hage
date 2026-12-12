"use strict";
// The built-in filing page half (Filing and Describe), through the real page host.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const EXTENSIONS = path.join(__dirname, "../../src/hage/extensions");

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", value: "", blurred: 0,
    blur: () => { node.blurred += 1; },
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
const byText = (node, text) => find(node, (n) => n.text === text)[0];
const settle = () => new Promise((r) => setTimeout(r, 0));

const TASKS = [
  {id: "t_b", name: "Billing", description: null, archived: false},
  {id: "t_a", name: "Auth", description: null, archived: false},
  {id: "t_old", name: "Old work", description: null, archived: true},
];
const form = (more = {}) => ({id: "s_12345678abc", agent: "claude", name: "fix tests", liveness: "exited",
  parentId: null, taskId: null, ...ExtHost.sessionFacts({}), ...more});

const row = (id, name) => ({id, name, status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
  page: {file: "page.js", style: "page.css"}, needs: {}, settings: [], public: {}});

async function panel({sessions = [], replies = {}, also = []} = {}) {
  const calls = [];
  const loaded = [row("filing", "Filing and Describe"), ...also.map((id) => row(id, id))];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: ["session.assign", "session.describe", "task.list", "terminal.focus"],
    rpc: async (method) => {
      if (method === "extensions.list") return {extensions: loaded};
      throw new Error(`unknown ${method}`);
    },
    importModule: (url) => import(path.join(EXTENSIONS, decodeURIComponent(url.split("/")[2]), "page.js")),
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    later: () => {},
    redraw: () => {}, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async (name, params) => {
        calls.push([name, params]);
        const r = replies[name];
        if (r instanceof Error) throw r;
        return r ?? {};
      },
      sessions: () => sessions, tasks: () => TASKS, herdr: () => true, setting: () => null,
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag), text: {},
  });
  await host.boot();
  const draw = (x) => host.panelSections(x, "actions");
  const mount = (x, key) => draw(x).find((s) => s.kids[1].dataset.key === key).kids[1];
  const notices = () => host.notices().map((n) => [n.text, n.tone]);
  return {host, calls, draw, mount, notices};
}

test("Filing and Describe are two sections at the actions anchor, before terminal-actions", async () => {
  const {draw} = await panel({also: ["terminal-actions"]});
  const x = form({terminal: {pane: "w1:p2", resume: null}});
  const sections = draw(x);
  assert.deepEqual(sections.map((s) => s.kids[1].dataset.key), ["filing", "describe", "reach"]);
  assert.ok(sections.every((s) => s.kids[0].text === ""));
});

test("the picker lists the open tasks by name, with the session's archived task, and files the session", async () => {
  const {mount, calls, notices} = await panel();
  const filed = mount(form({taskId: "t_old", taskAssignedBy: "human"}), "filing");
  const select = find(filed, (n) => n.tag === "select")[0];
  assert.deepEqual(find(select, (n) => n.tag === "option").map((o) => [o.attrs.value, o.text, Boolean(o.attrs.selected)]),
    [["", "Unassigned", false], ["t_a", "Auth", false], ["t_b", "Billing", false], ["t_old", "Old work (archived)", true]]);
  const target = {value: "t_b", blur: () => {}};
  select.attrs.onchange({target});
  await settle();
  assert.deepEqual(calls, [["session.assign", {sessionId: "s_12345678abc", task: "t_b"}]]);
  assert.deepEqual(notices(), [["filing: filed under Billing by you", "info"]]);
  target.value = "";
  select.attrs.onchange({target});
  await settle();
  assert.deepEqual(calls[1], ["session.assign", {sessionId: "s_12345678abc", task: null}]);
  assert.equal(notices()[1][0], "filing: taken out by hand — no rule will file it");
});

test("a rule's placement can be kept, and a session kept out by hand can go back to the rules", async () => {
  const {mount, calls, notices} = await panel();
  const byRule = mount(form({taskId: "t_a", taskAssignedBy: "rule"}), "filing");
  assert.equal(byText(byRule, "let rules file this"), undefined);
  byText(byRule, "keep it here").attrs.onclick();
  await settle();
  const out = mount(form({id: "s_2", taskAssignedBy: "human"}), "filing");
  assert.equal(byText(out, "keep it here"), undefined);
  byText(out, "let rules file this").attrs.onclick();
  await settle();
  assert.deepEqual(calls, [["session.assign", {sessionId: "s_12345678abc", task: "t_a"}],
    ["session.assign", {sessionId: "s_2", release: true}]]);
  assert.deepEqual(notices().map(([t]) => t), ["filing: kept under Auth by you", "filing: released to the rules"]);
  assert.equal(byText(mount(form({id: "s_3"}), "filing"), "let rules file this"), undefined);
});

test("a spawned session follows its root's task: no picker, a line that names the root", async () => {
  const root = form({id: "s_aaaaaaaa11", taskId: "t_a", taskAssignedBy: "human"});
  const mid = form({id: "s_bbbbbbbb22", parentId: root.id});
  const kid = form({id: "s_cccccccc33", parentId: mid.id});
  const orphan = form({id: "s_dddddddd44", parentId: "s_forgotten"});
  const {mount} = await panel({sessions: [root, mid, kid, orphan]});
  const filed = mount(kid, "filing");
  assert.equal(find(filed, (n) => n.tag === "select").length, 0);
  assert.equal(filed.textContent, "Task: Auth, its root's. Move the root aaaaaaaa to move this tree.");
  assert.equal(find(mount(orphan, "filing"), (n) => n.tag === "select").length, 1);
});

test("a refused filing says why", async () => {
  const {mount, notices} = await panel({replies: {"session.assign": new Error("no such task")}});
  byText(mount(form({taskId: "t_a", taskAssignedBy: "rule"}), "filing"), "keep it here").attrs.onclick();
  await settle();
  assert.deepEqual(notices(), [["filing: session.assign refused: no such task", "caution"]]);
});

test("Describe opens a box with the description, and Save writes it", async () => {
  const {mount, calls, notices} = await panel();
  const x = form({description: "the login bug"});
  const m = mount(x, "describe");
  assert.equal(byText(mount(form({id: "s_2"}), "describe"), "describe it…").tag, "button");
  byText(m, "edit description").attrs.onclick();
  const box = find(m, (n) => n.tag === "textarea")[0];
  assert.equal(box.value, "the login bug");
  box.attrs.oninput({target: {value: "the logout bug"}});
  mount(x, "describe");
  const again = find(m, (n) => n.tag === "textarea")[0];
  assert.equal(again.value, "the logout bug");
  byText(m, "Save").attrs.onclick();
  await settle();
  assert.deepEqual(calls, [["session.describe", {sessionId: "s_12345678abc", description: "the logout bug"}]]);
  assert.deepEqual(notices(), [["filing: described by you", "info"]]);
  assert.equal(byText(m, "edit description").tag, "button");
  assert.ok(again.blurred);
});

test("Clear removes the description; Cancel and Esc close the box and write nothing", async () => {
  const {mount, calls} = await panel();
  const x = form({description: "the login bug"});
  const m = mount(x, "describe");
  byText(m, "edit description").attrs.onclick();
  assert.equal(byText(m, "Save").attrs.onpointerdown !== undefined, true);
  byText(m, "Cancel").attrs.onclick();
  assert.equal(find(m, (n) => n.tag === "textarea").length, 0);
  byText(m, "edit description").attrs.onclick();
  let stopped = false;
  find(m, (n) => n.tag === "textarea")[0].attrs.onkeydown({key: "Escape", stopPropagation: () => { stopped = true; }});
  assert.ok(stopped);
  assert.equal(find(m, (n) => n.tag === "textarea").length, 0);
  byText(m, "edit description").attrs.onclick();
  find(m, (n) => n.tag === "textarea")[0].attrs.onkeydown({key: "a", stopPropagation: () => assert.fail()});
  byText(m, "Clear").attrs.onclick();
  await settle();
  assert.deepEqual(calls, [["session.describe", {sessionId: "s_12345678abc", description: null}]]);
  const none = mount(form({id: "s_2"}), "describe");
  byText(none, "describe it…").attrs.onclick();
  assert.equal(byText(none, "Clear"), undefined);
});
