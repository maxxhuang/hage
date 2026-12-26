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

export const matchRule = (name, rules) => rules.find((r) => r.re.test(name)) || null;

export function beadsFor(uses, rules) {
  const beads = new Map();
  for (const use of uses || []) {
    const rule = matchRule(use.name, rules);
    if (!rule) continue;
    if (!beads.has(rule)) beads.set(rule, {rule, icon: rule.icon, skills: new Map(), uses: 0});
    const bead = beads.get(rule);
    bead.uses++;
    const s = bead.skills.get(use.name) || {name: use.name, count: 0, first: use.at, last: use.at, origins: []};
    s.count++;
    if (use.at < s.first) s.first = use.at;
    if (use.at > s.last) s.last = use.at;
    if (use.origin && !s.origins.includes(use.origin)) s.origins.push(use.origin);
    bead.skills.set(use.name, s);
  }
  return rules.filter((r) => beads.has(r)).map((r) => {
    const b = beads.get(r);
    return {...b, skills: [...b.skills.values()].sort((a, c) => a.first - c.first)};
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
