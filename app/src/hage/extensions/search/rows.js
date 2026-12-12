// The Palette's rows, with no DOM: the text and its tokens, the search request, what a hit shows
// and what a press on it does, the On disk picker's groups, and the Resume sheet's choices.

export const KINDS = ["sessions", "tasks", "messages", "artifacts"];
export const KIND_TITLE = {sessions: "Sessions", tasks: "Tasks", messages: "Messages", artifacts: "Artifacts"};
export const KIND_WORD = {session: "sessions", sessions: "sessions", task: "tasks", tasks: "tasks", message: "messages",
  messages: "messages", artifact: "artifacts", artifacts: "artifacts"};
export const PLACES = ["live", "exited", "archived", "forgotten", "disk"];
export const PLACE_LABEL = {live: "Live", exited: "Exited", archived: "Archived", forgotten: "Forgotten", disk: "On disk"};
export const SINCE = {today: "today", "7d": 7 * 86400, "30d": 30 * 86400, "90d": 90 * 86400};
const TOKEN = /\b(kind|state|task|since|in):("([^"]*)"|\S+)/g;
export const LIMIT = 20;
export const SORTS = [
  ["best", "Best match", "Closest matches first: your exact words, then the closest topic."],
  ["recent", "Most recent", "Latest activity first. Word and meaning matches are mixed."],
];
const TAG = {exact: "exact", words: "all words", meaning: "meaning"};

// The text the person typed: a query, and the tokens that filter it.
export function parse(text) {
  const filters = {kind: null, state: null, task: null, since: null, scope: "all"};
  const invalid = [];
  const query = text.replace(TOKEN, (whole, name, raw, quoted) => {
    const value = quoted ?? raw;
    if (name === "kind" || name === "state") {
      const list = value.split(",").map((v) => v.trim()).filter(Boolean);
      const known = name === "kind" ? list.map((v) => KIND_WORD[v]) : list.filter((v) => PLACES.includes(v));
      invalid.push(...list.filter((v) => !(name === "kind" ? KIND_WORD[v] : PLACES.includes(v))));
      filters[name] = [...new Set([...(filters[name] || []), ...known.filter(Boolean)])];
    } else if (name === "task") {
      const names = quoted !== undefined ? [value] : value.split(",").map((v) => v.trim()).filter(Boolean);
      filters.task = [...new Set([...(filters.task || []), ...names])];
    } else if (name === "since") {
      if (value in SINCE || sinceDays(value)) filters.since = value;
      else invalid.push(`since:${value}`);
    } else if (value === "session") {
      filters.scope = "session";
    } else {
      invalid.push(`in:${value}`);
    }
    return " ";
  }).replace(/\s+/g, " ").trim();
  return {query, filters, invalid};
}

// The text that the chips and checkboxes write: a token per filter, in the order they read.
export function tokensOf(filters) {
  const out = [];
  if (filters.kind?.length) out.push(`kind:${filters.kind.map((k) => k.replace(/s$/, "")).join(",")}`);
  if (filters.state?.length) out.push(`state:${filters.state.join(",")}`);
  for (const t of filters.task || []) out.push(`task:${/[\s,]/.test(t) ? `"${t}"` : t}`);
  if (filters.since) out.push(`since:${filters.since}`);
  if (filters.scope === "session") out.push("in:session");
  return out;
}

// Replaces the filters of a text (the query stays), keeping the words the person typed.
export function withFilters(text, filters) {
  const {query} = parse(text);
  return [query, ...tokensOf(filters)].filter(Boolean).join(" ");
}

export function toggled(list, value) {
  const set = new Set(list || []);
  if (set.has(value)) set.delete(value);
  else set.add(value);
  return set.size ? [...set] : null;
}

const startOfToday = (now) => {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.getTime() / 1000;
};

