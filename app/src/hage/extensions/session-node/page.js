// The session node, card G: the title (your Description or the ≈ Subject, with the ≈ Session ask under it), the slots (Now, Needs, Next, Plan), the
// + chips, and a footer of repo · ticket · branch · name with the state on its right. The agent icon sits in a left column.
// It makes the slot `session-node.node`; others add badges and lines to it, or wrap it.
// Its display flags are its settings (extension.json); a flag whose data is not built is `hidden`.

// Base sizes, before scaling; at the default scale (12.5 / 11) the title and slots are 13 px.
const PAD_X = 10, PAD_TOP = 6, PAD_BOT = 5;
const FS = 11.45, TITLE_PITCH = 14.3, TITLE_LINES = 3, VERBATIM_LINES = 3;
const SLOT_PITCH = 15, SLOT_GAP = 2, CHIP_W = 38.5, CHIP_GAP = 5.3;
const PLUS_PITCH = 15, PLUS_FS = 8.4, TAG_FS = 8.4, TAG_GAP = 5, TAG_PAD = 3.5;
const FOOT_FS = 8.8, FOOT_PITCH = 13, FOOT_GAP = 3;
const NODE_MIN = 58, ICON = 36, LEAD = 55.1;   // the icon's disc, and the text's left edge
const DOT = 6, STEP_IN = 14;
const KIN_FS = 9.6, KIN_PITCH = 13, KIDS_FS = 9.2, KIDS_PITCH = 15, KIDS_GAP = 5, KC_H = 12.5, KC_MAX = 120;

// Next's source, as a small tag before its text: a plan item, or the Assistant's offer or Result to review.
// A red loose end's kind is a boxed tag in capitals in the Assistant's colour for the kind, and a
// link: the Assistant opens its item (`data-assistant-open`, the session id).
const NEXT_TAG = {plan: "plan", offer: "offer", result: "result"};
const LOOSE = new Set(["decision", "approval", "error", "interrupted", "action"]);
function nextTag(x) {
  const from = x.next?.from;
  if (LOOSE.has(from)) return {text: from.toUpperCase(), cls: `k-${from} link`, open: x.id};
  return NEXT_TAG[from] ? {text: NEXT_TAG[from], cls: "src"} : null;
}
// The Needs kind (an open ask), as a small boxed tag in capitals.
const needsTag = (x) => (x.needs?.kind ? {text: x.needs.kind.toUpperCase(), cls: `k-${x.needs.kind}`} : null);
const tagWidth = (tag, sc, text) => (tag ? text.width(tag.text, `600 ${TAG_FS * sc}px`) + (2 * TAG_PAD + TAG_GAP) * sc : 0);
function tagBox(s, tag, x, base, w, sc) {
  return s("g", {class: `kt ${tag.cls}`, dataset: tag.open ? {assistantOpen: tag.open} : undefined},
    tag.open ? s("title", {text: "open it in the Assistant"}) : null,
    s("rect", {x, y: base - TAG_FS * sc - 0.5 * sc, width: w - TAG_GAP * sc, height: TAG_FS * sc + 3 * sc, rx: 3 * sc}),
    s("text", {x: x + TAG_PAD * sc, y: base - 1 * sc, "font-size": TAG_FS * sc, text: tag.text}));
}

const planText = (x) => (x.plan?.total > 0 ? `${x.plan.done}/${x.plan.total}` + (x.plan.current ? ` · ${x.plan.current}` : "") : null);
// The slots, top to bottom. `text(x)` is null while the slot has no data: the slot is then not
// drawn.
const SLOTS = [
  {key: "now", label: "Now", text: (x) => x.now?.text || null, inf: (x) => x.now?.from === "activity"},
  {key: "needs", label: "Needs", text: (x) => x.needs?.text || null, tag: (x) => needsTag(x), wrap: () => true, bold: true},
  {key: "next", label: "Next", leanLabel: "→", text: (x) => x.next?.text || null, tag: nextTag, shown: (x) => !x.needs,
    stale: (x) => x.next?.stale === true, wrap: (x) => LOOSE.has(x.next?.from)},
  {key: "plan", label: "Plan", flag: "plan", text: planText, stale: (x) => x.plan?.stale === true},
];
// The + chips, each behind its flag (a setting). `chip(x)` gives the chip's text, or
// {text, tone, tip}, or null; a chip with no `chip` yet has no data built, and its flag is hidden
// in Settings. Plan is a chip only under the trail; with the slots it is the Plan slot.
const CI = {pass: "✓", fail: "✗", run: "…"};
const PLUS = [
  {flag: "plan", trail: true, chip: (x) => planText(x) && {text: planText(x), tone: x.plan.stale ? "stale" : null}},
  {flag: "youWrote", chip: (x) => (x.youWroteAt ? youWrote(x.youWroteAt) : null)},
  {flag: "pr", chip: (x) => x.pr && {
    text: `PR ${x.pr.number}` + (x.pr.state !== "open" ? ` ${x.pr.state}` : (x.pr.draft ? " draft" : "") + (x.pr.ci ? ` · CI ${CI[x.pr.ci]}` : "")),
    tone: x.pr.state !== "open" ? x.pr.state : x.pr.ci, tip: x.pr.url}},
  {flag: "files", chip: (x) => x.files && `${x.files.count} file${x.files.count === 1 ? "" : "s"} · ${x.files.last}`},
];
const chipOf = (c) => (typeof c === "string" ? {text: c} : c);

