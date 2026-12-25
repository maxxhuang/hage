"use strict";
// The prompt box and the drive controls (Send, Interrupt, Stop). Loaded after fleet.js and
// spawn.js. Settings → Prompting chooses the place and the send key.
//
// A box is one DOM node per place and session, kept across renders: a poll redraws the panel
// every 2 s, and a box rebuilt under your typing would lose the text and the caret.

const DRIVE = {
  nodes: new Map(),     // `${place}:${sessionId}` → box node
  drafts: new Map(),    // sessionId → text not sent yet; shared by every box of the session
  trail: new Map(),     // sessionId → [{text, how, why, at, sig}], newest last
  pending: new Map(),   // sessionId → "resuming" or "stopping", while this page waits for it
  stopAsk: null,        // the Stop dialog: {sid, busy, error}
  busy: new Set(),      // sessionIds with a call in flight
  target: null,         // the composer's session
  hand: null,           // the hand-over dialog: {sid, to: "hage"|"pane", plan, busy, stuck, error}
};

const rowOf = (sid) => fleet?.list.sessions.find((r) => r.sessionId === sid);
const driveMode = (x) => DriveModel.mode(x, agentCap(x.agent), DRIVE.pending.get(x.sessionId));
const sendHint = () => (settings.sendKey === "mod" ? "⌘↵ sends · ↵ new line" : "↵ sends · ⇧↵ new line");

// ---------------------------------------------------------------- one box

function boxFor(place, x) {
  const key = `${place}:${x.sessionId}`;
  let node = DRIVE.nodes.get(key);
  if (!node) {
    node = buildBox(place, x.sessionId);
    DRIVE.nodes.set(key, node);
  }
  updateBox(node, x);
  return node;
}

function buildBox(place, sid) {
  const ta = h("textarea", {class: "dv-in", rows: place === "row" ? "1" : "2", "aria-label": "prompt",
    oninput: (e) => { DRIVE.drafts.set(sid, e.target.value); grow(e.target); syncDrafts(sid, e.target); },
    onkeydown: (e) => keyIn(e, sid)});
  const node = h("div", {class: `drive dv-${place}`, dataset: {sid},
    onpointerdown: (e) => e.stopPropagation(), onclick: (e) => e.stopPropagation()},
    place === "row" ? null : h("div", {class: "dv-head"}),
    h("div", {class: "dv-write"}, ta, h("div", {class: "dv-over", text: "Resuming…"})),
    h("div", {class: "dv-ctl"}),
    h("ol", {class: "dv-trail"}));
  node.ta = ta;
  return node;
}

// A redraw takes the box out of the page for a moment, and out of the page it measures 0 high:
// it is sized again once it is back (placeDrive).
function grow(ta) {
  if (!ta.isConnected) return;
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight + 2, ta.closest(".dv-row") ? 90 : 200) + "px";
}

function syncDrafts(sid, from) {
  for (const n of DRIVE.nodes.values()) {
    if (n.dataset.sid === sid && n.ta !== from) n.ta.value = DRIVE.drafts.get(sid) || "";
  }
}

function keyIn(e, sid) {
  e.stopPropagation();
  if (e.key === "Escape") { e.target.blur(); return; }
  if (!DriveModel.sends(e, settings.sendKey)) return;
  e.preventDefault();
  const x = rowOf(sid);
  if (x) sendPrompt(x);
}

const PLACEHOLDER = {
  cannot: "hage cannot drive this agent",
  unready: "hage cannot resume it",
  exited: "write to bring it back: Resume and send",
  idle: "write to the agent…",
};

function updateBox(node, x) {
  const sid = x.sessionId, m = driveMode(x), compact = node.classList.contains("dv-row");
  const mid = m === "turn" ? DriveModel.duringTurn(x.duringTurn) : null;
  node.dataset.mode = m;
  const head = node.querySelector(".dv-head");
  if (head) {
    head.replaceChildren(
      node.classList.contains("dv-composer")
        ? h("span", {class: "dv-to"}, "to ", agentIcon(x.agent, "agicon"),
          h("span", {class: "mono", text: short(x)}), " ", lineOf(x).text || shortCwd(x.cwd))
        : h("span", {class: "dv-to", text: "Prompt"}),
      h("span", {class: `dv-state ${m}`, text: DriveModel.stateLine(x, m)}));
  }
  const ta = node.ta;
  if (document.activeElement !== ta) {
    ta.value = DRIVE.drafts.get(sid) || "";
    grow(ta);
  }
  ta.disabled = ["cannot", "unready", "terminal", "resuming", "stopping"].includes(m);
  ta.placeholder = m === "turn" ? `write during the turn: Send ${mid ? mid.note : "sends"}` : PLACEHOLDER[m] || "";
  node.querySelector(".dv-write").hidden = m === "terminal";
  node.querySelector(".dv-ctl").replaceChildren(...(m === "terminal" ? handOver(x, compact) : driveControls(x, m, mid, compact))
    .filter(Boolean));
  const trail = (DRIVE.trail.get(sid) || []).slice(compact ? -1 : -3);
  node.querySelector(".dv-trail").replaceChildren(...trail.map((t) => h("li", {class: t.sig ? "sig" : null},
    h("span", {class: "dv-when", text: histClock(t.at)}),
    h("span", {class: "dv-how", text: t.how}),
    h("span", {class: "dv-what", text: `“${oneLine(t.text).slice(0, 80)}”`, title: t.why || t.text}))));
}