// The search request for the Palette: what `ext.search.search` takes.
export function request(parsed, {now = Date.now(), picked = null, limit = LIMIT, sort = "best", offset = 0} = {}) {
  const f = parsed.filters;
  const scope = f.scope === "session" && picked ? picked : "all";
  const kinds = f.kind?.length ? KINDS.filter((k) => f.kind.includes(k)) : KINDS;
  let lastActivity = null;
  if (f.since === "today") lastActivity = (now / 1000) - startOfToday(now);
  else if (f.since) lastActivity = sinceDays(f.since) * 86400;
  return {
    query: parsed.query,
    scope,
    kinds,
    filters: {task: f.task, state: f.state, lastActivity, asOf: lastActivity === null ? null : now / 1000, kind: null, status: null},
    limitPerKind: limit,
    offset,
    sort,
  };
}

// The sections of a result, in their order. A kind the request did not ask for is absent.
export function sections(result) {
  return KINDS.filter((k) => result?.[k]).map((kind) => ({...result[kind], kind, title: KIND_TITLE[kind], offset: result[kind].offset ?? 0}));
}

// How a hit matched, and its meaning score: "exact · 62%". None for an empty query's hit.
export function matchTag(hit) {
  const tag = TAG[hit.level];
  if (!tag) return null;
  return hit.score === null || hit.score === undefined ? tag : `${tag} · ${Math.round(hit.score * 100)}%`;
}

// A section's hits with a separator ({sep, n}) before each Best match level on the page; n is the
// level's total over the whole list. No separator when one level is the whole list, or in Most recent.
export function sectionRows(section) {
  const totals = {exact: section.exactTotal ?? 0, related: section.relatedTotal ?? 0};
  if (!totals.exact || !totals.related) return section.hits;
  const out = [];
  let last = null;
  for (const hit of section.hits) {
    const level = hit.level === "exact" ? "exact" : "related";
    if (level !== last) out.push({sep: level === "exact" ? "Exact words" : "Related", n: totals[level]});
    last = level;
    out.push(hit);
  }
  return out;
}

// The pager under a section: its page, the page numbers to show (first, last, the page and its
// neighbours; null is a gap) and the range "21–40 of 105". None when the list fits one page.
export function pagerOf(section, limit = LIMIT) {
  const pages = Math.ceil(section.count / limit);
  if (pages < 2) return null;
  const page = Math.floor(section.offset / limit) + 1;
  const keep = [...new Set([1, page - 1, page, page + 1, pages])].filter((p) => p >= 1 && p <= pages).sort((a, b) => a - b);
  const numbers = [];
  keep.forEach((p, i) => {
    if (i && p > keep[i - 1] + 1) numbers.push(null);
    numbers.push(p);
  });
  const range = `${section.offset + 1}–${section.offset + section.hits.length} of ${section.count}`;
  return {page, pages, numbers, range};
}

export const hitKey = (hit) => `${hit.kind}:${hit.key}`;

export function ago(at, now = Date.now() / 1000) {
  if (at === null || at === undefined || at === 0) return "no activity";
  const s = now - at;
  const units = [[86400 * 30, "mo"], [86400, "d"], [3600, "h"], [60, "min"]];
  const [size, unit] = units.find(([n]) => s >= n) ?? [];
  return unit ? `${Math.floor(s / size)} ${unit} ago` : "just now";
}

export const folder = (cwd) => (cwd ? cwd.split("/").filter(Boolean).slice(-2).join("/") || cwd : null);

// The snippet as runs: each highlight marks a span of it (`[start, end]`, in characters).
export function runs(snippet = "", highlights = []) {
  const out = [];
  let at = 0;
  for (const [start, end] of [...highlights].sort((a, b) => a[0] - b[0])) {
    if (start < at || end > snippet.length) continue;
    if (start > at) out.push({text: snippet.slice(at, start), mark: false});
    out.push({text: snippet.slice(start, end), mark: true});
    at = end;
  }
  if (at < snippet.length) out.push({text: snippet.slice(at), mark: false});
  return out;
}

// What a press on a hit can do, in order; the first is the primary one.
export function actionsFor(hit, {indexed = new Set()} = {}) {
  if (hit.kind === "tasks") return ["filterTask"];
  if (hit.kind === "artifacts") {
    const owner = hit.place === "forgotten" ? ["restore"] : hit.sessionId ? ["goOwner"] : [];
    return ["openFile", "reveal", ...owner];
  }
  const byPlace = {
    live: ["go"],
    exited: ["resume", "go"],
    archived: ["open", "unarchive", "resume"],
    forgotten: ["restore", "resume"],
    disk: ["resume", "adopt", indexed.has(hit.binding) ? "unindex" : "index"],
  };
  return byPlace[hit.place] || [];
}

