// A session's subagents: the marks on its node's edge (beads, rail or tab), the list a Tab or a
// "+N" opens, the rows under the session in a list view (the Ledger), and the picked session's
// list in its panel, after the activity row and "now".
// The panel reads `session.subagents` every 5 s while the session is alive; one time else.

import * as T from "./tree.js";

const FRESH_MS = 5000;
// A copy of fleet.js PH_BASE until #343: a session node's least height, before scaling: the agent icon's column
const PH_BASE = 58;

const got = new Map();   // sessionId → {reply, at, loading, error, alive}
const openers = new Map();   // "sid list" → the element of the last draw that opens that list
const beadsOver = new Map();   // sessionId → the ids of the beads that did not fit at the last draw
const rowsOpen = new Set();   // sessions whose count row or "+N more" row is open in a list view

const stateOf = T.stateOf;

function span(seconds) {
  const s = Math.max(0, seconds);
  for (const [unit, size] of [["d", 86400], ["h", 3600], ["m", 60]]) {
    if (s >= size) return `${Math.round(s / size)} ${unit}`;
  }
  return `${Math.round(s)} s`;
}
const age = (sub, now) => (!sub.startedAt ? "" : sub.endedAt ? `ran ${span(sub.endedAt - sub.startedAt)}` : span(now - sub.startedAt));
const ageNow = (sub) => age(sub, Date.now() / 1000);

const nameOf = (s) => s.description || s.type || s.id || "unknown";
const stepOf = (s) => s.lastStep || (stateOf(s) === "running" ? "starting…" : "—");

// null: nothing to show. A session with no transcript cannot say whether it has subagents.
export function view(reply, now) {
  if (!reply) return null;
  if (reply.readable === false) return {heading: "subagents", note: "no transcript yet: subagents not readable", rows: []};
  const subs = reply.subagents || [];
  if (!subs.length) return null;
  return {heading: `subagents (${subs.length})`, note: null, rows: T.nested(subs).map(({sub: s, level}) => {
    const state = stateOf(s);
    return {id: s.id, level, name: nameOf(s), type: s.type || "", bg: !!s.background, state, age: age(s, now), step: stepOf(s)};
  })};
}

// The mark of a state at (cx, cy): its shape says how it ended.
function markShape(svg, st, cx, cy, r) {
  const shape = T.mark(st), cls = `sm sm-${st}`;
  if (shape === "square") return [svg("rect", {class: cls, x: cx - r * 0.82, y: cy - r * 0.82, width: r * 1.64, height: r * 1.64, rx: r * 0.2})];
  if (shape === "cut") {
    const k = r * 0.48;
    return [svg("circle", {class: cls, cx, cy, r}), svg("path", {class: "sm-cut", "stroke-width": Math.max(1, r * 0.34),
      d: `M${cx - k} ${cy - k}L${cx + k} ${cy + k}M${cx + k} ${cy - k}L${cx - k} ${cy + k}`})];
  }
  return [svg("circle", {class: cls, cx, cy, r: shape === "ring" ? r - 0.6 : r})];
}
const mark = (svg, state) => svg("svg", {class: "sm-icon", viewBox: "0 0 12 12", width: 11, height: 11, "aria-hidden": "true"},
  markShape(svg, state, 6, 6, 4.4));

// ---------------------------------------------------------------- the node edge

const lit = (ctx, sid, sub) => ctx.picked === sid && ctx.focus?.subagent === sub.id;
const subsOf = (x, ctx) => T.shown(x, ctx.settings("subagentsTree"));
const styleOf = (ctx) => ctx.settings("subagentNodes");
const font = (px, weight = 400) => `${weight} ${px}px`;

// A Rail pill, left to right, before scaling: the name at NAME_X, at most NAME_SHARE of the pill;
// STEP_GAP; the step; BG_GAP; the bg label, BG_INSET from the pill's end. A step with no label
// stops END_INSET from the end.
const NAME_X = 16, NAME_SHARE = 0.58, STEP_GAP = 7, BG_GAP = 4, BG_INSET = 7, END_INSET = 5;

