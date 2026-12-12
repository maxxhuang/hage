// The picked session's background jobs in its panel, after its subagents. It reads
// `session.backgroundJobs` every 5 s while the session is alive; one time else. No job: no section.
// On the node, a rail of its running jobs from the session form's `jobs` (the row field, #585).

const FRESH_MS = 5000;
const STATES = ["running", "failed", "stopped", "done", "ended"];
// After `subagents` (100) at the same anchor.
const ORDER = 110;

const got = new Map();   // sessionId → {reply, at, loading, error, alive}

const stateOf = (j) => (STATES.includes(j.state) ? j.state : "running");

function span(seconds) {
  const s = Math.max(0, seconds);
  for (const [unit, size] of [["d", 86400], ["h", 3600], ["m", 60]]) {
    if (s >= size) return `${Math.round(s / size)} ${unit}`;
  }
  return `${Math.round(s)} s`;
}
const age = (j, now) => (!j.startedAt ? "" : j.endedAt ? `ran ${span(j.endedAt - j.startedAt)}` : span(now - j.startedAt));

// null: nothing to show.
export function view(reply, now) {
  const jobs = reply?.readable === false ? [] : reply?.backgroundJobs || [];
  if (!jobs.length) return null;
  const rows = [...jobs].sort((a, b) => (a.startedAt || 0) - (b.startedAt || 0)).map((j) => ({
    id: j.id, label: j.label || j.command || j.id || "unknown", how: j.how || "",
    kind: j.kind === "process" ? "process" : "", state: stateOf(j),
    exit: Number.isInteger(j.exitCode) ? `exit ${j.exitCode}` : "", age: age(j, now), output: j.output || "",
    note: j.note || "", subagent: j.subagentId ? j.subagentLabel : ""}));
  return {heading: `background jobs (${jobs.length})`, rows};
}

function body(sid, ctx) {
  const h = ctx.html, mine = got.get(sid);
  const v = view(mine?.reply, Date.now() / 1000);
  if (!v) return [];
  const row = (r) => h("li", {class: `job-l job-${r.state}`},
    h("div", {class: "job-top"},
      h("span", {class: "job-name", title: r.label, text: r.label}),
      h("span", {class: "job-state", text: r.state}),
      h("span", {class: "job-exit mono", text: r.exit}),
      h("span", {class: "job-age mono", text: r.age})),
    h("div", {class: "job-bottom"},
      h("span", {class: "job-how mono", text: r.how}),
      r.kind ? h("span", {class: "job-kind mono", text: r.kind}) : null,
      r.subagent ? h("span", {class: "job-sub", title: "started by this subagent", text: `in ${r.subagent}`}) : null,
      h("span", {class: "job-out mono", title: r.output, text: r.output})),
    r.note ? h("div", {class: "job-note", text: r.note}) : null);
  return [h("ol", {class: "job-list"}, v.rows.map(row)),
    mine.error ? h("div", {class: "job-err", text: `not read again: ${mine.error}`}) : null];
}

// ---------------------------------------------------------------- the job rail on the node

// A copy of fleet.js PH_BASE: a session node's least height, before scaling: the agent icon's column.
const PH_BASE = 58;
// Unscaled heights, as the subagents rail: the top gap, a pill and its gap, the "+N more" line.
const FOLD = 4, RAIL_TOP = 6, PILL = 21, MORE_H = 16;
const OPEN = "click: open its session at Activity";

// A fold that would hide only one pill shows it instead.
export function rail(running) {
  const all = running?.jobs || [];
  if (all.length <= FOLD + 1) return {rows: all, more: []};
  return {rows: all.slice(0, FOLD), more: all.slice(FOLD)};
}
export function room(running) {
  const {rows, more} = rail(running);
  return rows.length ? RAIL_TOP + rows.length * PILL + (more.length ? MORE_H : 0) : 0;
}

const labelOf = (j) => j.label || j.id || "unknown";
const ageNow = (j) => (j.startedAt ? span(Date.now() / 1000 - j.startedAt) : "");