function ago(ts) {
  if (!ts) return "never";
  const secs = Math.max(0, Date.now() / 1000 - ts);
  if (secs < 90) return "now";
  const mins = secs / 60, hours = mins / 60, days = hours / 24;
  if (mins < 60) return Math.round(mins) + "m";
  if (hours < 48) return Math.round(hours) + "h";
  if (days < 400) return Math.round(days) + "d";
  return Math.round(days / 365) + "y";
}

function youWrote(ts) {
  const age = ago(ts);
  return age === "now" ? "you wrote just now" : `you wrote ${age} ago`;
}

const lastPart = (path) => (path || "").split("/").filter(Boolean).at(-1) || null;
// The line: your Description, else the ≈ Subject, else the agent's title, else what you wrote first.
const lineOf = (x) => ({text: x.lineFrom ? x.line : x.line.split("/").slice(-2).join("/"), inf: x.lineFrom === "subject",
  label: x.lineFrom === "subject" ? "Sub" : null});
const bare = (s) => s.replace(/^≈\s*/, "").trim().toLowerCase();
// [title, second line]. The second is the ≈ Session ask, in the Request ink, only when a model inferred
// it and it differs from the title. Title order "ask" puts it first. A second line that is the ask
// carries the label User, one that is the ≈ Subject carries Sub.
function titlesOf(x, order) {
  const line = lineOf(x);
  const ask = x.ask?.from === "sessionAsk" && x.ask.text && bare(x.ask.text) !== bare(line.text)
    ? {text: `≈ ${x.ask.text}`, inf: true, label: "User"} : null;
  if (!ask) return [line, null];
  return order === "ask" ? [ask, line] : [line, ask];
}

function stateBit(x, lean, pulled) {
  const age = ago(x.lastActivityAt);
  if (lean) {
    const usual = x.state === "running" || x.attention === "you";
    const old = x.lastActivityAt && Date.now() / 1000 - x.lastActivityAt >= 3600;
    return [usual ? null : x.state, old || x.attention === "you" ? age : null].filter(Boolean).join(" · ") || null;
  }
  const extra = [x.start, pulled].filter(Boolean);
  return [`${x.state} · ${age}` + (x.silent ? " silent" : ""), ...extra].join(" · ");
}

function flagsOf(hage) {
  const get = (key) => hage.settings.get(key);
  return {lean: get("lean") === true, on: (flag) => get(flag) === true, collapsed: get("children") === "collapsed",
    titleOrder: get("titleOrder"), full: get("fullText") === true};
}

// ---------------------------------------------------------------- children

// Needs you in a roll-up is the Lanes rule (`needsYou`): an open ask, or a red loose end.
const needOf = (x) => x.needsYou || null;
const urgentOf = (a, b) => (!a ? b : !b ? a : (b.tier ?? 4) < (a.tier ?? 4) ? b : a);

// A session's short label elsewhere on a card: its title, else (only a folder) its name.
const labelOf = (x) => (x.lineFrom ? x.line : x.name || lineOf(x).text);

// A child drawn away from its parent (`ctx.under` is not set) says whose child it is.
function kinOf(x, ctx) {
  if (!x.parentId || ctx.under) return null;
  const p = ctx.session(x.parentId);
  return p ? `${x.start === "fork" ? "⑂ fork of" : "↳ child of"} ${labelOf(p)}` : null;
}