// What a "+N" or a Tab lists: the beads that did not fit, the rail's fold, or all top ones.
function listed(x, subs, list, style) {
  if (list !== "more") return T.top(subs);
  if (style === "rail") return T.rail(subs).more;
  const over = beadsOver.get(x.id) || new Set();
  return T.chrono(T.top(subs)).filter((s) => over.has(s.id));
}

function edge(hage) {
  const open = {sid: null, list: null};
  const isOpen = (sid, list) => pop.isOpen() && open.sid === sid && open.list === list;

  // The list a Tab or a "+N" opens, under it; it follows that element of each draw.
  const pop = hage.layer({key: "list", kind: "popover", mount: (el, ctx) => {
    const fill = (c) => {
      const {sid, list} = c.args, x = c.session(sid);
      const subs = x ? subsOf(x, c) : [];
      const rows = T.nested(subs, T.byNow, listed(x || {id: sid}, subs, list, styleOf(c)));
      if (!rows.length) { c.close(); return; }
      const h = c.html;
      el.replaceChildren(h("div", {class: "subpop-h", text: `${list === "more" ? "more " : ""}subagents · ${T.words(rows.map((r) => r.sub))}`}),
        h("ol", {class: "subpop-list"}, rows.map(({sub, level}) => {
          const st = stateOf(sub);
          return h("li", {style: level ? `--lv:${level}` : null, class: level ? "sub-kid" : null},
            h("button", {class: `subpop-row sr-${st}` + (lit(c, sid, sub) ? " sub-lit" : ""), onclick: (e) => {
              e.stopPropagation?.();
              c.close();
              c.open(sid, e, {subagent: sub.id});
            }},
            level ? h("span", {class: "sub-tie", "aria-hidden": "true", text: "└"}) : null,
            mark(c.svg, st), h("span", {class: "sub-name", text: nameOf(sub)}), h("span", {class: "sub-step", text: stepOf(sub)}),
            h("span", {class: "sub-age mono", text: ageNow(sub)})));
        })));
    };
    fill(ctx);
    return {update: fill};
  }});

  function draw(x, at, ctx) {
    const subs = subsOf(x, ctx);
    if (!subs.length) return null;
    const s = ctx.svg, {l, w, sc} = at, style = styleOf(ctx), g = s("g", {class: `subs subs-${style}`});
    // Beads sit on the face's bottom border; the Rail and the Tab hang under the edges before
    // them, such as the job rail, as the host stacks their rooms.
    const b = style === "beads" ? at.b : ctx.room?.t ?? at.b;
    const x0 = l + 0.5 * PH_BASE * sc;
    const node = (sub, ...kids) => ctx.part(s("g", {class: "subn" + (ctx.focus?.subagent === sub.id ? " subn-focus" : ""),
      dataset: {sub: sub.id}}, kids));
    const opener = (list, ...kids) => {
      const el = ctx.part(s("g", {class: "subx" + (isOpen(x.id, list) ? " subx-open" : ""), dataset: {list}}, kids));
      openers.set(`${x.id} ${list}`, el);
      return el;
    };
    if (style === "beads") {
      const r = 4.6 * sc, pitch = 13 * sc, seat = r + 1.8 * sc;
      const cap = Math.max(3, Math.floor((w - (x0 - l) - 34 * sc) / pitch));
      const {shown, more} = T.beads(subs, cap);
      beadsOver.set(x.id, new Set(more.map((m) => m.id)));
      shown.forEach((sub, i) => {
        const cx = x0 + i * pitch;
        g.append(node(sub, s("circle", {class: "under", cx, cy: b, r: seat}), s("circle", {class: "bead-seat", cx, cy: b, r: seat}),
          sub.background ? s("circle", {class: "bead-bg", cx, cy: b, r: seat}) : null, markShape(s, stateOf(sub), cx, b, r)));
      });
      if (more.length) {
        const cx = x0 + shown.length * pitch + 4 * sc, text = `+${more.length}`;
        const tw = ctx.text.width(text, font(9.5 * sc, 600)) + 9 * sc;
        const box = {x: cx - 3 * sc, y: b - 6.5 * sc, width: tw, height: 13 * sc, rx: 6.5 * sc};
        g.append(opener("more", s("rect", {class: "under", ...box}), s("rect", {class: "bead-more", ...box}),
          s("text", {class: "bead-more-n", x: box.x + tw / 2, y: b + 3.3 * sc, "text-anchor": "middle", "font-size": 9.5 * sc, text})));
      }
      return g;
    }
    if (style === "rail") {
      const ph = 17 * sc, gap = (T.PILL - 17) * sc, pl = x0 + 11 * sc, pw = l + w - pl;
      const {rows, more} = T.rail(subs);
      const cy = (i) => b + T.RAIL_TOP * sc + i * (ph + gap) + ph / 2;
      const last = more.length ? cy(rows.length) - 2 * sc : cy(rows.length - 1);
      const bottom = b + T.room("rail", subs) * sc;
      g.append(s("rect", {class: "under", x: x0 - 6 * sc, y: b, width: l + w - x0 + 6 * sc, height: bottom - b, rx: 6 * sc}));
      const d = `M${x0} ${b}V${last}`;
      g.append(s("path", {class: "rail", d}), s("path", {class: "rail-in", d}),
        s("path", {class: "rail-end", d: `M${x0 - 4 * sc} ${last}H${x0 + 4 * sc}`}));
      rows.forEach((sub, i) => {
        const y = cy(i), st = stateOf(sub), own = T.under(sub, subs);
        const tag = own ? ` +${own}` : "";
        const nf = font(10.5 * sc, 500), bf = font(9 * sc);
        const name = ctx.text.clip(nameOf(sub), NAME_SHARE * pw - (tag ? ctx.text.width(tag, nf) : 0), nf) + tag;
        const nameX = pl + NAME_X * sc, stepX = nameX + ctx.text.width(name, nf) + STEP_GAP * sc;
        const bgEnd = pl + pw - BG_INSET * sc;
        const stepEnd = sub.background ? bgEnd - ctx.text.width("bg", bf) - BG_GAP * sc : pl + pw - END_INSET * sc;
        g.append(s("path", {class: "rail-stub", d: `M${x0} ${y}H${pl}`}), node(sub,
          s("rect", {class: `pill pill-${st}`, x: pl, y: y - ph / 2, width: pw, height: ph, rx: ph / 2}),
          markShape(s, st, pl + 8.5 * sc, y, 3.6 * sc),
          s("text", {class: "sub-name", x: nameX, y: y + 3.6 * sc, "font-size": 10.5 * sc, text: name}),
          s("text", {class: "sub-step", x: stepX, y: y + 3.6 * sc, "font-size": 10 * sc,
            text: ctx.text.clip(stepOf(sub), stepEnd - stepX, font(10 * sc))}),
          sub.background ? s("text", {class: "pill-bg", x: bgEnd, y: y + 3.4 * sc, "text-anchor": "end",
            "font-size": 9 * sc, text: "bg"}) : null));
      });
      if (more.length) {
        const y = cy(rows.length) - 2 * sc;
        g.append(opener("more", s("rect", {class: "sub-hit", x: pl, y: y - 7 * sc, width: pw, height: 14 * sc}),
          s("text", {class: "sub-more", x: pl + 4 * sc, y: y + 3.5 * sc, "font-size": 10 * sc,
            text: `+${more.length} more · ${T.words(more)} ${isOpen(x.id, "more") ? "▴" : "▾"}`})));
      }
      return g;
    }
    // Tab: hangs from the node's bottom-right border, a mark and a count per state.
    const th = 17 * sc, r = 3 * sc, pad = 7 * sc, parts = T.counts(T.top(subs));
    const partW = parts.map(([, n]) => 10 * sc + ctx.text.width(String(n), font(10 * sc, 500)) + 7 * sc);
    const tw = pad + partW.reduce((a, c) => a + c, 0) + 12 * sc;
    const R = l + w - 12 * sc, L = R - tw, live = subs.some((sub) => stateOf(sub) === "running");
    const d = `M${L} ${b - 1}V${b + th - r}Q${L} ${b + th} ${L + r} ${b + th}H${R - r}Q${R} ${b + th} ${R} ${b + th - r}V${b - 1}`;
    const tab = opener("all", s("path", {class: "under", d}), s("path", {class: "tab" + (live ? " tab-live" : ""), d}));
    if (live) tab.append(s("path", {class: "tab-bar", d: `M${L + 1.1} ${b + 1}V${b + th - r}`}));
    let cx = L + pad;
    parts.forEach(([k, n], i) => {
      tab.append(...markShape(s, k, cx + 3.5 * sc, b + th / 2, 3.5 * sc),
        s("text", {class: `tab-n ct-${k}`, x: cx + 10 * sc, y: b + th / 2 + 3.5 * sc, "font-size": 10 * sc, text: String(n)}));
      cx += partW[i];
    });
    tab.append(s("text", {class: "sub-chev", x: R - 9 * sc, y: b + th / 2 + 3.5 * sc, "font-size": 9 * sc,
      text: isOpen(x.id, "all") ? "▾" : "▸"}));
    g.append(tab);
    return g;
  }

  function press(x, el, e, ctx) {
    if (el.dataset.sub) {
      pop.close();
      ctx.open(x.id, e, {subagent: el.dataset.sub});
      return;
    }
    const list = el.dataset.list;
    if (isOpen(x.id, list)) { pop.close(); return; }
    Object.assign(open, {sid: x.id, list});
    const key = `${x.id} ${list}`;
    pop.open({sid: x.id, list}, {anchor: () => openers.get(key) || null});
  }

  function card(x, el, ctx) {
    const h = ctx.html, subs = subsOf(x, ctx);
    if (el.dataset.sub) {
      const sub = (x.subagents || []).find((v) => v.id === el.dataset.sub);
      if (!sub) return null;
      const st = stateOf(sub), own = T.nested(subs, T.chrono, [sub]).slice(1).map((r) => r.sub);
      return [h("div", {class: "subcard-h"}, mark(ctx.svg, st), h("b", {text: nameOf(sub)})),
        h("div", {class: "subcard-m", text: [st, ageNow(sub), sub.type, sub.background ? "background" : null].filter(Boolean).join(" · ")}),
        h("div", {class: "subcard-s", text: stepOf(sub)}),
        own.length ? h("div", {class: "subcard-m", text: `${own.length} subagent${own.length === 1 ? "" : "s"} of its own · ${T.words(own)}`}) : null,
        h("div", {class: "nowords", text: "click: open its session at Subagents"})];
    }
    const list = el.dataset.list, shown = listed(x, subs, list, styleOf(ctx));
    return [h("div", {class: "subcard-h"}, h("b", {text: `${shown.length} subagent${shown.length === 1 ? "" : "s"}`})),
      h("div", {class: "subcard-m", text: T.words(shown)}),
      h("div", {class: "nowords", text: isOpen(x.id, list) ? "click: close the list" : "click: list them"})];
  }

  hage.session.edge("marks", {
    measure: (x, ctx) => T.room(styleOf(ctx), subsOf(x, ctx)) * ctx.sc,
    draw, press, card,
  });
}

