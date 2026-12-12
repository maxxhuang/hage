// A session's skill uses: name pills (Rail) or one tab (Tab) on its node's right edge, the
// timeline card either opens, and the picked session's list in its panel, after the background
// jobs. The edge reads `row.skills` that `session.list` carries; the panel reads
// `session.skills` every 5 s while the session is alive, one time else.

import * as T from "./tree.js";

const FRESH_MS = 5000;
// After `subagents` (100) and `background-jobs` (110) at the same anchor.
const ORDER = 120;
const GAP = 8, SPINE = 8;

const got = new Map();   // sessionId → {reply, at, loading, error, alive}
const openers = new Map();   // "sid part" → the element of the last draw that opens the card
const card = new Map();   // sessionId → {open: skill keys, all}: what its card shows

const font = (px, weight = 400) => `${weight} ${px}px`;
const nowSec = () => Date.now() / 1000;

// An origin's mark at (cx, cy): a dot for you, a diamond for the model, a clock for a schedule.
function originMark(svg, origin, cx, cy, r) {
  if (origin === "model") return svg("path", {class: "og og-model", d: `M${cx} ${cy - r * 1.15}L${cx + r * 1.15} ${cy}L${cx} ${cy + r * 1.15}L${cx - r * 1.15} ${cy}Z`});
  if (origin === "scheduled") return svg("g", {class: "og og-scheduled"}, svg("circle", {cx, cy, r: r * 0.95}),
    svg("path", {d: `M${cx} ${cy - r * 0.55}V${cy}H${cx + r * 0.5}`}));
  return svg("circle", {class: "og og-human", cx, cy, r: r * 0.85});
}
// A use inside a subagent: an elbow after the marks.
const subMark = (svg, cx, cy, r) => svg("path", {class: "og og-sub", d: `M${cx - r} ${cy - r}V${cy + r * 0.6}H${cx + r}`});
const MARK_PITCH = 2.6;
const marksWidth = (g, r) => (Math.min(g.origins.length, 3) + (g.inSub ? 1 : 0)) * MARK_PITCH * r;
function marksAt(svg, g, x, cy, r) {
  const out = g.origins.slice(0, 3).map((o, i) => originMark(svg, o, x + i * r * MARK_PITCH, cy, r));
  if (g.inSub) out.push(subMark(svg, x + out.length * r * MARK_PITCH, cy, r * 0.8));
  return out;
}
const icon = (svg, origin) => svg("svg", {class: "og-icon", viewBox: "0 0 12 12", width: 11, height: 11, "aria-hidden": "true"},
  originMark(svg, origin, 6, 6, 4.2));

const modeOf = (ctx) => ctx.settings("skillsTree");
const styleOf = (ctx) => ctx.settings("skillNodes");
const groupsOf = (x, ctx) => T.group(T.shown(x, modeOf(ctx)));

// ---------------------------------------------------------------- the card

const where = (u) => (u.subagentId ? `in subagent “${u.subagentLabel || u.subagentId}”` : "in the session");

function usesList(h, svg, g) {
  return h("ol", {class: "sk-uses"}, g.uses.map((u) => h("li", {},
    h("span", {class: "sk-t mono", text: T.clock(u.at)}), icon(svg, u.origin),
    h("span", {class: `sk-o sk-o-${u.origin}`, text: u.origin}),
    h("span", {class: "sk-in", text: where(u)}))));
}

