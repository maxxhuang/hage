"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {pathToFileURL} = require("node:url");

const DIR = path.join(__dirname, "../../src/hage/extensions/skill-beads");
const load = (f) => import(pathToFileURL(path.join(DIR, f)).href);

const rulesOf = async (list) => (await load("rules.js")).parseRules(JSON.stringify(list)).rules;
const use = (name, at, origin = "human") => ({name, short: name.split(":").pop(), origin, at, turn: 1, subagentId: null, subagentLabel: null});

test("parseRules reads a good list", async () => {
  const {parseRules} = await load("rules.js");
  const {rules, errors} = parseRules('[{"pattern":"pstack:.*","icon":"P"},{"pattern":"tdd","icon":":bolt"}]');
  assert.deepEqual(errors, []);
  assert.deepEqual(rules.map((r) => [r.index, r.pattern, r.icon]), [[0, "pstack:.*", "P"], [1, "tdd", ":bolt"]]);
  assert.ok(rules[0].re instanceof RegExp);
});

test("empty and blank give no rules and no error", async () => {
  const {parseRules} = await load("rules.js");
  for (const raw of ["", "   ", undefined, "[]"]) assert.deepEqual(parseRules(raw), {rules: [], errors: []}, String(raw));
});

test("invalid JSON and a non-list give no rules and one error", async () => {
  const {parseRules} = await load("rules.js");
  for (const raw of ["[{", "{}"]) {
    const {rules, errors} = parseRules(raw);
    assert.deepEqual(rules, [], String(raw));
    assert.equal(errors.length, 1, String(raw));
    assert.equal(errors[0].index, -1);
  }
});

test("a bad regex skips that rule only", async () => {
  const {parseRules} = await load("rules.js");
  const {rules, errors} = parseRules('[{"pattern":"(","icon":"a"},{"pattern":"ok","icon":"b"}]');
  assert.deepEqual(rules.map((r) => r.index), [1]);
  assert.equal(errors.length, 1);
  assert.equal(errors[0].index, 0);
});

test("the first matching rule wins; a case-insensitive regex search of the full name", async () => {
  const {matchRule} = await load("rules.js");
  const rules = await rulesOf([{pattern: "pstack:t.*", icon: "a"}, {pattern: "pstack:.*", icon: "b"}, {pattern: "tdd", icon: "c"}]);
  assert.equal(matchRule("pstack:tdd", rules).icon, "a");
  assert.equal(matchRule("PSTACK:Why", rules).icon, "b");
  assert.equal(matchRule("tdd", rules).icon, "c");
  assert.equal(matchRule("my-tdd", rules).icon, "c");
  assert.equal(matchRule("other", rules), null);
  const anchored = await rulesOf([{pattern: "^tdd$", icon: "d"}]);
  assert.equal(matchRule("pstack:tdd", anchored), null);
  assert.equal(matchRule("TDD", anchored).icon, "d");
});

test("a skill with no match has no bead", async () => {
  const {beadsFor} = await load("rules.js");
  const rules = await rulesOf([{pattern: "pstack:.*", icon: "P"}]);
  assert.deepEqual(beadsFor([use("other", 1)], rules), []);
  assert.deepEqual(beadsFor([], rules), []);
});

test("beads come in rule order, with counts, first, last and origins", async () => {
  const {beadsFor} = await load("rules.js");
  const rules = await rulesOf([{pattern: "grill.*", icon: "G"}, {pattern: "pstack:.*", icon: "P"}]);
  const beads = beadsFor([
    use("pstack:why", 30), use("pstack:tdd", 10, "model"), use("pstack:tdd", 50, "human"),
    use("pstack:tdd", 20, "model"), use("grilling", 5), use("noise", 1),
  ], rules);
  assert.deepEqual(beads.map((b) => [b.icon, b.uses]), [["G", 1], ["P", 4]]);
  assert.equal(beads[1].rule, rules[1]);
  assert.deepEqual(beads[1].skills, [
    {name: "pstack:tdd", count: 3, first: 10, last: 50, origins: ["model", "human"]},
    {name: "pstack:why", count: 1, first: 30, last: 30, origins: ["human"]},
  ]);
});