// ---------------------------------------------------------------- the rows in a list view

// Beads: each row by start. Rail: four, then a "+N more" row. Tab: a count row that opens them.
export function rowsFor(style, subs, open) {
  if (!subs.length) return [];
  const each = (order, roots) => T.nested(subs, order, roots).map((r) => ({kind: "sub", ...r}));
  if (style === "beads") return each(T.chrono);
  if (style === "rail") {
    const {rows, more} = T.rail(subs);
    if (!more.length) return each(T.byNow, rows);
    return [...each(T.byNow, open ? T.top(subs) : rows), {kind: "more", more}];
  }
  return [{kind: "count"}, ...(open ? each(T.byNow) : [])];
}

function rows(x, ctx) {
  const subs = subsOf(x, ctx), open = rowsOpen.has(x.id), h = ctx.html;
  if (!subs.length) rowsOpen.delete(x.id);
  const toggle = () => {
    if (open) rowsOpen.delete(x.id); else rowsOpen.add(x.id);
    ctx.redraw();
  };
  return rowsFor(styleOf(ctx), subs, open).map((r) => {
    if (r.kind === "sub") {
      const sub = r.sub, st = stateOf(sub);
      return {key: sub.id, level: r.level, mark: mark(ctx.svg, st), kind: sub.type || null,
        state: h("span", {class: `sst sst-${st}`, text: st}), flags: ["subagent", sub.background ? "bg" : null].filter(Boolean),
        age: ageNow(sub), title: nameOf(sub), line: stepOf(sub), lit: ctx.focus?.subagent === sub.id,
        press: (e) => ctx.open(x.id, e, {subagent: sub.id})};
    }
    const some = r.more || T.top(subs);
    const text = r.kind === "count" ? `${T.words(some)} ${open ? "▾" : "▸"}`
      : open ? "show four ▴" : `+${r.more.length} more · ${T.words(r.more)} ▾`;
    return {key: r.kind, mark: T.counts(some).map(([k]) => mark(ctx.svg, k)), flags: ["subagents"],
      title: h("span", {class: "sub-moretext", text}), open, press: toggle};
  });
}