// Every skill at its first use; a row opens to each use; a long list folds.
function timeline(h, svg, groups, st, refill) {
  const {rows, more} = T.card(groups, st.all);
  const items = rows.map((g) => {
    const open = st.open.has(g.key);
    return h("li", {class: "tl-i" + (open ? " tl-open" : "")},
      h("button", {class: "tl-row", onclick: (e) => { e.stopPropagation?.(); if (open) st.open.delete(g.key); else st.open.add(g.key); refill(); }},
        h("span", {class: "sk-t mono", text: T.clock(g.first.at)}), h("span", {class: "tl-dot"}),
        h("span", {class: "tl-name", text: g.short}), h("span", {class: "tl-full", text: g.name !== g.short ? g.name : ""}),
        h("span", {class: "tl-trail"}, ...g.origins.map((o) => icon(svg, o)), g.inSub ? h("span", {class: "tl-sub", title: "used in a subagent", text: "↳"}) : null),
        h("span", {class: "sk-n mono", text: `×${g.count}`})),
      open ? usesList(h, svg, g) : null);
  });
  if (more.length) {
    items.push(h("li", {}, h("button", {class: "tl-more", onclick: (e) => { e.stopPropagation?.(); st.all = true; refill(); }},
      `+${more.length} more · ${more.map((g) => g.short).join(", ")} ▾`)));
  }
  return h("ol", {class: "tl"}, items);
}

// ---------------------------------------------------------------- the node edge

