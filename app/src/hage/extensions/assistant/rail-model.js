// What the Rail shows, as data: the tiers, a row's words, the marked quote, the strip and the
// width rules. No page here, so the node tests read it as it is.

export const TIERS = [
  {tier: 1, title: "Asks", kind: "ask"},
  {tier: 2, title: "Decisions and approvals", kind: "decision"},
  {tier: 3, title: "Errors and cut turns", kind: "error"},
  {tier: 4, title: "Actions for you", kind: "action"},
  {tier: 5, title: "Offers", kind: "offer"},
  {tier: 6, title: "Results to review", kind: "result"},
  {tier: 7, title: "Running", kind: "running"},
];

export const KIND_NAMES = {
  ask: "ask", decision: "decision", approval: "approval", error: "error", interrupted: "interrupted",
  action: "action", offer: "offer", result: "result to review", promoted: "approval · promoted", running: "running turn",
  job: "running job",
};

// A count's name for a kind, where it is not the kind's name: "1 result", "2 results".
const COUNT_NAMES = {result: "result"};
export const kindCount = (n, kind) => {
  const name = COUNT_NAMES[kind] || KIND_NAMES[kind] || kind;
  return `${n} ${name}${n === 1 ? "" : "s"}`;
};

export const FOUND_BY = {
  regex: "the phrase check", jev: "Jev", model: "the model", ended: "how the turn ended",
  report: "the turn's report",
};

export const WIDTH = {default: 490, min: 280, strip: 52, fleet: 400, gap: 24, snap: 40, step: 24, list: 320, panel: 320};

// A session's title is its line as its node shows it: the folder's last two parts when the line
// has no source. The name is a handle, not the title.
export function fullSessionTitle(form, sid) {
  const id = sid.slice(2, 10);
  if (!form) return id;
  const text = form.lineFrom ? form.line : (form.line || "").split("/").slice(-2).join("/");
  return text || id;
}

export function sessionTitle(form, sid) {
  const text = fullSessionTitle(form, sid);
  return text.length > 52 ? `${text.slice(0, 51)}…` : text;
}

// The queue (ranked by the daemon) grouped by tier; a tier with no item is left out.
export function tiers(items) {
  return TIERS.map((t) => ({...t, items: items.filter((i) => i.tier === t.tier)})).filter((t) => t.items.length);
}

// Not queue items: no count, strip or banner reads them, and an open one is not marked seen.
const NOT_QUEUED = new Set(["running", "job"]);
export const notQueued = (row) => NOT_QUEUED.has(row.kind);

export const runningRows = (running) => running.map((r) =>
  ({id: `running/${r.sessionId}`, sessionId: r.sessionId, agent: r.agent, kind: "running", tier: 7, at: r.startedAt}));

// A session's background jobs while no real turn runs, as its Job glow (`jobs` is the
// background-jobs row field; `labels` newest first). A loose end of the same session keeps its own row.
export const jobRows = (forms) => forms.filter((f) => f.jobs && !f.realTurn).map((f) =>
  ({id: `job/${f.id}`, sessionId: f.id, agent: f.agent, kind: "job", tier: 7, at: f.jobs.jobs[0]?.startedAt ?? null,
    labels: f.jobs.jobs.map((j) => j.label)}));

// The count comes first: the row clips its end.
export const jobWhat = ({labels}) => (labels.length > 1 ? `running ${labels.length} jobs, newest: ${labels[0]}` : `running a job: ${labels[0]}`);

// The row's hover: every running job's label, newest first, one a line.
export const jobTitle = (row) => row.labels.join("\n");