export function badgesOf(hit, {indexed = new Set()} = {}) {
  return [
    hit.place === "disk" && indexed.has(hit.binding) ? "messages indexed" : null,
    hit.transcriptGone ? "transcript gone" : null,
  ].filter(Boolean);
}

export const ACTION_LABEL = {pick: "Pick", go: "Go to node", open: "Open", unarchive: "Unarchive", restore: "Restore", resume: "Resume…",
  adopt: "Adopt this one", index: "Index its conversation", unindex: "Remove from index", goOwner: "Go to owner",
  filterTask: "Show its sessions", openFile: "Open", reveal: "Reveal"};

export const ACTION_TIP = {
  openFile: "open the file with the Editor command in Settings",
  reveal: "show the file in its folder",
  goOwner: "show the session that made the file",
  restore: "bring its saved record back, without starting the agent",
  adopt: "add only this agent session to the fleet, without starting it",
  unarchive: "show it in the fleet again",
  index: "read its messages into search, without adopting it",
  unindex: "its messages leave search; its label stays",
  resume: "choose a model and effort, then start the agent on the same conversation",
};

// Undo after a forget: the record is back, the agent is not started.
export const undoText = (name) => `Closed «${name || "session"}»`;

// The On disk line of the footer.
export function diskLine(view, now = Date.now() / 1000) {
  if (!view) return {text: "Nothing is scanned until you press Scan disk.", scanned: false};
  const snap = view.snapshot;
  if (!snap.inventoryId) return {text: "Nothing is scanned until you press Scan disk.", scanned: false};
  const when = snap.at ? new Date(snap.at * 1000).toLocaleString() : "unknown time";
  return {
    text: `Labels from the scan of ${when}`,
    indexSet: view.indexSet.length,
    scanning: Boolean(snap.scanning),
    scanned: true,
    ago: ago(snap.at, now),
  };
}

// The progress that results depend on: the messages still being read, and the picks not yet read.
export function indexingLine(progress, view) {
  const pending = (view?.indexSet || []).filter((e) => !e.indexedAt).length;
  const done = progress?.done ?? 0;
  const total = (progress?.total ?? 0) + pending;
  if (done >= total) return null;
  return `Indexing ${done.toLocaleString("en-US")} / ${total.toLocaleString("en-US")} — results may be partial`;
}

// --------------------------------------------------------------------------- picker

export const PICK_TEMP = "Temporary folders";

// The picker's view of the disk groups: one agent tab, a filter, and whether indexed sessions show.
export function pickerView(view, {agent, filter = "", showIndexed = false} = {}) {
  const needle = filter.trim().toLowerCase();
  const keep = (s, g) => {
    if (!showIndexed && (s.state === "indexed" || s.state === "reading")) return false;
    return !needle || (g.cwd ?? "").toLowerCase().includes(needle) || (s.title ?? "").toLowerCase().includes(needle);
  };
  const agents = view?.agents || [];
  if (!agents.some((a) => a.agent === agent)) agent = agents[0]?.agent ?? null;
  const shown = (view?.groups || []).filter((g) => g.agent === agent).map((g) => {
    const sessions = g.sessions.filter((s) => keep(s, g));
    return {...g, sessions, shown: sessions.length};
  }).filter((g) => g.shown > 0);
  return {
    agent,
    agents,
    folders: shown.filter((g) => !g.temporary),
    temporary: shown.filter((g) => g.temporary),
  };
}

// The sessions of a group that a pick may take: those not indexed yet.
export const pickable = (session) => session.state === "none";

// A group's tick: `all` when each pickable session is picked, `some` when part is, else `none`.
export function tick(group, picked) {
  const ok = group.sessions.filter(pickable);
  const n = ok.filter((s) => picked.has(s.key)).length;
  if (!ok.length) return "none";
  return n === 0 ? "none" : n === ok.length ? "all" : "some";
}

