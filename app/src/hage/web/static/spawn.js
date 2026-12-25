"use strict";
// Spawning a session, closing one, and naming one. All sit outside #root, so a poll never rebuilds them
// under your typing; they redraw only on their own changes. Loaded after fleet.js.
//   Settings → Spawn form: popover (at the click), sheet (right-hand), composer (a bottom bar).
//   Settings → Run in: a Herdr pane (the agent's own CLI is the one writer) or hage (ACP, no pane).

let spawning = null;   // the open form's state
let closing = null;    // {id, busy, error} while the Close session dialog is open
let naming = null;     // SessionNaming's state while the Name dialog is open

// ---------------------------------------------------------------- the spawn form

// Every spawn but the fleet's starts in its parent's directory: a session's cwd, or a task's.
async function openSpawn(from, e) {
  // A child's Seed choice follows the handoff extension, which can be switched off.
  if (!ui.agents || from.parentId) await refreshAgents();
  const parent = from.parentId ? lin().byId.get(from.parentId) : null;
  const task = from.taskId ? fleet.list.tasks.find((t) => t.taskId === from.taskId) : null;
  const dir = parent ? null : Lineage.taskDir(task, fleet.list.sessions);
  const start = parent ? firstStart(parent) : null;
  spawning = {from: from.kind, parentId: parent?.sessionId || null, taskId: parent ? null : task?.taskId || "",
    newTask: "", cwd: parent ? parent.cwd : dir?.cwd || "", cwdFrom: dir ? dirFrom(dir) : null,
    agent: start === "fork" ? parent.agent : ui.agents?.defaultAgent || ui.agents?.agents?.[0]?.agent, start, prompt: "", description: "",
    runIn: fleet.list.herdr ? from.runIn || settings.runIn : "hage",
    error: null, blankInstead: false, busy: false, focus: true, more: false, picks: {}, cats: {}, pickNote: null,
    at: e?.clientX !== undefined ? {x: e.clientX, y: e.clientY} : {x: innerWidth / 2, y: innerHeight / 3}};
  spawning.view = spawnView(spawning);
  drawSpawn();
}

const dirFrom = (dir) => (dir.sessionId ? `where its latest session, ${dir.sessionId.slice(2, 10)}, works` : dir.from);

function closeSpawn() {
  spawning = null;
  drawSpawn();
}

const dirSummary = (sp) => (sp.cwd.trim() ? shortCwd(sp.cwd) : "a directory is needed");

const spawnParent = (sp) => (sp.parentId ? lin().byId.get(sp.parentId) || null : null);

function fromLine(sp) {
  const p = spawnParent(sp);
  if (p) {
    return h("div", {class: "from"}, "Spawned from ", agentIcon(p.agent, "agicon"), " ",
      h("span", {class: "mono", text: short(p)}), " ", h("b", {text: lineOf(p).text || shortCwd(p.cwd)}),
      h("span", {class: "hint", text: ` · ${stateOf(p).text}${p.archived ? " · archived" : ""}`
        + (p.origin === "foreign" ? " · started outside hage" : "")}));
  }
  const t = fleet.list.tasks.find((t) => t.taskId === sp.taskId);
  return h("div", {class: "from", text: sp.from === "fleet" && !t ? "A new session, from the fleet"
    : t ? `A new session in ${t.name}` : "A new session, unassigned"});
}

// A fork starts in its parent's directory: the agent looks the parent up by it.
function dirField(sp) {
  const locked = isFork(sp);
  const why = () => (locked ? "The parent's directory: a fork starts where its parent works."
    : !sp.cwd.trim() ? (sp.from === "fleet" && !sp.taskId ? "Needed: the fleet has no directory to start in."
      : !sp.taskId || sp.taskId === "new" ? "Needed: no task gives a directory to start in."
      : "Needed: hage knows no directory for this task.")
    : sp.parentId ? "The parent's directory. Change it to start somewhere else."
    : sp.cwdFrom ? `From ${sp.cwdFrom}. Change it to start somewhere else.`
    : "Change it to start somewhere else.");
  const note = h("span", {class: "hint" + (sp.cwd.trim() ? "" : " warn-s"), text: why()});
  const input = h("input", {class: "mono", placeholder: "/path/to/work/in", "aria-label": "directory",
    disabled: locked || null,
    oninput: (e) => {
      sp.cwd = e.target.value;
      sp.cwdFrom = null;
      note.textContent = why();
      note.classList.toggle("warn-s", !sp.cwd.trim());
      const summary = document.querySelector("#spawn .dirsum");
      if (summary) summary.textContent = dirSummary(sp);
    }});
  input.value = sp.cwd;
  return h("label", {class: "field"}, "Directory", input, note);
}

function taskSelect(sp) {
  return h("select", {class: "pick", "aria-label": "task", onchange: (e) => {
    sp.taskId = e.target.value;
    const dir = Lineage.taskDir(fleet.list.tasks.find((t) => t.taskId === sp.taskId), fleet.list.sessions);
    if (dir && !sp.cwd.trim()) Object.assign(sp, {cwd: dir.cwd, cwdFrom: dirFrom(dir)});
    drawSpawn();
  }},
  h("option", {value: "", text: "No task", selected: !sp.taskId}),
  fleet.list.tasks.filter((t) => !t.archived).sort((a, b) => a.name.localeCompare(b.name))
    .map((t) => h("option", {value: t.taskId, text: t.name, selected: sp.taskId === t.taskId})),
  h("option", {value: "new", text: "New task…", selected: sp.taskId === "new"}));
}