// A parent's shown children, oldest first, each with its roll-up state: `you` when it or a
// session under it needs you (`need`: the most urgent, by tier), else `run` while it is alive, else `done`.
function kidsOf(x, ctx) {
  const under = new Map();
  for (const r of ctx.shown()) if (r.parentId) under.set(r.parentId, [...(under.get(r.parentId) || []), r]);
  const kids = under.get(x.id);
  if (!kids) return null;
  const need = (k, seen) => {
    if (seen.has(k.id)) return null;
    seen.add(k.id);
    return (under.get(k.id) || []).reduce((n, d) => urgentOf(n, need(d, seen)), needOf(k));
  };
  return [...kids].sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0)).map((k) => {
    const n = need(k, new Set());
    return {x: k, need: n, state: n ? "you" : k.liveness === "alive" ? "run" : "done"};
  });
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// The roll-up strip: the counts, then (folded) a chip per child; lean keeps only the counts and
// the chips of children that need you. Items flow left to right and wrap. Crimson (`sig`) is an
// open ask only; a red loose end takes its kind's colour (`k-<kind>`).
function stripOf(kids, folded, lean, room, sc, text) {
  const n = (st) => kids.filter((k) => k.state === st).length, forks = kids.filter((k) => k.x.start === "fork").length;
  const top = kids.reduce((a, k) => urgentOf(a, k.need), null);
  const fs = KIDS_FS * sc, gap = KIDS_GAP * sc;
  const counts = [
    {cls: "kn head", text: `${folded ? "▸" : "▾"} ${plural(kids.length, "child", "children")}`},
    ...[["you", "needs you"], ["run", "running"], ["done", "done"]].filter(([st]) => n(st))
      .map(([st, w]) => ({cls: st === "you" ? `kn you k-${top.kind}` : `kn ${st}`, text: `${n(st)} ${w}`})),
    ...(forks && !lean ? [{cls: "kn fk", text: `⑂ ${plural(forks, "fork", "forks")}`}] : []),
  ].map((c) => ({...c, w: text.width(c.text, `600 ${fs}px`)}));
  const chips = !folded ? [] : kids.filter((k) => !lean || k.state === "you").map((k) => {
    const label = text.fit(labelOf(k.x), KC_MAX * sc, fs);
    return {cls: k.need ? `kc you k-${k.need.kind}` : `kc ${k.state}`, text: label, tip: k.x.line, id: k.x.id, w: text.width(label, `500 ${fs}px`) + 10 * sc};
  });
  let at = 0, row = 0;
  const place = (it) => {
    if (at && at + it.w > room) { row += 1; at = 0; }
    const out = {...it, x: at, row};
    at += it.w + gap;
    return out;
  };
  const items = counts.map(place);
  if (chips.length) { row += 1; at = 0; }
  items.push(...chips.map(place));
  return {items, rows: row + 1, sig: top?.kind === "ask"};
}

// The card does not widen, so a word wider than `room` breaks: after its last / - _ . that fits,
// else at the last character that fits.
function wrapInside(text, s, room, font) {
  return text.wrap(s, room, font).flatMap((line) => {
    const out = [];
    while (line && text.width(line, font) > room) {
      let n = 1;
      while (n < line.length && text.width(line.slice(0, n + 1), font) <= room) n += 1;
      const soft = Math.max(...[..."/-_."].map((c) => line.lastIndexOf(c, n - 1)));
      const cut = soft > 0 ? soft + 1 : n;
      out.push(line.slice(0, cut));
      line = line.slice(cut);
    }
    return line ? [...out, line] : out;
  });
}