function edge(hage) {
  const open = {sid: null};
  const isOpen = (sid) => pop.isOpen() && open.sid === sid;

  // The timeline card, under the pill or the tab; it follows that element of each draw.
  const pop = hage.layer({key: "uses", kind: "popover", mount: (el, ctx) => {
    const fill = (c) => {
      const {sid, skill} = c.args, x = c.session(sid), h = c.html;
      const groups = x ? groupsOf(x, c) : [];
      if (!groups.length) { c.close(); return; }
      if (!card.has(sid)) card.set(sid, {open: new Set(), all: false});
      const st = card.get(sid);
      if (skill && st.pressed !== skill) { st.pressed = skill; st.open.add(skill); }
      el.replaceChildren(h("div", {class: "sk-pophead", text: `skills · ${T.words(groups)}${modeOf(c) === "recent" ? " · newest turn" : ""}`}),
        timeline(h, c.svg, groups, st, () => fill(c)));
    };
    fill(ctx);
    return {update: fill};
  }});

  const opener = (ctx, x, part, cls, ...kids) => {
    const el = ctx.part(ctx.svg("g", {class: cls + (isOpen(x.id) ? " sk-open" : ""), dataset: {part}}, kids));
    openers.set(`${x.id} ${part}`, el);
    return el;
  };

  const pillName = (g) => g.short;
  const pillWidth = (g, ctx) => {
    const sc = ctx.sc, r = 3.4 * sc;
    return 8 * sc + marksWidth(g, r) + 6 * sc + ctx.text.width(pillName(g), font(10.5 * sc, 500))
      + 10 * sc + ctx.text.width(`×${g.count}`, font(9.5 * sc, 600)) + 7 * sc;
  };

  // The room Rail takes on the node's right: its widest pill, a spine and a gap.
  function measure(x, ctx) {
    if (styleOf(ctx) !== "rail") return 0;
    const groups = groupsOf(x, ctx);
    if (!groups.length) return 0;
    const wide = Math.max(...T.rail(groups).rows.map((g) => pillWidth(g, ctx))) / ctx.sc;
    return {w: (GAP + SPINE + T.railWidth(wide) + 4) * ctx.sc, h: T.railHeight(groups) * ctx.sc};
  }

  function drawRail(x, at, ctx, groups) {
    const s = ctx.svg, sc = at.sc, g = s("g", {class: "sk sk-rail"});
    const sx = at.r + GAP * sc, pl = sx + SPINE * sc, ph = 17 * sc;
    const pw = (ctx.room.w || 0) - (GAP + SPINE + 4) * sc;
    const {rows, more} = T.rail(groups);
    const cy = (i) => at.t + T.RAIL_TOP * sc + i * T.PILL * sc + ph / 2;
    const last = more.length ? cy(rows.length) - 2 * sc : cy(rows.length - 1);
    const y0 = at.t + 14 * sc;
    g.append(s("path", {class: "sk-spine", d: `M${at.r} ${y0}H${sx}V${last}`}),
      s("path", {class: "sk-end", d: `M${sx - 4 * sc} ${last}H${sx + 4 * sc}`}));
    rows.forEach((sk, i) => {
      const y = cy(i), count = `×${sk.count}`, r = 3.4 * sc;
      const nw = ctx.text.width(count, font(9.5 * sc, 600)), mx = pl + 8 * sc, tx = mx + marksWidth(sk, r) - r + 6 * sc;
      g.append(s("path", {class: "sk-stub", d: `M${sx} ${y}H${pl}`}), opener(ctx, x, sk.key, "skn",
        s("rect", {class: "sk-pill", x: pl, y: y - ph / 2, width: pw, height: ph, rx: ph / 2}),
        ...marksAt(s, sk, mx, y, r),
        s("text", {class: "sk-name", x: tx, y: y + 3.6 * sc, "font-size": 10.5 * sc,
          text: ctx.text.clip(pillName(sk), pl + pw - tx - nw - 12 * sc, font(10.5 * sc, 500))}),
        s("text", {class: "sk-count", x: pl + pw - 7 * sc, y: y + 3.4 * sc, "font-size": 9.5 * sc, "text-anchor": "end", text: count})));
    });
    if (more.length) {
      const y = cy(rows.length) - 2 * sc;
      g.append(opener(ctx, x, "more", "skx", s("rect", {class: "sk-hit", x: pl, y: y - 7 * sc, width: pw, height: 14 * sc}),
        s("text", {class: "sk-more", x: pl + 4 * sc, y: y + 3.5 * sc, "font-size": 10 * sc,
          text: `+${more.length} more ${isOpen(x.id) ? "▴" : "▾"}`})));
    }
    return g;
  }

  // One tab joined to the node's right border: the skill count, and a strip per origin.
  function drawTab(x, at, ctx, groups) {
    const s = ctx.svg, sc = at.sc, g = s("g", {class: "sk sk-tab"});
    const uses = T.total(groups);
    const tw = 22 * sc, th = Math.min(at.b - at.t - 16 * sc, 46 * sc), L = at.r - 1, top = at.t + 8 * sc, rr = 5 * sc;
    const d = `M${L} ${top}H${L + tw - rr}Q${L + tw} ${top} ${L + tw} ${top + rr}V${top + th - rr}Q${L + tw} ${top + th} ${L + tw - rr} ${top + th}H${L}`;
    const kids = [s("path", {class: "sk-tabf", d}),
      s("text", {class: "sk-tab-n", x: L + tw / 2, y: top + 13 * sc, "font-size": 11 * sc, "text-anchor": "middle", text: String(groups.length)}),
      s("text", {class: "sk-tab-s", x: L + tw / 2, y: top + 22 * sc, "font-size": 6.8 * sc, "text-anchor": "middle", text: groups.length === 1 ? "skill" : "skills"})];
    let y = top + 26 * sc;
    const sh = th - 30 * sc;
    for (const o of T.ORIGINS) {
      const n = groups.reduce((a, k) => a + k.uses.filter((u) => u.origin === o).length, 0);
      if (!n) continue;
      const hh = Math.max(2 * sc, (sh * n) / uses);
      kids.push(s("rect", {class: `sk-strip sk-strip-${o}`, x: L + 5 * sc, y, width: tw - 10 * sc, height: Math.max(1, hh - 1), rx: 1.2 * sc}));
      y += hh;
    }
    g.append(opener(ctx, x, "tab", "skx", ...kids));
    return g;
  }

  function draw(x, at, ctx) {
    const groups = groupsOf(x, ctx);
    if (!groups.length) return null;
    return styleOf(ctx) === "rail" ? drawRail(x, at, ctx, groups) : drawTab(x, at, ctx, groups);
  }

  function press(x, el, e) {
    const part = el.dataset.part;
    if (isOpen(x.id)) { pop.close(); return; }
    open.sid = x.id;
    pop.open({sid: x.id, skill: part === "more" || part === "tab" ? null : part},
      {anchor: () => openers.get(`${x.id} ${part}`) || null});
  }

  function hoverCard(x, el, ctx) {
    const h = ctx.html, groups = groupsOf(x, ctx), part = el.dataset.part, sk = groups.find((g) => g.key === part);
    if (sk) {
      const by = T.ORIGINS.map((o) => [o, sk.uses.filter((u) => u.origin === o).length]).filter(([, n]) => n).map(([o, n]) => `${n} ${o}`);
      return [h("div", {class: "sk-h"}, ...sk.origins.map((o) => icon(ctx.svg, o)), h("b", {text: sk.name}), h("span", {class: "sk-n mono", text: `×${sk.count}`})),
        h("div", {class: "sk-m", text: `first used ${T.clock(sk.first.at)} · ${by.join(" · ")}`}),
        sk.inSub ? h("div", {class: "sk-m", text: "used in a subagent too"}) : null,
        h("div", {class: "nowords", text: "click: the timeline"})];
    }
    return [h("div", {class: "sk-h"}, h("b", {text: T.words(groups)})),
      h("div", {class: "sk-m", text: groups.map((g) => `${g.short} ×${g.count}`).join(", ")}),
      h("div", {class: "nowords", text: isOpen(x.id) ? "click: close the timeline" : "click: the timeline"})];
  }

  hage.session.edge("skills", {side: "right", measure, draw, press, card: hoverCard});
}