function newTaskBox(sp) {
  if (sp.taskId !== "new") return null;
  const box = h("input", {placeholder: "What is this work? In your own words.", "aria-label": "new task's description",
    oninput: (e) => { sp.newTask = e.target.value; }});
  box.value = sp.newTask;
  return box;
}

function taskField(sp) {
  const p = spawnParent(sp);
  if (p) {
    return h("div", {class: "field"}, "Task", h("span", {class: "hint",
      text: `${rootOf(p).task || "Unassigned"}: a spawned session follows its root's task, so it is not chosen here.`}));
  }
  return h("label", {class: "field"}, "Task", taskSelect(sp), newTaskBox(sp),
    sp.taskId === "new" ? h("span", {class: "hint", text: "hage derives the handle from the description and freezes it."}) : null);
}

const agentsOffered = () => ui.agents?.agents || [];

// Why this agent cannot be chosen for this spawn, or null.
function agentBar(sp, c) {
  const p = spawnParent(sp);
  if (!c.create) return c.reason;
  if (isFork(sp) && p && c.agent !== p.agent) return "a fork keeps its parent's agent";
  if (sp.runIn === "pane" && !c.pane) return c.paneReason;
  return null;
}

function agentButtons(sp) {
  return agentsOffered().map((c) => {
    const bar = agentBar(sp, c);
    return h("button", {type: "button", class: "act" + (sp.agent === c.agent ? " on" : ""),
      disabled: bar ? true : null,
      title: bar || `start ${c.agent}`,
      onclick: () => { sp.agent = c.agent; drawSpawn(); }},
    agentIcon(c.agent, "agicon"), ` ${agentPickLabel(sp, c.agent)}`);
  });
}

const agentsRow = (sp) => h("div", {class: "agents", "data-pick": "agents"}, agentButtons(sp));

function agentField(sp) {
  return h("div", {class: "field"}, "Agent", agentsRow(sp), pickRows(sp),
    h("span", {class: "hint", text: isFork(sp) ? "A fork keeps its parent's agent."
      : sp.runIn === "pane" ? "Greyed out: hage cannot start that agent in a Herdr pane."
      : "Greyed out: hage cannot start that agent."}));
}

// ---------------------------------------------------------------- model and effort (#594)
// The pick is kept for each agent while the form is open; a new form starts clean. The catalog
// is the agent's `agent.models` reply, read once for each form and agent, and again about every
// 2 s while the daemon refreshes it. A catalog or pick change repaints only the [data-pick]
// parts, so a prompt being typed keeps its focus.
// The rows also serve the live popover (live-pick.js): its state has the same `agent`, `picks`,
// `cats` and `pickNote`, and a `view` that says where it paints and what a committed pick does.

const spawnView = (sp) => ({
  alive: () => spawning === sp,
  root: () => document.getElementById("spawn"),
  place: (el) => placeSpawn(el, sp),
  live: false,
  picked: () => {},
});

const pickOf = (sp, agent = sp.agent) => (sp.picks[agent] ||= ModelPick.blank());
const catOf = (sp, agent = sp.agent) => sp.cats[agent]?.data || null;
const picking = (sp) => Boolean(agentCap(sp.agent)?.models);
const pickConfig = (sp) => (picking(sp) ? ModelPick.config(catOf(sp), pickOf(sp)) : null);

function agentPickLabel(sp, agent) {
  const said = sp.picks[agent] ? ModelPick.label(catOf(sp, agent), sp.picks[agent]) : "";
  return said ? `${agent} · ${said}` : agent;
}

function ensureCatalog(sp) {
  if (picking(sp) && !sp.cats[sp.agent]) readCatalog(sp, sp.agent, false);
}

async function readCatalog(sp, agent, refresh) {
  sp.cats[agent] = {data: sp.cats[agent]?.data || null, error: null};
  let data = null, error = null;
  try {
    data = await rpc("agent.models", refresh ? {agent, refresh: true} : {agent});
  } catch (e) {
    error = e.message;
  }
  if (!sp.view.alive()) return;
  sp.cats[agent] = {data: data || sp.cats[agent].data, error};
  if (data?.refreshing) setTimeout(() => { if (sp.view.alive()) readCatalog(sp, agent, false); }, 2000);
  if (sp.agent === agent) paintPick(sp);
}

function refreshCatalog(sp) {
  readCatalog(sp, sp.agent, true);
  paintPick(sp);
}

function pickModel(sp, id) {
  const {pick, note} = ModelPick.withModel(catOf(sp), pickOf(sp), id);
  sp.picks[sp.agent] = pick;
  sp.pickNote = note;
  paintPick(sp);
  sp.view.picked(sp);
}

function pickEffort(sp, effort) {
  pickOf(sp).effort = effort || null;
  paintPick(sp);
  sp.view.picked(sp);
}

// `open` shows or shuts the typed-id field; shut, it is not sent. `text` is what is typed.
function typeModel(sp, open, text) {
  const p = pickOf(sp);
  if (text !== undefined) {
    p.typed = text;
    return paintPick(sp, "typed");
  }
  Object.assign(p, {typing: open, typed: open ? p.typed : ""});
  sp.focusTyped = open;
  paintPick(sp);
  if (!open) sp.view.picked(sp);
}

const PICK_PARTS = {
  agents: agentsRow,
  model: (sp) => modelRow(sp),
  typed: (sp) => typedRow(sp),
  status: (sp) => catalogLine(sp),
  effort: (sp) => effortRow(sp),
  mchip: (sp) => modelChip(sp),
  echip: (sp) => effortChip(sp),
};

