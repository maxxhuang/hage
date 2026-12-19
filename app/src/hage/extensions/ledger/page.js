// The Ledger: one table per task, a row per session, its spawned sessions folded under it and
// the extensions' rows under it (`ctx.rows`: the subagents). Core keeps the window, the panel,
// the task order and the columns.

const DAY = 86400;
const QUOTE_CAP = 80;
const FILED_MS = 10000;
const HEADS = ["session", "agent", "state", "last wrote", "said", "working directory", "task"];
const UNASSIGNED = "unassigned";

// Per browser, under the keys core used before the move, so a fold survives the move.
const FOLDED = "hage.folded", CLOSED = "hage.closed", OPENED = "hage.unfolded";
function readStore(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}
function writeStore(key, value) {
  try { localStorage.setItem(key, value); } catch { /* no storage: this page load only */ }
}
function loadSet(key) {
  try { return new Set(JSON.parse(readStore(key) || "[]")); } catch { return new Set(); }
}
function keepSet(key, set) {
  writeStore(key, JSON.stringify([...set]));
}
const folded = loadSet(FOLDED);     // sessions whose spawned sessions are folded
const opened = loadSet(OPENED);     // with Children collapsed: sessions whose spawned sessions are open
const closed = loadSet(CLOSED);     // task keys whose table is closed
const filed = new Map();            // sessionId → {taskId, at}: a choice the next poll has not shown yet

// Card details: Plain is the face alone, 240 px wide; Full is the whole node at its default width.
const DETAILS = "hage.ledger.details", DETAILS_VALUES = [["full", "Full"], ["plain", "Plain"]];
const PLAIN_WIDTH = 240;
function loadDetails() {
  return readStore(DETAILS) === "full" ? "full" : "plain";
}
function keepDetails(value) {
  writeStore(DETAILS, value);
}

// ---------------------------------------------------------------- words

const now = () => Date.now() / 1000;
function ago(ts) {
  if (!ts) return "never";
  const secs = Math.max(0, now() - ts);
  if (secs < 90) return "now";
  const mins = secs / 60, hours = mins / 60, days = hours / 24;
  if (mins < 60) return Math.round(mins) + "m";
  if (hours < 48) return Math.round(hours) + "h";
  if (days < 400) return Math.round(days) + "d";
  return Math.round(days / 365) + "y";
}
function shortCwd(path) {
  const home = (path || "").replace(/^\/Users\/[^/]+/, "~").replace(/^\/private\/tmp/, "/tmp");
  const parts = home.split("/");
  return parts.length > 4 ? `${parts[0]}/${parts[1]}/…/${parts.slice(-2).join("/")}` : home;
}
const plural = (n, one, many) => (n === 1 ? one : many);

// ---------------------------------------------------------------- groups and lineage

const waiting = (x) => x.attention === "you";
const alive = (x) => x.liveness === "alive";
const silentFor = (x) => (x.silent ? `silent ${ago(x.lastActivityAt)}` : null);
const rank = (a, b) => (waiting(b) - waiting(a)) || (alive(b) - alive(a))
  || ((b.lastActivityAt || 0) - (a.lastActivityAt || 0));

// Task headers carry the declared name only. An order you dragged wins; a task you never
// placed keeps its default spot (more sessions first, Unassigned last) after them.
export function groups(rows, tasks, order) {
  const byTask = new Map(tasks.map((t) => [t.id, {key: t.id, name: t.name, desc: t.description, colour: t.colour, rows: [], task: true}]));
  const loose = {key: UNASSIGNED, name: "Unassigned", desc: "No task.", colour: "var(--task-none)", rows: [], task: false};
  for (const x of rows) (byTask.get(x.taskId) || loose).rows.push(x);
  const out = [...byTask.values()].filter((g) => g.rows.length);
  out.sort((a, b) => b.rows.length - a.rows.length);
  if (loose.rows.length) out.push(loose);
  for (const g of out) g.rows.sort(rank);
  const at = new Map(order.map((k, i) => [k, i]));
  out.sort((a, b) => (at.get(a.key) ?? Infinity) - (at.get(b.key) ?? Infinity));
  return out;
}