function body(sid, focus, ctx) {
  const h = ctx.html, mine = got.get(sid);
  if (mine?.error && !mine.reply) return [h("div", {class: "sub-err", text: `not read: ${mine.error}`})];
  const v = view(mine?.reply, Date.now() / 1000);
  if (!v) return [];
  const row = (r) => {
    const li = h("li", {class: `sub-l sub-${r.state}` + (r.level ? " sub-kid" : ""), style: r.level ? `--lv:${r.level}` : null},
      h("div", {class: "sub-top"},
        r.level ? h("span", {class: "sub-tie", "aria-hidden": "true", text: "└"}) : null,
        h("span", {class: "sub-name", title: r.name, text: r.name}),
        h("span", {class: "sub-state"}, mark(ctx.svg, r.state), ` ${r.state}`),
        h("span", {class: "sub-age mono", text: r.age})),
      h("div", {class: "sub-bottom"},
        h("span", {class: "sub-type mono", text: r.type}),
        h("span", {class: "sub-bg mono", text: r.bg ? "bg" : ""}),
        h("span", {class: "sub-step", title: r.step, text: r.step})));
    if (focus?.subagent === r.id) {
      li.classList.add("sub-focus");
      focus.reveal(li);
    }
    return li;
  };
  return [v.note ? h("div", {class: "sub-note", text: v.note}) : h("ol", {class: "sub-list"}, v.rows.map(row)),
    mine.error ? h("div", {class: "sub-err", text: `not read again: ${mine.error}`}) : null];
}

export default function register(hage) {
  edge(hage);
  hage.session.rows("list", rows);

  function read(session, done) {
    const sid = session.id, alive = session.liveness === "alive", mine = got.get(sid);
    if (mine?.loading) return;
    if (mine && mine.alive === alive && (!alive || Date.now() - mine.at < FRESH_MS)) return;
    got.set(sid, {...mine, loading: true});
    hage.core.call("session.subagents", {sessionId: sid})
      .then((reply) => got.set(sid, {reply, at: Date.now(), alive}))
      .catch((err) => got.set(sid, {...mine, at: Date.now(), alive, error: err.message || String(err)}))
      .finally(done);
  }

  hage.panel.section({key: "list", at: "activity",
    title: (session) => view(got.get(session.id)?.reply, Date.now() / 1000)?.heading || "subagents",
    mount: (el, ctx) => {
      let now = ctx;
      const draw = () => el.replaceChildren(...body(now.session.id, now.focus, now).filter(Boolean));
      const show = (c) => { now = c; read(c.session, draw); draw(); };
      show(ctx);
      return {update: show};
    }});
}