// Every [data-pick] part but `keep` is built again; the popover is placed again as it grows.
function paintPick(sp, keep = null) {
  const el = sp.view.root();
  if (!sp.view.alive() || el?.hidden !== false) return;
  for (const old of el.querySelectorAll("[data-pick]")) {
    const key = old.dataset.pick;
    if (key !== keep && PICK_PARTS[key]) old.replaceWith(PICK_PARTS[key](sp));
  }
  if (sp.focusTyped) { sp.focusTyped = false; el.querySelector(".mp-typein")?.focus(); }
  sp.view.place(el);
}

const pickHidden = (key) => h("span", {hidden: true, "data-pick": key});
const parentModel = (sp) => (sp.view.live || !isFork(sp) ? null : ShownModel.of(spawnParent(sp)).model);

function typeToggle(sp) {
  const p = pickOf(sp);
  return h("button", {type: "button", class: "mp-typeto" + (p.typing ? " on" : ""), text: "✎",
    title: p.typing ? "use the list again" : "type a model id that is not in the list",
    "aria-pressed": String(p.typing), onclick: () => typeModel(sp, !p.typing)});
}

function modelOptions(sp, cat = catOf(sp), ch = ModelPick.chosen(cat, pickOf(sp))) {
  return [h("option", {value: "", text: ModelPick.defaultOption(cat, parentModel(sp), sp.view.live).text, selected: !ch.id}),
    ch.typed ? h("option", {value: "", text: `${ch.id} (typed)`, selected: true}) : null,
    ch.id && !ch.typed && !ch.entry ? h("option", {value: ch.id, text: `${ch.id} (not in the list)`, selected: true}) : null,
    (cat?.models || []).map((m) => h("option", {value: m.id, selected: !ch.typed && ch.id === m.id,
      text: ModelPick.name(cat, m.id) || m.id}))];
}

function modelSelect(sp, cls) {
  const cat = catOf(sp), ch = ModelPick.chosen(cat, pickOf(sp));
  return h("select", {class: cls, "aria-label": "model", disabled: pickOf(sp).typing || null,
    title: ch.id ? null : ModelPick.defaultOption(cat, parentModel(sp), sp.view.live).title,
    onchange: (e) => pickModel(sp, e.target.value || null)}, modelOptions(sp, cat, ch));
}

function modelRow(sp) {
  if (!picking(sp)) return pickHidden("model");
  return h("div", {class: "mp-brow", "data-pick": "model"}, h("span", {class: "mp-blab", text: "Model"}),
    modelSelect(sp, "pick mp-msel"), typeToggle(sp));
}

function typedRow(sp) {
  const p = pickOf(sp);
  if (!picking(sp) || !p.typing) return pickHidden("typed");
  const input = h("input", {class: "mono mp-typein", spellcheck: "false", "aria-label": "model id",
    placeholder: "a model id, sent as typed", oninput: (e) => typeModel(sp, true, e.target.value),
    onchange: () => sp.view.picked(sp)});
  input.value = p.typed;
  return h("div", {class: "mp-typed", "data-pick": "typed"}, input,
    h("span", {class: "hint", text: "hage does not check it; the agent refuses an id it does not know."}));
}

function catalogLine(sp) {
  if (!picking(sp)) return pickHidden("status");
  const read = sp.cats[sp.agent], cat = read?.data || null;
  const said = read?.error && !cat ? {kind: "failed", text: `Not read: ${read.error}`} : ModelPick.status(cat, Date.now() / 1000);
  return h("div", {class: "mp-status", "data-pick": "status"},
    said.kind === "refreshing" ? h("span", {class: "mp-spin", "aria-hidden": "true"}) : null,
    h("span", {class: `mp-${said.kind}`, text: said.text}),
    said.kind === "refreshing" || said.kind === "loading" ? null
      : h("button", {type: "button", class: "mp-refresh", text: "↻", title: "read the model list again", onclick: () => refreshCatalog(sp)}));
}

// Only a live session can state an effort that the list does not offer; a spawn sends none.
const unlistedOf = (sp, e) => (sp.view.live ? e.unlisted : null);

function effortHint(sp, e) {
  const lines = [e.none ? "This model has no effort setting." : null,
    e.unsure ? `hage does not know this model's efforts: these are all of ${sp.agent}'s. The agent may clamp or refuse one.` : null,
    sp.view.live && !e.def && !e.none ? "Default applies at the next resume: hage knows no default effort to state now." : null,
    unlistedOf(sp, e) ? `${unlistedOf(sp, e)} is not in the catalog.` : null,
    sp.pickNote];
  sp.pickNote = null;
  const text = lines.filter(Boolean).join(" ");
  return text ? h("div", {class: "hint mp-ehint", text}) : null;
}

function effortRow(sp) {
  const e = ModelPick.efforts(catOf(sp), pickOf(sp));
  if (!picking(sp) || !e.axis) return pickHidden("effort");
  const now = pickOf(sp).effort;
  const extra = unlistedOf(sp, e);
  const unlisted = (x) => Boolean(x) && x === extra;
  const mark = (x) => (unlisted(x) ? " unlisted" : e.unsure && x ? " unsure" : "");
  const seg = e.none && !extra ? h("span", {class: "mp-dim", text: "none"})
    : h("div", {class: "mp-seg", role: "radiogroup", "aria-label": "effort"},
      [null, ...e.list, ...(extra ? [extra] : [])].map((x) => h("button", {type: "button", role: "radio", class: (now === x ? "on" : "") + mark(x),
        "aria-checked": String(now === x), text: ModelPick.effortWord(e, x), title: unlisted(x) ? "not in the catalog" : null,
        onclick: () => pickEffort(sp, x)})));
  return h("div", {class: "mp-effort", "data-pick": "effort"},
    h("div", {class: "mp-brow"}, h("span", {class: "mp-blab", text: "Effort"}), seg), effortHint(sp, e));
}