// Over every session, so a parent outside the window still links its children.
function lineage(all) {
  const byId = new Map(all.map((x) => [x.id, x])), children = new Map();
  for (const x of all) {
    if (!x.parentId || !byId.has(x.parentId)) continue;
    if (!children.has(x.parentId)) children.set(x.parentId, []);
    children.get(x.parentId).push(x);
  }
  for (const k of children.values()) k.sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0));
  return {byId, children};
}
const kidsOf = (ix, id) => ix.children.get(id) || [];
const descendants = (ix, id) => kidsOf(ix, id).flatMap((k) => [k, ...descendants(ix, k.id)]);
function rootOf(ix, x) {
  let r = x;
  while (r.parentId && ix.byId.has(r.parentId)) r = ix.byId.get(r.parentId);
  return r;
}

// Rows in tree order. Every row with children folds; a folded one counts what waits under it.
// Roots that name the same forgotten parent (`missingParent`, the label saved when it went) hang
// under one ghost entry `{ghost: label, kids}`, at the place of the first of them. A reference
// only: the ghost has no row, no key and no fold.
export function tree(ix, rows, shut) {
  const vis = new Set(rows.map((x) => x.id));
  const out = [];
  const walk = (x, depth) => {
    const ks = kidsOf(ix, x.id).filter((k) => vis.has(k.id));
    const waits = descendants(ix, x.id).filter((d) => vis.has(d.id) && waiting(d)).length;
    const open = !shut.has(x.id);
    out.push({x, depth, kids: ks.length, open, waits});
    if (open) ks.forEach((k) => walk(k, depth + 1));
  };
  const roots = rows.filter((x) => !(x.parentId && vis.has(x.parentId)));
  const ghosted = new Set();
  for (const x of roots) {
    const ghost = x.missingParent;
    if (!ghost) { walk(x, 0); continue; }
    if (ghosted.has(ghost.sessionId)) continue;
    ghosted.add(ghost.sessionId);
    const under = roots.filter((r) => r.missingParent?.sessionId === ghost.sessionId);
    out.push({ghost, depth: 0, kids: under.length});
    under.forEach((r) => walk(r, 1));
  }
  return out;
}

// ---------------------------------------------------------------- drawing