const noBlur = (e) => e.preventDefault();

function driveControls(x, m, mid, compact) {
  if (["cannot", "unready", "stopping"].includes(m)) return [];
  const busy = DRIVE.busy.has(x.sessionId);
  const out = [h("button", {class: "act fill dv-send", text: m === "exited" || m === "resuming" ? "Resume and send" : "Send",
    disabled: m === "resuming" || busy, title: mid ? mid.says : m === "exited"
      ? "hage resumes the conversation, then sends; hage drives it from then on" : "send it as the next turn",
    onpointerdown: noBlur, onclick: () => sendPrompt(x)})];
  if (mid) out.push(h("span", {class: "dv-note", text: mid.note, title: mid.says}));
  if (m === "turn" && !x.ownTurn) {
    out.push(h("button", {class: "act stop dv-int", text: "Interrupt", disabled: busy, onpointerdown: noBlur,
      title: agentForm(x.agent)?.interruptTitle || "ends the running turn; the session stays",
      onclick: () => interrupt(x)}));
  }
  out.push(...sessionControls(x, m, busy, compact));
  const hookNote = agentForm(x.agent)?.hookNote;
  if (m === "exited" && hookNote && !fleet.list.hooks?.[x.agent]?.installed) {
    out.push(h("span", {class: "dv-note", text: hookNote.text, title: hookNote.title}));
  }
  if (!compact) out.push(h("span", {class: "dv-key", text: sendHint()}));
  return out;
}

// Stop and Move to Herdr: also at the panel's foot when the Prompt box is hidden.
function sessionControls(x, m, busy, compact) {
  const out = [];
  if (m === "turn" || m === "idle") {
    out.push(h("button", {class: "act stop dv-stop", text: "Stop session…", disabled: busy, onpointerdown: noBlur,
      title: "stops the process; the session stays, and Resume and send brings it back",
      onclick: () => openStop(x)}));
  }
  if (m === "idle" && DriveModel.handOvers(x, agentCap(x.agent), fleet.list.herdr).moveToHerdr) {
    out.push(moveButton(x));
  }
  return out;
}

const moveButton = (x) => h("button", {class: "act", text: "Move to Herdr…", onpointerdown: noBlur,
  title: x.drives ? "end hage's process and resume the conversation in a new Herdr tab, its one writer from then on"
    : "end its terminal's process and resume the conversation in a new Herdr tab",
  onclick: () => openHand(rowNow(x), "pane")});

// Two writers on one conversation corrupt it, so a session live in a terminal is never written
// here: it is handed over (its process ends first) or forked.
function handOver(x, compact) {
  const can = DriveModel.handOvers(x, agentCap(x.agent), fleet.list.herdr);
  return [
    compact ? null : h("p", {class: "dv-handsay", text: DriveModel.handOverLine(x, can)}),
    can.takeOver ? h("button", {class: "act", text: "Take over…", onpointerdown: noBlur,
      title: "end its terminal's process, then resume the conversation in hage and drive it",
      onclick: () => openHand(rowNow(x), "hage")}) : null,
    can.moveToHerdr ? moveButton(x) : null,
    can.fork ? h("button", {class: "act", text: "Fork into hage…",
      title: "a new session spawned from this one, driven by hage; this one keeps running in its terminal",
      onclick: (e) => openSpawn({kind: "session", parentId: x.sessionId, runIn: "hage"}, e)}) : null,
  ];
}

// ---------------------------------------------------------------- the hand-over dialog (#156)