// Sheet and popover: under the agent buttons.
function pickRows(sp) {
  return h("div", {class: "mp-b", hidden: !picking(sp) || null},
    modelRow(sp), typedRow(sp), catalogLine(sp), effortRow(sp));
}

// Composer: a model chip with ✎ and an effort chip; the typed id and the catalog line below.
function modelChip(sp) {
  if (!picking(sp)) return pickHidden("mchip");
  return h("label", {class: "chiplab", "data-pick": "mchip"}, "model ", modelSelect(sp, "pick chipsel"), typeToggle(sp));
}

function effortChip(sp) {
  const e = ModelPick.efforts(catOf(sp), pickOf(sp));
  if (!picking(sp) || !e.axis) return pickHidden("echip");
  const now = pickOf(sp).effort;
  return h("label", {class: "chiplab", "data-pick": "echip"}, "effort ",
    h("select", {class: "pick chipsel" + (e.unsure ? " unsure" : ""), "aria-label": "effort", disabled: e.none || null,
      title: e.unsure ? `hage does not know this model's efforts: these are all of ${sp.agent}'s` : null, onchange: (ev) => pickEffort(sp, ev.target.value)},
      h("option", {value: "", text: e.none ? "none" : ModelPick.effortWord(e, null), selected: !now}),
      e.list.map((x) => h("option", {value: x, text: x + (e.unsure ? "?" : ""), selected: now === x}))));
}

function composerPickLine(sp) {
  return h("div", {class: "mp-cline", hidden: !picking(sp) || null}, typedRow(sp), catalogLine(sp));
}

// ---------------------------------------------------------------- run in: hage or a Herdr pane

const RUN_IN = [["hage", "hage"], ["pane", "Herdr pane"]];

function runInSays(sp) {
  if (sp.runIn === "hage") return {note: "hage runs the agent and drives it: no pane, no terminal."};
  const c = agentCap(sp.agent);
  if (c && !c.pane) return {warn: c.paneReason};
  if (c?.paneReason) return {note: `${c.paneReason}.`};
  return {note: "The agent's own CLI runs in a new Herdr pane, the one writer. hage shows it and its asks,"
    + " and does not drive it: you prompt it in the pane." + (isFork(sp) ? " hage makes the fork, then the pane continues it." : "")};
}

function setRunIn(sp, where) {
  sp.runIn = where;
  drawSpawn();
}

function runInButtons(sp) {
  return RUN_IN.map(([where, label]) => {
    const off = where === "pane" && !fleet.list.herdr;
    return h("button", {type: "button", class: "act" + (sp.runIn === where ? " on" : ""), text: label,
      disabled: off || null, title: off ? "Herdr is not running, so hage cannot open a pane" : `run it in ${label}`,
      onclick: () => setRunIn(sp, where)});
  });
}

function runInNote(sp, tag = "span") {
  const says = runInSays(sp);
  const off = !fleet.list.herdr ? " Herdr is not running, so a pane cannot be chosen." : "";
  return h(tag, {class: "hint" + (says.warn ? " warn-s" : ""), text: (says.warn || says.note) + off});
}

function runInField(sp) {
  return h("div", {class: "field"}, "Run in", h("div", {class: "agents"}, runInButtons(sp)), runInNote(sp));
}

// ---------------------------------------------------------------- start: fork, seed or blank
// Fork: the agent copies the parent's conversation (same agent, same directory). Seed: hage hands
// the parent's context to a new conversation as text, for any agent (#176). Blank: no context.

const START = [["fork", "⑂ Fork"], ["seed", "Seed"], ["blank", "Blank"]];

const isFork = (sp) => sp.start === "fork" && Boolean(spawnParent(sp));
const canFork = (p) => Boolean(p && agentCap(p.agent)?.fork && p.readable && p.fork !== false);
const canSeed = (p) => Boolean(p && agentCap(p.agent)?.seed && p.readable);
const firstStart = (p) => (canFork(p) ? "fork" : canSeed(p) ? "seed" : "blank");

// Why this start cannot be chosen for this parent, or null.
function startBar(p, start) {
  if (start === "blank") return null;
  if (!p.readable) return `${short(p)} has no conversation on disk yet`;
  if (start === "fork" && !agentCap(p.agent)?.fork) return `hage cannot fork a ${p.agent} session`;
  if (start === "fork" && p.fork === false) return `hage cannot fork ${short(p)}: it ${p.notForkableReason || "could not resume it"}`;
  if (start === "seed" && !agentCap(p.agent)?.seed) {
    return agentCap(p.agent)?.seedReason || `hage cannot read a ${p.agent} session for a handoff`;
  }
  return null;
}

// The page may not have the extension's row yet, after a reload hint.
function handoffVia() {
  try { return Ext.setting("handoff", "via"); } catch { return "file"; }
}

// What the spawn does with the parent's conversation, in words; `warn` when it falls short.
function startSays(sp) {
  const p = spawnParent(sp);
  if (!p) return null;
  if (sp.start === "fork") {
    return {note: `The child starts from ${short(p)}'s conversation, up to its last complete turn. The parent is not changed.`};
  }
  if (sp.start === "seed") {
    const where = handoffVia() === "prompt" ? "inside the first prompt" : "in a file the first prompt names";
    if (sp.runIn === "pane" && !sp.prompt.trim()) {
      return {note: `A new conversation gets ${short(p)}'s context as text, ${where}: its latest summary and the turns`
        + " after it. With no first prompt, the handoff is the pane's first prompt: the agent reads it, says so, and waits."};
    }
    return {note: `A new conversation gets ${short(p)}'s context as text, ${where}: its latest summary and the turns`
      + " after it." + (sp.prompt.trim() ? "" : " It waits for your first prompt, which carries it.")};
  }
  if (!p.readable) return {note: `Blank: ${short(p)} has no conversation on disk yet, so there is nothing to fork or hand off.`};
  return {note: "Blank: the child starts with no conversation."};
}