// SVG text does not wrap, so the card lays out its own lines and takes the size they need.
function layout(x, ctx, flags) {
  const {sc, text} = ctx, w = ctx.width, room = w - (LEAD + PAD_X) * sc, fs = FS * sc;
  const titleFont = `650 ${fs}px`, fullRoom = room;
  const [head, second] = titlesOf(x, flags.titleOrder);
  const wrapTitle = (s, inf, font, room = fullRoom) =>
    clampLines(text, wrapInside(text, s, room, font), flags.full && inf ? Infinity : TITLE_LINES, room, fs);
  const title = wrapTitle(head.text, head.inf, titleFont);
  const subW = second?.label ? CHIP_W * sc : 0, subRoom = room - (subW ? subW + CHIP_GAP * sc : 0);
  const sub = second ? {lines: wrapTitle(second.text, second.inf, `${fs}px`, subRoom), inf: second.inf, label: second.label, chipW: subW} : null;
  const trail = flags.on("trail") ? trailOf(x, flags, room - STEP_IN * sc, sc, text) : null;
  const slots = trail ? [] : SLOTS.flatMap((d) => {
    const t = d.text(x);
    if (!t || (d.shown && !d.shown(x)) || (d.flag && !flags.on(d.flag))) return [];
    const label = flags.lean ? (d.key === "now" ? null : d.leanLabel || d.label) : d.label;
    const chipW = label ? (label.length > 2 ? CHIP_W : 10) * sc : 0;
    const textRoom = room - chipW - (label ? CHIP_GAP * sc : 0);
    const font = `${d.bold ? 600 : 400} ${fs}px`;
    const tag = d.tag?.(x) || null;
    const tagW = tagWidth(tag, sc, text);
    const inf = Boolean(d.inf?.(x)), max = flags.full ? (inf ? Infinity : VERBATIM_LINES) : d.wrap?.(x) ? 2 : 1;
    const lines = max > 1 ? wrapAfter(text, t, textRoom, tagW, font, fs, max) : [text.fit(t, textRoom - tagW, fs)];
    return [{key: d.key, label, chipW, lines, tag, tagW, inf, stale: Boolean(d.stale?.(x))}];
  });
  const plus = plusOf(PLUS.filter((p) => p.chip && flags.on(p.flag) && (trail || !p.trail)).map((p) => p.chip(x)).filter(Boolean)
    .map(chipOf), flags.full, room, sc, text);
  const kinText = kinOf(x, ctx), kin = !kinText ? null
    : flags.full ? clampLines(text, wrapInside(text, kinText, room, `${KIN_FS * sc}px`), VERBATIM_LINES, room, KIN_FS * sc)
      : [text.fit(kinText, room, KIN_FS * sc)];
  const kids = kidsOf(x, ctx);
  const folded = typeof ctx.folded === "boolean" ? ctx.folded : flags.collapsed;
  const strip = kids ? stripOf(kids, folded, flags.lean, room, sc, text) : null;
  const foot = footOf(x, flags, ctx, room);
  const lines = (kin ? kin.length * KIN_PITCH : 0) + (strip ? KIDS_GAP + strip.rows * KIDS_PITCH : 0) + title.length * TITLE_PITCH
    + (sub ? sub.lines.length * TITLE_PITCH : 0)
    + (trail ? SLOT_GAP + trail.reduce((n, r) => n + r.lines.length * SLOT_PITCH, 0) : 0) + slots.reduce((n, s) => n + s.lines.length * SLOT_PITCH + SLOT_GAP, 0)
    + plus.h / sc + FOOT_GAP + foot.lines.length * FOOT_PITCH;
  return {kin, title, titleInf: head.inf, sub, slots, trail, plus, foot, strip, w, h: Math.max(NODE_MIN, PAD_TOP + lines + PAD_BOT) * sc};
}

// The trail: the end lines of the last finished turns, with Now after them while a turn runs;
// the newest is the current step. Then the Needs line of a waiting session, else Next. Lean
// keeps one step. Null (the card keeps its slots) until a turn has an end line.
function trailOf(x, flags, room, sc, text) {
  const steps = x.trail?.steps || [];
  if (!steps.length) return null;
  const fs = FS * sc, keep = flags.lean ? 1 : 3;
  const running = x.liveness === "alive" && x.trail.open && !x.needs && x.now;
  // A step is a model's end line (`model`); the running Now is one only when it is the ≈ Activity.
  const past = [...steps.map((t) => ({text: t.text, inf: false, model: true})),
    ...(running ? [{text: x.now.text, inf: x.now.from === "activity", model: x.now.from === "activity"}] : [])].slice(-keep);
  const rows = past.map((p, i) => ({cls: !x.needs && i === past.length - 1 ? "step cur" : "step",
    lines: flags.full ? clampLines(text, wrapInside(text, p.text, room, `${fs}px`), p.model ? Infinity : VERBATIM_LINES, room, fs)
      : [text.fit(p.text, room, fs)], inf: p.inf}));
  const tagged = (cls, label, tag, t, wrap, weight = 600) => {
    const labelW = label ? text.width(label, `600 ${TAG_FS * sc}px`) + TAG_GAP * sc : 0;
    const tagW = tagWidth(tag, sc, text), max = flags.full ? VERBATIM_LINES : wrap ? 2 : 1;
    const lines = max > 1 ? wrapAfter(text, t, room, labelW + tagW, `${weight} ${fs}px`, fs, max)
      : [text.fit(t, room - labelW - tagW, fs)];
    return {cls, label, labelW, tag, tagW, lines, inf: false};
  };
  let end = null;
  if (x.needs) end = tagged("step ask", null, needsTag(x), x.needs.text, true);
  else if (x.next?.text) {
    end = tagged(x.next.stale ? "step nx stale" : "step nx", flags.lean ? "→" : "next", nextTag(x), x.next.text, LOOSE.has(x.next.from), 400);
  }
  if (end) {
    if (rows.length) rows[rows.length - 1].cls += " pre-nx";
    rows.push(end);
  }
  return rows;
}

