"use strict";
// The live model popover (#597): the agent icon on a session panel's header opens the spawn
// form's Model and Effort rows for that session. A choice applies on select through
// `session.setConfig`; during a turn the daemon holds it for the next one. A pane session's
// popover only reads: hage has no channel into the pane's process. Loaded after spawn.js.

let livePick = null;
const TURN_HELD = "A turn runs: the change applies from the next turn.";

const PANE_CONFIG = "Runs in a pane: change it there with /model";

function liveReadOnly(x) {
  if (inPane(x) && !x.drives) return PANE_CONFIG;
  const cap = agentCap(x.agent);
  if (!cap?.setConfig || !cap?.models) return `hage cannot change the model of this ${x.agent} session`;
  return null;
}

async function openLivePick(x, e) {
  if (!ui.agents) await refreshAgents();
  const lp = livePick = {sessionId: x.sessionId, agent: x.agent, row: x, config: {...x.config}, held: {...x.heldConfig}, configAt: x.configAt ?? null,
    picks: {[x.agent]: ModelPick.fromConfig(x.config)}, cats: {}, pickNote: null, said: null,
    queue: Promise.resolve(), readOnly: liveReadOnly(x), at: {x: e?.clientX ?? innerWidth / 2, y: e?.clientY ?? 80}};
  lp.view = {alive: () => livePick === lp, root: () => document.getElementById("livepick"),
    place: (el) => placeLivePick(el, lp), live: true, picked: livePicked};
  drawLivePick();
}

function closeLivePick() {
  livePick = null;
  drawLivePick();
}

// Changes go one at a time, each against the config the last reply stated.
function livePicked(lp) {
  if (lp.readOnly) return;
  const pick = pickOf(lp);
  const next = {model: ModelPick.chosen(catOf(lp), pick).id, effort: pick.effort};
  lp.queue = lp.queue.then(() => applyLive(lp, next));
}

async function applyLive(lp, next) {
  const change = ModelPick.changes(lp.config, next);
  if (!change) return;
  lp.said = {kind: "applying", text: "applying…"};
  drawLivePick(lp);
  try {
    const r = await rpc("session.setConfig", {sessionId: lp.sessionId, config: change});
    Object.assign(lp, {config: r.config, held: r.held || {}, configAt: r.configAt ?? lp.configAt});
    lp.said = r.status === "applied" ? {kind: "applied", text: "Applied."}
      : Object.keys(lp.held).length ? {kind: "held", text: TURN_HELD}
      : {kind: "held", text: "Saved: it applies when the session resumes."};
    const row = fleet.list.sessions.find((s) => s.sessionId === lp.sessionId);
    if (row) Object.assign(row, {config: r.config, heldConfig: lp.held, configAt: lp.configAt});
  } catch (e) {
    lp.said = {kind: "failed", text: e.message};
  }
  lp.picks[lp.agent] = ModelPick.fromConfig(lp.config);
  drawLivePick(lp);
  render();
}

// The session's shown value, with the config and held change the last reply stated.
const liveLabel = (lp) => modelLabel({...(fleet.list.sessions.find((s) => s.sessionId === lp.sessionId) || lp.row),
  config: lp.config, heldConfig: lp.held, configAt: lp.configAt});

function liveHead(lp) {
  const said = liveLabel(lp);
  return h("div", {class: "bar"},
    h("span", {class: "lp-title"}, agentIcon(lp.agent, "agicon"), " ",
      h("b", {text: said, title: said})),
    h("button", {class: "act plain", text: "×", "aria-label": "close", title: "close (Esc)", onclick: closeLivePick}));
}

// What the agent reported, then what hage stated: a pane session's popover, or an agent hage
// cannot change.
function liveRows(lp) {
  const row = fleet.list.sessions.find((s) => s.sessionId === lp.sessionId) || lp.row;
  return [["Reported", ModelPick.reportedText(row.reported, Date.now() / 1000, Catalogs.get(lp.agent))],
    ["Model", lp.config.model || null], ["Effort", lp.config.effort || null]];
}

function liveStated(lp) {
  const empty = {Reported: "not reported yet"};
  const row = ([label, value]) => h("div", {class: "mp-brow"}, h("span", {class: "mp-blab", text: label}),
    h("span", {class: value ? "mono" : "mp-dim", text: value || empty[label] || "Agent default"}));
  return h("div", {class: "mp-b"}, liveRows(lp).map(row), h("div", {class: "hint lp-note", text: lp.readOnly}));
}

function liveSaid(lp) {
  const said = lp.said || (Object.keys(lp.held).length ? {kind: "held", text: TURN_HELD} : null);
  return said ? h("div", {class: `lp-said lp-${said.kind}`, role: "status", text: said.text}) : null;
}

function drawLivePick(only = livePick) {
  const el = document.getElementById("livepick");
  const lp = livePick;
  if (only !== lp) return;
  if (!lp) { el.hidden = true; el.replaceChildren(); return; }
  el.hidden = false;
  el.className = "spawn-form live-pick";
  el.replaceChildren(...[liveHead(lp), lp.readOnly ? liveStated(lp) : [pickRows(lp), liveSaid(lp)]].flat(Infinity).filter(Boolean));
  placeLivePick(el, lp);
  if (!lp.readOnly) ensureCatalog(lp);
}

const newerRow = (lp, row) => (row.configAt ?? 0) >= (lp.configAt ?? 0);
const replaceIfChanged = (old, node) => { if (old && !old.isEqualNode(node)) old.replaceWith(node); };

function followLivePick() {
  const lp = livePick;
  const row = lp && fleet.list.sessions.find((s) => s.sessionId === lp.sessionId);
  if (!row || lp.said?.kind === "applying" || !newerRow(lp, row)) return;
  const changedElsewhere = ModelPick.changes(lp.config, row.config);
  const holdChanged = JSON.stringify(lp.held) !== JSON.stringify({...row.heldConfig});
  Object.assign(lp, {row, config: {...row.config}, held: {...row.heldConfig}, configAt: row.configAt ?? null});
  if (changedElsewhere) {
    const {typed, typing} = pickOf(lp);
    lp.picks[lp.agent] = {...ModelPick.fromConfig(lp.config), typed, typing};
    paintPick(lp, "typed");
  }
  // The turn's hold line goes when the change applies; another client's hold replaces an earlier result.
  const held = Object.keys(lp.held).length > 0;
  if (holdChanged && lp.said && (held ? lp.said.kind !== "held" : lp.said.text === TURN_HELD)) lp.said = null;
  const el = document.getElementById("livepick");
  replaceIfChanged(el.querySelector(".bar"), liveHead(lp));
  if (lp.readOnly) replaceIfChanged(el.querySelector(".mp-b"), liveStated(lp));
  else followSaid(el, liveSaid(lp));
}

function followSaid(el, said) {
  const old = el.querySelector(".lp-said");
  if (old && said) replaceIfChanged(old, said);
  else if (old) old.remove();
  else if (said) el.querySelector(".mp-b").after(said);
}

function placeLivePick(el, lp) {
  const w = el.offsetWidth, ht = el.offsetHeight;
  el.style.left = clamp(lp.at.x - 12, 8, innerWidth - w - 8) + "px";
  el.style.top = clamp(lp.at.y + 16, 8, Math.max(8, innerHeight - ht - 8)) + "px";
}

// A click outside the popover, or Esc, closes it.
document.addEventListener("click", (e) => {
  if (!livePick || e.target.closest?.("#livepick, .agpick, [data-livepick]")) return;
  closeLivePick();
}, true);

addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !livePick) return;
  e.stopImmediatePropagation();
  closeLivePick();
}, true);