function setStart(sp, start) {
  sp.start = start;
  const p = spawnParent(sp);
  if (start === "fork") Object.assign(sp, {agent: p.agent, cwd: p.cwd});
  drawSpawn();
}

function startButtons(sp) {
  const p = spawnParent(sp);
  return START.map(([start, label]) => {
    const bar = startBar(p, start);
    return h("button", {type: "button", class: "act" + (sp.start === start ? " on" : ""), text: label,
      disabled: bar ? true : null, title: bar || `start: ${start}`, "aria-pressed": String(sp.start === start),
      onclick: () => setStart(sp, start)});
  });
}

function startNote(sp, tag = "span") {
  const says = startSays(sp);
  return says ? h(tag, {class: "hint" + (says.warn ? " warn-s" : ""), text: says.warn || says.note}) : null;
}

function startField(sp) {
  if (!spawnParent(sp)) return null;
  return h("div", {class: "field"}, "Start", h("div", {class: "agents"}, startButtons(sp)), startNoteOf(sp));
}

// The session's Description: your words, stored verbatim, and the name its row shows first.
function describeBox(sp) {
  const box = h("input", {class: "describe", "aria-label": "description",
    placeholder: "Description, optional: your words for this session",
    oninput: (e) => { sp.description = e.target.value; }});
  box.value = sp.description;
  return box;
}

function describeField(sp) {
  return h("label", {class: "field"}, "Description", describeBox(sp),
    h("span", {class: "hint", text: "Optional. It names the session's row, before anything a model infers. Edit it later in its panel."}));
}

function promptBox(sp, rows) {
  const box = h("textarea", {class: "prompt", rows: String(rows), "aria-label": "first prompt",
    placeholder: "First prompt, optional. Empty: the session starts and waits for you.",
    oninput: (e) => {
      const had = Boolean(sp.prompt.trim());
      sp.prompt = e.target.value;
      if (had !== Boolean(sp.prompt.trim()) && sp.start === "seed") redrawStartNote(sp);
    },
    onkeydown: (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submitSpawn(); } }});
  box.value = sp.prompt;
  return box;
}

// The prompt box keeps its focus: only the note that depends on it is redrawn.
function redrawStartNote(sp) {
  const old = document.querySelector("#spawn .start-note");
  if (old) old.replaceWith(startNoteOf(sp));
}

const startNoteOf = (sp, tag = "span") => {
  const el = startNote(sp, tag);
  if (el) el.classList.add("start-note");
  return el || h(tag, {class: "start-note", hidden: true});
};

const spawnLabel = (sp) => (sp.busy ? "Spawning…" : isFork(sp) ? "Spawn the fork" : sp.start === "seed" && spawnParent(sp) ? "Spawn, seeded" : "Spawn");

function errorBox(sp) {
  if (!sp.error) return null;
  return h("div", {class: "warn sig spawn-error", role: "alert"}, sp.error,
    sp.blankInstead ? h("button", {class: "act", text: "Start it blank instead",
      onclick: () => { sp.start = "blank"; submitSpawn(); }}) : null);
}

function spawnActions(sp) {
  return h("div", {class: "row"},
    h("button", {class: "act fill", text: spawnLabel(sp), disabled: sp.busy || null, onclick: submitSpawn}),
    h("button", {class: "act", text: "Cancel", onclick: closeSpawn}),
    h("span", {class: "hint", text: "⌘↵ spawns · Esc cancels"}));
}

function sheetForm(sp) {
  return [
    h("div", {class: "sh"}, h("h2", {text: "New session"}),
      h("button", {class: "act plain close", text: "×", "aria-label": "close", onclick: closeSpawn})),
    fromLine(sp), startField(sp), agentField(sp), runInField(sp), taskField(sp), dirField(sp), describeField(sp),
    h("label", {class: "field"}, "First prompt", promptBox(sp, 5)),
    errorBox(sp), spawnActions(sp)];
}

function popForm(sp) {
  const t = fleet.list.tasks.find((t) => t.taskId === sp.taskId);
  const folded = h("details", {class: "more", open: sp.more || !sp.cwd.trim() || sp.taskId === "new" || null,
    ontoggle: (e) => { sp.more = e.target.open; }},
  h("summary", {}, "Directory and task ",
    h("span", {class: "mono hint dirsum", text: dirSummary(sp)}),
    spawnParent(sp) ? null : h("span", {class: "hint", text: ` · ${t?.name || (sp.taskId === "new" ? "a new task" : "no task")}`})),
  dirField(sp), taskField(sp));
  return [
    h("div", {class: "bar"}, h("b", {text: "New session"}),
      h("button", {class: "act plain x", text: "×", "aria-label": "close", onclick: closeSpawn})),
    fromLine(sp), promptBox(sp, 3),
    agentsRow(sp), pickRows(sp),
    h("div", {class: "agents runin"}, h("span", {class: "hint", text: "Run in "}), runInButtons(sp)), runInNote(sp, "div"),
    spawnParent(sp) ? h("div", {class: "agents"}, h("span", {class: "hint", text: "Start "}), startButtons(sp)) : null,
    startNoteOf(sp, "div"),
    describeBox(sp), folded, errorBox(sp), spawnActions(sp)];
}