export function pick(picked, group, on) {
  const next = new Set(picked);
  for (const s of group.sessions) {
    if (!pickable(s)) continue;
    if (on) next.add(s.key);
    else next.delete(s.key);
  }
  return next;
}

// The footer's line when meaning search does not run: the result's `meaning`, with its reason.
export function meaningLine(meaning) {
  if (!meaning || meaning.on) return null;
  return meaning.reason ? `meaning search off: ${meaning.reason}` : "meaning search off";
}

// The footer's sums: folders with a pick, sessions picked, and what the index reads.
export function pickSummary(picked, view) {
  const folders = (view?.groups || []).filter((g) => g.sessions.some((s) => picked.has(s.key))).length;
  return {folders, sessions: picked.size};
}

// --------------------------------------------------------------------------- resume

// The first line of the Resume sheet: what happens before the agent starts.
export function resumeLead(where) {
  if (where === "disk") return "hage adopts it by its binding, then resumes it.";
  if (where === "forgotten") return "hage restores its record, then resumes it.";
  if (where === "archived") return "hage unarchives it, then resumes it.";
  return "hage resumes it.";
}

// The model chips of a catalog from `agent.models`: its default is tagged.
export function modelChoices(catalog) {
  return (catalog?.models || []).map((m) => ({id: m.id, label: m.label && m.label !== m.id ? m.label : m.id,
    isDefault: Boolean(m.default)}));
}

// The effort chips for a model (or for the catalog's default model when none is chosen). A model
// that lists no efforts has none; an unknown list (`efforts: null`) is the agent's union.
export function effortChoices(catalog, model) {
  const models = catalog?.models || [];
  const entry = model ? models.find((m) => m.id === model) : models.find((m) => m.default);
  const union = catalog?.efforts || [];
  const list = !entry ? union : entry.efforts === null ? union : entry.efforts || [];
  return {list, none: list.length === 0, def: entry?.defaultEffort ?? null};
}

// The buttons of a refused Resume: Check again; Adopt this one when a process writes a file On disk;
// Restore only for a forgotten session (the record comes back, the agent does not start).
export function refusalActions(where, failed = []) {
  const out = ["check"];
  if (where === "disk" && failed.some((c) => c.name === "writer")) out.push("adopt");
  if (where === "forgotten") out.push("restore");
  return out;
}

export function failedChecks(checks = []) {
  return checks.filter((c) => !c.ok).map((c) => ({name: c.name, reason: c.reason, next: c.next}));
}

// --------------------------------------------------------------------------- the inspector

// What a text match marks, as the daemon's `needles_of`: the whole query, then each word of 3 or more characters.
export function needles(query = "") {
  const q = query.trim().toLowerCase();
  return q ? [q, ...q.split(/\s+/).filter((w) => w.length >= 3)] : [];
}

// The spans of the needles in a text, overlaps merged.
export function spansOf(text = "", query = "") {
  const low = text.toLowerCase(), found = [];
  for (const n of needles(query)) {
    for (let at = low.indexOf(n); at >= 0; at = low.indexOf(n, at + n.length)) found.push([at, at + n.length]);
  }
  const merged = [];
  for (const [s, e] of found.sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
    if (merged.length && s <= merged.at(-1)[1]) merged.at(-1)[1] = Math.max(merged.at(-1)[1], e);
    else merged.push([s, e]);
  }
  return merged;
}

export const marks = (text, query) => runs(text || "", spansOf(text || "", query));

const FORM_FROM = {description: "description", subject: "subject"};
const bare = (s) => (s || "").replace(/^≈\s*/, "").replace(/…$/, "").trim().toLowerCase();

// The form names both the agent's title and the first message `title`; the line's text tells them apart.
function formFrom(facts, form) {
  if (FORM_FROM[form.lineFrom]) return FORM_FROM[form.lineFrom];
  if (form.lineFrom !== "title") return "folder";
  const line = bare(form.line);
  const first = bare(facts?.firstMessage);
  return first && first.startsWith(line) && !bare(facts?.agentTitle).startsWith(line) ? "firstMessage" : "agentTitle";
}

// Card G's title: the node's own line for a session in the fleet, else the title search saved by the same rule.
export function titleOf(facts, form) {
  const from = form ? formFrom(facts, form) : facts?.titleFrom ?? "folder";
  return {text: form ? form.line : facts?.title ?? "", from, inf: from === "subject"};
}