// ---------------------------------------------------------------- the panel section

// null: nothing to show. A session with no transcript cannot say whether it used a skill.
export function view(reply, now = nowSec()) {
  const uses = reply?.readable === false ? [] : reply?.skills || [];
  if (!uses.length) return null;
  const rows = [...uses].sort((a, b) => (a.at ?? Infinity) - (b.at ?? Infinity)).map((u) => ({
    short: u.short || u.name, name: u.name || u.short, origin: u.origin || "model", time: T.clock(u.at, now),
    subagent: u.subagentId ? u.subagentLabel || u.subagentId : ""}));
  return {heading: `skills (${uses.length})`, rows};
}

function body(sid, ctx) {
  const h = ctx.html, mine = got.get(sid);
  const v = view(mine?.reply);
  if (!v) return [];
  const row = (r) => h("li", {class: `sku-l sku-${r.origin}`},
    h("div", {class: "sku-top"},
      h("span", {class: "sku-name", title: r.name, text: r.short}),
      h("span", {class: "sku-origin"}, icon(ctx.svg, r.origin), ` ${r.origin}`),
      h("span", {class: "sku-time mono", text: r.time})),
    h("div", {class: "sku-bottom"},
      h("span", {class: "sku-full mono", text: r.name !== r.short ? r.name : ""}),
      r.subagent ? h("span", {class: "sku-sub", title: "used by this subagent", text: `in ${r.subagent}`}) : null));
  return [h("ol", {class: "sku-list"}, v.rows.map(row)),
    mine.error ? h("div", {class: "sku-err", text: `not read again: ${mine.error}`}) : null];
}

export default function register(hage) {
  edge(hage);

  function read(session, done) {
    const sid = session.id, alive = session.liveness === "alive", mine = got.get(sid);
    if (mine?.loading) return;
    if (mine && mine.alive === alive && (!alive || Date.now() - mine.at < FRESH_MS)) return;
    got.set(sid, {...mine, loading: true});
    hage.core.call("session.skills", {sessionId: sid})
      .then((reply) => got.set(sid, {reply, at: Date.now(), alive}))
      .catch((err) => got.set(sid, {...mine, at: Date.now(), alive, error: err.message || String(err)}))
      .finally(done);
  }

  hage.panel.section({key: "list", at: "activity", order: ORDER,
    title: (session) => view(got.get(session.id)?.reply)?.heading || "skills",
    mount: (el, ctx) => {
      let now = ctx;
      const draw = () => el.replaceChildren(...body(now.session.id, now).filter(Boolean));
      const show = (c) => { now = c; read(c.session, draw); draw(); };
      show(ctx);
      return {update: show};
    }});
}
