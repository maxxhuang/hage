// Skill beads: one corner mark on a session node's top-left corner for each skill icon rule that
// matched a skill the session used, after the start mark and the scheduler's clock (order 20).
// The rules are the extension's hidden setting `rules`, edited in its Settings tab.

import {cardBody, iconFor, keyOf} from "./beads.js";
import {beadsFor, parseRules} from "./rules.js";
import {beadsTab} from "./tab.js";

const ORDER = 20;

export default function register(hage) {
  let read = {raw: null, rules: []};
  const rulesNow = () => {
    const raw = hage.settings.get("rules");
    if (read.raw !== raw) read = {raw, rules: parseRules(raw).rules};
    return read.rules;
  };
  const beadsOf = (session) => beadsFor(session.skills, rulesNow());
  const beadOf = (session, key) => beadsOf(session).find((b) => keyOf(b) === key) || null;

  // The pinned card: under the bead, with every use, until Esc or a press outside it.
  const shown = {sid: null, key: null};
  const pop = hage.layer({key: "card", kind: "popover", mount: (el, ctx) => {
    const fill = (c) => {
      const {sid, key, pattern} = c.args, session = c.session(sid), bead = session && beadOf(session, key);
      // A key is the rule's place in the list: moving a rule must not turn the card into another rule's.
      if (!bead || bead.rule.pattern !== pattern) { c.close(); return; }
      el.replaceChildren(...cardBody(c, bead, {pinned: true}));
    };
    fill(ctx);
    return {update: fill};
  }});

  hage.session.corner("beads", {
    corner: "top-left",
    order: ORDER,
    marks: (session) => beadsOf(session).map((b) => ({
      key: keyOf(b), icon: iconFor(b.icon, b.skills[0].name), title: `${b.rule.pattern}: ${b.skills.map((s) => s.name).join(", ")}`})),
    card: (session, key, ctx) => {
      const bead = beadOf(session, key);
      return bead ? cardBody(ctx, bead) : null;
    },
    press: (session, key, _ev, ctx) => {
      if (pop.isOpen() && shown.sid === session.id && shown.key === key) { pop.close(); return; }
      Object.assign(shown, {sid: session.id, key});
      pop.open({sid: session.id, key, pattern: beadOf(session, key)?.rule.pattern}, {anchor: () => ctx.mark(key)});
    },
  });

  hage.settings.tab(beadsTab(hage));
}