export default function register(hage) {
  // The row shows the change at the next poll; until then the picker keeps your choice.
  async function assign(sid, taskId, said) {
    filed.set(sid, {taskId, at: Date.now()});
    try {
      await hage.core.call("session.assign", {sessionId: sid, task: taskId});
      hage.notice(said);
    } catch (error) {
      filed.delete(sid);
      hage.notice(`session.assign refused: ${error.message}`, {tone: "caution"});
    }
  }
  function taskOf(x) {
    const f = filed.get(x.id);
    if (f && (f.taskId === x.taskId || Date.now() - f.at > FILED_MS)) filed.delete(x.id);
    return filed.has(x.id) ? filed.get(x.id).taskId : x.taskId;
  }

  // `v` holds the view across draws. A kept element outlives the draw that made it, so its handlers read `v` at the event.
  function draw(el, v) {
    const c = v.c;
    const h = c.html;
    const all = c.sessions(), ix = lineage(all), tasks = c.tasks();
    for (const set of [folded, opened]) for (const id of [...set]) if (!ix.byId.has(id)) set.delete(id);
    // The Children setting of card G is the default; a twist keeps its own choice per row.
    const collapsed = c.children === "collapsed";
    const shut = {has: (id) => (collapsed ? !opened.has(id) : folded.has(id))};
    const gs = groups(c.shown(), tasks, c.taskOrder());
    const plain = loadDetails() === "plain";
    const bar = h("nav", {class: "ledgerbar"}, h("span", {class: "opt"}, h("span", {class: "lb", text: "Card details"}),
      h("select", {"aria-label": "Card details", onchange: (e) => { keepDetails(e.target.value); v.c.redraw(); }},
        DETAILS_VALUES.map(([value, word]) => h("option", {value, selected: plain ? value === "plain" : value === "full", text: word})))));
    v.gs = gs;
    v.presses = new Map();
    for (const [key, {sect}] of [...v.sects]) if (!gs.some((g) => g.key === key)) { v.sectionWidths?.unobserve(sect); v.sects.delete(key); }
    if (!gs.length) { hage.keep(el, [bar, h("div", {class: "empty", text: "No session in this window."})]); return; }
    const cols = c.columns();

    const icon = (agent) => {
      const a = c.agentIcon(agent);
      const img = h("img", {class: "agicon", src: a.href, alt: agent, title: agent});
      img.addEventListener?.("error", () => img.replaceWith(h("span", {class: "agicon glyph-disc", style: `background:${a.color}`,
        text: a.glyph})), {once: true});
      return img;
    };
    function taskPicker(x) {
      if (x.start) {
        const root = rootOf(ix, x);
        return h("span", {class: "follows", title: "a spawned session follows its root's task",
          text: `${tasks.find((t) => t.id === root.taskId)?.name || "Unassigned"} · its root's`});
      }
      const was = x.missingTask ? h("span", {class: "flag ghost", text: `was in ${x.missingTask.name || x.missingTask.taskId} · task deleted`,
        title: "its task was deleted: a reference only, no task was made for it"}) : null;
      const current = taskOf(x);
      const open = tasks.filter((t) => !t.archived || t.id === current).sort((a, b) => a.name.localeCompare(b.name));
      return [was, h("select", {class: "pick", "aria-label": "file under a task",
        title: tasks.find((t) => t.id === current)?.name || "Unassigned",
        onclick: (e) => e.stopPropagation(),
        onchange: (e) => {
          const id = e.target.value;
          e.target.blur();
          assign(x.id, id || null, id ? `filed under ${v.c.tasks().find((t) => t.id === id)?.name} by you`
            : "taken out by hand — no rule will file it");
        }},
        h("option", {value: "", selected: !current, text: "Unassigned"}),
        open.map((t) => h("option", {value: t.id, selected: t.id === current, text: t.name + (t.archived ? " (archived)" : "")})))];
    }

    // A forgotten parent over the rows spawned from it: the saved label, nothing to pick or fold.
    function ghostRow({ghost}) {
      const short = ghost.sessionId.slice(2, 10), title = ghost.name || ghost.description || short;
      const hint = `${title}: forgotten parent, a reference only. Not a session to open.`;
      return h("tr", {class: "ghost", title: hint, dataset: {rk: `ghost|${ghost.sessionId}`}},
        h("td", {class: "id"}, h("span", {class: "cell"}, h("span", {class: "indent", style: "--d:0"}),
          h("span", {class: "twist none", "aria-hidden": "true"}), h("i", {class: "dot ghost"}), h("span", {class: "mono", text: short}))),
        h("td", {class: "ag mono"}, ghost.agent ? h("span", {class: "cell"}, icon(ghost.agent), ghost.agent) : null),
        h("td", {class: "st"}, h("span", {class: "flag", text: "forgotten parent"})),
        h("td", {class: "ac mono"}),
        h("td", {class: "sd"}, h("div", {class: "nm", text: title}), ghost.name && ghost.description ? h("div", {class: "qt", text: ghost.description}) : null),
        h("td", {class: "cw mono", title: ghost.cwd || null, text: shortCwd(ghost.cwd)}),
        h("td", {class: "tk"}), cols.map(() => h("td", {class: "xcol"})));
    }

    function prose(x) {
      const ownLine = x.lineFrom === "description" || x.lineFrom === "subject";
      return [
        h("div", {class: "nm" + (x.lineFrom === "subject" ? " inf" : "") + (ownLine ? "" : " fb"),
          title: x.lineHint || null, text: x.lineFrom ? x.line : ""}),
        h("div", {class: "qt" + (x.saidFrom === "activity" ? " inf" : "")}, h("span", {title: x.saidHint || null, text: x.said}),
          x.saidCut ? h("span", {class: "cut", text: ` last words cut at ${QUOTE_CAP} characters`}) : null)];
    }

    // A row with spawned sessions under it folds them; folded over one that waits on you, it says so in crimson.
    function sessionRow({x, depth, kids, open, waits}) {
      const halo = c.halo(x.id), pulled = c.pulled(x.id), glow = c.glow(x.id);
      const flags = [x.taskAssignedBy === "rule" ? "by rule" : null, x.keptOut ? "kept out" : null,
        x.standingGrant ? "standing grant" : null, silentFor(x)].filter(Boolean);
      const twist = kids ? h("button", {class: "twist" + (waits ? " sig" : "") + (open ? " open" : ""),
        "aria-expanded": String(open), "aria-label": open ? "fold its spawned sessions" : "show its spawned sessions",
        title: `${open ? "fold" : "show"} its ${kids} spawned ${plural(kids, "session", "sessions")}`
          + (waits ? `; ${waits} under it ${plural(waits, "waits", "wait")} on you` : ""),
        onclick: (e) => {
          e.stopPropagation();
          const [set, key] = v.c.children === "collapsed" ? [opened, OPENED] : [folded, FOLDED];
          if (set.has(x.id)) set.delete(x.id); else set.add(x.id);
          keepSet(key, set);
          v.c.redraw();
        }}, c.svg("svg", {viewBox: "0 0 16 16", width: 14, height: 14, "aria-hidden": "true"}, c.svg("path", {d: "M6 3.5 10.5 8 6 12.5"})))
        : h("span", {class: "twist none", "aria-hidden": "true"});
      // Full: the node draws the badges, so the state cell leaves them out.
      // Card G's strip counts the children; the flags are for the plain row. Its dot glows, not its plate.
      const face = c.node(x.id, {under: depth > 0, folded: Boolean(kids) && !open, glow: false, plain,
        width: plain ? PLAIN_WIDTH : null});
      return h("tr", {
        class: [waiting(x) ? "att" : "", c.picked === x.id ? "picked" : "", halo ? "halo" : "", pulled ? "dimmed" : ""]
          .filter(Boolean).join(" ") || null,
        style: [halo, glow?.style].filter(Boolean).join(";") || null,
        dataset: {key: x.id, session: x.id, rk: x.id, ...(glow ? {glow: glow.state} : {}), ...(glow?.steady ? {glowSteady: ""} : {})},
        onclick: (e) => v.c.pick(x.id, e),
      },
        h("td", {class: "id", title: x.id}, h("span", {class: "cell"}, h("span", {class: "indent", style: `--d:${depth}`}), twist,
          h("i", {class: `dot ${x.mark}`}), h("span", {class: "mono", text: x.id.slice(2, 10)}))),
        h("td", {class: "ag mono"}, h("span", {class: "cell"}, icon(x.agent), x.agent)),
        h("td", {class: "st", title: [x.state, ...flags].join(" · ")}, x.attention === "unseen" ? h("i", {class: "unseen",
          title: "unseen result: its last turn left you something (a loose end)"}) : null,
          h("span", {class: x.mark === "sig" ? "sig" : null, text: x.state}),
          flags.map((f) => h("span", {class: "flag", text: f})), plain ? c.badges(x.id) : null,
          x.start ? h("span", {class: "flag", text: x.start}) : null,
          kids && !open && !face ? [h("span", {class: "flag", text: `${kids} spawned`}),
            waits ? h("span", {class: "flag waits", text: `${waits} ${plural(waits, "waits", "wait")} on you`}) : null] : null,
          pulled ? h("span", {class: "flag", text: pulled}) : null),
        h("td", {class: "ac mono" + (x.silent ? " stale-age" : ""), text: ago(x.lastActivityAt)}),
        h("td", {class: "sd"}, face || prose(x)),
        h("td", {class: "cw mono", title: x.cwd, text: shortCwd(x.cwd)}),
        h("td", {class: "tk"}, taskPicker(x)),
        c.columns(x.id));
    }

    // An extension's row spans the extensions' columns too.
    function extRows(x, depth) {
      const blank = () => cols.map(() => h("td", {class: "xcol"}));
      return c.rows(x.id).map((r) => {
        const rk = `${x.id}|${r.ext}|${r.key}`;
        if (r.press) v.presses.set(rk, r.press);
        return h("tr", {
          class: ["xrow", `ext-${r.ext}`, r.press ? "xpress" : "", r.lit ? "xlit" : ""].filter(Boolean).join(" "),
          dataset: {sid: x.id, ext: r.ext, row: r.key, rk},
          "aria-expanded": r.open === null ? null : String(r.open),
          onclick: (e) => { e.stopPropagation?.(); v.presses.get(rk)?.(e); }},
          h("td", {class: "id"}, h("span", {class: "cell"},
            h("span", {class: "indent", style: `--d:${depth + 1 + r.level}`}), h("span", {class: "xelbow", "aria-hidden": "true"}))),
          h("td", {class: "ag mono"}, h("span", {class: "cell"}, r.mark, r.kind === null ? null : h("span", {class: "xkind"}, r.kind))),
          h("td", {class: "st"}, r.state, r.flags.map((f) => h("span", {class: "flag xrowflag"}, f))),
          h("td", {class: "ac mono"}, r.age),
          h("td", {class: "sd"}, h("div", {class: "nm"}, r.title), r.line === null ? null : h("div", {class: "qt xqt"}, r.line)),
          h("td", {class: "cw"}), h("td", {class: "tk"}), blank());
      });
    }

    // Anchored, the picked session's panel opens in a row under it. The row in the page is refreshed, not rebuilt.
    function panelRow(x, was) {
      const rk = `panel|${x.id}`, old = was.get(rk);
      const td = old ? old.firstChild : h("td", {colspan: String(HEADS.length + cols.length)});
      if (!c.panelHere(td)) return null;
      const cls = waiting(x) ? "ctxrow att" : "ctxrow";
      if (!old) return h("tr", {class: cls, dataset: {rk}}, td);
      old.className = cls;
      return old;
    }

    const head = (g) => [
      h("span", {class: "grip", "aria-hidden": "true", text: "⠿"}),
      h("span", {class: "tw"}), h("i", {class: "hue", "aria-hidden": "true"}), h("h2", {text: g.name}),
      h("span", {class: "meta", text: `${g.rows.length} sessions`}),
      h("span", {class: "desc", text: g.desc || ""}),
      g.task ? h("button", {class: "act", text: "edit task",
        onclick: (e) => { e.preventDefault(); e.stopPropagation(); v.c.editTask(g.key, e); }}) : null,
      h("button", {class: "act", text: "new session", title: g.task ? `a new session in ${g.name}` : "a new session, unassigned",
        onclick: (e) => { e.preventDefault(); e.stopPropagation(); v.c.newSession(g.task ? g.key : null, e); }})];
    const thead = () => h("thead", {}, h("tr", {}, HEADS.map((t) => h("th", {text: t})),
      cols.map((col) => h("th", {class: "xcol", text: col.title}))));
    const clearDrop = () => el.querySelectorAll(".sect.moving,.sect.drop-before,.sect.drop-after")
      .forEach((s) => s.classList.remove("moving", "drop-before", "drop-after"));

    // A task's section is made once; its summary, header and rows are placed by key on each draw.
    function shell(key) {
      const sect = h("details", {class: "sect", dataset: {key}});
      sect.open = !closed.has(key);
      const summary = h("summary", {draggable: "true", title: "drag to move this task and its sessions", dataset: {task: key},
        ondragstart: (e) => {
          v.dragging = key;
          v.c.hold(true);
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", key);
          sect.classList.add("moving");
        },
        ondragend: () => { v.dragging = null; clearDrop(); v.c.hold(false); }});
      sect.addEventListener("dragover", (e) => {
        if (!v.dragging || key === v.dragging) return;
        e.preventDefault();
        const r = sect.getBoundingClientRect(), after = e.clientY > r.top + Math.min(r.height / 2, 40);
        el.querySelectorAll(".sect.drop-before,.sect.drop-after").forEach((s) => s.classList.remove("drop-before", "drop-after"));
        sect.classList.add(after ? "drop-after" : "drop-before");
      });
      sect.addEventListener("drop", (e) => {
        const dragging = v.dragging;
        if (!dragging) return;
        e.preventDefault();
        const after = sect.classList.contains("drop-after");
        const keys = v.gs.map((x) => x.key).filter((k) => k !== dragging);
        keys.splice(keys.indexOf(key) + (after ? 1 : 0), 0, dragging);
        clearDrop();
        v.c.setTaskOrder(keys);
      });
      // A group drawn open fires a toggle too; only a change by hand counts.
      sect.addEventListener("toggle", () => {
        if (sect.open !== closed.has(key)) return;
        if (sect.open) closed.delete(key); else closed.add(key);
        keepSet(CLOSED, closed);
        const g = v.gs.find((x) => x.key === key);
        if (g?.rows.some((x) => x.id === v.c.picked) || v.c.pickedTask === key) v.c.redraw();
      });
      v.sectionWidths?.observe(sect);
      return {sect, summary, table: h("table", {class: "led"}), tbody: h("tbody", {})};
    }

    function sectionOf(g) {
      let parts = v.sects.get(g.key);
      if (!parts) { parts = shell(g.key); v.sects.set(g.key, parts); }
      const {sect, summary, table, tbody} = parts;
      hage.keep(summary, head(g));
      sect.style.setProperty("--hue", g.colour);
      if (c.pickedTask === g.key) sect.classList.add("sect-picked"); else sect.classList.remove("sect-picked");
      const inline = h("div", {});
      if (sect.open && g.task) c.taskPanelHere(inline, g.key);
      hage.keep(table, [thead(), tbody]);
      const was = new Map([...tbody.childNodes].map((r) => [r.dataset.rk, r]));
      // Full: the node draws the subagents on its edge, so the rows under it wait for Plain.
      const rows = tree(ix, g.rows, shut).map((o) => (o.ghost ? ghostRow(o)
        : [sessionRow(o), plain ? extRows(o.x, o.depth) : null, sect.open && c.picked === o.x.id ? panelRow(o.x, was) : null]));
      hage.keep(tbody, rows.flat(Infinity).filter(Boolean), (n) => n.dataset?.rk);
      hage.keep(sect, [summary, [...inline.childNodes], table]);
      return sect;
    }

    hage.keep(el, [bar, gs.map(sectionOf)]);
  }

  // Order 10: beside the Constellation, before the other views.
  hage.view({key: "ledger", title: "Ledger", order: 10, mount: (el, ctx) => {
    const sectionWidths = typeof ResizeObserver === "function"
      ? new ResizeObserver((es) => es.forEach((e) => e.target.style.setProperty("--section-w", `${e.contentRect.width}px`))) : null;
    const v = {c: ctx, gs: [], sects: new Map(), presses: new Map(), dragging: null, sectionWidths};
    draw(el, v);
    return {update: (c) => { v.c = c; draw(el, v); }, dispose: () => sectionWidths?.disconnect()};
  }});
}