function composerForm(sp) {
  const p = spawnParent(sp);
  const agent = h("select", {class: "pick chipsel", "aria-label": "agent", onchange: (e) => { sp.agent = e.target.value; drawSpawn(); }},
    agentsOffered().map((c) => h("option", {value: c.agent, selected: sp.agent === c.agent,
      disabled: agentBar(sp, c) ? true : null,
      text: c.agent + (agentBar(sp, c) ? ` — ${agentBar(sp, c)}` : "")})));
  const runIn = h("select", {class: "pick chipsel", "aria-label": "run in", onchange: (e) => setRunIn(sp, e.target.value)},
    RUN_IN.map(([where, label]) => h("option", {value: where, text: label, selected: sp.runIn === where,
      disabled: (where === "pane" && !fleet.list.herdr) || null})));
  const dir = h("input", {class: "mono chipin" + (sp.cwd.trim() ? "" : " needed"), placeholder: "directory: needed",
    "aria-label": "directory", size: String(Math.max(19, Math.min(46, sp.cwd.length + 1))), disabled: isFork(sp) || null,
    oninput: (e) => { sp.cwd = e.target.value; e.target.classList.toggle("needed", !sp.cwd.trim()); }});
  dir.value = sp.cwd;
  return [
    h("div", {class: "crow"}, fromLine(sp),
      h("button", {class: "act plain x", text: "×", "aria-label": "close", onclick: closeSpawn})),
    h("div", {class: "crow chips"},
      p ? h("label", {class: "chiplab"}, "start ", h("select", {class: "pick chipsel", "aria-label": "start",
        onchange: (e) => setStart(sp, e.target.value)}, START.map(([start, label]) => h("option", {value: start,
          text: label + (startBar(p, start) ? ` — ${startBar(p, start)}` : ""), selected: sp.start === start,
          disabled: startBar(p, start) ? true : null})))) : null,
      h("label", {class: "chiplab"}, "agent ", agent), modelChip(sp), effortChip(sp),
      h("label", {class: "chiplab"}, "run in ", runIn),
      p ? h("span", {class: "chipnote", text: `task: ${rootOf(p).task || "Unassigned"} (its root's)`})
        : h("label", {class: "chiplab"}, "task ", taskSelect(sp)),
      h("label", {class: "chiplab"}, "in ", dir)),
    composerPickLine(sp), newTaskBox(sp), startNoteOf(sp, "div"), runInNote(sp, "div"), describeBox(sp),
    h("div", {class: "crow"}, promptBox(sp, 3),
      h("button", {class: "act fill go", text: spawnLabel(sp), disabled: sp.busy || null, onclick: submitSpawn})),
    errorBox(sp)];
}

function drawSpawn() {
  const el = document.getElementById("spawn");
  const sp = spawning;
  if (!sp) { el.hidden = true; el.replaceChildren(); el.className = ""; return; }
  const kind = settings.spawnForm;
  el.hidden = false;
  el.className = `spawn-form spawn-${kind}` + (kind === "sheet" ? " sheet" : "");
  const kids = kind === "sheet" ? sheetForm(sp) : kind === "composer" ? composerForm(sp) : popForm(sp);
  el.replaceChildren(...kids.flat(Infinity).filter(Boolean));
  placeSpawn(el, sp);
  if (sp.focus) { sp.focus = false; el.querySelector("textarea.prompt")?.focus(); }
  if (sp.focusTyped) { sp.focusTyped = false; el.querySelector(".mp-typein")?.focus(); }
  ensureCatalog(sp);
}

function placeSpawn(el, sp) {
  if (settings.spawnForm === "popover") {
    const w = el.offsetWidth, ht = el.offsetHeight;
    el.style.left = clamp(sp.at.x + 14, 8, innerWidth - w - 8) + "px";
    el.style.top = clamp(sp.at.y - 24, 8, Math.max(8, innerHeight - ht - 8)) + "px";
  } else {
    el.style.left = el.style.top = "";
  }
}

// A refused fork or handoff leaves nothing behind, so it can be sent again as a blank child.
const startRefused = (error) => /nothing to fork|nothing to hand off|cannot hand off|busy/i.test(error.message);

async function submitSpawn() {
  const sp = spawning;
  if (!sp || sp.busy) return;
  const p = spawnParent(sp);
  Object.assign(sp, {busy: true, error: null, blankInstead: false});
  drawSpawn();
  try {
    if (sp.taskId === "new") {
      // Kept on the form, so a spawn that fails after it does not make the task twice.
      sp.taskId = (await rpc("task.new", {description: sp.newTask, roots: []})).taskId;
    }
    const config = pickConfig(sp);
    const made = await rpc("session.new", {
      parent: sp.parentId, start: p ? sp.start : null, agent: sp.agent,
      cwd: isFork(sp) ? null : sp.cwd.trim() || null,
      task: p ? null : sp.taskId || null,
      description: sp.description.trim() ? sp.description : null,
      prompt: sp.prompt.trim() || null, runsIn: sp.runIn, ...(config ? {config} : {})});
    closeSpawn();
    ui.notice = `spawned ${made.sessionId.slice(2, 10)}` + (p ? ` from ${short(p)}, ${{fork: "a fork", seed: "seeded", blank: "blank"}[made.start] || made.start}` : "")
      + (made.runsIn === "pane" ? ` in Herdr pane ${made.paneId}: answer any dialog there` + (made.paneNote ? `. ${made.paneNote}` : "")
        : made.prompted ? "; its first prompt is running" : "; it waits for you");
    ui.picked = made.sessionId;
    await poll();
    if (!fleet.list.sessions.some((x) => x.sessionId === made.sessionId)) {
      ui.notice += ". It works in a temp folder, so it is not drawn: Settings → Temp dirs → Show lists it";
      render();
    }
  } catch (error) {
    Object.assign(sp, {busy: false, error: `Not spawned: ${error.message}`, blankInstead: Boolean(p && sp.start !== "blank" && startRefused(error))});
    drawSpawn();
  }
}