async function openHand(x, to) {
  DRIVE.hand = {sid: x.sessionId, to, plan: null, busy: false, stuck: null, error: null};
  drawHand();
  try {
    DRIVE.hand.plan = await rpc("session.handOverPlan", {sessionId: x.sessionId});
  } catch (error) {
    DRIVE.hand.error = error.message;
  }
  drawHand();
}

function cancelHand() {
  if (DRIVE.hand?.busy) return;
  DRIVE.hand = null;
  drawHand();
}

function drawHand() {
  const el = document.getElementById("handover");
  const d = DRIVE.hand, x = d && rowOf(d.sid);
  if (!d || !x) { el.hidden = true; el.replaceChildren(); return; }
  el.hidden = false;
  const verb = d.to === "hage" ? "Take over" : "Move to Herdr";
  const cancel = h("button", {class: "act", text: d.stuck ? "Leave it running" : "Cancel", disabled: d.busy || null, onclick: cancelHand});
  const go = d.stuck
    ? h("button", {class: "act stop", text: d.busy ? "Ending…" : "Force end", disabled: d.busy || null,
      title: "SIGKILL: the process ends at once, with no chance to save", onclick: () => doHand(true)})
    : h("button", {class: "act stop", text: d.busy ? DriveModel.handOverPhase(x, d.to, d.plan) : verb,
      disabled: d.busy || !DriveModel.canHandOver(d.plan, d.to) || null, onclick: () => doHand(false)});
  el.replaceChildren(h("div", {class: "dialog", role: "alertdialog", "aria-modal": "true",
    "aria-labelledby": "hand-title", "aria-describedby": "hand-says"},
  h("h2", {id: "hand-title"}, `${verb} `, agentIcon(x.agent, "agicon"), " ", h("span", {class: "mono", text: short(x)}), "?"),
  h("div", {class: "dname", text: lineOf(x).text || shortCwd(x.cwd)}),
  d.plan ? h("ul", {id: "hand-says"}, DriveModel.handOverSays(x, d.to, d.plan).map((line) => h("li", {text: line})))
    : d.error ? null : h("p", {id: "hand-says", text: "Reading its process…"}),
  d.stuck ? h("div", {class: "warn sig", role: "alert",
    text: `Process ${d.stuck} did not end in 10 s. Force end it? Nothing was resumed.`}) : null,
  d.error ? h("div", {class: "warn sig", role: "alert", text: d.error}) : null,
  h("div", {class: "row"}, go, cancel)));
  el.onclick = (e) => { if (e.target === el) cancelHand(); };
  if (!d.busy) (DriveModel.canHandOver(d.plan, d.to) ? go : cancel).focus();
}

async function doHand(force) {
  const d = DRIVE.hand, x = rowOf(d.sid);
  Object.assign(d, {busy: true, error: null});
  drawHand();
  // The poll moves the button from "Ending…" to "Loading…" when the pid goes.
  const tick = setInterval(() => { poll().then(drawHand); }, 700);
  try {
    const reply = await rpc(d.to === "hage" ? "session.takeOver" : "session.moveToHerdr",
      {sessionId: d.sid, ...(force ? {force: true} : {})});
    if (!reply.ended) {
      Object.assign(d, {busy: false, stuck: reply.pid});
      return;
    }
    DRIVE.hand = null;
    ui.notice = d.to === "hage" ? `took over ${short(x)}: hage drives it now`
      : `moved ${short(x)} to Herdr pane ${reply.paneId}: that tab is its one writer now`;
  } catch (error) {
    // After its process ended, a failure leaves the session exited with the reason: no retry.
    Object.assign(d, {busy: false, stuck: null, error: `Not handed over: ${error.message}`});
  } finally {
    clearInterval(tick);
    await poll();
    drawHand();
    render();
  }
}

addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !DRIVE.hand) return;
  e.stopImmediatePropagation();
  cancelHand();
}, true);

// ---------------------------------------------------------------- the Stop dialog

function openStop(x) {
  DRIVE.stopAsk = {sid: x.sessionId, busy: false, error: null};
  drawStop();
}

function cancelStop() {
  if (DRIVE.stopAsk?.busy) return;
  DRIVE.stopAsk = null;
  drawStop();
}