// The first `max` lines; the last one kept ends with … when more did not fit.
function clampLines(text, lines, max, room, fs) {
  if (lines.length <= max) return lines;
  const keep = max - 1, cut = text.fit(lines.slice(keep).join(" "), room, fs);
  return [...lines.slice(0, keep), cut.endsWith("…") ? cut : `${lines[keep]}…`];
}

// `max` lines at most (Infinity: all); the first starts after the kind tag, so it has `tagW` less room.
function wrapAfter(text, t, room, tagW, font, fs, max) {
  if (!tagW) return clampLines(text, wrapInside(text, t, room, font), max, room, fs);
  const [head = ""] = wrapInside(text, t, room - tagW, font);
  const rest = head.endsWith("…") ? "" : t.slice(head.length).trim();
  return [head, ...(rest ? clampLines(text, wrapInside(text, rest, room, font), max - 1, room, fs) : [])];
}

// Chip and footer text is mono, 0.6 em a character: wrap it by characters, at a space where it
// can. The first line has `first` characters, the others `max`.
function monoWrap(t, max, first = max) {
  const out = [];
  let line = "";
  const room = () => (out.length ? max : first);
  for (const word of t.split(" ")) {
    const next = line ? `${line} ${word}` : word;
    if (next.length <= room()) { line = next; continue; }
    if (line) out.push(line);
    line = word;
    while (line.length > room()) { const n = Math.max(1, room()); out.push(line.slice(0, n)); line = line.slice(n); }
  }
  return line ? [...out, line] : out;
}
const monoClamp = (lines, max) => (lines.length <= max ? lines : [...lines.slice(0, max - 1), `${lines[max - 1].slice(0, -1)}…`]);

// The + chips, placed left to right on one row. With `full` they wrap to new rows, and a chip
// wider than the card wraps its own text to VERBATIM_LINES at most. `h` is the height they take, scaled.
function plusOf(plus, full, room, sc, text) {
  if (!plus.length) return {chips: [], h: 0};
  const fsP = PLUS_FS * sc, pad = 10 * sc, gap = 4 * sc, lineH = 10 * sc, rowGap = 3 * sc;
  let at = 0, y = 0, rowH = 0;
  const chips = plus.map((c) => {
    const lines = full ? monoClamp(monoWrap(c.text, Math.floor((room - pad) / (0.6 * fsP))), VERBATIM_LINES) : [c.text];
    const w = (full ? Math.max(...lines.map((l) => l.length)) * 0.6 * fsP : text.width(c.text, `500 ${fsP}px`)) + pad;
    const ht = 12 * sc + (lines.length - 1) * lineH;
    if (full && at && at + w > room) { at = 0; y += rowH + rowGap; rowH = 0; }
    const out = {...c, lines, x: at, y, w, ht};
    at += w + gap;
    rowH = Math.max(rowH, ht);
    return out;
  });
  return {chips, h: y + rowH + (PLUS_PITCH - 12) * sc};
}

// The footer: model · repo · ticket · branch · name, with the state on the first line's right.
function footOf(x, flags, ctx, room) {
  const {sc, text} = ctx, ffs = FOOT_FS * sc;
  const st = stateBit(x, flags.lean, ctx.pulled);
  const stW = st ? text.width(st, `600 ${ffs}px`) + 6 * sc : 0;
  const model = x.model?.name || x.model?.model || null;
  const where = [model, lastPart(x.cwd), x.ticket, flags.lean ? null : x.branch, x.name].filter(Boolean).join(" · ");
  if (!where) return {lines: [null], st};
  if (!flags.full) return {lines: [text.fit(where, room - stW, ffs, 0.6)], st};
  const per = 0.6 * ffs;
  return {lines: monoClamp(monoWrap(where, Math.floor(room / per), Math.floor((room - stW) / per)), VERBATIM_LINES), st};
}

