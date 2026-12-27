// What a skill bead looks like and says: its icon, and the card of a rule's skills and their uses.

import {drawGlyph} from "./glyphs.js";
import {iconOf} from "./rules.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (n) => String(n).padStart(2, "0");

// The clock, with the day before it when it is not today.
export function clock(at, now = Date.now() / 1000) {
  if (at === null || at === undefined) return "–";
  const d = new Date(at * 1000), n = new Date(now * 1000), hm = `${two(d.getHours())}:${two(d.getMinutes())}`;
  const today = d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
  return today ? hm : `${MONTHS[d.getMonth()]} ${d.getDate()} ${hm}`;
}

export const keyOf = (bead) => `rule-${bead.rule.index}`;

// The first letter of a skill's short name, for a rule with no usable icon.
export function letterOf(skillName) {
  const icon = iconOf(String(skillName ?? "").split(":").pop().replace(/^:+/, ""));
  return icon?.kind === "char" ? icon.text.toUpperCase() : "?";
}

// A corner mark's icon: the character as text, or a function that draws a named glyph.
export function iconFor(text, skillName) {
  const icon = iconOf(text);
  if (icon?.kind === "glyph") return (svg) => drawGlyph(svg, icon.name);
  return icon ? icon.text : letterOf(skillName);
}

// A bead drawn small, for the Settings tab and the card.
export function disc(svg, icon, size = 20) {
  const inner = typeof icon === "function"
    ? svg("g", {class: "sb-glyph", transform: "translate(3.6 3.6) scale(1.4)"}, icon(svg))
    : svg("text", {class: "sb-char", x: 12, y: 12, "text-anchor": "middle", "dominant-baseline": "central", "font-size": 13, text: icon});
  return svg("svg", {class: "sb-disc", viewBox: "0 0 24 24", width: size, height: size, "aria-hidden": "true"},
    svg("circle", {cx: 12, cy: 12, r: 11}), inner);
}

const where = (u) => (u.subagentId ? `in subagent “${u.subagentLabel || u.subagentId}”` : "in the session");

// The card of one bead (a built bead of `beadsFor`). Pinned, it adds every use.
export function cardBody(ctx, bead, {pinned = false} = {}) {
  const h = ctx.html, typed = bead.icon.trim();
  return [
    h("div", {class: "sb-h"}, disc(ctx.svg, iconFor(bead.icon, bead.skills[0].name)),
      h("code", {class: "sb-rule", text: bead.rule.pattern}), typed ? h("span", {class: "sb-icon", text: `icon ${typed}`}) : null),
    ...bead.skills.map((sk) => h("div", {class: "sb-skill"},
      h("div", {class: "sb-line"}, h("b", {text: sk.name}), h("span", {class: "sb-n mono", text: `×${sk.count}`})),
      h("div", {class: "sb-m", text: `first ${clock(sk.first)} · last ${clock(sk.last)} · ${sk.origins.join(", ") || "–"}`}))),
    pinned
      ? h("ol", {class: "sb-uses"}, bead.all.map((u) => h("li", {},
        h("span", {class: "sb-t mono", text: clock(u.at)}), h("span", {class: "sb-s", text: u.short || u.name}),
        h("span", {class: `sb-o sb-o-${u.origin}`, text: u.origin}), h("span", {class: "sb-in", text: where(u)}))))
      : h("div", {class: "nowords", text: "press: every use"}),
  ];
}