// ---------------------------------------------------------------- Close session
// Close = stop (only a session hage drives) + forget. The dialog says what each part does to
// this session before anything happens; nothing is sent until "Close session". A session in a
// Herdr pane is never stopped by hage, so for it the action is named Forget.

const driven = (x) => x.drives;
const closeWord = (x) => (inPane(x) ? "Forget" : "Close session");

function closeSays(x) {
  const ks = kidsOf(x), asks = (fleet.asks.asks || []).filter((a) => a.sessionId === x.sessionId);
  return [
    driven(x) ? `Stops its ${x.agent} process. A turn in progress ends unfinished.`
      : inPane(x) ? `hage forgets this session. The agent keeps running in its Herdr pane; stop it there.`
      : x.liveness === "alive" ? `hage does not drive it, so hage cannot stop it: its ${x.agent} keeps running`
        + " in its own terminal. hage only forgets it."
      : `Its ${x.agent} process has already ended (${x.liveness}); nothing is stopped.`,
    "Forgets it: it leaves the fleet, and a sweep does not bring it back. Closed → Forgotten restores its saved record without resuming.",
    asks.length ? `${asks.length === 1 ? "The ask" : `${asks.length} asks`} waiting on you ${asks.length === 1 ? "ends" : "end"} unanswered.` : null,
    ks.length ? `Its ${ks.length} spawned session${ks.length === 1 ? "" : "s"} (${ks.map(short).join(", ")})`
      + " stay open with their saved parent reference." : null,
    x.description ? "Your description, name and filing are retained for Restore." : null,
    `${x.agent}'s own conversation files stay on disk.`,
  ].filter(Boolean);
}

function openClose(x) {
  closing = {id: x.sessionId, busy: false, error: null};
  drawClose();
}

function cancelClose() {
  if (closing?.busy) return;
  closing = null;
  drawClose();
}

function drawClose() {
  const el = document.getElementById("closer");
  const c = closing, x = c && lin().byId.get(c.id);
  if (!x) { el.hidden = true; el.replaceChildren(); return; }
  el.hidden = false;
  const cancel = h("button", {class: "act", text: "Cancel", disabled: c.busy || null, onclick: cancelClose});
  el.replaceChildren(h("div", {class: "dialog", role: "alertdialog", "aria-modal": "true",
    "aria-labelledby": "close-title", "aria-describedby": "close-says"},
  h("h2", {id: "close-title"}, inPane(x) ? "Forget " : "Close ", agentIcon(x.agent, "agicon"), " ", h("span", {class: "mono", text: short(x)}), "?"),
  h("div", {class: "dname", text: lineOf(x).text || shortCwd(x.cwd)}),
  h("ul", {id: "close-says"}, closeSays(x).map((line) => h("li", {text: line}))),
  c.error ? h("div", {class: "warn sig", role: "alert", text: c.error}) : null,
  h("div", {class: "row"},
    h("button", {class: "act stop", text: c.busy ? (inPane(x) ? "Forgetting…" : "Closing…") : closeWord(x), disabled: c.busy || null,
      onclick: () => doClose(x)}),
    cancel)));
  el.onclick = (e) => { if (e.target === el) cancelClose(); };
  if (!c.busy) cancel.focus();
}

async function doClose(x) {
  const c = closing;
  Object.assign(c, {busy: true, error: null});
  drawClose();
  const ks = kidsOf(x).length;
  let stopped = false;
  try {
    if (driven(x)) {
      try {
        await rpc("session.stop", {sessionId: x.sessionId});
        stopped = true;
      } catch (error) {
        // A session hage started under an earlier daemon runs on, but this one does not hold it.
        if (!/nothing to stop/.test(error.message)) throw error;
      }
    }
    await rpc("session.forget", {sessionId: x.sessionId});
    closing = null;
    drawClose();
    if (ui.picked === x.sessionId) ui.picked = null;
    ui.notice = (inPane(x) ? `forgot ${short(x)}; its Herdr pane runs on` : `closed ${short(x)}: ${stopped ? "stopped and " : ""}forgotten`)
      + (ks ? `; ${ks} spawned session${ks === 1 ? " keeps its" : "s keep their"} saved parent reference` : "");
    await poll();
  } catch (error) {
    // A stop that worked and a forget that failed leave it exited, still listed: say so.
    Object.assign(c, {busy: false, error: `Not ${inPane(x) ? "forgotten" : "closed"}${stopped ? " (it was stopped)" : ""}: ${error.message}`});
    drawClose();
    poll();
  }
}

// ---------------------------------------------------------------- Name a session
// The logic is the daemon's `session.name`; SessionNaming holds the steps.

function openNaming(x) {
  const opened = naming = SessionNaming.open(x);
  drawNaming(true);
  SessionNaming.advise(opened, rpc).then((r) => {
    if (naming !== opened || !r.advice) return;
    naming.advice = r.advice;
    paintAdvice();
  });
  SessionNaming.suggestable(opened, rpc).then((ok) => {
    if (naming !== opened || !ok) return;
    naming.canSuggest = true;
    paintAdvice();
  });
}