function agentIcon(session, x, y, size, ctx) {
  const s = ctx.svg, a = ctx.agentIcon(session.agent), r = size / 2;
  const icon = s("image", {class: "agimg", href: a.href, x, y, width: size, height: size});
  icon.addEventListener("error", () => icon.replaceWith(
    s("circle", {class: "glyph-bg", cx: x + r, cy: y + r, r, fill: a.color}),
    s("text", {class: "glyph", x: x + r, y: y + r * 1.4, "font-size": size * 0.9, "text-anchor": "middle", text: a.glyph})),
  {once: true});
  return s("g", {class: "agicon"}, s("title", {text: session.model?.label || session.agent}), icon);
}

function draw(hage, x, box, ctx) {
  const flags = flagsOf(hage), {sc, svg: s, text} = ctx, L = ctx.measured;
  const PW = box.w, PH = box.h, left = box.cx - PW / 2, top = box.cy - PH / 2;
  const fs = FS * sc, tx = left + LEAD * sc, room = PW - (LEAD + PAD_X) * sc;
  const edge = (cls, gap) => s("rect", {class: cls, x: left - gap, y: top - gap,
    width: PW + 2 * gap, height: PH + 2 * gap, rx: 10 * sc + gap, pathLength: "100"});
  let y = top + PAD_TOP * sc;
  let kin = null;
  if (L.kin) {
    kin = L.kin.map((t) => {
      y += KIN_PITCH * sc;
      return s("text", {class: "kin", x: tx, y: y - 3.4 * sc, "font-size": KIN_FS * sc, text: t});
    });
  }
  const title = L.title.map((t) => {
    y += TITLE_PITCH * sc;
    return s("text", {class: "ttl" + (L.titleInf ? " inf" : ""), x: tx, y: y - 3.6 * sc, "font-size": fs, text: t});
  });
  if (L.sub) {
    const {chipW, label} = L.sub, ink = tx + (chipW ? chipW + CHIP_GAP * sc : 0), y0 = y;
    L.sub.lines.forEach((t) => {
      y += TITLE_PITCH * sc;
      title.push(s("text", {class: "ttl2" + (L.sub.inf ? " inf" : ""), x: ink, y: y - 3.4 * sc, "font-size": FS * sc, text: t}));
    });
    if (label) {
      title.push(s("g", {class: `slot ${label.toLowerCase()}`},
        s("rect", {class: "chip", x: tx, y: y0 + 1.5 * sc, width: chipW, height: (SLOT_PITCH - 1) * sc, rx: 4 * sc}),
        s("text", {class: "chip-t", x: tx + chipW / 2, y: y0 + TITLE_PITCH * sc - 3.4 * sc, "font-size": FS * sc, "text-anchor": "middle", text: label})));
    }
  }
  const slots = L.slots.map((sl) => {
    const y0 = y + SLOT_GAP * sc, cx = tx + sl.chipW / 2, ink = tx + sl.chipW + (sl.label ? CHIP_GAP * sc : 0);
    y = y0 + sl.lines.length * SLOT_PITCH * sc;
    const base = y0 + SLOT_PITCH * sc - 4 * sc;
    return s("g", {class: `slot ${sl.key}` + (sl.stale ? " stale" : "")},
      sl.label && sl.chipW > 10 * sc ? s("rect", {class: "chip", x: tx, y: y0 + 1 * sc, width: sl.chipW, height: SLOT_PITCH * sc - 1 * sc, rx: 4 * sc}) : null,
      sl.label ? s("text", {class: "chip-t", x: cx, y: base, "font-size": fs, "text-anchor": "middle", text: sl.label}) : null,
      sl.tag ? tagBox(s, sl.tag, ink, base, sl.tagW, sc) : null,
      sl.lines.map((t, i) => s("text", {class: "slot-t" + (sl.inf ? " inf" : ""), x: ink + (i ? 0 : sl.tagW), y: base + i * SLOT_PITCH * sc, "font-size": fs, text: t})));
  });
  let trail = null;
  if (L.trail) {
    y += SLOT_GAP * sc;
    const r = DOT / 2 * sc, ink = tx + STEP_IN * sc;
    trail = s("g", {class: "trail"}, s("title", {text: "≈ each step is a model's line for how a turn ended"}), L.trail.map((row, i) => {
      const y0 = y, cy = y0 + SLOT_PITCH * sc / 2, base = y0 + SLOT_PITCH * sc - 4 * sc;
      y += row.lines.length * SLOT_PITCH * sc;
      const last = i === L.trail.length - 1, at = ink + (row.labelW || 0);
      return s("g", {class: row.cls},
        last ? null : s("line", {class: "link", x1: tx + r, x2: tx + r, y1: cy + r, y2: y + SLOT_PITCH * sc / 2 - r}),
        s("circle", {class: "dot", cx: tx + r, cy, r: r - 0.5 * sc}),
        row.label ? s("text", {class: "nx-l", x: ink, y: base, "font-size": TAG_FS * sc, text: row.label}) : null,
        row.tag ? tagBox(s, row.tag, at, base, row.tagW, sc) : null,
        row.lines.map((t, j) => s("text", {class: "tr-t" + (row.inf ? " inf" : ""), x: j ? ink : at + (row.tagW || 0),
          y: base + j * SLOT_PITCH * sc, "font-size": FS * sc, text: t})));
    }));
  }
  let plus = null;
  if (L.plus.chips.length) {
    const fsP = PLUS_FS * sc, y0 = y + 1.5 * sc;
    plus = s("g", {class: "plus"}, L.plus.chips.map(({lines, tone, tip, x: at, y: cy, w, ht}) =>
      s("g", {class: tone ? `plus-chip ${tone}` : "plus-chip"},
        tip ? s("title", {text: tip}) : null,
        s("rect", {x: tx + at, y: y0 + cy, width: w, height: ht, rx: 5 * sc}),
        lines.map((t, i) => s("text", {x: tx + at + 5 * sc, y: y0 + cy + (8.7 + i * 10) * sc, "font-size": fsP, text: t})))));
    y += L.plus.h;
  }
  let strip = null;
  if (L.strip) {
    const y0 = y + KIDS_GAP * sc * 0.6, fs = KIDS_FS * sc, ht = KC_H * sc;
    strip = s("g", {class: "kids" + (L.strip.sig ? " sig" : "")},
      s("line", {class: "kids-rule", x1: tx, x2: tx + room, y1: y0, y2: y0}),
      L.strip.items.map((it) => {
        const ry = y0 + 2 * sc + it.row * KIDS_PITCH * sc;
        if (it.cls.startsWith("kn")) return s("text", {class: it.cls, x: tx + it.x, y: ry + ht - 3 * sc, "font-size": fs, text: it.text});
        return s("g", {class: it.cls, dataset: {kid: it.id}}, s("title", {text: it.tip}),
          s("rect", {x: tx + it.x, y: ry + 1 * sc, width: it.w, height: ht, rx: ht / 2}),
          s("text", {x: tx + it.x + 5 * sc, y: ry + ht - 2.2 * sc, "font-size": fs, text: it.text}));
      }));
    y += (KIDS_GAP + L.strip.rows * KIDS_PITCH) * sc;
  }
  const footY = y + (FOOT_GAP + FOOT_PITCH) * sc - 3 * sc, ffs = FOOT_FS * sc, {st} = L.foot;
  const tip = [x.agent, x.model?.label, x.cwd, x.branch, x.id].filter(Boolean).join(" · ");
  return s("g", {},
    s("title", {text: tip}),
    ctx.halo ? s("g", {class: "halo", style: ctx.glow ? `${ctx.halo};--halo-c:var(--glow-${ctx.glow.state})` : ctx.halo},
      edge("halo-base", 8 * sc), edge("halo-run", 8 * sc)) : s("g", {class: "part-none"}),
    ctx.picked ? s("rect", {class: "ring", x: left - 4, y: top - 4, width: PW + 8, height: PH + 8, rx: 10 * sc + 4}) : s("g", {class: "part-none"}),
    s("rect", {class: "under", x: left, y: top, width: PW, height: PH, rx: 10 * sc}),
    s("rect", {class: "plate", x: left, y: top, width: PW, height: PH, rx: 10 * sc}),
    kin, title, slots, trail, plus, strip,
    agentIcon(x, left + (NODE_MIN - ICON) / 2 * sc, top + (NODE_MIN - ICON) / 2 * sc, ICON * sc, ctx),
    L.foot.lines.map((t, i) => (t ? s("text", {class: "foot", x: tx, y: footY + i * FOOT_PITCH * sc, "font-size": ffs, text: t}) : null)),
    st ? s("text", {class: "st", x: left + PW - PAD_X * sc, y: footY, "font-size": ffs, "text-anchor": "end", text: st}) : null,
    x.attention === "unseen" ? unseenDot(left + PW, top, sc, s) : null);
}