function edge(hage) {
  function draw(x, at, ctx) {
    const {rows, more} = rail(x.jobs);
    if (!rows.length) return null;
    const s = ctx.svg, {l, w, sc} = at, t = ctx.room?.t ?? at.b, g = s("g", {class: "jobs"});
    const x0 = l + 0.5 * PH_BASE * sc, ph = 17 * sc, gap = (PILL - 17) * sc, pl = x0 + 11 * sc, pw = l + w - pl;
    const cy = (i) => t + RAIL_TOP * sc + i * (ph + gap) + ph / 2;
    const last = more.length ? cy(rows.length) - 2 * sc : cy(rows.length - 1);
    g.append(s("rect", {class: "under", x: x0 - 6 * sc, y: t, width: l + w - x0 + 6 * sc, height: room(x.jobs) * sc, rx: 6 * sc}),
      s("path", {class: "jrail", d: `M${x0} ${t}V${last}`}),
      s("path", {class: "jrail-end", d: `M${x0 - 4 * sc} ${last}H${x0 + 4 * sc}`}));
    rows.forEach((j, i) => {
      const y = cy(i), when = ageNow(j);
      const aw = when ? ctx.text.width(when, `400 ${9.5 * sc}px`) + 8 * sc : 0;
      g.append(s("path", {class: "jrail-stub", d: `M${x0} ${y}H${pl}`}), ctx.part(s("g", {class: "jobn", dataset: {job: j.id}},
        s("rect", {class: "jpill", x: pl, y: y - ph / 2, width: pw, height: ph, rx: 3 * sc}),
        s("path", {class: "jmark", d: `M${pl + 6 * sc} ${y - 3 * sc}L${pl + 9.5 * sc} ${y}L${pl + 6 * sc} ${y + 3 * sc}`}),
        s("text", {class: "jn-name", x: pl + 15 * sc, y: y + 3.6 * sc, "font-size": 10.5 * sc,
          text: ctx.text.clip(labelOf(j), pw - 22 * sc - aw, `500 ${10.5 * sc}px`)}),
        when ? s("text", {class: "jn-age", x: pl + pw - 7 * sc, y: y + 3.4 * sc, "text-anchor": "end", "font-size": 9.5 * sc, text: when}) : null)));
    });
    if (more.length) {
      const y = cy(rows.length) - 2 * sc;
      g.append(ctx.part(s("g", {class: "jobx"}, s("rect", {class: "jn-hit", x: pl, y: y - 7 * sc, width: pw, height: 14 * sc}),
        s("text", {class: "jn-more", x: pl + 4 * sc, y: y + 3.5 * sc, "font-size": 10 * sc, text: `+${more.length} more`}))));
    }
    return g;
  }

  function card(x, el, ctx) {
    const h = ctx.html, {more} = rail(x.jobs);
    if (el.dataset.job) {
      const j = (x.jobs?.jobs || []).find((v) => v.id === el.dataset.job);
      if (!j) return null;
      return [h("b", {text: labelOf(j)}),
        h("div", {class: "jobcard-m", text: ["running", ageNow(j), j.subagentLabel ? `in ${j.subagentLabel}` : null].filter(Boolean).join(" · ")}),
        h("div", {class: "nowords", text: OPEN})];
    }
    return [h("b", {text: `${more.length} more job${more.length === 1 ? "" : "s"}`}),
      h("div", {class: "jobcard-m", text: more.map(labelOf).join(" · ")}),
      h("div", {class: "nowords", text: OPEN})];
  }

  hage.session.edge("jobs", {
    measure: (x, ctx) => room(x.jobs) * ctx.sc,
    draw, card,
    press: (x, el, e, ctx) => ctx.open(x.id, e, {tab: "activity"}),
  });
}

export default function register(hage) {
  edge(hage);

  function read(session, done) {
    const sid = session.id, alive = session.liveness === "alive", mine = got.get(sid);
    if (mine?.loading) return;
    if (mine && mine.alive === alive && (!alive || Date.now() - mine.at < FRESH_MS)) return;
    got.set(sid, {...mine, loading: true});
    hage.core.call("session.backgroundJobs", {sessionId: sid})
      .then((reply) => got.set(sid, {reply, at: Date.now(), alive}))
      .catch((err) => got.set(sid, {...mine, at: Date.now(), alive, error: err.message || String(err)}))
      .finally(done);
  }

  hage.panel.section({key: "list", at: "activity", order: ORDER,
    title: (session) => view(got.get(session.id)?.reply, Date.now() / 1000)?.heading || "background jobs",
    mount: (el, ctx) => {
      let now = ctx;
      const draw = () => el.replaceChildren(...body(now.session.id, now).filter(Boolean));
      const show = (c) => { now = c; read(c.session, draw); draw(); };
      show(ctx);
      return {update: show};
    }});
}