function drawStop() {
  const el = document.getElementById("stopper");
  const d = DRIVE.stopAsk, x = d && rowOf(d.sid);
  if (!d || !x) { el.hidden = true; el.replaceChildren(); return; }
  el.hidden = false;
  const cancel = h("button", {class: "act", text: "Cancel", disabled: d.busy || null, onclick: cancelStop});
  el.replaceChildren(h("div", {class: "dialog", role: "alertdialog", "aria-modal": "true",
    "aria-labelledby": "stop-title", "aria-describedby": "stop-says"},
  h("h2", {id: "stop-title"}, "Stop ", agentIcon(x.agent, "agicon"), " ", h("span", {class: "mono", text: short(x)}), "?"),
  h("div", {class: "dname", text: lineOf(x).text || shortCwd(x.cwd)}),
  h("ul", {id: "stop-says"},
    h("li", {text: x.turn === "running" ? `Stops its ${x.agent} process. The turn in progress ends unfinished.`
      : `Stops its ${x.agent} process.`}),
    h("li", {text: "The session stays in hage: Resume and send brings it back."})),
  d.error ? h("div", {class: "warn sig", role: "alert", text: d.error}) : null,
  h("div", {class: "row"},
    h("button", {class: "act stop", text: d.busy ? "Stopping…" : "Stop session", disabled: d.busy || null,
      onclick: () => stop(x)}),
    cancel)));
  el.onclick = (e) => { if (e.target === el) cancelStop(); };
  if (!d.busy) cancel.focus();
}

addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !DRIVE.stopAsk) return;
  e.stopImmediatePropagation();
  cancelStop();
}, true);

// ---------------------------------------------------------------- what the controls do

function trailNote(sid, text, how, extra = {}) {
  const list = DRIVE.trail.get(sid) || [];
  list.push({text, how, at: now(), ...extra});
  DRIVE.trail.set(sid, list.slice(-6));
}

async function driveCall(x, method, params) {
  DRIVE.busy.add(x.sessionId);
  render();
  try {
    return await rpc(method, {sessionId: x.sessionId, ...params});
  } finally {
    DRIVE.busy.delete(x.sessionId);
    if (DRIVE.pending.get(x.sessionId) === "resuming") DRIVE.pending.delete(x.sessionId);
    await poll();
  }
}

function putBack(sid, notSent) {
  DRIVE.drafts.set(sid, DriveModel.backToBox(DRIVE.drafts.get(sid), notSent));
  syncDrafts(sid, null);
}

async function sendPrompt(x) {
  const sid = x.sessionId, text = (DRIVE.drafts.get(sid) || "").trim();
  const m = driveMode(x);
  if (!text || DRIVE.busy.has(sid) || !["idle", "turn", "exited"].includes(m)) return;
  DRIVE.drafts.delete(sid);
  syncDrafts(sid, null);
  if (m === "exited") DRIVE.pending.set(sid, "resuming");
  try {
    const reply = await driveCall(x, "session.prompt", {text});
    trailNote(sid, text, DriveModel.outcome(reply));
    ui.notice = null;
  } catch (error) {
    putBack(sid, [text]);
    trailNote(sid, text, "not sent · back in the box", {why: error.message, sig: true});
    ui.notice = `not sent: ${error.message}`;
  }
  render();
}

async function interrupt(x) {
  try {
    const {notSent} = await driveCall(x, "session.cancel", {});
    for (const t of notSent || []) {
      trailNote(x.sessionId, t, "not sent · back in the box", {why: "it waited for the next turn, and the turn was cut", sig: true});
    }
    putBack(x.sessionId, notSent);
    ui.notice = notSent?.length ? `interrupted · ${notSent.length} queued not sent: back in the box` : null;
  } catch (error) {
    ui.notice = `interrupt refused: ${error.message}`;
  }
  render();
}

async function stop(x) {
  const d = DRIVE.stopAsk;
  Object.assign(d, {busy: true, error: null});
  drawStop();
  DRIVE.pending.set(x.sessionId, "stopping");
  try {
    await driveCall(x, "session.stop", {});
    DRIVE.stopAsk = null;
    ui.notice = `stopped ${short(x)}; it stays in hage`;
  } catch (error) {
    DRIVE.pending.delete(x.sessionId);
    Object.assign(d, {busy: false, error: `Not stopped: ${error.message}`});
  }
  drawStop();
  render();
}

// ---------------------------------------------------------------- where the boxes go