test("iconOf: a letter, one grapheme of an emoji, a named glyph", async () => {
  const {iconOf} = await load("rules.js");
  assert.deepEqual(iconOf("  Tdd "), {kind: "char", text: "T"});
  assert.deepEqual(iconOf("👨‍👩‍👧 family"), {kind: "char", text: "👨‍👩‍👧"});
  assert.deepEqual(iconOf("🇹🇼"), {kind: "char", text: "🇹🇼"});
  assert.deepEqual(iconOf(":bolt"), {kind: "glyph", name: "bolt"});
});

test("iconOf: an unknown glyph and empty text give null", async () => {
  const {iconOf} = await load("rules.js");
  assert.equal(iconOf(":nope"), null);
  assert.equal(iconOf(":"), null);
  assert.equal(iconOf(":constructor"), null);
  assert.equal(iconOf(""), null);
  assert.equal(iconOf("   "), null);
  assert.equal(iconOf(undefined), null);
});

test("every named glyph draws through the svg factory", async () => {
  const {GLYPH_NAMES, drawGlyph} = await load("glyphs.js");
  assert.equal(GLYPH_NAMES.length, 8);
  const svg = (tag, attrs) => ({tag, attrs});
  for (const name of GLYPH_NAMES) assert.ok(drawGlyph(svg, name).length > 0, name);
  assert.deepEqual(drawGlyph(svg, "nope"), []);
});

test("uses with one short name are one skill, matched by its full name", async () => {
  const {beadsFor} = await load("rules.js");
  const rules = await rulesOf([{pattern: "^pstack:", icon: "P"}]);
  const beads = beadsFor([
    {name: "pstack:tdd", short: "tdd", origin: "model", at: 10},
    {name: "pstack:tdd", short: "TDD", origin: "human", at: 20},
  ], rules);
  assert.deepEqual(beads.map((b) => [b.icon, b.uses, b.skills.length]), [["P", 2, 1]]);
  assert.deepEqual(beads[0].skills[0], {name: "pstack:tdd", count: 2, first: 10, last: 20, origins: ["model", "human"]});
});

test("every use of a bead's skills is listed oldest first, by the rule that took its skill", async () => {
  const {beadsFor} = await load("rules.js");
  const rules = await rulesOf([{pattern: "^pstack:", icon: "P"}, {pattern: "grill", icon: "G"}]);
  const beads = beadsFor([use("pstack:why", 30), use("grilling", 5), use("pstack:tdd", 10), use("noise", 1), use("pstack:tdd", 50)], rules);
  assert.deepEqual(beads.map((b) => b.all.map((u) => [u.short, u.at])), [[["tdd", 10], ["why", 30], ["tdd", 50]], [["grilling", 5]]]);
});

test("a skill is matched once, not once for each of its uses", async () => {
  const {beadsFor} = await load("rules.js");
  let tests = 0;
  const rule = {index: 0, pattern: "x", icon: "X", re: {test: () => { tests++; return true; }}};
  const beads = beadsFor([use("pstack:tdd", 1), use("pstack:tdd", 2), use("pstack:tdd", 3), use("pstack:why", 4)], [rule]);
  assert.equal(beads[0].all.length, 4);
  assert.equal(tests, 2, "one for each distinct skill");
});

test("readList keeps every item the tab edits, a bad pattern too; writeList saves an empty list as the empty text", async () => {
  const {readList, writeList} = await load("rules.js");
  assert.deepEqual(readList('[{"pattern":"(","icon":"x"},{"pattern":"a"},5]'), [{pattern: "(", icon: "x"}, {pattern: "a", icon: ""}, {pattern: "", icon: ""}]);
  for (const raw of ["", "{", "{}", "null", undefined]) assert.deepEqual(readList(raw), [], String(raw));
  assert.equal(writeList([]), "");
  assert.equal(writeList([{pattern: "a", icon: "A", extra: 1}]), '[{"pattern":"a","icon":"A"}]');
  assert.deepEqual(readList(writeList([{pattern: "a", icon: "A"}])), [{pattern: "a", icon: "A"}]);
});