// A loose end you have not seen: an ink dot, not crimson, which only an ask takes.
function unseenDot(right, top, sc, s) {
  const r = 4 * sc;
  return s("circle", {class: "unseen-dot", cx: right - r * 2.6, cy: top + r * 2.6, r},
    s("title", {text: "unseen result: its last turn left you something (a loose end)"}));
}

// The start mark, a top-left corner mark of a child: how it began. Icons are drawn in a 12-unit box.
const START = {
  fork: ["a fork: it began with its parent's conversation", (s) => [
    s("circle", {cx: 3.5, cy: 2.5, r: 1.5}), s("circle", {cx: 3.5, cy: 9.5, r: 1.5}),
    s("circle", {cx: 8.5, cy: 4.5, r: 1.5}), s("path", {d: "M3.5 4V8M8.5 6c0 2-5 1.5-5 2"})]],
  seeded: ["seeded: its first prompt carried its parent's context as text", (s) => [
    s("path", {d: "M3 1.5h4.2L9.5 3.8v6.7H3z"}), s("path", {d: "M4.6 5.3h3.3M4.6 7.1h3.3M4.6 8.9h2.2"})]],
  blank: ["blank: it began with no conversation", (s) => [
    s("circle", {cx: 6, cy: 6, r: 3.6, "stroke-dasharray": "1.6 1.4"})]],
};