// Card G's second line: the ≈ Session ask, when it is not the title.
export const askLine = (title, ask) => (ask && bare(ask) !== bare(title.text) ? `≈ ${ask.trim()}` : null);

const SAVED_NOTE = {forgotten: "No node: from its saved record", disk: "Not in hage: from the disk scan"};
const PLACE_STATE = {exited: "exited", archived: "archived", forgotten: "forgotten", disk: "on disk"};

// The session header (card G): the title and second line by its rule, the Now slot, and the footer
// (model · folder · ticket · branch · name, the state on its right). With no node it is dashed.
export function cardOf(facts, form, now = Date.now() / 1000) {
  const title = titleOf(facts, form);
  const ask = askLine(title, form ? (form.ask?.from === "sessionAsk" ? form.ask.text : null) : facts?.ask);
  const said = form?.now?.text ? {text: form.now.from === "activity" ? `≈ ${form.now.text}` : form.now.text,
    inf: form.now.from === "activity"} : null;
  const model = form ? form.model?.name || form.model?.label : facts?.model;
  const foot = [model, folder(form?.cwd ?? facts?.cwd), form?.pr?.number ? `#${form.pr.number}` : null, form?.branch,
    form?.name ?? facts?.name].filter(Boolean).join(" · ");
  const state = form?.state || PLACE_STATE[facts?.place] || facts?.place;
  return {agent: form?.agent ?? facts?.agent ?? null, title, ask, now: said, foot,
    state: [state, ago(form?.lastActivityAt ?? facts?.lastActivityAt, now)].filter(Boolean).join(" · "),
    saved: !form && facts?.place in SAVED_NOTE, note: form ? null : SAVED_NOTE[facts?.place] ?? null};
}

const has = (v) => v !== null && v !== undefined && v !== "";

// The facts card G leaves out, as `[label, value, class]`. The fact the title came from is not said again.
export function factRows(facts, form, now = Date.now() / 1000, {indexed = new Set()} = {}) {
  const f = facts || {};
  const from = titleOf(f, form).from;
  const model = form ? form.model?.name || form.model?.label : f.model;
  const disk = f.place === "disk"
    ? `On disk, not adopted; its messages are ${indexed.has(f.binding) ? "indexed" : "not indexed"}` : null;
  const rows = [
    from !== "description" && ["Description", form?.description ?? f.description],
    from !== "subject" && ["≈ Subject", f.subject],
    from !== "agentTitle" && ["Agent title", f.agentTitle],
    from !== "firstMessage" && ["First message", f.firstMessage],
    ["Task", f.task],
    ["Folder", form?.cwd ?? f.cwd, "mono"],
    ["Branch", form?.branch, "mono"],
    ["Agent", model?.startsWith(f.agent) ? model : [f.agent, model].filter(Boolean).join(" · ")],
    ["Session", f.sessionId, "mono"],
    ["Place", disk],
    ["Started", f.createdAt ? ago(f.createdAt, now) : null],
    ["Last wrote", (form?.lastActivityAt ?? f.lastActivityAt) ? ago(form?.lastActivityAt ?? f.lastActivityAt, now) : null],
  ];
  return rows.filter((r) => r && has(r[1])).map(([k, v, cls = null]) => [k, v, cls]);
}

// A session's or task's labels: the matched ones first, each group in its own order.
export function labelRows(labels = []) {
  const all = labels.map((l) => ({...l, hit: l.highlights.length > 0}));
  return [...all.filter((l) => l.hit), ...all.filter((l) => !l.hit)];
}

const WINDOW = {messages: {base: 1, step: 3}, artifacts: {base: 2, step: 5}};
export const LINE_STEP = WINDOW.artifacts.step;

// What `context` asks for after `above` presses of Earlier (▲) and `below` of Later (▼).
export function windowOf(kind, {above = 0, below = 0} = {}) {
  const w = WINDOW[kind];
  return w ? {before: w.base + w.step * above, after: w.base + w.step * below} : {before: 0, after: 0};
}

