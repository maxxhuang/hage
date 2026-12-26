// Skill icon rules: a regex on a skill's full name, first match wins, one bead per matching rule.
// Stored as a JSON string of [{pattern, icon}].

import {hasGlyph} from "./glyphs.js";

export function parseRules(raw) {
  const rules = [], errors = [];
  let list;
  try {
    list = JSON.parse(String(raw ?? "").trim() || "null");
  } catch (e) {
    return {rules, errors: [{index: -1, message: `The rules are not valid JSON: ${e.message}`}]};
  }
  if (list === null) return {rules, errors};
  if (!Array.isArray(list)) return {rules, errors: [{index: -1, message: "The rules are not a list."}]};
  list.forEach((item, index) => {
    const pattern = item && typeof item.pattern === "string" ? item.pattern : "";
    if (!pattern) { errors.push({index, message: "The pattern is empty."}); return; }
    let re;
    try { re = new RegExp(pattern, "i"); }
    catch (e) { errors.push({index, message: `The pattern is not a valid regex: ${e.message}`}); return; }
    rules.push({index, pattern, re, icon: typeof item.icon === "string" ? item.icon : ""});
  });
  return {rules, errors};
}

// The saved list as the Settings tab edits it: every item, a bad pattern too. Not a list: empty.
export function readList(raw) {
  let list;
  try { list = JSON.parse(String(raw ?? "").trim() || "null"); } catch { return []; }
  if (!Array.isArray(list)) return [];
  return list.map((item) => ({pattern: typeof item?.pattern === "string" ? item.pattern : "", icon: typeof item?.icon === "string" ? item.icon : ""}));
}

// An empty list is saved as the empty text, the setting's default.
export const writeList = (list) => (list.length ? JSON.stringify(list.map(({pattern, icon}) => ({pattern, icon}))) : "");

export const matchRule = (name, rules) => rules.find((r) => r.re.test(name)) || null;

const skillKey = (use) => String(use.short || use.name || "").toLowerCase();

// Each distinct skill goes to the first rule that matches its full name.
export function beadsFor(uses, rules) {
  const skills = new Map();
  for (const use of uses || []) {
    const key = skillKey(use);
    if (!key) continue;
    const s = skills.get(key) || {name: use.name, count: 0, first: use.at, last: use.at, origins: []};
    s.count++;
    if (use.at < s.first) s.first = use.at;
    if (use.at > s.last) s.last = use.at;
    if (use.origin && !s.origins.includes(use.origin)) s.origins.push(use.origin);
    skills.set(key, s);
  }
  const beads = new Map();
  for (const s of skills.values()) {
    const rule = matchRule(s.name, rules);
    if (!rule) continue;
    if (!beads.has(rule)) beads.set(rule, {rule, icon: rule.icon, skills: [], uses: 0, all: []});
    const bead = beads.get(rule);
    bead.skills.push(s);
    bead.uses += s.count;
  }
  // Every use of a bead's skills, oldest first, for the pinned card.
  for (const use of uses || []) {
    const skill = skills.get(skillKey(use)), rule = skill && matchRule(skill.name, rules);
    if (rule) beads.get(rule).all.push(use);
  }
  return rules.filter((r) => beads.has(r)).map((r) => {
    const b = beads.get(r);
    return {...b, skills: b.skills.sort((a, c) => a.first - c.first), all: b.all.sort((a, c) => a.at - c.at)};
  });
}

const segmenter = new Intl.Segmenter(undefined, {granularity: "grapheme"});

export function iconOf(text) {
  const t = String(text ?? "").trim();
  if (!t) return null;
  if (t[0] === ":") return t.length > 1 && hasGlyph(t.slice(1)) ? {kind: "glyph", name: t.slice(1)} : null;
  const [first] = segmenter.segment(t);
  return {kind: "char", text: first.segment};
}
