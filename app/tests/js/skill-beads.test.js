"use strict";
// The built-in skill-beads extension through the real page host: its corner marks, hover and pinned
// card, and its Settings tab. The rules module has its own tests (skill-beads-rules.test.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ExtHost = require("../../src/hage/web/static/ext-host.js");

const DIR = path.join(__dirname, "../../src/hage/extensions/skill-beads");
const MANIFEST = JSON.parse(fs.readFileSync(path.join(DIR, "extension.json"), "utf8"));
const PAGE = path.join(DIR, "page.js");

function el(tag, props = {}, kids = []) {
  const node = {tag, attrs: {}, dataset: {}, kids: [], text: "", style: {}, hidden: false,
    classList: {
      contains: (c) => (node.attrs.class || "").split(" ").includes(c),
      add: (...cs) => { node.attrs.class = [...new Set([...(node.attrs.class || "").split(" ").filter(Boolean), ...cs])].join(" "); },
      remove: (...cs) => { node.attrs.class = (node.attrs.class || "").split(" ").filter((c) => c && !cs.includes(c)).join(" "); },
      toggle: (c, on) => node.classList[on ? "add" : "remove"](c),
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
const byLabel = (label) => (n) => n.attrs["aria-label"] === label;
const texts = (g, c) => find(g, cls(c)).map((n) => n.textContent);
const settle = () => new Promise((r) => setTimeout(r, 0));

// Local times that do not depend on the machine's zone: the clock prints the day before a time that is not today.
const at = (hh, mm) => new Date(2025, 0, 2, hh, mm).getTime() / 1000;
const use = (name, when, more = {}) => ({name, short: name.split(":").pop(), origin: "model", at: when, turn: 1, subagentId: null, subagentLabel: null, ...more});
const session = (more = {}) => ({id: "s_1", agent: "claude", name: "fix tests", liveness: "alive", ...more});
const rulesText = (list) => JSON.stringify(list);

const OTHERS = {
  "session-node": (hage) => hage.session.corner("start", {corner: "top-left", order: 0,
    marks: () => [{key: "start", icon: "S", title: "forked"}]}),
  scheduler: (hage) => hage.session.corner("clock", {corner: "top-left", order: 10,
    marks: () => [{key: "clock", icon: "C", title: "scheduled"}]}),
};

// The host with skill-beads (from its real manifest), the stand-ins for the marks that come before it, and
// a daemon that keeps the saved settings.
async function world({rules = "", sessions = [session()], core = {}, others = [], status = "loaded", failSave = null} = {}) {
  const field = {sessions, settings: {skillsTree: "off", skillNodes: "rail", ...core}, body: h("body", {}), redraws: 0};
  const saves = [];
  let stored = {"skill-beads": {rules}};
  const rows = [{...MANIFEST, status, source: "built-in", version: 1, oldestVersion: 1, page: {file: "page.js", style: "page.css"}, needs: {}, public: {}},
    ...others.map((id) => ({id, name: id, description: id, status: "loaded", source: "built-in", version: 1, oldestVersion: 1,
      page: {file: "page.js", style: null}, needs: {}, settings: [], public: {}}))];
  const host = ExtHost.create({
    tabId: "t",
    pageCore: [],
    rpc: async (method, params) => {
      if (method === "extensions.list") return {extensions: rows};
      if (method === "settings.set") {
        if (failSave) throw new Error(failSave);
        saves.push(params);
        stored = {...stored, "skill-beads": {...stored["skill-beads"], ...params.extensions["skill-beads"]}};
        return {extensions: stored};
      }
      throw new Error(`unknown ${method}`);
    },
    importModule: async (url) => {
      if (url === "/ext/skill-beads/page.js") return import(PAGE);
      const id = url.split("/")[2];
      return OTHERS[id] ? {default: OTHERS[id]} : null;
    },
    addStyle: () => {},
    stream: () => new Promise(() => {}),
    redraw: () => { field.redraws++; }, reload: () => {}, warn: (w) => { throw new Error(w); },
    core: {
      call: async () => ({}),
      sessions: () => field.sessions, tasks: () => [], setting: (key) => field.settings[key] ?? null,
      picked: () => null, open: () => {},
      nodeClass: () => "plate-obs",
      agentIcon: () => ({href: "", color: "#888", glyph: "●"}),
    },
    html: h, svg: h, isElement: (v) => Boolean(v && v.tag),
    text: {width: (t) => String(t).length * 6, fit: (t) => t},
    body: () => field.body,
    reveal: () => {},
  });
  await host.boot();
  host.settingsValues(stored);
  // A draw puts its elements in the page and takes the session's earlier ones out, as a redraw does.
  const inPage = (g, on) => find(g, () => true).forEach((n) => { n.isConnected = on; });
  const drawn = new Map();
  // `keep`: the page keeps the elements it has for equal ones (Keep), so the new draw is not in it.
  const node = (x = field.sessions[0], sc = 1, keep = false) => {
    const L = host.measureNode(x, {sc, width: 270 * sc});
    const g = host.drawNode(x, {x: 0, y: 0, w: L.w, h: L.h}, {sc, measured: L});
    if (keep) return g;
    if (drawn.has(x.id)) inPage(drawn.get(x.id), false);
    inPage(g, true);
    drawn.set(x.id, g);
    return g;
  };
  const marks = (g = node()) => find(g, cls("xmark")).filter((m) => !m.dataset.more);
  const pressOn = (mark) => { host.pressed({target: mark}); return host.edgePart(mark).press({}); };
  const tab = () => host.settingsTabPages().find((t) => t.name === "Skill beads");
  return {host, field, saves, node, marks, pressOn, tab, stored: () => stored};
}

const TDD = [use("pstack:tdd", at(9, 15), {origin: "human"}), use("pstack:tdd", at(10, 30)), use("pstack:why", at(9, 40)), use("grilling", at(8, 5)), use("noise", at(8, 0))];
const RULES = rulesText([{pattern: "grill.*", icon: "G"}, {pattern: "pstack:.*", icon: "P"}]);

test("the manifest declares sessionData skills and one hidden text setting for the rules, empty by default", () => {
  assert.deepEqual(MANIFEST.sessionData, ["skills"]);
  assert.deepEqual(MANIFEST.settings.map((s) => [s.key, s.kind, s.default, s.hidden]), [["rules", "text", "", true]]);
});

test("beads come in rule order on the top-left corner, after the start mark and the clock", async () => {
  const w = await world({rules: RULES, others: ["session-node", "scheduler"], sessions: [session({skills: TDD})]});
  const g = w.node();
  const [corner] = find(g, cls("xcorner"));
  assert.equal(corner.dataset.corner, "top-left");
  const row = w.marks(g);
  assert.deepEqual(row.map((m) => m.dataset.mark), ["start", "clock", "rule-0", "rule-1"]);
  assert.deepEqual(row.map((m) => m.dataset.ext), ["session-node", "scheduler", "skill-beads", "skill-beads"]);
  assert.deepEqual(row.slice(2).map((m) => find(m, cls("xmark-glyph"))[0].text), ["G", "P"]);
  assert.equal(find(g, cls("xcorner")).length, 1);
});

test("a rule that no skill matched has no bead, and a skill that no rule matched has none", async () => {
  const w = await world({rules: rulesText([{pattern: "nothing", icon: "N"}, {pattern: "grill", icon: "G"}]), sessions: [session({skills: TDD})]});
  assert.deepEqual(w.marks().map((m) => m.dataset.mark), ["rule-1"]);
  const quiet = await world({rules: RULES, sessions: [session({skills: [use("noise", 1)]})]});
  assert.deepEqual(find(quiet.node(), cls("xcorner")), []);
});

test("with no rules, or no skill uses, a node has no bead", async () => {
  for (const rules of ["", "[]", "  "]) {
    const w = await world({rules, sessions: [session({skills: TDD})]});
    assert.deepEqual(find(w.node(), cls("xcorner")), [], JSON.stringify(rules));
  }
  const none = await world({rules: RULES, sessions: [session()]});
  assert.deepEqual(find(none.node(), cls("xcorner")), []);
});

test("a bad pattern skips only its own rule; the saved text that is no list shows no bead", async () => {
  const w = await world({rules: rulesText([{pattern: "(", icon: "B"}, {pattern: "grill", icon: "G"}]), sessions: [session({skills: TDD})]});
  assert.deepEqual(w.marks().map((m) => m.dataset.mark), ["rule-1"]);
  const junk = await world({rules: "{not json", sessions: [session({skills: TDD})]});
  assert.deepEqual(find(junk.node(), cls("xcorner")), []);
});

test("an icon is a character, an emoji, a named glyph, or the first letter of the skill when it is empty or unknown", async () => {
  const rules = rulesText([{pattern: "pstack:tdd", icon: "Tdd"}, {pattern: "grill", icon: "🧪 lab"}, {pattern: "pstack:why", icon: ":bolt"},
    {pattern: "noise", icon: ""}, {pattern: "other", icon: ":nope"}]);
  const w = await world({rules, sessions: [session({skills: [...TDD, use("pstack:other", 1)]})]});
  const row = w.marks();
  assert.deepEqual(row.map((m) => m.dataset.mark), ["rule-0", "rule-1", "rule-2", "rule-3", "rule-4"]);
  const glyph = (m) => find(m, cls("xmark-glyph"))[0]?.text;
  assert.deepEqual(row.map(glyph), ["T", "🧪", undefined, "N", "O"]);
  const [drawn] = find(row[2], cls("xmark-icon"));
  assert.ok(find(drawn, (n) => n.tag === "path").length > 0, "a named glyph is drawn as shapes");
});

test("an icon that looks like markup is written as text", async () => {
  const w = await world({rules: rulesText([{pattern: "grill", icon: "<img src=x onerror=alert(1)>"}]), sessions: [session({skills: TDD})]});
  const [mark] = w.marks();
  assert.equal(find(mark, cls("xmark-glyph"))[0].text, "<");
  assert.deepEqual(find(mark, (n) => n.tag === "img"), []);
});

test("the hover card shows the rule's pattern and icon, and each skill's count, first and last use and origins", async () => {
  const w = await world({rules: RULES, sessions: [session({skills: [...TDD, use("pstack:tdd", at(11, 0), {subagentId: "a1", subagentLabel: "Reviewer", origin: "scheduled"})]})]});
  const [, p] = w.marks();
  const card = w.host.edgePart(p).card();
  const text = card.map((n) => n.textContent);
  assert.equal(text[0], "Ppstack:.*icon P", "the bead, the pattern, the icon as typed");
  assert.deepEqual(text.slice(1, 3), ["pstack:tdd×3first Jan 2 09:15 · last Jan 2 11:00 · human, model, scheduled", "pstack:why×1first Jan 2 09:40 · last Jan 2 09:40 · model"]);
  assert.equal(text[3], "press: every use");
  assert.ok(card.every((n) => find(n, cls("sb-uses")).length === 0), "the hover card lists no uses");
  const [g] = w.marks();
  assert.match(w.host.edgePart(g).card().map((n) => n.textContent).join("|"), /^Ggrill\.\*icon G\|grilling×1/);
});

test("a press pins the card with every use: time, skill, origin, and the session or the named subagent", async () => {
  const w = await world({rules: RULES, sessions: [session({skills: [...TDD, use("pstack:tdd", at(11, 0), {subagentId: "a1", subagentLabel: "Reviewer", origin: "scheduled"})]})]});
  const [, p] = w.marks();
  assert.equal(w.pressOn(p), true);
  const [pop] = w.field.body.kids;
  assert.ok(cls("xlayer-popover")(pop));
  assert.deepEqual(find(pop, (n) => n.tag === "li").map((li) => li.kids.map((k) => k.textContent)), [
    ["Jan 2 09:15", "tdd", "human", "in the session"],
    ["Jan 2 09:40", "why", "model", "in the session"],
    ["Jan 2 10:30", "tdd", "model", "in the session"],
    ["Jan 2 11:00", "tdd", "scheduled", "in subagent “Reviewer”"]]);
  assert.match(texts(pop, "sb-line").join("|"), /pstack:tdd×3\|pstack:why×1/);
  assert.equal(texts(pop, "sb-rule")[0], "pstack:.*");
});

test("Esc closes the pinned card; a press outside closes it; a press on the same bead closes it; another bead moves it", async () => {
  const w = await world({rules: RULES, sessions: [session({skills: TDD})]});
  const [g, p] = w.marks();
  const open = () => w.field.body.kids.length;
  w.pressOn(p);
  assert.equal(open(), 1);
  const esc = {key: "Escape", preventDefault() {}};
  assert.equal(w.host.escape(esc), true);
  assert.equal(open(), 0);
  w.pressOn(p);
  w.host.pressed({target: find(w.node(), cls("plate"))[0] || h("div")});
  assert.equal(open(), 0, "a press outside");
  w.pressOn(p);
  w.pressOn(w.marks()[1]);
  assert.equal(open(), 0, "a press on the pinned bead toggles it");
  w.pressOn(p);
  w.pressOn(g);
  assert.equal(open(), 1);
  assert.equal(texts(w.field.body.kids[0], "sb-rule")[0], "grill.*", "the card of the other bead");
});

test("a pinned card follows its own session: the same bead of another session opens that session's card", async () => {
  const a = session({id: "s_a", skills: [use("pstack:tdd", at(9, 0))]}), b = session({id: "s_b", skills: [use("pstack:why", at(9, 5)), use("pstack:why", at(9, 6))]});
  const w = await world({rules: RULES, sessions: [a, b]});
  w.pressOn(w.marks(w.node(a))[0]);
  assert.match(texts(w.field.body.kids[0], "sb-line")[0], /pstack:tdd×1/);
  w.pressOn(w.marks(w.node(b))[0]);
  assert.equal(w.field.body.kids.length, 1);
  assert.match(texts(w.field.body.kids[0], "sb-line")[0], /pstack:why×2/);
});

test("the pinned card shows a new use after a redraw, and closes when its bead is gone", async () => {
  const x = session({skills: [use("pstack:tdd", at(9, 0))]});
  const w = await world({rules: RULES, sessions: [x]});
  w.pressOn(w.marks()[0]);
  assert.equal(find(w.field.body.kids[0], (n) => n.tag === "li").length, 1);
  w.field.sessions = [{...x, skills: [...x.skills, use("pstack:tdd", at(9, 30))]}];
  w.host.sweep();
  assert.equal(find(w.field.body.kids[0], (n) => n.tag === "li").length, 2);
  w.field.sessions = [{...x, skills: []}];
  w.host.sweep();
  assert.equal(w.field.body.kids.length, 0);
});

test("moving a rule while its card is pinned closes the card instead of showing another rule's", async () => {
  const x = session({skills: TDD});
  const w = await world({rules: RULES, sessions: [x]});
  const [, p] = w.marks();
  w.pressOn(p);
  assert.equal(texts(w.field.body.kids[0], "sb-rule")[0], "pstack:.*");
  // Swapped: rule-1 is now the grilling rule, which has a bead too.
  w.host.settingsValues({"skill-beads": {rules: rulesText([{pattern: "pstack:.*", icon: "P"}, {pattern: "grill.*", icon: "G"}])}});
  w.node();
  w.host.sweep();
  assert.equal(w.field.body.kids.length, 0);
});

test("the pinned card stays under its bead when a redraw keeps the page's element, and when it replaces it", async () => {
  const x = session({skills: TDD});
  const w = await world({rules: RULES, sessions: [x]});
  const [, p] = w.marks();
  w.pressOn(p);
  w.node(x, 1, true);
  w.host.sweep();
  assert.equal(w.field.body.kids.length, 1, "an equal element stays: the card follows it");
  w.node(x);
  w.host.sweep();
  assert.equal(w.field.body.kids.length, 1, "a new element: the card follows that one");
  w.pressOn(w.marks()[1]);
  assert.equal(w.field.body.kids.length, 0, "and a press on it still toggles");
});

test("the beads show with the Skills rail off, and no Rail is drawn", async () => {
  const w = await world({rules: RULES, core: {skillsTree: "off"}, sessions: [session({skills: TDD})]});
  assert.deepEqual(w.marks().map((m) => m.dataset.mark), ["rule-0", "rule-1"]);
  assert.deepEqual(find(w.node(), cls("xedge")), [], "no Rail draws");
});

test("skill-beads off draws no bead", async () => {
  const w = await world({rules: RULES, status: "off", sessions: [session({skills: TDD})]});
  assert.deepEqual(find(w.node(), cls("xcorner")), []);
});

// ---------------------------------------------------------------- the Settings tab

const inputs = (root) => ({
  patterns: find(root, cls("sb-pattern")).filter((n) => n.tag === "input"),
  icons: find(root, cls("sb-icon-in")),
});
const type = (input, value) => { input.attrs.value = value; input.attrs.oninput({target: {value}}); };
const settingBodies = (w) => w.saves.map((s) => s.extensions["skill-beads"].rules);

test("the tab is called Skill beads; with no rules it says that no beads show", async () => {
  const w = await world();
  assert.equal(w.tab().name, "Skill beads");
  const root = w.tab().draw();
  assert.equal(find(root, cls("sb-empty"))[0].hidden, false);
  assert.match(texts(root, "sb-empty")[0], /^No beads show/);
  assert.deepEqual(find(root, cls("sb-row")), []);
  assert.deepEqual(texts(root, "sb-glyph-help"), GLYPHS.map((g) => `:${g}`));
});
const GLYPHS = ["star", "bolt", "check", "flask", "book", "gear", "bug", "pencil"];

test("the tab has one row for each saved rule, with its pattern, icon and a live preview", async () => {
  const w = await world({rules: RULES});
  const root = w.tab().draw();
  const rows = find(root, cls("sb-row"));
  assert.equal(rows.length, 2);
  assert.equal(find(root, cls("sb-empty"))[0].hidden, true);
  const {patterns, icons} = inputs(root);
  assert.deepEqual(patterns.map((p) => p.attrs.value), ["grill.*", "pstack:.*"]);
  assert.deepEqual(icons.map((p) => p.attrs.value), ["G", "P"]);
  assert.deepEqual(rows.map((r) => find(find(r, cls("sb-preview"))[0], cls("sb-char"))[0].text), ["G", "P"]);
  type(icons[0], ":bolt");
  assert.ok(find(find(rows[0], cls("sb-preview"))[0], cls("sb-glyph")).length > 0, "a glyph name previews as the glyph");
  type(icons[0], "🧪 lab");
  assert.equal(find(find(rows[0], cls("sb-preview"))[0], cls("sb-char"))[0].text, "🧪");
  type(icons[0], ":nope");
  assert.match(texts(rows[0], "sb-error").join(" "), /No glyph named nope/);
  type(icons[0], "");
  assert.equal(find(find(rows[0], cls("sb-preview"))[0], cls("sb-char"))[0].text, "?");
});

test("a bad pattern shows an error line on its row only", async () => {
  const w = await world({rules: RULES});
  const root = w.tab().draw();
  const [first, second] = find(root, cls("sb-row")), {patterns} = inputs(root);
  type(patterns[1], "pstack:(");
  assert.match(texts(second, "sb-error")[0], /not a valid regex/);
  assert.equal(texts(first, "sb-error")[0], "");
  type(patterns[1], "pstack:.*");
  assert.equal(texts(second, "sb-error")[0], "");
});

test("Try a skill name says which rule matches, and none when no rule does", async () => {
  const w = await world({rules: RULES});
  const root = w.tab().draw(), box = find(root, byLabel("Try a skill name"))[0];
  const say = (v) => { box.attrs.oninput({target: {value: v}}); return texts(root, "sb-try-result")[0]; };
  assert.equal(say("PSTACK:Tdd"), "Rule 2 matches: pstack:.*");
  assert.equal(say("grilling"), "Rule 1 matches: grill.*");
  assert.match(say("other"), /^No rule matches/);
  assert.equal(say(""), "");
  say("grilling");
  assert.deepEqual(find(root, cls("sb-row")).map((r) => cls("sb-match")(r)), [true, false]);
});

test("a rule with no icon previews the first letter of the name in the try box", async () => {
  const w = await world({rules: rulesText([{pattern: "pstack:", icon: ""}])});
  const root = w.tab().draw(), box = find(root, byLabel("Try a skill name"))[0];
  box.attrs.oninput({target: {value: "pstack:why"}});
  assert.equal(find(find(root, cls("sb-preview"))[0], cls("sb-char"))[0].text, "W");
});

test("adding a rule saves at once through hage.settings.set, and the bead shows", async () => {
  const x = session({skills: TDD});
  const w = await world({sessions: [x]});
  const root = w.tab().draw();
  find(root, cls("sb-add"))[0].attrs.onclick();
  assert.equal(find(root, cls("sb-row")).length, 1);
  await settle();
  assert.deepEqual(settingBodies(w), ['[{"pattern":"","icon":""}]']);
  assert.deepEqual(w.marks(), [], "an empty pattern gives no bead");
  const {patterns, icons} = inputs(root);
  type(patterns[0], "grill");
  type(icons[0], "G");
  patterns[0].attrs.onchange();
  await settle();
  assert.deepEqual(settingBodies(w).at(-1), '[{"pattern":"grill","icon":"G"}]');
  assert.deepEqual(w.saves.at(-1), {extensions: {"skill-beads": {rules: '[{"pattern":"grill","icon":"G"}]'}}});
  assert.deepEqual(w.marks().map((m) => m.dataset.mark), ["rule-0"]);
  assert.ok(w.field.redraws > 0, "the host redraws after a save");
  assert.match(texts(root, "sb-note")[0], /^Saved/);
});

test("typing saves a moment later, once; a change flushes it", async (t) => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  const w = await world({rules: RULES});
  const root = w.tab().draw(), {patterns} = inputs(root);
  type(patterns[0], "grill");
  type(patterns[0], "grilling");
  t.mock.timers.tick(599);
  assert.equal(w.saves.length, 0);
  t.mock.timers.tick(1);
  await Promise.resolve();
  assert.deepEqual(settingBodies(w), [rulesText([{pattern: "grilling", icon: "G"}, {pattern: "pstack:.*", icon: "P"}])]);
  type(patterns[1], "pstack:tdd");
  patterns[1].attrs.onchange();
  await Promise.resolve();
  assert.equal(w.saves.length, 2, "a change saves at once");
  t.mock.timers.tick(5000);
  assert.equal(w.saves.length, 2, "and the timer has nothing left to save");
});

test("leaving the tab saves a typed change that is still waiting", async () => {
  const w = await world({rules: RULES});
  const root = w.tab().draw(), {patterns} = inputs(root);
  type(patterns[0], "grilled");
  w.host.sweep();
  await settle();
  assert.deepEqual(settingBodies(w), [rulesText([{pattern: "grilled", icon: "G"}, {pattern: "pstack:.*", icon: "P"}])]);
});

test("rows move up and down and are removed; each change saves the new order, and the beads follow", async () => {
  const w = await world({rules: RULES, sessions: [session({skills: TDD})]});
  let root = w.tab().draw();
  const btn = (row, label) => find(row, (n) => n.attrs["aria-label"] === label)[0];
  const rows = () => find(root, cls("sb-row"));
  assert.equal(btn(rows()[0], "Move up").attrs.disabled, true);
  assert.equal(btn(rows()[1], "Move down").attrs.disabled, true);
  btn(rows()[1], "Move up").attrs.onclick();
  await settle();
  assert.deepEqual(inputs(root).patterns.map((p) => p.attrs.value), ["pstack:.*", "grill.*"]);
  assert.deepEqual(settingBodies(w).at(-1), rulesText([{pattern: "pstack:.*", icon: "P"}, {pattern: "grill.*", icon: "G"}]));
  assert.deepEqual(w.marks().map((m) => find(m, cls("xmark-glyph"))[0].text), ["P", "G"], "the beads follow the order");
  btn(rows()[0], "Move down").attrs.onclick();
  await settle();
  assert.deepEqual(inputs(root).patterns.map((p) => p.attrs.value), ["grill.*", "pstack:.*"]);
  btn(rows()[0], "Remove the rule").attrs.onclick();
  await settle();
  assert.equal(rows().length, 1);
  assert.deepEqual(w.marks().map((m) => find(m, cls("xmark-glyph"))[0].text), ["P"]);
  btn(rows()[0], "Remove the rule").attrs.onclick();
  await settle();
  assert.equal(w.stored()["skill-beads"].rules, "", "no rules is the empty text");
  assert.equal(find(root, cls("sb-empty"))[0].hidden, false);
  assert.deepEqual(find(w.node(), cls("xcorner")), []);
  root = null;
});

test("a refused save says so in the tab and keeps what was typed", async () => {
  const w = await world({rules: RULES, failSave: "rules is text"});
  const root = w.tab().draw(), {patterns} = inputs(root);
  type(patterns[0], "grilled");
  patterns[0].attrs.onchange();
  await settle();
  assert.match(texts(root, "sb-note")[0], /^Not saved: rules is text/);
  assert.equal(inputs(root).patterns[0].attrs.value, "grilled");
});

test("a refused save keeps what was typed when the tab draws again", async () => {
  const w = await world({rules: RULES, failSave: "rules is text"});
  const page = w.tab(), root = page.draw();
  const row = find(root, cls("sb-row"))[0];
  type(inputs(root).patterns[0], "grilled");
  inputs(root).patterns[0].attrs.onchange();
  await settle();
  page.draw();
  assert.equal(find(root, cls("sb-row"))[0], row, "the rows are not built again");
  assert.equal(inputs(root).patterns[0].attrs.value, "grilled");
  // The next try saves it again.
  inputs(root).patterns[0].attrs.onchange();
  await settle();
  assert.match(texts(root, "sb-note")[0], /^Not saved/);
});

test("a saved text that is not in the tab's own form does not rebuild the rows at each draw", async () => {
  const messy = '[ {"icon": "G", "pattern": "grill.*"} ]';
  const w = await world({rules: messy});
  const page = w.tab(), root = page.draw();
  const row = find(root, cls("sb-row"))[0];
  page.draw();
  page.draw();
  assert.equal(find(root, cls("sb-row"))[0], row);
  assert.deepEqual(inputs(root).patterns.map((p) => p.attrs.value), ["grill.*"]);
});

test("a saved text that is not a list is shown in the tab, until a rule is saved over it", async () => {
  const w = await world({rules: "{oops"});
  const page = w.tab(), root = page.draw();
  assert.match(texts(root, "sb-error")[0], /not valid JSON.*replaces it/);
  find(root, cls("sb-add"))[0].attrs.onclick();
  const {patterns} = inputs(root);
  type(patterns[0], "grill");
  patterns[0].attrs.onchange();
  await settle();
  assert.equal(texts(root, "sb-error")[0], "");
  assert.deepEqual(settingBodies(w).at(-1), rulesText([{pattern: "grill", icon: ""}]));
});

test("rules saved elsewhere show when the tab draws again; the tab's own save does not rebuild its rows", async () => {
  const w = await world({rules: RULES});
  const page = w.tab(), root = page.draw();
  const row = find(root, cls("sb-row"))[0];
  type(inputs(root).patterns[0], "grilled");
  inputs(root).patterns[0].attrs.onchange();
  await settle();
  page.draw();
  assert.equal(find(root, cls("sb-row"))[0], row, "the row element stays while this tab saved the value");
  w.host.settingsValues({"skill-beads": {rules: rulesText([{pattern: "elsewhere", icon: "E"}])}});
  page.draw();
  assert.deepEqual(inputs(root).patterns.map((p) => p.attrs.value), ["elsewhere"]);
});