// An artifact's name: its file's, when its title is a path.
export const fileName = (hit) => (hit.title || "").split("/").filter(Boolean).at(-1) || hit.title || "";

// The kinds as a segmented control: All, then each kind with its count.
export function kindTabs(result, kindFilter) {
  const count = (k) => result?.[k]?.count ?? 0;
  const on = new Set(kindFilter || []);
  return [{kind: "all", label: "All", count: KINDS.reduce((n, k) => n + count(k), 0), on: !kindFilter?.length},
    ...KINDS.map((k) => ({kind: k, label: KIND_TITLE[k], count: count(k), on: on.has(k)}))];
}

// The whole match in each state (before the hit limit), for the Filters popover.
export function stateCounts(result) {
  const out = Object.fromEntries(PLACES.map((p) => [p, 0]));
  for (const k of ["sessions", "messages", "artifacts"]) for (const [p, n] of Object.entries(result?.[k]?.states || {})) if (p in out) out[p] += n;
  return out;
}

// The days of a `since:` value: 7d is 7; `today` has none.
export function sinceDays(value) {
  const m = /^(\d+)d$/.exec(value || "");
  return m && Number(m[1]) >= 1 ? Number(m[1]) : null;
}

// One removable chip in the field for each active filter (the kind is the segmented control).
export function filterChips(f) {
  return [...(f.state || []).map((s) => ({name: "state", value: s, label: PLACE_LABEL[s]})),
    ...(f.since ? [{name: "since", value: f.since, label: f.since === "today" ? "Today" : `Last ${sinceDays(f.since)} d`}] : []),
    ...(f.task || []).map((t) => ({name: "task", value: t, label: `Task: ${t}`})),
    ...(f.scope === "session" ? [{name: "scope", value: "session", label: "This session"}] : [])];
}

const DONE_TOKEN = /\b(?:kind|state|task|since|in):(?:"[^"]*"|\S+)\s+/g;
const PENDING_TOKEN = /\b(?:kind|state|task|since|in):\S*$/;

// The search field: a token that a space ends leaves the field and joins the filters (a chip); one
// still being typed stays in the field and is not sent. An unknown token stays, and `parse` names it.
export function takeField(value, filters) {
  const f = {...filters};
  const field = value.replace(DONE_TOKEN, (token) => {
    const got = parse(token);
    if (got.invalid.length) return token;
    for (const name of ["kind", "state", "task"]) if (got.filters[name]) f[name] = [...new Set([...(f[name] || []), ...got.filters[name]])];
    if (got.filters.since) f.since = got.filters.since;
    if (got.filters.scope === "session") f.scope = "session";
    return "";
  });
  const words = field.replace(PENDING_TOKEN, "").replace(/\s+/g, " ").trim();
  return {field, text: [words, ...tokensOf(f)].filter(Boolean).join(" ")};
}

// The Filters layout setting: a row under the field that folds to one line of chips (fold, the
// default), the popover by its button on the right (popover), the row with no fold (inline), the
// button first under the field (button), or the popover as a band under the field (band).
export const FILTERS_LAYOUTS = ["fold", "popover", "inline", "button", "band"];
const PLACEMENT = {
  popover: {button: "right", pop: "button", inline: false, fold: false},
  inline: {button: null, pop: null, inline: true, fold: false},
  fold: {button: null, pop: null, inline: true, fold: true},
  button: {button: "left", pop: "button", inline: false, fold: false},
  band: {button: "right", pop: "band", inline: false, fold: false},
};
export const filtersPlacement = (layout) => PLACEMENT[layout] ?? PLACEMENT.fold;

// The Task group: the ticked tasks first, then the first `limit` others; the rest behind Show all.
// A filter shows every task whose name holds it.
export function taskList(tasks, ticked = [], {open = false, filter = "", limit = 5} = {}) {
  const needle = filter.trim().toLowerCase();
  if (needle) return {shown: tasks.filter((t) => t.name.toLowerCase().includes(needle)), more: 0};
  const on = tasks.filter((t) => ticked.includes(t.name)), off = tasks.filter((t) => !ticked.includes(t.name));
  const shown = open ? [...on, ...off] : [...on, ...off.slice(0, limit)];
  return {shown, more: tasks.length - shown.length};
}