// How long a turn has run: "42 s", "4 min", "2 h 17 min".
export function ran(at, now) {
  const s = Math.floor(Math.max(0, now - at));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

// A promoted offer keeps the gift with the up-arrow: you see that a rule ranked it.
export function iconKind(item, part = null) {
  const kind = (part || item).kind;
  return kind === "approval" && item.rule && (!part || part === item.items.find((p) => p.kind === "approval"))
    ? "promoted" : kind;
}

// The kind chips of an item: one per kind, with how many of its parts have that kind. `mark` is
// the kind its words have in the quote.
export function chipGroups(item) {
  if (!item.items.length) return [{kind: item.kind, mark: item.kind, n: 1}];
  const groups = new Map();
  for (const p of item.items) {
    const kind = iconKind(item, p);
    const g = groups.get(kind) ?? groups.set(kind, {kind, mark: p.kind, n: 0}).get(kind);
    g.n += 1;
  }
  return [...groups.values()];
}

export const isUnseen = (item) => item.seenAt === null || item.seenAt === undefined;

// One line for the row: the agent's words of its first part, the reason, or the ask's tool.
export function whatOf(item) {
  if (item.kind === "ask") {
    const call = item.ask?.toolCall || {};
    return call.title || call.rawInput?.command || call.name || "a tool waits for your answer";
  }
  return item.items.find((p) => p.quote)?.quote || item.reason || KIND_NAMES[item.kind];
}

// The tail with each part's quote marked where it stands: [{text, kind}] where kind is null for
// plain text. A quote not found in the tail is shown alone, marked. `cut` says the turn stopped.
export function quoteParts(tail, parts, {interrupted = false} = {}) {
  const marks = parts.filter((p) => p.quote);
  if (!tail) return {parts: marks.map((p) => ({text: p.quote, kind: p.kind})), clipped: false, cut: interrupted};
  const at = marks.map((p) => {
    const k = p.kind === "interrupted" ? tail.lastIndexOf(p.quote) : tail.indexOf(p.quote);
    return {a: k, b: k + p.quote.length, kind: p.kind, quote: p.quote};
  });
  const missing = at.filter((m) => m.a < 0);
  const found = at.filter((m) => m.a >= 0).sort((x, y) => x.a - y.a);
  const out = [];
  let k = 0;
  for (const m of found) {
    if (m.a < k) continue;
    if (m.a > k) out.push({text: tail.slice(k, m.a), kind: null});
    out.push({text: tail.slice(m.a, m.b), kind: m.kind});
    k = m.b;
  }
  if (k < tail.length) out.push({text: tail.slice(k), kind: null});
  return {parts: [...missing.map((m) => ({text: m.quote, kind: m.kind})), ...out], clipped: true, cut: interrupted};
}

// Where an item came from, in words: [found, rule?, late?].
export function provenance(item) {
  if (item.kind === "ask") return {found: "an ask: the agent waits for your answer · not inferred", rule: null, late: false};
  const checks = (item.found || "").split("+").filter(Boolean).map((c) => FOUND_BY[c] || c);
  return {
    found: `inferred · found by ${checks.length ? checks.join(" and ") : "the loose-end check"}`,
    rule: item.rule || null,
    late: Boolean(item.late),
  };
}

// The collapsed strip: one group per kind, in rank order, with its count and unseen count.
export function stripGroups(items) {
  const groups = [];
  for (const i of items) {
    let g = groups.find((x) => x.kind === i.kind);
    if (!g) groups.push(g = {kind: i.kind, icon: iconKind(i), items: [], unseen: 0});
    g.items.push(i);
    if (isUnseen(i) && i.kind !== "ask") g.unseen++;
  }
  return groups;
}

// The widest the rail may be: 60 % of the window, the fleet keeps its 400 px, and `reserved` (the sidebar and
// the list, in Three panes) stays in view.
export const maxWidth = (viewport, reserved = 0) =>
  Math.max(WIDTH.min, Math.min(viewport * 0.6, viewport - WIDTH.fleet - WIDTH.gap, viewport - reserved));
// Three panes keeps the sidebar, the list's 320 px and the inspector's 320 px floor beside the rail, open or not.
export const reservedWidth = (layout, side) => (layout === "panes" ? side + WIDTH.list + WIDTH.panel : 0);
export const clampWidth = (w, viewport, reserved = 0) => Math.round(Math.max(WIDTH.min, Math.min(maxWidth(viewport, reserved), w)));

// Past the minimum the edge resists more the further you pull (a rubber band).
export const rubber = (over, dim = WIDTH.min, c = 0.55) => (over * dim * c) / (dim + c * Math.abs(over));

// A drag's width on screen and, at release, what it becomes: a width, or the strip.
export function dragged(raw, viewport, reserved = 0) {
  if (raw >= WIDTH.min) return {shown: clampWidth(raw, viewport, reserved), collapse: false};
  return {shown: Math.max(WIDTH.strip, WIDTH.min - rubber(WIDTH.min - raw)), collapse: raw < WIDTH.min - WIDTH.snap};
}

// A short age: "now", "4 min", "3 h", "2 d".
export function age(at, now) {
  const s = Math.max(0, now - at);
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} d`;
}

// What changed in a row that makes it draw again.
export const rowSig = (item, open) => JSON.stringify([item.seenAt, item.kind, item.items, item.draft, item.rule, item.at, item.sent, item.refused, item.act, item.acting, item.labels, open]);