const startOf = (x) => START[x.start] || START.blank;

// The clear bead, a top-right corner mark: a press wipes the session's loose ends.
const SCRUB_MS = 260, scrubbed = new Map();

// A press redraws the nodes, so the scrub is a CSS animation that each redraw picks up where it is.
function scrubStyle(id, reach) {
  const age = Date.now() - (scrubbed.get(id) ?? -Infinity);
  return age < SCRUB_MS ? `--reach:${reach}px;animation:clear-scrub ${SCRUB_MS}ms ease-in-out ${-age}ms 1 both` : null;
}

// An eraser over a baseline, in a 12-unit box.
const clearIcon = (id) => (s) => [
  s("g", {transform: "translate(6 5.6) rotate(-38)"},
    s("g", {class: "clear-scrub", style: scrubStyle(id, 2.6)},
      s("rect", {class: "clear-body", x: -3.4, y: -1.9, width: 6.8, height: 3.8, rx: 1.1}),
      s("rect", {class: "clear-tip", x: -3.4, y: -1.9, width: 3, height: 3.8, rx: 1.1}))),
  s("path", {class: "clear-line", d: "M2.6 9.3H9.4"})];

export default function register(hage) {
  hage.slot("node", {
    measure: (x, ctx) => layout(x, ctx, flagsOf(hage)),
    draw: (x, box, ctx) => draw(hage, x, box, ctx),
  }, {public: true});
  hage.session.corner("start", {
    corner: "top-left", order: 0,
    // A child that waits on you (an open ask) has its start mark in the signal colour.
    marks: (x) => (x.start ? [{key: "start", icon: startOf(x)[1], title: startOf(x)[0], signal: x.waitsOnYou}] : []),
    card: (x, key, ctx) => {
      const parent = x.parentId && ctx.session(x.parentId);
      return [ctx.html("b", {text: startOf(x)[0]}),
        parent ? ctx.html("div", {text: `Parent: ${labelOf(parent)}`}) : null];
    },
  });
  hage.session.corner("clear", {
    corner: "top-right", order: 0,
    marks: (x) => (x.looseEnd ? [{key: "clear", icon: clearIcon(x.id), title: "Clear the loose end"}] : []),
    press: (x) => {
      scrubbed.set(x.id, Date.now());
      setTimeout(() => hage.ext("assistant").call("dismissSession", {sessionId: x.id}).catch(() => {}), SCRUB_MS);
    },
    card: (x, key, ctx) => [ctx.html("b", {text: "Clear the loose end"}),
      ctx.html("div", {text: "Press to wipe this session's loose ends. Its asks stay."})],
  });
}