// A model call can take seconds: a reply for a dialog closed or opened again is dropped.
async function suggestName() {
  const n = naming;
  if (!n || n.suggesting) return;
  const ask = n.suggesting = {};
  n.error = null;
  paintAdvice();
  const patch = await SessionNaming.suggest(n, rpc);
  if (naming?.suggesting !== ask) return;
  Object.assign(naming, patch, {suggesting: null});
  if (patch.error) drawNaming(true); else paintAdvice();
}

// The ghost text and its source line, drawn in place so the caret stays where it is.
let adviceParts = null;
function paintAdvice() {
  const n = naming, {ghost, why, input, suggest} = adviceParts || {};
  if (!n || !ghost) return;
  const button = SessionNaming.suggestButton(n);
  Object.assign(suggest, {hidden: button.hidden, disabled: button.disabled, textContent: button.text});
  const rest = SessionNaming.ghost(n);
  ghost.replaceChildren(n.value, h("b", {text: rest}));
  input.placeholder = SessionNaming.placeholder(n);
  const line = SessionNaming.adviceLine(n);
  why.hidden = !line;
  why.replaceChildren(...(line ? [line, " ", h("kbd", {text: "Tab"}), " to take it."] : []));
}

function cancelNaming() {
  if (naming?.busy) return;
  naming = null;
  drawNaming();
}

async function stepNaming(step) {
  if (naming.busy) return;
  naming.busy = true;
  drawNaming();
  const next = await step(naming, rpc);
  if (next.step !== "done") {
    naming = next;
    drawNaming(next.step === "edit");
    return;
  }
  const r = next.result;
  naming = null;
  drawNaming();
  if (r) {
    ui.notice = r.name ? `${r.sessionId} is named ${r.name}` : `${r.sessionId} has no name`;
    await poll();
  }
}

function drawNaming(focus) {
  const el = document.getElementById("namer");
  const n = naming, x = n && lin().byId.get(n.id);
  if (!x) { el.hidden = true; el.replaceChildren(); return; }
  el.hidden = false;
  const holder = n.holder && lin().byId.get(n.holder);
  const cancel = h("button", {class: "act", text: "Cancel", disabled: n.busy || null, onclick: cancelNaming});
  const input = h("input", {class: "mono", value: n.value, disabled: n.busy || n.step === "confirm" || null,
    "aria-label": "session name", placeholder: SessionNaming.placeholder(n), maxlength: 64, spellcheck: "false",
    oninput: (e) => { n.value = e.target.value; paintAdvice(); },
    onscroll: (e) => { e.target.previousSibling.scrollLeft = e.target.scrollLeft; },
    onkeydown: (e) => {
      if (e.key === "Enter") return stepNaming(SessionNaming.save);
      const t = e.target, atEnd = t.selectionStart === t.value.length && t.selectionEnd === t.value.length;
      const taken = !e.shiftKey && SessionNaming.key(n, {key: e.key, atEnd});
      if (!taken) return;
      e.preventDefault();
      Object.assign(n, taken);
      t.value = n.value;
      paintAdvice();
    }});
  const confirming = n.step === "confirm";
  adviceParts = {ghost: h("div", {class: "name-ghost mono", "aria-hidden": "true"}), why: h("div", {class: "name-why", hidden: true}), input,
    suggest: h("button", {class: "act", hidden: true, title: "a model reads the description, subject, title, first message and folder; nothing is saved",
      onclick: suggestName})};
  el.replaceChildren(h("div", {class: "dialog", role: "dialog", "aria-modal": "true", "aria-labelledby": "name-title"},
    h("h2", {id: "name-title"}, n.had ? "Rename " : "Name ", agentIcon(x.agent, "agicon"), " ",
      h("span", {class: "mono", text: x.sessionId})),
    h("div", {class: "dname", text: lineOf(x).text || shortCwd(x.cwd)}),
    h("div", {class: "name-field"}, adviceParts.ghost, input),
    adviceParts.why,
    h("div", {class: "hint", text: "1-64 letters, digits, - and _. Agents and people address the session by it."}),
    confirming ? h("div", {class: "warn", role: "alert", text: n.warning}) : null,
    n.error ? h("div", {class: "warn sig", role: "alert"}, n.error,
      holder ? [": ", h("button", {class: "link", title: "open it",
        onclick: () => { cancelNaming(); pick(holder.sessionId); }}, holder.name || lineOf(holder).text || shortCwd(holder.cwd))] : null) : null,
    h("div", {class: "row"},
      confirming
        ? [h("button", {class: "act", text: n.busy ? "Renaming…" : "Rename", disabled: n.busy || null,
          onclick: () => stepNaming(SessionNaming.confirm)}),
        h("button", {class: "act", text: "Back", disabled: n.busy || null,
          onclick: () => { naming = SessionNaming.back(n); drawNaming(true); }})]
        : [h("button", {class: "act", text: n.busy ? "Saving…" : "Save", disabled: n.busy || null,
          onclick: () => stepNaming(SessionNaming.save)}),
        n.had ? h("button", {class: "act", text: "Clear", disabled: n.busy || null,
          title: "drop the name; it stays an address of this session until it is released",
          onclick: () => stepNaming(SessionNaming.clear)}) : adviceParts.suggest],
      cancel)));
  el.onclick = (e) => { if (e.target === el) cancelNaming(); };
  paintAdvice();
  if (focus && !n.busy) input.focus();
}

// Esc closes the dialog, then the form, before anything fleet.js closes.
addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !(spawning || closing || naming)) return;
  e.stopImmediatePropagation();
  if (naming) cancelNaming(); else if (closing) cancelClose(); else closeSpawn();
}, true);