function placeDrive() {
  if (!fleet) return;
  for (const [sid, what] of DRIVE.pending) {
    const x = rowOf(sid);
    if (what === "stopping" && (!x || (!x.drives && driveMode(x) !== "stopping"))) DRIVE.pending.delete(sid);
  }
  // Max (#151): in a list view (the Ledger) a row box or a bar would cover the rows around it, so
  // only the Constellation, which has plates, takes the setting.
  const place = shownView() !== "constellation" ? "panel" : settings.promptPlace;
  const used = new Set();
  const use = (p, x) => { const n = boxFor(p, x); used.add(n); return n; };
  const sid = ui.preview || ui.picked;
  const x = sid && rowOf(sid);
  if (x && (place === "panel" || place === "both")) {
    const panel = document.querySelector("#root .ctx-inline")
      || (!document.getElementById("ctx").hidden && document.getElementById("ctx"));
    if (panel) {
      panel.append(h("div", {class: "dv-foot"}, settings.convPrompt === "hide" ? stateOnly(x) : use("panel", x)));
      if (!panel.classList.contains("ctx-inline")) placeCtx();
    }
  }
  if (ui.picked && (place === "row" || place === "both")) {
    const y = rowOf(ui.picked);
    if (y) placeRow(use("row", y), y);
  }
  drawComposer(place === "composer" ? use : null);
  for (const n of DRIVE.nodes.values()) if (!used.has(n)) n.remove();
  for (const n of used) grow(n.ta);
}

// With no Prompt box, the foot still says whether a turn runs (Toad does not show it), and keeps
// the controls that are not about writing.
function stateOnly(x) {
  const m = driveMode(x);
  const ctl = m === "terminal" ? handOver(x, true)
    : ["cannot", "unready", "stopping"].includes(m) ? [] : sessionControls(x, m, DRIVE.busy.has(x.sessionId), true);
  return h("div", {class: "drive dv-state-only", dataset: {mode: m}, onpointerdown: (e) => e.stopPropagation(),
    onclick: (e) => e.stopPropagation()},
    h("div", {class: "dv-head"}, h("span", {class: "dv-to", text: "Session"}),
      h("span", {class: `dv-state ${m}`, text: DriveModel.stateLine(x, m)}),
      h("div", {class: "dv-ctl"}, ...ctl.filter(Boolean))));
}

function placeRow(node, x) {
  const plate = document.querySelector(`#root g.leafg[data-key="${CSS.escape(x.sessionId)}"] rect.plate`);
  if (!plate) return;
  if (node.parentNode !== document.body) document.body.append(node);
  node.classList.add("dv-float");
  pinUnder(node, plate);
}

function pinUnder(node, plate) {
  const r = plate.getBoundingClientRect();
  node.style.left = `${Math.max(8, r.left)}px`;
  node.style.top = `${r.bottom + 6}px`;
  node.style.width = `${Math.max(340, r.width)}px`;
}

addEventListener("scroll", () => {
  const n = document.querySelector(".drive.dv-float");
  const plate = n && document.querySelector(`#root g.leafg[data-key="${CSS.escape(n.dataset.sid)}"] rect.plate`);
  if (plate) pinUnder(n, plate);
}, true);

function drawComposer(use) {
  let bar = document.getElementById("dv-bar");
  const hide = !use || (spawning && settings.spawnForm === "composer");
  document.body.classList.toggle("dv-has-bar", !hide);
  if (hide) { bar?.remove(); return; }
  if (ui.picked) DRIVE.target = ui.picked;
  const x = DRIVE.target && rowOf(DRIVE.target);
  if (!bar) {
    bar = h("div", {id: "dv-bar", role: "region", "aria-label": "prompt"});
    document.body.append(bar);
  }
  if (!x) {
    bar.replaceChildren(h("div", {class: "dv-empty", text: "Pick a session to write to it. The bar keeps the last one you picked."}));
    return;
  }
  const n = use("composer", x);
  if (n.parentNode !== bar) bar.replaceChildren(n);
}

// ---------------------------------------------------------------- hooks into the page

// Every render ends in drawCtx, and a hover calls it alone: either way the boxes follow.
const drawCtxWithoutDrive = drawCtx;
drawCtx = function (byId) {
  const ctx = document.getElementById("ctx"), key = ctx.dataset.key;
  const kept = ScrollKeep.take(ctx);
  drawCtxWithoutDrive(byId);
  placeDrive();
  // The prompt box makes the body shorter, so a place near its end was cut to the taller body's end.
  if (ctx.dataset.key === key) ScrollKeep.give(ctx, kept);
};

// fleet.js's holding() lets renders run while a prompt box has the focus; this gives the
// focus and the caret back after each one.
const renderWithoutDrive = render;
render = function () {
  const el = document.activeElement;
  const keep = el?.closest?.(".drive") ? {el, a: el.selectionStart, b: el.selectionEnd} : null;
  renderWithoutDrive();
  if (keep && keep.el.isConnected && document.activeElement !== keep.el) {
    keep.el.focus({preventScroll: true});
    keep.el.setSelectionRange(keep.a, keep.b);
  }
};

// Which agents hage can drive comes from agent.list.
refreshAgents().then(() => render());
