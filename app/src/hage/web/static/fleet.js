"use strict";
// The fleet view. Every string that came from an agent or a path reaches the DOM through
// textContent or setAttribute, never through markup: the feed is live, and agents read
// repositories and web pages.

const TOKEN = document.querySelector('meta[name="hage-token"]').content;
const HIDDEN_POLL_MS = 10000;
const BRIDGE_PROBE_MS = 1000;
const SVGNS = "http://www.w3.org/2000/svg";
// The page's --sf, for the canvas that measures node text: a canvas cannot read a CSS variable.
const SANS = '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", system-ui, sans-serif';

// Each agent's icon is the favicon of its official site: its agent form names the file. The glyph each
// agent prints in its own terminal title, on its own colour, stands in only if that file fails. The disc is
// the only place a brand colour appears, so crimson still means one thing. The agent's
// adapter extension gives all three in its form.
// The registered agents, from the server: a new adapter reaches the legend with no edit here.
const AGENTS = (document.documentElement.dataset.agents || "").split(" ").filter(Boolean);
// Each agent's form, as the page was served; `agent.list` gives it again with each refresh.
const AGENT_FORMS = (() => {
  try { return JSON.parse(document.documentElement.dataset.agentForms || "[]"); } catch { return []; }
})();
const agentForm = (agent) => (ui.agents?.agents || []).find((c) => c.agent === agent)?.form
  || AGENT_FORMS.find((f) => f.agent === agent) || null;
const iconUrl = (agent) => agentForm(agent)?.icon || "";
const agentLook = (agent) => {
  const form = agentForm(agent);
  return {href: iconUrl(agent), color: form?.brand || "#8A94A0", glyph: form?.glyph || "●"};
};

function agentIcon(agent, cls) {
  const look = agentLook(agent);
  const disc = () => h("span", {class: `${cls} glyph-disc`, style: `background:${look.color}`, text: look.glyph});
  if (!look.href) return disc();
  const img = h("img", {class: cls, src: look.href, alt: agent, title: agent});
  img.addEventListener("error", () => img.replaceWith(disc()), {once: true});
  return img;
}

const WINDOWS = [
  ["live", "live & waiting"], ["24h", "last day"], ["7d", "last week"], ["all", "every session"],
];
const VIEWS = [["constellation", "Constellation"]];

// The display settings. The bridge keeps them and draws them onto <html>; it also holds the
// defaults and refuses a value not offered here.
const SETTINGS = [
  ["layout", "Layout", [
    ["glass", "Inset glass", "One column under a glass toolbar. The Ledger's tasks are rounded cards; the panel grows out of the session or task you pick."],
    ["panes", "Three panes", "A sidebar holds the counts, what waits on you, the tasks and the controls. The list fills the middle; the inspector slides in from the right and the list makes room."],
    ["focus", "Focus + sheet", "A large title, the sessions waiting on you as cards, two-line Ledger rows. The panel is a bottom sheet: drag its bar to full height or down to close."]]],
  ["placement", "Panel", [
    ["anchored", "Anchored", "Beside the selected session or task, and it follows it. In the Ledger it opens under the row or the task's header."],
    ["docked", "Docked", "A rail on the right. The page narrows, so it covers nothing, and it stays until × or Esc."],
    ["floating", "Floating", "Opens near the click and stays where you leave it. Drag it by its bar."]]],
  ["highlight", "Selected", [
    ["slate", "Blue tint", "A light blue tint. Blue means selected; crimson still means only that you are needed."],
    ["wash", "Ink wash", "A neutral fill one step darker than the page, with an ink edge."],
    ["lift", "Lift", "The session comes up to white, ringed in ink."]]],
  ["theme", "Theme", [
    ["light", "Light", "Dark ink on pale paper."],
    ["dark", "Dark", "Pale ink on dark paper."]]],
  ["activityHalo", "New activity", [
    ["5", "5 s", "A session that wrote since the last poll shimmers for 5 seconds, in both views."],
    ["3", "3 s", "A session that wrote since the last poll shimmers for 3 seconds, in both views."],
    ["10", "10 s", "A session that wrote since the last poll shimmers for 10 seconds, in both views."],
    ["off", "Off", "No halo on new activity."]]],
  ["waitsBar", "Needs you", [
    ["badge", "Header badge", "No line over the list: a pill in the header that counts what waits on you and the problems; a dot says a notice is there. It turns crimson and glows only when a session waits on you; click it to see them."],
    ["strip", "Strip", "A folded line over the list: what waits on you, then problems, then notices. It turns crimson, with a count, only when a session waits on you; click it to see them."]]],
  ["hover", "Hover", [
    ["panel", "Panel", "In the Constellation, pointing at a session opens its panel. Move into the panel to keep it open."],
    ["card", "Card", "In the Constellation, pointing at a session shows a small read-only card. Click to open the panel."],
    ["off", "Off", "Nothing opens when you point at a session. Click to open the panel."]]],
  ["tempDirs", "Temp dirs", [
    ["hide", "Hide", "Sessions that work in a temp folder (/tmp, /private/var/folders) are left out, unless one waits on you."],
    ["show", "Show", "Sessions that work in a temp folder are listed with the rest."]]],
  ["historyStyle", "History", [
    ["list", "List", "A session's Activity history is a list under its Activity field."],
    ["rail", "Rail", "A session's Activity history sits on a time rail that ends at the newest turn."],
    ["pairs", "Pairs", "Each turn of the Activity history shows your request, then the agent's line."]]],
  ["lineage", "Lineage", [
    ["stack", "Stack", "In the Constellation, spawned sessions hang under their parent, indented, on a rail. The Ledger folds them under the parent in every Lineage."],
    ["orbit", "Orbit", "In the Constellation, spawned sessions circle their parent as sessions circle a hub; dragging a session carries its tree."],
    ["branch", "Branch", "In the Constellation, a tree grows right from the parent, with a curve to each spawned session."],
    ["tray", "Tray", "In the Constellation, the parent says “⑂ N spawned”; open it for one-line rows."]]],
  ["fleetLines", "Fleet lines", [
    ["show", "Show", "In the Constellation, a dotted line joins the fleet to each task."],
    ["press", "On press", "The lines from the fleet to the tasks are hidden. Hold a task's node to see its line."]]],
  ["subagentsTree", "Subagents in the tree", [
    ["off", "Off", "The Constellation and the Ledger show no subagents. The session panel still lists them under Activity."],
    ["running", "Running", "Only running subagents show under their session, in the Constellation and the Ledger."],
    ["recent", "Recent", "Running subagents, and ended ones until the session's next turn, show under their session."],
    ["all", "All", "Every subagent the session ran shows under it. Subagent nodes fold the long list."]]],
  ["subagentNodes", "Subagent nodes", [
    ["tab", "Tab", "A tab hangs from the plate's bottom-right edge with a mark and a count per state. Click it for the list. In the Ledger, one count row opens the rows."],
    ["beads", "Beads", "A mark per subagent, set into the plate's bottom edge in start order, then “+N”. A ring round a mark: it runs in the background. The Ledger shows every row."],
    ["rail", "Rail", "Small pills under the plate (name, last step, bg), four of them, then “+N more”. The Ledger shows four rows and a “+N more” row."]]],
  ["skillsTree", "Skills on the node", [
    ["off", "Off", "The Constellation shows no skill uses. The session panel still lists them."],
    ["recent", "Recent", "Skills the session used in its newest turn show on its node."],
    ["all", "All", "Every skill the session used shows on its node, one mark per skill at its first use."]]],
  ["skillNodes", "Skill nodes", [
    ["rail", "Rail", "Name pills outside the node's right border, in order of first use, then “+N more”. The node takes room on its right."],
    ["tab", "Tab", "One “N skills” tab on the node's right edge. The node takes no room."]]],
  ["spawnForm", "Spawn form", [
    ["popover", "Popover", "The new-session form opens where you clicked: prompt and agent first; directory and task folded."],
    ["sheet", "Sheet", "The new-session form opens as the right-hand sheet, every field showing."],
    ["composer", "Composer", "The new-session form is a bar along the bottom: the prompt first and largest, the options as chips."]]],
  ["runIn", "Run in", [
    ["hage", "hage", "A new session runs in hage, driven over ACP with no pane. The form can still choose a Herdr pane."],
    ["pane", "Herdr pane", "A new session runs as its agent's own CLI in a Herdr pane: the pane is its one writer, and hage does not drive it. The form can still choose hage."]]],
  ["promptPlace", "Prompt box", [
    ["panel", "Panel", "In the Constellation, the prompt box sits at the foot of the session panel, under the Activity history. The Ledger always puts it there."],
    ["row", "Row", "In the Constellation, a one-line prompt box opens under the selected session's plate. The Ledger always puts the box in the panel."],
    ["both", "Panel + row", "In the Constellation, both: the box at the panel's foot, and the one-line box under the plate; one draft. The Ledger always puts the box in the panel."],
    ["composer", "Composer", "In the Constellation, a bar along the bottom of the page writes to the selected session. The Ledger always puts the box in the panel."]]],
  ["convPrompt", "Prompt in panel", [
    ["hide", "Hide", "No tab of the session panel has the Prompt box: you write in Toad, and Toad gets the room. The foot still shows the state, such as “in a turn”, with Stop and Move to Herdr."],
    ["show", "Show", "Every tab of the session panel keeps the Prompt box at the panel's foot, with Send, Stop and Move to Herdr."]]],
  ["sendKey", "Send key", [
    ["enter", "Enter", "Enter sends; Shift+Enter makes a new line. As in the coding agents' own prompts."],
    ["mod", "⌘/Ctrl+Enter", "⌘+Enter (Ctrl+Enter) sends; Enter makes a new line."]]],
  ["terminalView", "Terminal view", [
    ["toad", "Toad", "Watch in Herdr opens Toad, which renders markdown and code; you can prompt and answer asks in it. hage watch when hage finds no Toad (see hage doctor)."],
    ["watch", "hage watch", "Watch in Herdr opens hage watch: plain lines, coloured by kind, read-only."]]],
  ["toadCloseKey", "Close from Toad", [
    ["auto", "Auto", "Shift+Esc on macOS and Windows, Ctrl+Esc on other systems. Plain Esc stays Toad's."],
    ["shift", "Shift+Esc", "Shift+Esc in Toad closes the panel. Chrome on Linux and ChromeOS may open its Task Manager."],
    ["ctrl", "Ctrl+Esc", "Ctrl+Esc in Toad closes the panel. Windows keeps this key for its Start menu."],
    ["alt", "Alt+Esc", "Alt+Esc in Toad closes the panel. Windows and some Linux desktops keep this key to switch windows."],
    ["off", "Off", "No key in Toad closes the panel; × does, and Esc when the focus is outside Toad."]]],
];
const settings = Object.fromEntries(SETTINGS.map(([key, , options]) => {
  const drawn = document.documentElement.dataset[key];
  return [key, options.some(([o]) => o === drawn) ? drawn : options[0][0]];
}));
settings.textLength = document.documentElement.dataset.textLength ?? "80";
// [key, label, min, max, default, what it says]: whole numbers for the Conversation tab.
const PIXEL_ROWS = [
  ["convWidth", "Conversation width", 400, 4000, "980", "The session panel opens at this width, 400 to 4000 pixels. Drag the panel's edge to change it in this browser; a new value here replaces the drag."],
  ["convHeight", "Conversation height", 200, 4000, "640", "The session panel opens at this height, 200 to 4000 pixels. Drag the panel's edge to change it in this browser; a new value here replaces the drag."],
  ["convFontSize", "Conversation font size", 8, 40, "16", "Toad's text in the Conversation tab, 8 to 40 pixels. A change starts the open views again."],
  ["convKeepViews", "Kept conversations", 1, 20, "5", "How many conversations stay open in hage web, across all browser tabs, 1 to 20, the one on show included. Past it, the one left longest ago ends; under memory pressure, sooner. Each keeps a Toad running."],
  ["convKeepMinutes", "Keep a hidden conversation", 1, 240, "", "Empty: no age limit. A number from 1 to 240 also ends a conversation left out of sight that many minutes.", "no limit"],
  ["convMemoryMb", "Memory for kept conversations", 256, 32768, "", "Empty: a tenth of this machine's RAM, from 1 to 4 GiB. Past it, hage web ends the hidden conversations used least recently; a conversation on show is never ended. The HAGE_CONV_PRESSURE_MB variable overrides this.", "a tenth of RAM"]];
for (const [key, , , , fallback] of PIXEL_ROWS) settings[key] = document.documentElement.dataset[key] ?? fallback;
for (const {key, swatch} of StatusGlow.STATES) {
  const drawn = document.documentElement.dataset[key];
  settings[key] = StatusGlow.CHOICES.includes(drawn) && !StatusGlow.refused(drawn) ? drawn : swatch;
}
const panelPlace = () => Layouts.placement(settings);

const saved = {
  get(key, fallback) {
    try { return localStorage.getItem("hage." + key) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem("hage." + key, value); } catch { /* private window */ }
  },
};

const ui = {
  view: new URLSearchParams(location.search).get("view") || saved.get("view", "constellation"),
  window: saved.get("window", "7d"),
  size: +saved.get("size", 1.1),
  spacing: +saved.get("spacing", 1.2),
  legendOpen: saved.get("legendOpen", "0") === "1",
  topFolded: saved.get("topFolded", "0") === "1",   // the top bar shows one row, for a short window
  spots: Spots.load(saved.get("spots", null)),
  keepFocusOn: null,  // the session a `panel.go` with `focus: false` opened
  picked: null,
  preview: null,      // the session a hover is showing in the panel
  taskOrder: JSON.parse(saved.get("taskOrder", "[]")),   // task keys in the order you dragged them
  ctxPos: null,       // {x, y}: where a floating panel was left
  dragging: false,
  held: null,         // the hub key whose fleet line is held in view (Fleet lines: On press)
  renderWaiting: false,
  scroll: null,
  field: null,
  notice: null,
  ack: null,          // {id, action, state, label, said}: a terminal button's answer, for a few seconds
  resuming: null,     // {at, of, rows: sessionId → "waiting" | "busy" | "done" | "failed"} while Resume all runs
  settingsOpen: false,
  settingsTab: saved.get("settingsTab", null),
  lastWrote: null,    // sessionId → its newest write at the previous poll; null until the first
  polledAt: 0,        // seconds, the previous poll's time
  halos: new Map(),   // sessionId → the halo's end, epoch ms
  glowWhy: null,      // {key, text}: why a glow colour row did not take a refused swatch
  // Lineage, per browser like spots: trays open in the Constellation, and in Orbit each spawned
  // session's spot relative to its parent.
  trayOpen: loadSet("trayOpen"),
  kidSpots: JSON.parse(saved.get("kidSpots", "null")) || {at: {}},
  shown: [],         // the rows the window shows, with the pulled ones
  pulled: new Set(),  // drawn only because a session under it is shown
  agents: null,       // agent.list: what a spawn can choose, and the default agent
  needsOpen: false,   // the Needs you strip or badge is unfolded; each page load starts folded
  dismissed: null,    // Needs you: problem key → fingerprint, kept by the bridge; null until read
  waitsCount: 0,
  waitsAt: 0,         // performance.now() when the count last went up, for the one-time flash
};

// What decides the room under a plate; a reload keeps it, so only a change re-places plates.
const roomStyle = () => (settings.subagentsTree === "off" ? "off" : `${settings.subagentsTree} ${settings.subagentNodes}`)
  + ` | ${settings.skillsTree === "off" ? "off" : `${settings.skillsTree} ${settings.skillNodes}`}`;
ui.roomStyle = roomStyle();

function loadSet(key) {
  try { return new Set(JSON.parse(saved.get(key, "[]"))); } catch { return new Set(); }
}
const keepSet = (key) => saved.set(key, JSON.stringify([...ui[key]]));
const keepKidSpots = () => saved.set("kidSpots", JSON.stringify(ui.kidSpots));

let fleet = null;           // the last snapshot the daemon gave, kept when it goes away
let halvesReady = false;    // true once the extension page halves registered (boot): the first render waits for it
let trouble = null;         // {kind, message} while the last poll failed
let timer = null;          // the ask read, or a hidden tab's read
let fullTimer = null;     // the full read (SessionList.pollPlan)
let lastParams = null;    // the params of the last full read
const fullReads = new Set();  // the params of each full read in flight

// ---------------------------------------------------------------- dom helpers

function build(ns, tag, props, kids) {
  const node = ns ? document.createElementNS(ns, tag) : document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "text") node.textContent = value;
    else if (key === "class") node.setAttribute("class", value);
    else if (key === "style") node.style.cssText = value;   // CSSOM, which the CSP allows
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(typeof kid === "string" ? document.createTextNode(kid) : kid);
  }
  return node;
}
const h = (tag, props, ...kids) => build(null, tag, props, kids);
const s = (tag, props, ...kids) => build(SVGNS, tag, props, kids);

// A box that each draw reuses, so the parts under the pointer stay: Keep places its kids in it.
// One owner per name: a second caller with the name would take the box from the first.
const keptBoxes = new Map();
function keptBox(name, tag, props, kids) {
  let el = keptBoxes.get(name);
  if (!el) keptBoxes.set(name, el = h(tag));
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) el.removeAttribute(key);
    else el.setAttribute(key, value);
  }
  Keep.place(el, kids);
  return el;
}

// ---------------------------------------------------------------- the bridge

// One socket per page carries rpc, events and journal follows (#839); until it is ready, HTTP does.
const pageSocket = typeof WebSocket === "undefined" ? null
  : PageSocket.create({url: `ws://${location.host}/api/page/ws`, token: TOKEN, WebSocket});
const rpc = (method, params) => (pageSocket?.isReady() ? pageSocket.call(method, params)
  : post("/api/rpc", {method, params}));
const post = (path, payload) => request("POST", path, payload);

async function request(method, path, payload) {
  let reply;
  try {
    reply = await fetch(path, {
      method,
      headers: {"Content-Type": "application/json", "X-Hage-Token": TOKEN},
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
  } catch {
    throw Object.assign(new Error("hage web is not answering"), {kind: "bridge-gone"});
  }
  if (reply.status === 403) {
    // A page from before hage web ran again on the new code: its token is no longer valid.
    throw Object.assign(new Error("hage web is not answering"), {kind: "bridge-gone"});
  }
  const body = await reply.json().catch(() => ({}));
  if (!reply.ok) {
    const message = body.message || body.detail || `HTTP ${reply.status}`;
    throw Object.assign(new Error(message), {kind: body.error || "http", code: body.code, data: body.data});
  }
  return body.result;
}

// What the board draws now: its window and the session its panel has open (#728). A task panel,
// Settings and the other views read every row.
const board = () => ({temp: settings.tempDirs, view: shownView(), taskView, window: ui.window,
  settingsOpen: ui.settingsOpen, picked: ui.picked});
const listParams = (temp) => SessionList.listParams({...board(), temp});
const paramsKey = (params) => JSON.stringify(params);

// The agents' model catalogs: every agent with a row, drawn or not.
function refreshCatalogs(agents) {
  Catalogs.refresh([...new Set(agents)].filter((a) => agentCap(a)?.models), rpc)
    .then((came) => { if (came) render(); });
}

async function poll() {
  clearTimeout(fullTimer);
  const temp = settings.tempDirs;
  const params = listParams(temp);
  const key = paramsKey(params);
  fullReads.add(key);
  const since = ui.polledAt;
  const seq = rowClock.start();
  // Only a windowed board's slow read checks the hints, and only against rows every hint reached.
  const audit = params.window !== undefined && heldTrusted && paramsKey(params) === lastParams
    ? hintAudit.started() : null;
  try {
    const [list, asks] = await Promise.all([rpc("session.list", params), readAsks()]);
    if (temp !== settings.tempDirs) { audit?.dropped(); return; }  // the switch moved while this was in flight; a newer poll runs
    audit?.finished(fleet?.list.sessions || [], list.sessions, [...hintReads.unanswered(), ...unreadIds]);
    unreadIds.clear();
    heldTrusted = params.window !== undefined;
    list.sessions = rowClock.merge(fleet?.list.sessions || [], list.sessions, null, seq);
    fleet = {list, asks: fleet?.asks ?? {asks: []}, windowed: params.window !== undefined};
    takeAsks(asks);
    ui.polledAt = now();
    trouble = null;
    lastParams = key;
    rowAsks.clear();
    rowAbsent.clear();
    noteActivity(list.sessions, since);
    Ext.polled();
    followLivePick();
    refreshCatalogs(list.agents);
    openPicked(true);
  } catch (error) {
    audit?.dropped();
    heldTrusted = false;
    trouble = {kind: error.kind, message: error.message};
    if (error.kind === "bridge-gone") awaitBridge();
  } finally {
    fullReads.delete(key);
  }
  render();
  // The daemon never auto-restarts, so neither does the page: a dead one stays visible.
  if (!trouble || trouble.kind === "daemon-error") schedule();
}

// Ids an extension asked for by `ctx.session(id)` and not answered yet, or answered with no row.
const rowAsks = new Set();
const rowAbsent = new Set();
const rowClock = SessionList.rowClock();
// The hint reads' view of the list: `fleet.list`, kept in `fleet`.
const rowPage = {
  get list() { return fleet?.list ?? null; },
  set list(list) { fleet = {...fleet, list}; },
  asks: rowAsks, absent: rowAbsent, clock: rowClock,
};
// The rows the daemon named as changed (`sessionsChanged`) and the rows an extension asked for are read by id (#728).
const hintReads = SessionList.hintReads({
  read: (ids) => rpc("session.list", SessionList.hintParams(board(), ids)),
  page: rowPage,
  applied: applyHinted,
  // Reported and counted; any failure but a gone bridge waits for the next slow read, so a failed read
  // is not retried in a loop. Its rows are stale until then, which the slow read does not count again.
  fail: (error, ids) => {
    for (const id of ids) unreadIds.add(id);
    reportHints([], 1);
    if (error.kind === "bridge-gone") poll();
  },
});

// The full read's check of the hints (#733): a field no hint brought goes to the daemon's log and count.
// The held rows are trusted only after a windowed full read on a stream that has not dropped since.
let heldTrusted = false;
const unreadIds = new Set();
const reportHints = (missed, failedReads) => rpc("hints.report", {missed, failedReads}).catch(() => {});
const hintAudit = SessionList.hintAudit({report: (missed) => reportHints(missed, 0)});
let streams = 0;
// A stream that connects again lost the hints between: the rows are read again, and that read checks nothing.
function onStreamReady() {
  if (streams++ === 0 || !fleet) return;
  heldTrusted = false;
  poll();
}

function applyHinted() {
  const since = ui.polledAt;
  ui.polledAt = now();
  noteActivity(fleet.list.sessions, since);
  Ext.polled();
  followLivePick();
  refreshCatalogs([...(fleet.list.agents || []), ...fleet.list.sessions.map((x) => x.agent)]);
  render();
}

function onSessionsChanged(hint) {
  hintAudit.hinted(hint.ids || []);
  hintReads.ask(SessionList.changedRead(hint));
}

// A row the board's window left out is read by id; the next draw shows it.
function sessionForm(sid) {
  const x = rowAt(sid);
  if (x) return extForm(x);
  if (fleet) SessionList.askRow(rowPage, sid, hintReads);
  return null;
}

// An update makes hage web run itself again on the new code: this page reloads when it answers.
let bridgeWaiting = false;
function awaitBridge() {
  if (bridgeWaiting) return;
  bridgeWaiting = true;
  const probe = async () => {
    try {
      if ((await fetch("/", {cache: "no-store"})).ok) { location.reload(); return; }
    } catch { /* not back yet */ }
    setTimeout(probe, BRIDGE_PROBE_MS);
  };
  setTimeout(probe, BRIDGE_PROBE_MS);
}

// Every board reads its asks every POLL_MS, on their own timer: an answered ask leaves the page as
// soon, however long a full read of every row takes. A windowed board reads every row every
// SLOW_REFRESH_MS (`fullTimer`) and the rows between by hint; another view every POLL_MS.
function schedule() {
  clearTimeout(fullTimer);
  const {asksMs, fullMs} = SessionList.pollPlan({windowed: listParams(settings.tempDirs).window !== undefined});
  clearTimeout(timer);
  if (document.hidden) { timer = setTimeout(pollHidden, HIDDEN_POLL_MS); return; }
  timer = setTimeout(pollAsks, asksMs);
  fullTimer = setTimeout(poll, fullMs);
}

// The full read and the ask read overlap: an ask list read before the one shown is not put back.
let asksAsked = 0;
let asksShown = 0;
const readAsks = async () => { const seq = ++asksAsked; return {seq, asks: await rpc("ask.pending")}; };
function takeAsks({seq, asks}) {
  if (!fleet || seq < asksShown) return;
  asksShown = seq;
  fleet.asks = asks;
}

// A change of what the board reads reads every row now, unless that read is in flight.
async function pollAsks() {
  if (!fleet) { poll(); return; }
  const key = paramsKey(listParams(settings.tempDirs));
  if (key !== lastParams && !fullReads.has(key)) poll();
  try {
    takeAsks(await readAsks());
  } catch {
    poll();
    return;
  }
  render();
  if (document.hidden) { schedule(); return; }
  clearTimeout(timer);
  timer = setTimeout(pollAsks, SessionList.POLL_MS);
}

// A hidden tab reads only what waits on you, and says how many in its title.
async function pollHidden() {
  try { takeAsks(await readAsks()); } catch { /* the visible poll reports it */ }
  setTitle();
  schedule();
}

function setTitle() {
  const n = (fleet?.asks?.asks || []).length;
  document.title = n ? `(${n}) hage` : "hage";
}

document.addEventListener("visibilitychange", async () => {
  if (document.hidden || trouble) return;
  await Promise.all([refreshSettings(), refreshAskTools(), refreshDismissed()]);
  poll();
});

// ---------------------------------------------------------------- new activity

// Only a newer write than the previous poll's lights a halo. The first poll, and a row not
// seen before, set the baseline: a reload must not flash the whole fleet.
// lastActivityAt moves only at the daemon's 60 s sweep; the `prose` extension reads quoteAt
// from the transcript every 2 s, so it carries a reply within a poll or two.
// Activity and Subject are the `inferred` extension's row fields; the agent's title, the first
// message and the quote are the `prose` extension's. Each is absent while its extension is off.
const inferredOf = (x) => x.ext?.inferred || {};
const proseOf = (x) => x.ext?.prose || {};
const wroteAt = (x) => Math.max(x.lastActivityAt || 0, proseOf(x).quoteAt || 0, inferredOf(x).activityAt || 0);
let haloTimer = null;

// A row the window had left is not in `before`: it still lights when it was made before the last
// poll and wrote since, so a long-idle session that wakes shows its halo as before (#728).
function noteActivity(rows, since) {
  const before = ui.lastWrote;
  ui.lastWrote = new Map(rows.map((x) => [x.sessionId, wroteAt(x)]));
  const made = new Map(rows.map((x) => [x.sessionId, x.createdAt || 0]));
  const secs = Number(settings.activityHalo);
  if (!before || !secs) return;
  const at = Date.now();
  for (const [id, wrote] of ui.lastWrote) {
    if (SessionList.haloMoved({before, id, wrote, made: made.get(id), since})) {
      ui.halos.set(id, Math.round(at + secs * 1000));
    }
  }
  endHalosSoon();
}

function endHalosSoon() {
  clearTimeout(haloTimer);
  const at = Date.now();
  for (const [id, end] of ui.halos) if (end <= at) ui.halos.delete(id);
  if (!ui.halos.size) return;
  const next = Math.min(...ui.halos.values());
  haloTimer = setTimeout(() => { endHalosSoon(); render(); }, next - at + 30);
}

// The page is rebuilt on every poll, so the halo's end (epoch ms) is the style's only value. It does
// not change while the halo runs, and the clock (StatusGlow.align) times the shimmer and the fade.
function haloStyle(id) {
  const end = ui.halos.get(id);
  return end > Date.now() ? `--halo-end:${end}` : null;
}

// ---------------------------------------------------------------- status glow

function glowOf(x) {
  if (!x) return null;
  const facts = StatusGlow.facts(x, {now: now(), wrote: wroteAt(x), crimson: stateOf(x).mark === "sig"});
  const state = StatusGlow.glow(facts, settings);
  return state ? Object.freeze({state, style: StatusGlow.style(state), steady: StatusGlow.steady(facts, state)}) : null;
}

// ---------------------------------------------------------------- reading a row

const now = () => Date.now() / 1000;
// An open ask: the crimson card. Only that (the Needs you lane takes more: NeedsYou.laneNeed).
const waiting = (x) => NeedsYou.waitsOnYou(x);

function lin() {
  if (lin.of !== fleet?.list) { lin.of = fleet?.list; lin.ix = Lineage.index(fleet?.list.sessions || []); }
  return lin.ix;
}
const parentOf = (x) => Lineage.parent(lin(), x);
const kidsOf = (x) => Lineage.kids(lin(), x.sessionId);
const rootOf = (x) => Lineage.root(lin(), x);
const short = (x) => x.sessionId.slice(2, 10);
const pulledWhy = (x) => (x.archived ? "archived" : "outside the window");
// How a spawned session began: a fork, a seed (its parent's context as text, #176) or blank.
const startOf = (x) => (x.forked ? "fork" : x.seeded ? "seeded" : "blank");
// Card G's Children setting; with session-node off, children are drawn as before.
function kidsSetting() {
  if (!(Ext?.loadedIds() || []).includes("session-node")) return "expanded";
  try { return Ext.setting("session-node", "children"); } catch { return "expanded"; }
}

const agentCap = (agent) => (ui.agents?.agents || []).find((c) => c.agent === agent);

let agentsPending = null;
function refreshAgents() {
  if (agentsPending) return agentsPending;
  agentsPending = (async () => {
    try { ui.agents = await rpc("agent.list"); } catch { /* the poll reports it */ }
    finally { agentsPending = null; }
  })();
  return agentsPending;
}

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

function since(ts) {
  const when = ago(ts);
  return when === "now" ? "just now" : when === "never" ? "never" : `${when} ago`;
}

function shortCwd(path) {
  const home = (path || "").replace(/^\/Users\/[^/]+/, "~").replace(/^\/private\/tmp/, "/tmp");
  const parts = home.split("/");
  return parts.length > 4 ? `${parts[0]}/${parts[1]}/…/${parts.slice(-2).join("/")}` : home;
}

// Fill encodes certainty. `unknown` is a value, not a failure: greying it would say "dead".
// The agent's own CLI in a Herdr pane is the one writer; hage does not drive it.
const inPane = (x) => x.runsIn === "pane";
// The agent has its own terminal and dialog: any session hage does not drive now.
const ownTerminal = (x) => !x.drives;
// A pane session whose agent hage has not seen running yet.
const paneStarting = (x) => inPane(x) && x.liveness !== "alive" && !x.transcript && !x.exitedAt;
// A pane session whose agent never started; its reason says why.
const paneFailed = (x) => inPane(x) && x.exitedAt && !x.transcript;

function stateOf(x) {
  if (waiting(x)) return {text: "waiting on you", mark: "sig"};
  if (paneFailed(x)) return {text: "did not start", mark: "gone"};
  if (x.unsentPrompt) return {text: "first prompt not sent", mark: "sig"};
  if (x.interrupted && !x.drives) {
    return x.interrupted.turnCut ? {text: "turn cut by a daemon stop", mark: "sig"} : {text: "stopped with the daemon", mark: "unk"};
  }
  if (paneStarting(x)) return {text: x.terminal?.waiting ? "waiting in its pane" : "starting in its pane", mark: "unk"};
  if (x.liveness === "alive") return {text: "running", mark: "obs"};
  if (x.liveness === "unknown") return {text: "unknown", mark: "unk"};
  return {text: x.liveness, mark: "gone"};
}

// mtime ≠ liveness: a process can be running and silent, and both are shown.
const silent = (x) => SessionList.silent(x, now());

const shown = (x) => SessionList.shows(x, {window: ui.window, now: now(), waiting: waiting(x)});

function rank(a, b) {
  return (waiting(b) - waiting(a))
    || ((b.liveness === "alive") - (a.liveness === "alive"))
    || ((b.lastActivityAt || 0) - (a.lastActivityAt || 0));
}

// Task headers carry the declared name only; a derived name never stands in for one.
function groups(sessions) {
  const byTask = new Map();
  for (const t of fleet.list.tasks) {
    byTask.set(t.taskId, {key: t.taskId, name: t.name, desc: t.description, rows: [], task: true});
  }
  const loose = {key: "unassigned", name: "Unassigned", desc: "No task.", rows: [], task: false};
  for (const x of sessions) (byTask.get(x.taskId) || loose).rows.push(x);
  const out = [...byTask.values()].filter((g) => g.rows.length);
  out.sort((a, b) => b.rows.length - a.rows.length);
  if (loose.rows.length) out.push(loose);
  for (const g of out) g.rows.sort(rank);
  // an order you set by dragging wins; a task you never placed keeps its default spot after them.
  const at = new Map(ui.taskOrder.map((k, i) => [k, i]));
  out.sort((a, b) => (at.get(a.key) ?? Infinity) - (at.get(b.key) ?? Infinity));
  return out;
}

// ---------------------------------------------------------------- chrome

function chrome(all, visible, ctl, items) {
  const live = all.filter((x) => x.liveness === "alive").length;
  const tasks = fleet.list.tasks.filter((t) => !t.archived).length;
  return keptBox("top", "div", {class: ui.topFolded ? "top folded" : "top"}, [
    h("h1", {text: "hage"}),
    h("div", {class: "sub"},
      h("b", {text: String(visible.length)}), ` of ${all.length} sessions · `,
      h("b", {text: String(live)}), " live · ",
      h("b", {text: String(tasks)}), tasks === 1 ? " task" : " tasks"),
    settings.layout !== "panes" && settings.waitsBar === "badge" ? needsBadge(all, items) : null,
    h("div", {class: "warn", text: fleet.list.sweptAt ? `swept ${since(fleet.list.sweptAt)}` : ""}),
    ui.notice ? h("div", {class: "warn sig", role: "status", text: ui.notice}) : null,
    extHeader(),
    settings.layout === "panes" ? null : foldButton(),
    ctl]);
}

function foldButton() {
  const label = ui.topFolded ? "Show the controls" : "Hide the controls";
  return h("button", {class: "fold", title: label, "aria-label": label, "aria-expanded": String(!ui.topFolded), onclick: () => {
      ui.topFolded = !ui.topFolded;
      saved.set("topFolded", ui.topFolded ? "1" : "0");
      render();
    }}, s("svg", {class: "fold-chev", viewBox: "0 0 10 6", "aria-hidden": "true"},
      s("polyline", {points: ui.topFolded ? "1,1 5,5 9,1" : "1,5 5,1 9,5"})));
}

// Three panes: the counts, Needs you, the tasks and the controls stay in a sidebar.
function sidebar(top, needs, gs, ctl) {
  const head = (text) => h("h3", {class: "side-head", text});
  return keptBox("side", "nav", {class: "side", "aria-label": "fleet"}, [
    top, head("Needs you"), needs,
    gs.length ? [head("Tasks"), h("ul", {class: "side-tasks"}, gs.map((g) =>
      h("li", {class: "pickable", title: `show ${g.name}`, style: `--hue:${TaskLines.colour(g.key)}`, onclick: () => showTask(g.key)},
        h("i", {"aria-hidden": "true"}), h("span", {text: g.name}), h("b", {text: String(g.rows.length)}))))] : null,
    head("Fleet"), ctl]);
}

function showTask(key) {
  const behavior = Spring.reduced.matches ? "auto" : "smooth";
  const sect = document.querySelector(`#root .xview [data-task="${CSS.escape(key)}"]`);
  if (sect) { sect.scrollIntoView({behavior, block: "start"}); return; }
  const hub = document.querySelector(`#root g.hubg[data-key="${CSS.escape("hub:" + key)}"] circle`);
  const field = hub?.closest(".scroller");
  if (!field) return;
  const r = hub.getBoundingClientRect(), v = field.getBoundingClientRect();
  field.scrollBy({left: r.left + r.width / 2 - (v.left + v.width / 2), top: r.top + r.height / 2 - (v.top + v.height / 2), behavior});
}

function troubleBox() {
  if (!trouble) return null;
  const said = {
    "daemon-unreachable": ["The daemon is not running.",
      "hage web does not restart it. Start it with any hage command, then retry."],
    "daemon-stopped": ["The daemon was stopped on purpose.",
      "No command starts it until you run `hage daemon start`. Then retry."],
    "bridge-gone": ["hage web has stopped, or is restarting.", "This page reloads when hage web answers."],
  }[trouble.kind] || ["The daemon refused a read.", trouble.message];
  return h("div", {class: "callout", role: "alert"},
    h("span", {class: "n", text: "!"}),
    h("span", {class: "what"}, h("b", {text: said[0]}), " ", said[1],
      fleet ? h("div", {class: "nowords", text: "Below is the last view it gave, dimmed."}) : null),
    trouble.kind === "bridge-gone" ? null
      : h("button", {class: "retry", text: "Retry", onclick: () => poll()}));
}


// ---------------------------------------------------------------- Needs you

// One list feeds the badge, the strip and the panes sidebar: core's asks and problems, and the
// extensions' problems and notices; the host puts them in order and hides a dismissed problem.
function coreNeeds(all) {
  const asks = fleet.asks.asks || [];
  const waits = all.filter(waiting).map((x) => {
    const a = asks.find((ask) => ask.sessionId === x.sessionId);
    return NeedsYou.need({key: `ask:${x.sessionId}`, kind: "ask", subject: "session", sessionId: x.sessionId, row: x,
      text: a ? waitLine(x, a) : "waiting on you", detail: a ? askDetail(x, a) : null, since: a?.createdAt || null, ask: a});
  });
  const gone = all.filter((x) => x.interrupted);
  const stopped = gone.length ? [NeedsYou.need({key: "interrupted", kind: "problem", subject: "session", rows: gone,
    text: `${gone.length === 1 ? "One session" : `${gone.length} sessions`} stopped when the daemon stopped`,
    action: {label: "Resume all"}, store: true})] : [];
  const updating = fleet.list.updating ? [NeedsYou.need({key: "updating", kind: "notice", subject: "hage",
    text: "hage is updating: new prompts are held and sent after the update"})] : [];
  return [...waits, ...NeedsYou.hookProblems(fleet.list.hooks), ...NeedsYou.unmatchedProblems(fleet.list.unattributed),
    ...NeedsYou.versionProblems(fleet.list.versionMismatch), ...NeedsYou.updateNotices(fleet.list.updateNotice),
    ...stopped, ...updating];
}

function needsOf(all) {
  const every = Ext.needs(coreNeeds(all), {});
  pruneDismissed(every);
  return ExtHost.needsList(every, ui.dismissed || {});
}

async function refreshDismissed() {
  try { ui.dismissed = await request("GET", "/api/dismissed"); } catch { /* the poll reports a dead bridge */ }
}

async function saveDismissed(change) {
  try {
    ui.dismissed = await request("PUT", "/api/dismissed", change);
  } catch (error) {
    ui.notice = `not saved: ${error.message}`;
  }
  render();
}

// A problem that is gone takes its stored dismissal with it.
function pruneDismissed(items) {
  if (!ui.dismissed || pruneDismissed.busy) return;
  const kept = NeedsYou.prune(ui.dismissed, items, Ext.loadedIds());
  const forget = Object.keys(ui.dismissed).filter((key) => !Object.hasOwn(kept, key));
  if (!forget.length) return;
  pruneDismissed.busy = true;
  saveDismissed({forget}).finally(() => { pruneDismissed.busy = false; });
}

// The interrupted sessions' × is the store's Dismiss, as `hage ls` sees it; a notice's × closes it;
// any other problem is hidden until its fingerprint changes.
function dismissNeed(item) {
  if (item.store) return act("session.dismissInterrupted", {});
  if (item.close) return item.close();
  saveDismissed({dismiss: {[item.key]: item.fingerprint ?? ""}});
}

// The Needs you items of the last draw. A kept control reads its item here, when it is pressed.
let shownNeeds = [];
const liveNeed = (key) => shownNeeds.find((x) => x.key === key);

const closeX = (item) => (item.dismissible
  ? h("button", {class: "act plain x", text: "×", "aria-label": "dismiss", title: item.store
      ? "remove these marks; the sessions stay as they are" : item.kind === "problem" ? "hide it until it changes" : "close it",
    disabled: item.store && ui.resuming ? true : null, onclick: (e) => {
      e.stopPropagation();
      const now = liveNeed(item.key);
      if (now) dismissNeed(now);
    }})
  : null);

const pickOnClick = (x) => (e) => {
  e.stopPropagation();
  flyTo(rowAt(x.sessionId) ?? x, e);
};

// The item flies to the session's node first, in whatever view is shown; with no node drawn, the
// panel opens at once.
async function flyTo(x, e) {
  const id = x.sessionId;
  await uncover(id);
  if (!NodeFlight.plateOf(id)) {
    if (ui.picked !== id) pick(id, e);
    return;
  }
  if (!await NodeFlight.fly(id, e.currentTarget, `${x.agent} · ${id.slice(2, 10)}`)) return;
  const r = NodeFlight.plateOf(id)?.getBoundingClientRect();
  if (ui.picked !== id) pick(id, r ? {clientX: r.right, clientY: r.top + r.height / 2} : null);
}

// A Ledger section closed by hand hides its rows: the one that holds the session opens first,
// and the Ledger keeps it open. A tick later its toggle has been kept, so a redraw does not
// close it again.
async function uncover(id) {
  const node = document.querySelector(`#root .xview [data-session="${CSS.escape(id)}"]`);
  let opened = false;
  for (let d = node?.closest("details:not([open])"); d; d = d.parentElement?.closest("details:not([open])")) {
    d.open = true;
    opened = true;
  }
  if (opened) await new Promise((r) => setTimeout(r, 0));
}

// An extension's `hage.panel.go` (#628): in whatever view is shown, the node comes to the centre
// of what you can see (a closed Ledger section opens first), the item `from` flies onto it, the
// plate pulses, and the panel opens at `tab`; with `panel` false the view moves and an open panel
// closes. With no node to fly to, the view stays and the notice says why. Gives centred,
// hidden, gone or superseded.
async function goTo(id, {tab = null, from = null, focus = true, panel = true} = {}) {
  let x = extRow(id);
  // An unforget or adopt just ran: the row is in the list only after the next poll.
  if (!x) { await poll(); x = extRow(id); }
  if (!x) {
    ui.notice = "Open session: hage no longer lists that session (it was forgotten)";
    render();
    return "gone";
  }
  const open = () => {
    if (!panel) return;
    ui.keepFocusOn = focus ? null : id;
    openPanel(id, null, tab ?? undefined);
  };
  await uncover(id);
  if (!NodeFlight.plateOf(id)) {
    ui.notice = noNodeWhy(x, panel);
    if (panel) open(); else render();
    return "hidden";
  }
  if (!panel) unpick();
  if (!await NodeFlight.fly(id, from, extForm(x).line || id.slice(2, 10))) return "superseded";
  open();
  return "centred";
}

function noNodeWhy(x, opens) {
  const name = extForm(x).name || extForm(x).line || x.sessionId.slice(2, 10);
  const why = x.archived ? `${name} is archived: this view does not draw archived sessions.`
    : !(ui.shown || []).some((y) => y.sessionId === x.sessionId) ? `The Show filter hides ${name}: choose a wider Show to see its node.`
    : `${name} has no node in this view now (it may be in a closed tray, or folded into its parent's strip).`;
  return opens ? `${why} Its panel is open.` : why;
}

// An extension's side column (`hage.side`): the page leaves its width free at the right edge.
let sideW = 0;
function setSide(px) {
  if (px === sideW) return;
  sideW = px;
  document.documentElement.style.setProperty("--xside-w", `${px}px`);
  document.body.classList.toggle("with-side", px > 0);
  fitField();
  placeSoon();
}
const pageRight = () => innerWidth - sideW;
// The room the page keeps beside its side column: in Three panes the sidebar, the list and the inspector's floor.
// The CSS values are fixed, so the style read runs once, not on each draw.
let panesRoom = null;
function sideRoom() {
  const root = document.documentElement;
  if (root.dataset.layout !== "panes") return 0;
  if (panesRoom === null) {
    const css = getComputedStyle(root);
    panesRoom = ["--side", "--panes-list", "--panes-panel"].reduce((sum, name) => sum + (parseFloat(css.getPropertyValue(name)) || 0), 0);
  }
  return panesRoom;
}

function callout(all, items) {
  const needs = NeedsYou.ofKind(items, "ask");
  if (!needs.length) {
    const expired = (fleet.asks.recentlyResolved || []).filter((a) => a.state === "expired");
    // A live foreign agent whose hook cannot reach hage can be at its own dialog unseen.
    const unseen = [...new Set(all.filter((x) => x.origin === "foreign" && x.liveness === "alive"
      && fleet.list.hooks?.[x.agent] && !fleet.list.hooks[x.agent].available).map((x) => x.agent))];
    return h("div", {class: "quiet-box", text: expired.length
      ? `Nothing is waiting on you through hage. ${expired.length} ask(s) expired recently;`
        + " an agent may still be at its own dialog."
      : unseen.length ? `Nothing is waiting on you through hage. A live ${unseen.join(", ")} session`
        + " can still wait at its own dialog, and hage cannot see it."
      : "Nothing is waiting on you."});
  }
  return h("div", {class: "callout waits"},
    h("span", {class: "n", text: String(needs.length)}),
    h("span", {class: "what"},
      h("b", {text: needs.length === 1 ? "One session is waiting on you." : `${needs.length} sessions are waiting on you.`}),
      h("ul", {}, needs.map(({row: x, ask, detail}) => h("li", {class: "pickable", title: "show it, and answer it, in the panel",
        onclick: pickOnClick(x)},
        h("span", {class: "mono", text: x.sessionId.slice(2, 10)}),
        h("span", {text: x.agent}),
        ask ? h("span", {class: "ask", text: `${detail} · asked ${since(ask.createdAt)}`}) : null,
        h("span", {class: "p mono", title: x.cwd, text: shortCwd(x.cwd)}))))),
    h("span", {class: "cmd mono", text: "click one, or hage pending"}));
}

// The run buttons of a Needs you item: its `actions` (level 120), else its one `action`.
function runButtons(item) {
  const list = item.actions ?? (item.action?.run ? [item.action] : []);
  return list.filter((a) => a.run).map((a) => h("button", {class: "act", text: a.label,
    onclick: (e) => { e.stopPropagation(); a.run(); }}));
}

function problemLine(item) {
  if (item.key === "interrupted") return stoppedLine(item);
  const a = item.action;
  return h("li", {class: "need"},
    h("span", {class: "need-text", title: item.title || null, text: item.text}),
    a?.command ? h("span", {class: "mono need-cmd", title: "run it in a terminal", text: a.command})
      : a?.text ? h("span", {class: "need-cmd", text: a.text})
      : runButtons(item),
    closeX(item));
}

// The sessions a daemon stop ended; each keeps its mark until it is resumed or dismissed.
function stoppedLine(item) {
  const gone = item.rows;
  const cut = gone.filter((x) => x.interrupted.turnCut).length;
  const run = ui.resuming;
  const ready = StopBox.toResume(gone);
  const state = (x) => StopBox.rowState(x, run);
  return h("li", {class: "need stopped"},
    h("span", {class: "need-text"},
      item.text + (cut ? ` (${cut} in a turn).` : "."),
      " A resume continues each conversation and sends no prompt."
        + (cut ? " A cut turn did not finish: check it before you go on." : ""),
      h("ul", {}, gone.map((x) => h("li", {class: "pickable", title: "show it in the panel", onclick: pickOnClick(x)},
        h("span", {class: "mono", text: x.sessionId.slice(2, 10)}),
        h("span", {text: x.agent}),
        h("span", {class: state(x) ? "resuming" : null,
          text: state(x) || (x.interrupted.turnCut ? "turn cut" : `stopped ${since(x.interrupted.at)}`)}),
        h("span", {class: "p mono", title: x.cwd, text: shortCwd(x.cwd)}))))),
    ready.length || run ? h("button", {class: run ? "act fill ack-busy" : "act fill", disabled: run ? true : null,
      text: run ? `Resuming ${run.at} of ${run.of}…` : item.action.label,
      title: "a new process continues each conversation; no prompt is sent",
      onclick: (e) => { e.stopPropagation(); resumeAll(StopBox.toResume(liveNeed(item.key)?.rows || [])); }}) : null,
    closeX(item));
}

function noticeLine(item) {
  return h("li", {class: `need xnotice tone-${item.tone || "info"}`, role: "status", title: item.title || null},
    h("span", {class: "need-text", text: item.text}),
    runButtons(item),
    item.action?.href ? h("a", {class: "act", href: item.action.href, target: "_blank", rel: "noopener", text: item.action.label}) : null,
    closeX(item));
}

// Each layout shows the same items in the same order: what waits on you, problems, notices.
function needsBlocks(all, items, owner) {
  const problems = NeedsYou.ofKind(items, "problem"), notices = NeedsYou.ofKind(items, "notice");
  return keptBox(`needs-${owner}`, "div", {class: "needs"}, [
    problems.length || notices.length ? h("h4", {class: "needs-head", text: "Waiting on you"}) : null,
    callout(all, items),
    problems.length ? h("section", {class: "needs-kind problems"},
      h("h4", {text: "Problems"}), h("ul", {}, problems.map(problemLine))) : null,
    notices.length ? h("section", {class: "needs-kind notices"},
      h("h4", {text: "Notices"}), h("ul", {}, notices.map(noticeLine))) : null]);
}

// Needs you starts folded, so the list starts higher: a strip over it, or a badge in the
// header (Settings → Look → Needs you). Only an ask makes it hot.
function noteWaits(all) {
  const n = all.filter(waiting).length;
  if (n > ui.waitsCount) ui.waitsAt = performance.now();
  ui.waitsCount = n;
}
const ARRIVE_MS = 1600;
const arrived = () => performance.now() - ui.waitsAt < ARRIVE_MS;

function foldWaits(open = !ui.needsOpen) {
  ui.needsOpen = open;
  render();
}

const chevron = () => h("span", {class: ui.needsOpen ? "waits-chev up" : "waits-chev", "aria-hidden": "true"});
const noteDot = (b) => (b.dot ? h("span", {class: "needs-note-dot", title: "a notice is there"}) : null);

function needsStrip(all, items) {
  const needs = NeedsYou.ofKind(items, "ask"), n = needs.length;
  const b = NeedsYou.badge(items);
  const p = NeedsYou.ofKind(items, "problem").length;
  const problems = p ? NeedsYou.count(p, "problem", "problems") : null;
  const flash = n && arrived();
  return keptBox("strip", "div", {class: ["waits-strip", n ? "hot" : "calm", b.warn ? "warn" : null, ui.needsOpen ? "open" : null,
    flash ? "arrived" : null].filter(Boolean).join(" ")}, [
    h("button", {class: "waits-head", "aria-expanded": String(ui.needsOpen), title: ui.needsOpen ? "fold" : "unfold",
      onclick: () => foldWaits()},
      chevron(),
      n ? h("span", {class: "waits-n", text: String(n)}) : h("span", {class: "waits-dot"}),
      h("span", {class: "waits-say", text: n
        ? (n === 1 ? "One session is waiting on you" : `${n} sessions are waiting on you`)
          + (problems ? ` · ${problems}` : "")
        : callout(all, items).textContent + (problems ? ` · ${problems}` : "")}),
      noteDot(b),
      n && !ui.needsOpen ? h("span", {class: "waits-who mono",
        text: needs.map(({row: x}) => `${x.agent} ${x.sessionId.slice(2, 8)}`).join(" · ")}) : null,
      items.length && !ui.needsOpen ? h("span", {class: "waits-hint", text: n ? "click to see them" : "click to see"}) : null),
    ui.needsOpen && items.length ? keptBox("waits-body", "div", {class: "waits-body"}, [needsBlocks(all, items, "strip")]) : null]);
}

function needsBadge(all, items) {
  const b = NeedsYou.badge(items);
  return keptBox("badge", "span", {class: "waits-badge-at"}, [
    h("button", {class: ["waits-badge", b.hot ? "hot" : "calm", b.warn ? "warn" : null, b.hot && arrived() ? "arrived" : null]
      .filter(Boolean).join(" "), "aria-expanded": String(ui.needsOpen),
      onclick: (e) => { e.stopPropagation(); foldWaits(); }},
      h("span", {class: "waits-dot"}), b.text, noteDot(b), chevron()),
    ui.needsOpen ? keptBox("waits-pop", "div", {class: "waits-pop"}, [needsBlocks(all, items, "pop")]) : null]);
}

// The badge's popover closes on any click but one on the badge or on the popover's own text; a
// click on a session in it closes it too, as the panel opens.
document.addEventListener("click", (e) => {
  if (!ui.needsOpen || settings.waitsBar !== "badge" || e.target.closest?.(".waits-badge")) return;
  if (e.target.closest?.(".waits-pop") && !e.target.closest(".pickable")) return;
  ui.needsOpen = false;
  setTimeout(render);
}, true);

async function resumeAll(rows) {
  if (ui.resuming || !rows.length) return;
  const run = ui.resuming = {at: 0, of: rows.length, rows: new Map(rows.map((x) => [x.sessionId, "waiting"]))};
  const refused = [];
  for (const x of rows) {
    run.at++;
    run.rows.set(x.sessionId, "busy");
    render();
    try {
      await rpc("session.resume", {sessionId: x.sessionId});
      run.rows.set(x.sessionId, "done");
    } catch (error) {
      run.rows.set(x.sessionId, "failed");
      refused.push(`${x.sessionId.slice(2, 10)}: ${error.message}`);
    }
  }
  ui.resuming = null;
  ui.notice = refused.length ? `not resumed: ${refused.join("; ")}` : `${rows.length} session(s) resumed`;
  await poll();
}

function toggles(label, options, current, choose) {
  return h("span", {class: "grp"}, label,
    options.map(([key, name]) => h("button", {
      class: key === current ? "on" : null, text: name, "aria-pressed": String(key === current),
      onclick: () => choose(key),
    })));
}

function controls(visible, all) {
  const choose = (field) => (key) => { ui[field] = key; saved.set(field, key); render(); if (field === "window") poll(); };
  const range = (label, field, min, max, step = 0.1) => h("label", {}, label, h("input", {
    type: "range", min, max, step: String(step), value: String(ui[field]),
    // On release: a redraw mid-drag would replace the slider under the pointer; a focused input holds render().
    onchange: (e) => { ui[field] = +e.target.value; saved.set(field, ui[field]); e.target.blur(); render(); },
  }));
  const tasks = fleet.list.tasks.slice().sort((a, b) => a.name.localeCompare(b.name));
  return keptBox("ctl", "div", {class: "ctl"}, [
    h("button", {class: ui.settingsOpen ? "act plain on" : "act plain", text: "Settings", "aria-expanded": String(ui.settingsOpen),
      "aria-controls": "settings", onclick: () => {
        ui.settingsOpen = !ui.settingsOpen;
        // The panel goes in above the view. On a scrolled page the browser's scroll anchoring keeps
        // the view still and puts the panel above the window, so go to the top first.
        if (ui.settingsOpen) scrollTo(0, 0);
        poll();  // Settings reads every row (its scope picker), and the board goes back to its window
        if (ui.settingsOpen) Promise.all([refreshAskTools(), refreshAgents()]).then(render);
        render();
      }}),
    h("button", {class: "act", text: "New task", onclick: (e) => openNew(e)}),
    h("button", {class: "act fill", text: "New session", title: "start a session from the fleet: it asks for a directory",
      onclick: (e) => openSpawn({kind: "fleet"}, e)}),
    tasks.length ? h("select", {class: "pick", "aria-label": "edit a task",
      onchange: (e) => { const id = e.target.value; e.target.blur(); if (id) openTask(id); }},
      h("option", {value: "", text: "Edit a task…"}),
      tasks.map((t) => h("option", {value: t.taskId, text: t.name + (t.archived ? " (archived)" : "")})))
      : null,
    toggles("View", [...VIEWS, ...Ext.views()], shownView(), choose("view")),
    toggles("Show", WINDOWS, ui.window, choose("window")),
    shownView() === "constellation" ? [
      range("size", "size", 1.1, 2, 0.05), range("spacing", "spacing", 0.6, 2.6),
      h("button", {class: "act", text: "reset positions", onclick: () => {
        Spots.resetAll(ui.spots);
        ui.kidSpots = {at: {}};
        keepKidSpots();
        render();
      }}),
    ] : null,
    h("span", {class: "note", text: `${visible.length} shown · ${all.length - visible.length} outside the window`
      + (fleet.list.hiddenTempCwd ? ` · ${fleet.list.hiddenTempCwd} in temp dirs hidden` : "")
      + (shownView() === "constellation" ? " · drag to rearrange · click to open" : " · click a row to open")}),
  ]);
}

// ---------------------------------------------------------------- settings
// In the page's flow, under the controls: it pushes the page down and never covers the panel.

// One tab at a time; SettingsGroups says which rows each tab holds and what a row is called there.
function settingsStrip() {
  if (!ui.settingsOpen) return null;
  const rows = new Map([
    ...SETTINGS.map(([key, label, options]) => [key, (name) => optionRow(key, name || label, options)]),
    ["textLength", (name) => textLengthRow(name || "Text length")],
    ...PIXEL_ROWS.map(([key, label, min, max, , says, placeholder]) => [key, (name) => pixelRow(key, name || label, min, max, says, placeholder)]),
    ...StatusGlow.STATES.map((st) => [st.key, (name) => glowRow(st, name || st.key)])]);
  if (ui.agents) rows.set("defaultAgent", (name) => defaultAgentRow(name || "Default agent"));
  if (ui.journalLimitMb !== undefined) rows.set("journalLimitMb", (name) => journalLimitRow(name || "Journal limit"));
  if (ui.maxHops !== undefined) rows.set("maxHops", (name) => maxHopsRow(name || "Most agent hops since the user's prompt"));
  if (ui.resumeInterrupted !== undefined) rows.set("resumeInterrupted", (name) => resumeInterruptedRow(name || "After a daemon stop"));
  if (ui.updateCheck !== undefined) rows.set("updateCheck", (name) => updateCheckRow(name || "Check for updates"));
  if (ui.agentAccess) {
    for (const [level, label, says] of ACCESS_ROWS) rows.set(`access:${level}`, (name) => accessRow(level, name || label, says));
  }
  if (ui.history) {
    for (const [key, label, field, options] of HISTORY_ROWS) rows.set(key, (name) => historyRow(name || label, field, options));
  }
  for (const [agent, tools] of Object.entries(ui.askTools || {})) {
    rows.set(`asks:${agent}`, (name) => askToolRow(agent, tools, name || `${agent} asks`));
  }
  for (const agent of Object.keys(ui.askDeadline || {})) {
    rows.set(`deadline:${agent}`, (name) => deadlineRow(agent, name || `${agent} deadline`));
  }
  // An agent's rows are in its adapter extension's tab.
  const own = new Set(Ext.agentsWithTabs());
  const [extGroups, extRows] = extSettings(rows);
  const inExtTab = (key) => /^(asks|deadline):/.test(key) && own.has(key.split(":")[1]);
  const groups = [...SettingsGroups.arrange([...rows.keys()].filter((key) => !inExtTab(key))), ...extGroups];
  for (const [key, draw] of extRows) {
    const declaration = /^ext:[^:]+:.+/.test(key);
    rows.set(key, declaration && !settingsLoaded
      ? () => null
      : draw);
  }
  const now = SettingsGroups.pick(groups, ui.settingsTab);
  return keptBox("settings", "section", {id: "settings", class: "settings", "aria-label": "settings"}, [
    keptBox("settings-tabs", "div", {class: "tabs", role: "tablist", "aria-label": "settings groups"}, groups.map((g) => h("button", {
      role: "tab", id: `settings-tab-${g.id}`, class: g === now ? "on" : null, text: g.name,
      "aria-selected": String(g === now), "aria-controls": "settings-tabpanel",
      onclick: () => { ui.settingsTab = g.id; saved.set("settingsTab", g.id); render(); }}))),
    keptBox("settings-tabpanel", "div", {class: "tabpanel", id: "settings-tabpanel", role: "tabpanel", "aria-labelledby": `settings-tab-${now.id}`}, [
      h("p", {class: "tabsays", text: now.says}),
      (!settingsLoaded || !ui.agents) ? h("p", {class: "tabsays", role: "status",
        text: (settingsPending || agentsPending) ? "Loading server settings…" : "Server settings unavailable. Close and reopen Settings to retry."}) : null,
      now.rows.map((r) => rows.get(r.key)(r.label))])]);
}

function optionRow(key, label, options) {
  const chosen = options.find(([o]) => o === settings[key]);
  const off = SettingsGroups.off(key, settings);
  return h("div", {class: off ? "set off" : "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, options.map(([o, name, says]) => h("button", {
      class: o === settings[key] ? "on" : null, text: name, title: off || says, disabled: off ? true : null,
      "aria-pressed": String(o === settings[key]), onclick: () => chooseSetting(key, o),
    }))),
    h("span", {class: "says", text: off || (chosen ? chosen[2] : "")}));
}

// A glow colour: the named swatches, crimson and violet greyed with why, and off.
function glowRow({key, says}, label) {
  const loaded = Ext.loadedIds() || [];
  const off = SettingsGroups.off(key, settings, {assistant: loaded.includes("assistant"), backgroundJobs: loaded.includes("background-jobs"),
    subagents: settings.subagentsTree !== "off"});
  const why = ui.glowWhy?.key === key ? ui.glowWhy.text : null;
  return h("div", {class: off ? "set off" : "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp swatches", role: "radiogroup", "aria-label": label}, StatusGlow.CHOICES.map((name) => {
      const refused = StatusGlow.refused(name), on = settings[key] === name, colour = StatusGlow.chip(name);
      return h("button", {class: ["swatch", on ? "on" : null, refused ? "refused" : null].filter(Boolean).join(" "),
        role: "radio", "aria-checked": String(on), "aria-disabled": refused ? "true" : null, disabled: off ? true : null,
        title: off || (refused ? `${name}: ${refused}` : name), dataset: {swatch: name},
        onclick: () => {
          if (refused) { ui.glowWhy = {key, text: `Not ${name}: ${refused}`}; render(); return; }
          ui.glowWhy = null;
          chooseSetting(key, name);
        }},
      h("i", {class: "chip", style: colour && `--sw:${colour}`}),
      h("span", {text: name === "off" ? "Off" : name}));
    })),
    h("span", {class: "says", text: off || why || says}));
}

function pixelRow(key, label, min, max, says, placeholder = null) {
  const id = `set-${key}`;
  return h("div", {class: "set"},
    h("label", {class: "name", for: id, text: label}),
    h("span", {class: "grp"}, h("input", {id, class: "num", type: "number", min, max, step: 1, placeholder, value: settings[key],
      "aria-describedby": `${id}-says`, onchange: (e) => chooseSetting(key, e.target.value.trim())})),
    h("span", {class: "says", id: `${id}-says`, text: says}));
}

function textLengthRow(label) {
  return h("div", {class: "set"},
    h("label", {class: "name", for: "text-length", text: label}),
    h("span", {class: "grp"}, h("input", {id: "text-length", class: "num", type: "number", min: 10, max: 999,
      step: 1, placeholder: "whole", value: settings.textLength, "aria-describedby": "text-length-says",
      onchange: (e) => chooseSetting("textLength", e.target.value.trim())})),
    h("span", {class: "says", id: "text-length-says", text: settings.textLength
      ? `Subject and Activity are cut at a word near ${settings.textLength} characters, then wrap. Empty shows the whole text.`
      : `The whole Subject and Activity, wrapped. The agent's last words are still cut at ${QUOTE_CAP} characters, marked in red.`}));
}

// Kept by the daemon, not the bridge: hage new uses it too.
function defaultAgentRow(label) {
  const chosen = ui.agents.defaultAgent;
  return h("div", {class: "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, ui.agents.agents.map((c) => h("button", {
      class: c.agent === chosen ? "on" : null, text: c.agent, disabled: !c.create || null,
      title: c.create ? `new sessions start with ${c.agent}` : c.reason, "aria-pressed": String(c.agent === chosen),
      onclick: () => chooseDefaultAgent(c.agent)}))),
    h("span", {class: "says", text: `A new session starts with ${chosen} unless you pick another, here and in hage new.`
      + " A fork keeps its parent's agent. Greyed out: hage cannot start that agent."}));
}

async function chooseDefaultAgent(agent) {
  try {
    const {defaultAgent} = await rpc("settings.set", {defaultAgent: agent});
    ui.agents = {...ui.agents, defaultAgent};
    ui.notice = `new sessions start with ${defaultAgent}`;
  } catch (error) {
    ui.notice = `default agent not saved: ${error.message}`;
  }
  render();
}

// Kept by the daemon, not the bridge: the daemon infers the newest entries ahead of a read.
// [setting row key, label, the daemon's key, [value, name, what it says]]
const HISTORY_ROWS = [
  ["historyCount", "History entries", "count", [
    [3, "3", "The Activity history opens with the newest 3 turns; Show older adds 3 more."],
    [1, "1", "The Activity history opens with the newest turn; Show older adds 1 more."],
    [5, "5", "The Activity history opens with the newest 5 turns; Show older adds 5 more."],
    [8, "8", "The Activity history opens with the newest 8 turns; Show older adds 8 more."]]],
  ["historyRead", "History read", "read", [
    [48, "48 KB", "A finished turn's line reads up to 48 KB of it: its start and its end."],
    [16, "16 KB", "A finished turn's line reads up to 16 KB of it: cheaper, but a long turn loses more of its middle."],
    [32, "32 KB", "A finished turn's line reads up to 32 KB of it: its start and its end."],
    [96, "96 KB", "A finished turn's line reads up to 96 KB of it: its start and its end."],
    [192, "192 KB", "A finished turn's line reads up to 192 KB of it: costs more per turn."]]]];

function historyRow(label, field, options) {
  const value = ui.history[field];
  const chosen = options.find(([o]) => o === value);
  return h("div", {class: "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, options.map(([o, name, says]) => h("button", {
      class: o === value ? "on" : null, text: name, title: says, "aria-pressed": String(o === value),
      onclick: () => saveHistory({[field]: o}, `${label.toLowerCase()}: ${name}`)}))),
    h("span", {class: "says", text: chosen ? chosen[2] : ""}));
}

async function saveHistory(change, said) {
  try {
    ui.history = (await rpc("settings.set", {history: change})).history;
    ui.notice = said;
  } catch (error) {
    ui.notice = `history setting not saved: ${error.message}`;
  }
  render();
}

// Kept by the daemon, not the bridge: the daemon writes the journal.
function journalLimitRow(label) {
  const value = ui.journalLimitMb;
  return h("div", {class: "set"},
    h("label", {class: "name", for: "journal-limit", text: label}),
    h("span", {class: "grp"}, h("input", {id: "journal-limit", class: "num", type: "number", min: 0, step: 1, value,
      "aria-describedby": "journal-limit-says",
      onchange: (e) => saveJournalLimit(Number(e.target.value.trim() || 0))})),
    h("span", {class: "says", id: "journal-limit-says", text: (value
      ? `Each session hage drives keeps up to ${value} MB of what hage saw; above it, the oldest whole turns go.`
      : "Each session hage drives keeps all that hage saw. 0 = no limit.")
      + " Applies at the next turn end."}));
}

function resumeInterruptedRow(label) {
  const on = ui.resumeInterrupted;
  const choice = (value, text, says) => h("button", {class: on === value ? "on" : null, text, title: says,
    "aria-pressed": String(on === value), onclick: () => saveResumeInterrupted(value)});
  return h("div", {class: "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, choice(false, "Wait for me", "list them, and resume none"),
      choice(true, "Resume them", "resume them at start")),
    h("span", {class: "says", text: on
      ? "At start, the daemon resumes the sessions a stop ended, and sends no prompt. One whose turn was cut waits for you."
      : "At start, the daemon lists the sessions a stop ended; you resume them."}));
}

function updateCheckRow(label) {
  const on = ui.updateCheck;
  const choice = (value, text, says) => h("button", {class: on === value ? "on" : null, text, title: says,
    "aria-pressed": String(on === value), onclick: () => saveUpdateCheck(value)});
  return h("div", {class: "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, choice(true, "On", "check at start and once a day"),
      choice(false, "Off", "no check and no network call")),
    h("span", {class: "says", text: on
      ? "At start and once a day, the daemon asks PyPI for the newest release, or fetches origin for a checkout. A newer one shows as a notice."
      : "The daemon makes no network call for updates, and no update notice shows. Also HAGE_NO_UPDATE_CHECK=1."}));
}

const ACCESS_ROWS = [
  ["read", "Read", "ls, read, show, activity, pending, task ls, watch, message ls, schedule ls, show, runs, run and help, and the other reads."],
  ["talk", "Talk", "message send, reply, withdraw and discard; schedule add of a message schedule."],
  ["organise", "Organise", "name, describe and assign its own session, task new, and task rename and set on its own task; search index, search unindex and the On disk rescan."],
  ["drive", "Drive", "new, prompt, resume, stop and cancel; never prompt, cancel or stop on its own session; search resume; schedule add of a prompt or a spawn, edit, rename, delete, pause, resume, run now, cancel and ask-cancel (a command schedule: pause only)."],
];

function accessRow(level, label, says) {
  const on = ui.agentAccess[level];
  const choice = (value, text) => h("button", {class: on === value ? "on" : null, text,
    "aria-pressed": String(on === value), onclick: () => saveAccess(level, value)});
  return h("div", {class: "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, choice(true, "On"), choice(false, "Off")),
    h("span", {class: "says", text: (on ? "Agent sessions may run: " : "Refused for agent sessions: ") + says}));
}

async function saveAccess(level, value) {
  try {
    ui.agentAccess = (await rpc("settings.set", {agentAccess: {[level]: value}})).agentAccess;
  } catch (error) {
    ui.notice = `not saved: ${error.message}`;
  }
  render();
}

async function saveResumeInterrupted(value) {
  try {
    ui.resumeInterrupted = (await rpc("settings.set", {resumeInterrupted: value})).resumeInterrupted;
  } catch (error) {
    ui.notice = `not saved: ${error.message}`;
  }
  render();
}

async function saveUpdateCheck(value) {
  try {
    ui.updateCheck = (await rpc("settings.set", {updateCheck: value})).updateCheck;
  } catch (error) {
    ui.notice = `not saved: ${error.message}`;
  }
  render();
}

// Kept by the daemon: an agent message and a Drive prompt share it (#806).
function maxHopsRow(label) {
  const value = ui.maxHops;
  return h("div", {class: "set"},
    h("label", {class: "name", for: "max-hops", text: label}),
    h("span", {class: "grp"}, h("input", {id: "max-hops", class: "num", type: "number", min: 2, max: 100, step: 1, value,
      "aria-describedby": "max-hops-says", onchange: (e) => saveMaxHops(Number(e.target.value.trim()))})),
    h("span", {class: "says", id: "max-hops-says", text: `A turn the user starts has hop 0; a turn an agent starts has one more than the turn that sent it. At hop ${value} or more, an agent message or a Drive prompt is refused, so agents that answer each other stop until the user prompts. Applies at the next send.`}));
}

async function saveMaxHops(hops) {
  try {
    ui.maxHops = (await rpc("settings.set", {maxHops: hops})).maxHops;
    ui.notice = `agent hops limit ${ui.maxHops}`;
  } catch (error) {
    ui.notice = `hop limit not saved: ${error.message}`;
  }
  render();
}

async function saveJournalLimit(mb) {
  try {
    ui.journalLimitMb = (await rpc("settings.set", {journalLimitMb: mb})).journalLimitMb;
    ui.notice = ui.journalLimitMb ? `journal limit ${ui.journalLimitMb} MB per session` : "journals have no limit";
  } catch (error) {
    ui.notice = `journal limit not saved: ${error.message}`;
  }
  render();
}

// Kept by the daemon, not the bridge: the daemon reads it on every hook call.
function askToolRow(agent, tools, label) {
  const box = h("textarea", {class: "tools mono", rows: "2", spellcheck: "false",
    "aria-label": `${agent} tools that wait for you`});
  box.value = tools.join(", ");
  const ack = ui.ack?.id === `asks:${agent}` ? ui.ack : null;
  return h("div", {class: "set"},
    h("span", {class: "name", text: label}),
    h("span", {class: "grp"}, box,
      // Pressing the button would blur the box, and the render held while it had focus would
      // put the saved list back in it before the click reads it.
      h("button", {class: ack ? `ack-${ack.state}` : null, text: ack ? ack.label : "Save",
        disabled: ack?.state === "busy" || null, onpointerdown: keep, onclick: () => {
          const text = box.value;
          box.blur();
          saveAskTools(agent, text);
        }})),
    ack?.said ? h("span", {class: `says ack-said ack-${ack.state}`, role: "status", text: ack.said})
    : h("span", {class: "says", text: tools.length
      ? `hage stops these ${agent} tools and waits for your answer in this page or in the terminal`
        + " (hage pending, hage allow); every other tool runs at once. Names, separated by commas. Empty: ask about nothing."
      : `Empty: ${agent}'s own policy decides. Add tool names, separated by commas,`
        + " to stop them and answer in this page or in the terminal (hage pending, hage allow)."}));
}

// Only agents whose hook decides first have one: such an agent waits for hage until it ends.
function deadlineRow(agent, label) {
  const seconds = ui.askDeadline[agent];
  const id = `deadline-${agent}`;
  return h("div", {class: "set"},
    h("label", {class: "name", for: id, text: label}),
    h("span", {class: "grp"}, h("input", {id, class: "num", type: "number", min: 10, max: 3000, step: 1,
      value: seconds, "aria-describedby": `${id}-says`,
      onchange: (e) => saveDeadline(agent, e.target.value.trim())}), h("span", {text: "s"})),
    h("span", {class: "says", id: `${id}-says`, text: `An ask on a ${agent} that hage did not start ends`
      + ` Cancelled when nobody answers in ${seconds} s, and ${agent}'s own policy decides. ${agent} shows no dialog`
      + ` while hage waits. A ${agent} that hage started waits for your answer. 10 to 3000 s.`}));
}

async function saveDeadline(agent, text) {
  try {
    ui.askDeadline = (await rpc("settings.set", {askDeadline: {[agent]: Number(text)}})).askDeadline;
    ui.notice = `${agent} asks end after ${ui.askDeadline[agent]} s`;
  } catch (error) {
    ui.notice = `${agent} deadline not saved: ${error.message}`;
  }
  render();
}

// Save answers in its own button, as Focus in Herdr does.
function saveAskTools(agent, text) {
  const tools = text.split(/[\s,]+/).filter(Boolean);
  return acknowledge({sessionId: `asks:${agent}`}, "save", "Saving…", async () => {
    ui.askTools = (await rpc("settings.set", {askTools: {[agent]: tools}})).askTools;
    return ["Saved ✓", `${agent} asks about ${tools.length ? tools.join(", ") : "nothing"}`];
  });
}

let settingsPending = null;
let settingsLoaded = false;
function refreshAskTools() {
  if (settingsPending) return settingsPending;
  settingsPending = (async () => {
    try {
      const got = await rpc("settings.get");
      ({askTools: ui.askTools, askDeadline: ui.askDeadline, history: ui.history,
        journalLimitMb: ui.journalLimitMb, maxHops: ui.maxHops, resumeInterrupted: ui.resumeInterrupted, updateCheck: ui.updateCheck,
        assistantActing: ui.assistantActing, agentAccess: ui.agentAccess} = got);
      Ext.settingsValues(got.extensions);
      settingsLoaded = true;
    } catch { /* the poll reports it */ }
    finally { settingsPending = null; }
  })();
  return settingsPending;
}

// Applied at once, then saved; a refusal puts the old value back and says why.
async function chooseSetting(key, value) {
  const was = settings[key];
  if (was === value) return;
  settings[key] = value;
  if (key === "placement" || key === "layout") ui.ctxPos = null;
  if (key === "activityHalo" && value === "off") ui.halos.clear();
  if (key === "hover") ui.preview = null;
  render();
  if (key === "spawnForm") drawSpawn();
  if (key === "tempDirs") poll();
  try {
    await request("PUT", "/api/settings", {[key]: value});
  } catch (error) {
    if (settings[key] === value) settings[key] = was;
    ui.notice = `${key} not saved: ${error.message}`;
    if (key === "tempDirs") poll();
  }
  render();
}

// Another browser may have changed them while this tab was away.
async function refreshSettings() {
  try {
    const now = await request("GET", "/api/settings");
    if (now.placement !== settings.placement || now.layout !== settings.layout) ui.ctxPos = null;
    Object.assign(settings, now);
  } catch { /* the poll reports a dead bridge */ }
}

// ---------------------------------------------------------------- one session, in full

const PROSE = new Set(["description", "subject", "activity", "reported title", "first message", "quote"]);

// The one mark for a model's line, on the row and in the panel alike.
const INFERRED = "≈ ";
const INFERRED_NOTE = "inferred by a model from the conversation — it reports what was said, it does not check the work";

// Each line is a chain, and only the model's link carries the mark.
// Line: your Description, else Subject, else the agent's own title, else what the human typed first.
// State: Activity, else the agent's last words.
const oneLine = (t) => (t ? t.replace(/\s+/g, " ").trim() : null);
const lineOf = (x) => (x.description ? {text: oneLine(x.description), inf: false}
  : (inferredOf(x).subject || x.retained?.subject)
    ? {text: oneLine(inferredOf(x).subject || x.retained.subject), inf: true}
  : {text: oneLine(proseOf(x).title) || oneLine(x.retained?.agentTitle) || oneLine(proseOf(x).firstMessage), inf: false});
// An open ask is a fact from the ask store; the activity is a model's line and can lag by a minute.
const openAsk = (x) => (waiting(x) ? (fleet?.asks?.asks || []).find((a) => a.sessionId === x.sessionId) : null);
const hageAnswers = (a) => a.kinds.length && !a.handedBackAt;
const askDetail = (x, a) => (hageAnswers(a) ? a.title || a.name : `answer in ${x.agent}: ${a.title || a.name}`);
const waitLine = (x, a) => `waiting on you${hageAnswers(a) ? ": " : " — "}${askDetail(x, a)}`;
const saidOf = (x) => (openAsk(x) ? {text: waitLine(x, openAsk(x)), inf: false}
  : inferredOf(x).activity ? {text: oneLine(inferredOf(x).activity), inf: true}
  : {text: proseOf(x).quote ? `“${oneLine(proseOf(x).quote)}”` : null, inf: false});
// Card G's Full ≈ text setting: the Activity and the agent's last words are not cut here; the card wraps the last words to three lines.
function fullText() {
  try { return Ext.setting("session-node", "fullText") === true; } catch { return false; }
}
// Card G's slots. Now: the Activity, else the agent's last words. Needs: the open ask.
function cardNow(x) {
  const limit = settings.textLength ? +settings.textLength : null, act = inferredOf(x).activity, quote = proseOf(x).quote;
  return act ? {text: cutAt(INFERRED + oneLine(act), fullText() ? null : limit), from: "activity"}
    : quote ? {text: fullText() ? `“${oneLine(quote)}”` : cutAt(`“${oneLine(quote)}”`, limit ?? QUOTE_CAP), from: "quote"} : null;
}
// The title: the Session ask, else the first Request (both a model's), else the first message.
const cardAsk = (x) => (x.sessionAsk?.text ? {text: oneLine(x.sessionAsk.text), from: x.sessionAsk.from}
  : proseOf(x).firstMessage ? {text: oneLine(proseOf(x).firstMessage), from: "youWrote"} : null);
const cardNeeds = (x) => NeedsYou.cardNeeds(x, openAsk(x) || null);
// Needs you in Lanes: an open ask, or the Assistant's red loose end, with its kind and tier.
const laneNeed = (x) => {
  const n = NeedsYou.laneNeed(x);
  return n ? Object.freeze({...n}) : null;
};
// The trail: the end lines of the last finished turns (a model's), and whether a turn is open.
const cardTrail = (x) => (x.trail?.steps?.length ? Object.freeze({open: Boolean(x.trail.open),
  steps: Object.freeze(x.trail.steps.map((t) => Object.freeze({text: oneLine(t.text), at: t.at ?? null})))}) : null);
const cardNext = (x) => {
  const n = NeedsYou.cardNext(x);
  return n ? Object.freeze({...n, text: oneLine(n.text)}) : null;
};
// The agent's plan for + Plan progress; never one with no items.
const cardPlan = (x) => (x.plan?.total ? Object.freeze({done: x.plan.done, total: x.plan.total,
  current: x.plan.current ? oneLine(x.plan.current) : null, stale: Boolean(x.plan.stale)}) : null);
function cardPlus(x) {
  const own = x.ext?.["session-node"] || {}, frozen = (v) => (v ? Object.freeze({...v}) : null);
  return {pr: frozen(own.pr), files: frozen(own.files)};
}
const proseText = (p) => (p.text ? (p.inf ? INFERRED + p.text : p.text) : "");
const hint = (p, plain) => (p.inf ? `${p.text}\n\n${INFERRED_NOTE}` : plain || "");

// The model and effort a session shows (#579), with the agent's name: "claude · Opus 5.5 · high".
// A model reads as the name its agent's catalog gives it (#615), else as its short id.
const modelLabel = (x) => ModelPick.shownLabel(x.agent, ShownModel.of(x), inPane(x) || x.origin === "foreign", Catalogs.get(x.agent));
const modelName = (x) => ModelPick.name(Catalogs.get(x.agent), ShownModel.of(x).model);

function panelHead(x, interactive = true) {
  const st = stateOf(x), inf = inferredOf(x);
  const said = modelLabel(x);
  return h("div", {class: "ch"},
    interactive ? h("button", {class: "agpick", title: `${said} — ${liveReadOnly(x) ? "the model and effort" : "change the model and effort"}`, "aria-label": `model and effort: ${said}`,
      onclick: (e) => { e.stopPropagation(); openLivePick(rowNow(x), e); }}, agentIcon(x.agent, "glyphm")) : agentIcon(x.agent, "glyphm"),
    x.name ? h("span", {class: "chname", text: x.name, title: x.nameFixed
      ? "session name: an address of this session; fixed by the extension that created it"
      : "session name: an address of this session"}) : null,
    interactive && SessionNaming.renamable(x) ? h("button", {class: "act plain rename", text: x.name ? "rename" : "name",
      title: x.name ? "give it a new name, or clear it" : "give it a short name to address it by",
      onclick: (e) => { e.stopPropagation(); openNaming(rowNow(x)); }}) : null,
    x.description || inf.subject ? h("span", {class: "chn",
      text: x.description ? oneLine(x.description) : INFERRED + oneLine(inf.subject),
      title: x.description || `${inf.subject}\n\n${INFERRED_NOTE}`}) : null,
    h("span", {class: "mono", text: `[${x.sessionId}]`}),
    h("span", {class: "chs" + (st.mark === "sig" ? " sig" : ""), text: st.text}),
    h("span", {class: "chd", text: said}));
}

function facts(x, interactive) {
  const inf = inferredOf(x), pr = proseOf(x);
  const rows = [
    ["description", x.description],
    ["subject", inf.subject ? INFERRED + inf.subject : null],
    ["activity", inf.activity ? INFERRED + inf.activity : null],
    ["inferred from", inf.subject || inf.activity ? INFERRED_NOTE
      + (inf.activityAt ? ` · the activity reads the last 12 records, up to ${since(inf.activityAt)}` : "") : null],
    ["reported title", pr.title],
    ["first message", pr.firstMessage],
    ["quote", pr.quote ? `“${pr.quote}”` : null],
    ["quoted from", pr.quoteAt ? `${since(pr.quoteAt)} · ${new Date(pr.quoteAt * 1000).toLocaleString()} · the agent's own words` : null],
    ["state", x.livenessReason ? `${x.liveness} — ${x.livenessReason}` : x.liveness],
    ["last wrote", x.lastActivityAt ? `${since(x.lastActivityAt)} · ${new Date(x.lastActivityAt * 1000).toLocaleString()}` : "never"],
    ["task", TaskPanel.fact(x)],
    ["cwd", x.cwd],
    ["native id", x.agentSessionId],
    ["origin", x.origin === "foreign" ? "foreign — started outside hage" : x.origin],
    ["runs in", inPane(x) ? "a Herdr pane — its own terminal is the one writer; hage does not drive it" : null],
    ["second writer", x.secondWriter ? `process ${x.secondWriter} also runs this conversation. hage drives this session; do not resume it in a terminal` : null],
    ["gate", [x.gate?.coverage, x.gate?.note].filter(Boolean).join(" — ")],
    ["pid", x.pid ? String(x.pid) : null],
    ["grant", x.standingGrant ? "a standing grant is in force" : null],
    ["resumable", x.resumable ? "yes" : null],
    ["fidelity", x.fidelity ? "reduced fidelity: hage reads a lossy copy, not the full record" : null],
    ["terminal", terminalLine(x)],
  ];
  const fact = ([k, v]) => [
    h("dt", {text: k}), h("dd", {class: [PROSE.has(k) ? "prose" : k === "cwd" || k === "native id" ? "mono" : null,
      k === "subject" || k === "activity" ? k : null].filter(Boolean).join(" ") || null, text: v}),
  ];
  // The `activity` anchor is a fixed place in this order, so it holds with no activity row.
  const cut = rows.findIndex(([k]) => k === "activity") + 1;
  // Operations come first, so you can act without reading down; the facts follow.
  return [
    panelHead(x, interactive),
    interactive ? [askBlocks(x), paneNotes(x), lifeActions(x), Ext.panelSections(extForm(x), "actions")] : null,
    h("dl", {class: "facts"}, lineageFacts(x, interactive),
      rows.slice(0, cut).filter(([, v]) => v).map(fact),
      interactive ? Ext.panelSections(extForm(x), "activity") : null,
      rows.slice(cut).filter(([, v]) => v).map(fact), Ext.facts(extForm(x))),
  ];
}

function lifeActions(x) {
  const cap = agentCap(x.agent);
  return h("div", {class: "filing"},
    h("button", {class: "act", text: "Spawn from this…",
      title: cap?.fork ? "a new session spawned from this one; a fork by default"
        : cap?.seed ? `a new session spawned from this one; ${x.agent} cannot fork, so it is seeded with this one's context`
        : `a new session spawned from this one; ${x.agent} cannot fork, so it starts blank`,
      onclick: (e) => { e.stopPropagation(); openSpawn({kind: "session", parentId: x.sessionId}, e); }}),
    h("button", {class: "act stop closer", text: `${closeWord(x)}…`,
      title: inPane(x) ? "forget it: it leaves hage; its agent keeps running in its Herdr pane"
        : "stop it if hage drives it, then forget it: it leaves hage; the agent's files stay",
      onclick: (e) => { e.stopPropagation(); openClose(rowNow(x)); }}));
}

// What a session in a Herdr pane can and cannot do from this page, for its agent.
function paneNotes(x) {
  if (!inPane(x)) return null;
  return h("div", {class: "panenotes"},
    h("b", {text: "Runs in a Herdr pane"}),
    x.terminal?.waiting ? h("div", {class: "askwarn", text: "Waiting in the pane: answer its dialog there (trust this folder?)."})
      : paneStarting(x) ? h("div", {class: "hint", text: "Starting in the pane. Answer any dialog there."})
      : paneFailed(x) ? h("div", {class: "hint", text: "The agent did not start in this pane: see State. Forget it, or start a new session."}) : null,
    unsentPrompt(x),
    h("ul", {},
      h("li", {text: "Prompt and interrupt it in its pane while it runs there: hage does not drive it."}),
      agentForm(x.agent)?.paneAsks ? h("li", {text: agentForm(x.agent).paneAsks}) : null,
      h("li", {text: "Forget leaves the agent running in its pane; stop it there."})));
}

function lineageFacts(x, interactive) {
  const p = parentOf(x), ks = kidsOf(x);
  const link = (r) => interactive
    ? h("button", {class: "link", title: "open it", onclick: (e) => { e.stopPropagation(); pick(r.sessionId); }},
      h("span", {class: "mono", text: short(r)}), " ", lineOf(r).text || shortCwd(r.cwd),
      ui.pulled.has(r.sessionId) ? ` (${pulledWhy(r)})` : "")
    : h("span", {}, h("span", {class: "mono", text: short(r)}), " ", lineOf(r).text || shortCwd(r.cwd));
  return [
    p ? [h("dt", {text: "spawned from"}), h("dd", {}, link(p))] : null,
    x.parentId ? [h("dt", {text: "start"}), h("dd", {text: x.forked ? "a fork: it began with its parent's conversation"
      : x.seeded ? "seeded: its first prompt carried its parent's context as text"
      : "blank: it began with no conversation"})] : null,
    ks.length ? [h("dt", {text: "spawned"}), h("dd", {class: "kids"}, ks.map((k) => h("div", {},
      link(k), ` · ${startOf(k)} · ${stateOf(k).text}`)))] : null,
  ];
}

// ---------------------------------------------------------------- reaching a terminal

function terminalLine(x) {
  const t = x.terminal;
  if (!t) return null;
  if (t.pane) return `in Herdr pane ${t.pane}${t.waiting ? ", waiting at a dialog" : ""}`;
  if (t.tty) return `running on ${t.tty} — outside Herdr, so hage can only name it`;
  if (x.liveness === "alive") return "running, on no terminal hage can name";
  return t.resume ? "no process — reopen the conversation in a new CLI below" : "no process";
}

// A button carries its own answer: the page-wide notice sits far above the panel.
function ackButton(x, action, label, cls, title, run) {
  const ack = ui.ack?.id === x.sessionId ? ui.ack : null;
  return h("button", {
    class: `act ${cls}${ack?.action === action ? ` ack-${ack.state}` : ""}`,
    text: ack?.action === action ? ack.label : label, title,
    disabled: ack?.state === "busy" || null,
    onclick: () => run()});
}

function ackSaid(x, actions) {
  const ack = ui.ack?.id === x.sessionId ? ui.ack : null;
  return ack?.said && actions.includes(ack.action)
    ? h("span", {class: `ack-said ack-${ack.state}`, role: "status", text: ack.said}) : null;
}

async function focusPane(x) {
  const {pane, raised, viewMoves, herdrVersion} = await post("/api/focus", {sessionId: x.sessionId});
  if (!viewMoves) {
    return ["Herdr too old", `Herdr ${herdrVersion} does not move your view to a pane (fixed in 0.9.1): `
      + `upgrade Herdr, or go to pane ${pane} yourself`, "warn"];
  }
  return ["Focused ✓", raised ? `Herdr is on pane ${pane}, and its window is in front`
    : `Herdr is on pane ${pane}, but hage could not bring its window forward — only an iTerm window can be raised`];
}

function focusButton(x, action) {
  return ackButton(x, action, "Focus in Herdr", "", `make Herdr jump to pane ${x.terminal.pane} and bring its window forward`,
    () => acknowledge(rowNow(x), action, "Focusing…", () => focusPane(rowNow(x)))
      .then((ack) => { if (ack.state === "done") setTimeout(() => dismiss(x.sessionId), 1200); }));
}

// An ask only the agent's own dialog can settle: the way to that terminal sits in the ask.
function askReach(x) {
  if (x.terminal?.pane) return h("div", {class: "filing reach askreach"}, focusButton(x, "askfocus"), ackSaid(x, ["askfocus"]));
  const where = terminalLine(x);
  return where ? h("div", {class: "askwhere", text: `${x.agent}'s terminal: ${where}`}) : null;
}

async function acknowledge(x, action, busy, run) {
  const ack = {id: x.sessionId, action, state: "busy", label: busy, said: null};
  ui.ack = ack;
  render();
  try {
    [ack.label, ack.said, ack.state = "done"] = await run();
  } catch (error) {
    Object.assign(ack, {state: "failed", label: "Failed", said: error.message});
  }
  render();
  setTimeout(() => { if (ui.ack === ack) { ui.ack = null; render(); } }, 4000);
  return ack;
}

// The browser can leave the clipboard promise pending forever when it wants a gesture.
async function copy(text) {
  const stalled = new Promise((_, no) => setTimeout(() => no(new Error("stalled")), 2000));
  try {
    await Promise.race([navigator.clipboard.writeText(text), stalled]);
  } catch {
    throw new Error("the browser did not copy it — click the command to select it, then press ⌘C");
  }
}

// The bridge gave up on a pane's first prompt; the human types it in the pane.
function unsentPrompt(x) {
  const u = x.unsentPrompt;
  if (!u) return null;
  return h("div", {class: "unsent"},
    h("div", {class: "askwarn", text: `The first prompt was not sent${u.reason ? `: ${u.reason}` : ""}. Type it in the pane.`}),
    h("pre", {class: "verbatim", text: u.text}),
    h("div", {class: "filing"},
      h("button", {class: "act", text: "Copy", onclick: async (e) => {
        e.stopPropagation();
        try { await copy(rowNow(x).unsentPrompt?.text ?? ""); ui.notice = "the first prompt is on the clipboard"; }
        catch (error) { ui.notice = error.message; }
        render();
      }}),
      h("button", {class: "act", text: "Dismiss", title: "remove this note; the prompt is gone",
        onclick: (e) => { e.stopPropagation(); act("session.dismissUnsentPrompt", {sessionId: x.sessionId}); }})));
}

async function act(method, params, said) {
  try {
    const result = await rpc(method, params);
    ui.notice = said || null;
    return result;
  } catch (error) {
    ui.notice = `${method} refused: ${error.message}`;
    return null;
  } finally {
    await poll();
  }
}

// ---------------------------------------------------------------- answering an ask

// Keyed on kind, never on the option's id or label: an agent can write its allow_always label per ask.
const ASK_KINDS = [["allow_once", "Allow once", "fill"], ["allow_always", "Allow always", ""],
  ["reject_once", "Deny", "stop"], ["reject_always", "Deny always", "stop"]];
const SENT = {allow_once: "Allowed once", allow_always: "Allowed always", reject_once: "Denied",
  reject_always: "Denied always", answer: "Answered"};
const REFUSED = {
  [-32005]: "Already ended",
  [-32003]: "The agent stopped listening — answer it in the agent's own terminal",
  [-32007]: "Grant too wide",
};
const SAID_MS = 8000;
const details = new Map();    // askId → ask.show, or {error}; an ask's payload never changes
const answering = new Map();  // askId → {sessionId, title, state, said}
const drafts = new Map();     // askId → {question text → {picked, text}}
const feedbacks = new Map();  // askId → text sent with a deny
const steps = new Map();      // askId → the step a many-question form shows

const asksOf = (x) => (fleet.asks.asks || []).filter((a) => a.sessionId === x.sessionId)
  .sort((a, b) => a.createdAt - b.createdAt);
const stillPending = (askId) => (fleet.asks.asks || []).some((a) => a.askId === askId);

async function loadDetail(askId) {
  details.set(askId, null);
  try {
    details.set(askId, await rpc("ask.show", {askId}));
  } catch (error) {
    details.set(askId, {error: error.message});
  }
  render();
}

function askBlocks(x) {
  const asks = asksOf(x);
  const ended = [...answering].filter(([id, st]) => st.sessionId === x.sessionId && !stillPending(id));
  if (!asks.length && !ended.length) return null;
  return h("div", {class: "asks"},
    asks.map((a) => askBlock(x, a)),
    ended.map(([, st]) => h("div", {class: `asksaid ack-${st.state}`, role: "status", text: `${st.title}: ${st.said}`})));
}

function askBlock(x, a) {
  if (!details.has(a.askId)) loadDetail(a.askId);
  const d = details.get(a.askId);
  const st = answering.get(a.askId);
  return h("div", {class: "ask", dataset: {ask: a.askId}},
    h("div", {class: "askhead"},
      h("b", {text: "waiting on you"}),
      h("span", {class: "mono", text: a.name || a.kind || "?"}),
      h("span", {text: `asked ${since(a.createdAt)}`}),
      a.deadlineAt ? h("span", {class: "deadline", text: `${Math.max(0, Math.ceil(a.deadlineAt - now()))} s left,`
        + ` then ${x.agent}'s own policy decides`}) : null),
    // Without its observing hooks, an answer given at the agent's own dialog leaves the ask pending.
    ownTerminal(x) && fleet.list.hooks?.[x.agent]?.partial ? h("div", {class: "askwarn",
      text: "hage cannot see an answer given at the agent's own dialog."}) : null,
    a.subagent ? h("div", {class: "asksub", text: subagentLine(a.subagent)}) : null,
    a.askRule && !a.handedBackAt ? h("div", {class: "askwarn", text: `The rule ${a.askRule.rule} in ${a.askRule.file} makes`
      + ` ${x.agent} ask at its own dialog: allow it there. This page can only deny it.`}) : null,
    a.askRule && !a.handedBackAt ? askReach(x) : null,
    a.agentPolicy && !a.handedBackAt ? h("div", {class: "askwarn", text: policyLine(x, a.agentPolicy)}) : null,
    !d ? h("div", {class: "nowords", text: "Reading the ask…"})
      : d.error ? h("div", {class: "askwarn", text: d.error})
      : askBody(x, a, d, st),
    st ? h("div", {class: `asksaid ack-${st.state}`, role: "status", text: st.said}) : null);
}

// A stepped Question puts its form before the verbatim input, which repeats the questions.
function askBody(x, a, d, st) {
  const {title, input} = payload(d);
  if (a.handedBackAt) return [title, input, h("div", {class: "askwarn",
    text: a.agentPolicy ? `Left to ${x.agent}'s policy — if ${x.agent} asks, answer at its own dialog in its terminal.`
      : `Handed back — answer at ${x.agent}'s own dialog in its terminal. hage cannot answer it.`}), askReach(x)];
  const answers = [answerRow(x, a, d, st), handBackRow(x, a, st)];
  const questions = d.options.find((o) => o.kind === "answer")?.questions || [];
  return AskSteps.stepped(questions) ? [title, answers, input] : [title, input, answers];
}

function policyLine(x, p) {
  const said = `${x.agent}'s policy ${p.policy || "(unknown)"} (${p.source})`;
  if (p.gate !== "gating") return `${said} is not known, so an allow from here may not run the call.`
    + ` Deny it, or let ${x.agent} decide.`;
  return ownTerminal(x) ? `${said} decides an allow at ${x.agent}'s own dialog. This page can only deny it.`
    : `${said} blocks the call in headless mode. This page can only deny it.`;
}

function subagentLine(sub) {
  const name = sub.description || sub.type || sub.id || "unknown";
  return `asked by subagent: ${name}` + (sub.background ? " (background)" : "");
}

// Verbatim and whole: the payload is what you authorise, so it is never cut or paraphrased.
function payload(d) {
  const call = d.toolCall || {};
  const raw = call.rawInput || {};
  const plan = typeof raw.plan === "string" ? raw.plan : null;
  const other = Object.fromEntries(Object.entries(raw).filter(([k]) => k !== "command" && !(k === "plan" && plan !== null)));
  return {title: call.title && call.title !== raw.command ? h("div", {class: "asktitle", text: call.title}) : null, input: [
    raw.command ? [h("div", {class: "plabel", text: "command, verbatim"}),
      h("pre", {class: "verbatim mono", text: raw.command})] : null,
    plan !== null ? [h("div", {class: "plabel", text: "plan, verbatim"}),
      h("pre", {class: "verbatim mono", text: plan})] : null,
    (call.content || []).filter((c) => c.type === "diff").map((c) => [
      h("div", {class: "plabel", text: `diff ${c.path || ""}`}),
      c.oldText ? h("pre", {class: "verbatim mono old", text: c.oldText}) : null,
      h("pre", {class: "verbatim mono new", text: c.newText || ""})]),
    Object.keys(other).length ? [h("div", {class: "plabel", text: raw.command || plan !== null ? "the other input" : "input, verbatim"}),
      h("pre", {class: "verbatim mono", text: JSON.stringify(other, null, 2)})] : null,
  ]};
}

// A button's pointerdown would blur a box being typed in, and the render that blur lets
// through would replace the button before its click lands.
const keep = (e) => e.preventDefault();

function answerRow(x, a, d, st) {
  if (!d.options.length) return [h("div", {class: "askwarn",
    text: `${x.agent} waits at its own dialog. Answer it in ${x.agent}'s terminal; hage cannot answer it.`}),
    a.askRule ? null : askReach(x)];
  const offered = new Map(d.options.map((o) => [o.kind, o]));
  const busy = st?.state === "busy" || null;
  if (offered.has("answer")) return questionForm(x, a, offered, busy);
  const known = ASK_KINDS.filter(([k]) => offered.has(k));
  const extra = d.options.filter((o) => !ASK_KINDS.some(([k]) => k === o.kind));
  const labelled = known.some(([k]) => offered.get(k).label);
  return [h("div", {class: "filing answers"},
    known.map(([kind, label, cls]) => h("button", {class: `act ${cls}`, text: offered.get(kind).label || label,
      title: offered.get(kind).name, disabled: busy, onpointerdown: keep,
      onclick: () => answer(x, a, kind, null, feedbackFor(a, offered.get(kind)))})),
    extra.map((o) => h("button", {class: "act", text: o.name || o.kind, disabled: busy,
      onpointerdown: keep, onclick: () => answer(x, a, o.kind)})),
    offered.has("allow_always") && !labelled ? h("div", {class: "plabel always", text: offered.get("allow_always").name}) : null),
    feedbackBox(a, d.options)];
}

// The agent reads this text with a deny, as its own dialog's "what to change" text.
function feedbackBox(a, options) {
  const takes = options.find((o) => o.takesFeedback);
  if (!takes) return null;
  const box = h("input", {type: "text", class: "qtext", placeholder: `with "${takes.label || takes.name}": tell the agent what to change (optional)`,
    "aria-label": "text the agent reads with the deny", oninput: (e) => feedbacks.set(a.askId, e.target.value)});
  box.value = feedbacks.get(a.askId) || "";
  return box;
}

const feedbackFor = (a, option) => (option.takesFeedback && (feedbacks.get(a.askId) || "").trim()) || null;

function questionForm(x, a, offered, busy) {
  const questions = offered.get("answer").questions || [];
  if (!drafts.has(a.askId)) drafts.set(a.askId, {});
  const draft = drafts.get(a.askId);
  const slot = (q) => (draft[q.question] ||= {picked: [], text: ""});
  const edited = () => { if (answering.get(a.askId)?.state === "failed") answering.delete(a.askId); };
  const value = (q) => [...slot(q).picked, slot(q).text.trim()].filter(Boolean).join(", ");
  const send = () => {
    const blank = questions.filter((q) => !value(q));
    if (blank.length) {
      answering.set(a.askId, {sessionId: x.sessionId, title: a.name, state: "failed",
        said: `Not sent: answer every question (${blank.length} empty). A part answer would reach the agent as yours.`});
      render();
      return;
    }
    answer(x, a, "answer", Object.fromEntries(questions.map((q) => [q.question, value(q)])));
  };
  const fieldset = (q, i) => {
    const sl = slot(q);
    const choose = (c, on) => {
      sl.picked = q.multiSelect ? (on ? [...sl.picked, c] : sl.picked.filter((p) => p !== c)) : [c];
      edited();
    };
    const text = h("input", {type: "text", class: "qtext", placeholder: "or in your own words",
      "aria-label": `answer ${i + 1} in your own words`, oninput: (e) => { sl.text = e.target.value; edited(); }});
    text.value = sl.text;
    return h("fieldset", {class: "q"},
      h("legend", {text: `${i + 1}. ${q.question}${q.multiSelect ? "  (one or more)" : ""}`}),
      (q.choices || []).map((c) => h("label", {class: "choice"},
        h("input", {type: q.multiSelect ? "checkbox" : "radio", name: `${a.askId}-${i}`,
          checked: sl.picked.includes(c), onchange: (e) => { choose(c, e.target.checked); e.target.blur(); }}),
        c)),
      text);
  };
  const decline = () => offered.has("reject_once") ? h("button", {class: "act stop", text: "Decline", title: offered.get("reject_once").name,
    disabled: busy, onpointerdown: keep,
    onclick: () => answer(x, a, "reject_once", null, feedbackFor(a, offered.get("reject_once")))}) : null;
  if (AskSteps.stepped(questions)) return questionSteps(a, questions, value, fieldset, send, decline, busy, offered);
  return h("div", {class: "qform"},
    questions.map(fieldset),
    h("div", {class: "filing answers"},
      h("button", {class: "act fill", text: "Send answers", disabled: busy, onpointerdown: keep, onclick: send}),
      decline()),
    feedbackBox(a, [...offered.values()]));
}

// Many questions: one at a time, then Review, the one step that sends. Answers stay in `drafts`.
function questionSteps(a, questions, value, fieldset, send, decline, busy, offered) {
  const v = AskSteps.view(questions, value, steps.get(a.askId));
  // An own-words box keeps its focus through the button's pointerdown, and focus holds back render.
  const go = (step) => { steps.set(a.askId, AskSteps.clamp(step, v.n)); document.activeElement?.blur(); render(); };
  const goTo = (e) => go(Number(e.currentTarget.dataset.step));
  const bar = h("div", {class: "qsteps", role: "tablist", "aria-label": "questions"},
    v.segments.map((sg) => h("button", {class: ["qseg", sg.done && "done", sg.here && "here"].filter(Boolean).join(" "),
      role: "tab", "aria-selected": sg.here ? "true" : "false", title: sg.title, "aria-label": sg.title,
      dataset: {step: sg.step}, onpointerdown: keep, onclick: goTo})));
  const back = h("button", {class: "act plain", text: "‹ Back", disabled: v.back === null || null,
    dataset: {step: v.back}, onpointerdown: keep, onclick: goTo});
  const body = v.review
    ? [h("div", {class: "qstepof", text: `Review · ${v.n - v.blank} of ${v.n} answered`}),
      h("div", {class: "qreview"}, v.rows.map((r) => h("div", {class: "qrow"},
        h("div", {class: "qq", text: r.question}),
        h("div", {class: r.answer ? "qa" : "qa none", text: r.answer || "no answer"}),
        h("button", {class: "qchange", text: "Change", "aria-label": `change ${r.question}`,
          dataset: {step: r.step}, onpointerdown: keep, onclick: goTo})))),
      h("div", {class: "filing answers"}, back, h("span", {class: "qspace"}), decline(),
        h("button", {class: "act fill", text: "Send answers", disabled: busy || !v.canSend || null,
          title: v.canSend ? null : `answer every question first (${v.blank} empty)`, onpointerdown: keep, onclick: send}))]
    : [h("div", {class: "qstepof", text: `Question ${v.at + 1} of ${v.n}`}),
      fieldset(questions[v.at], v.at),
      h("div", {class: "filing answers"}, back, h("span", {class: "qspace"}), decline(),
        h("button", {class: "act fill", text: v.nextLabel, dataset: {step: v.next}, onpointerdown: keep, onclick: goTo}))];
  return h("div", {class: "qform stepped"}, bar, body, feedbackBox(a, [...offered.values()]));
}

// The click carries the askId it was drawn for, so a newer ask can never take this answer.
async function answer(x, a, kind, answers, feedback) {
  // A box keeping focus would hold back every render, and the answer's result with it.
  document.activeElement?.blur();
  const st = {sessionId: x.sessionId, title: a.name || a.kind, state: "busy", said: "Sending…"};
  answering.set(a.askId, st);
  if (!stillPending(a.askId)) {
    Object.assign(st, {state: "failed", said: "Not sent: this ask is no longer pending. The page is redrawn."});
  } else {
    render();
    try {
      await rpc("ask.answer", {askId: a.askId, kind, ...(answers ? {answers} : {}), ...(feedback ? {feedback} : {})});
      Object.assign(st, {state: "done", said: `${SENT[kind] || kind} ✓ — sent to the agent`});
      drafts.delete(a.askId);
      feedbacks.delete(a.askId);
      steps.delete(a.askId);
    } catch (error) {
      Object.assign(st, {state: "failed", said: refusal(error)});
    }
  }
  // The panel may close under it: an answered session in a temp dir drops out of the list.
  ui.notice = `${st.title}: ${st.said}`;
  await poll();
  setTimeout(() => { if (answering.get(a.askId) === st) { answering.delete(a.askId); render(); } }, SAID_MS);
}

// A held subagent ask (its agent shows no dialog of its own until hage lets go), or an
// ask under an agent policy hage cannot read (hage lets go, and the policy decides).
function handBackRow(x, a, st) {
  if (!a.canHandBack) return null;
  const pane = x.terminal?.pane;
  if (a.agentPolicy) return h("div", {class: "filing answers"},
    h("button", {class: "act", text: `Let ${x.agent} decide`, disabled: st?.state === "busy" || null,
      title: `hage gives no decision, and ${x.agent}'s own policy decides (it may run the call, or ask at its dialog)`,
      onpointerdown: keep, onclick: () => handBack(x, a)}));
  return [h("div", {class: "filing answers"},
    h("button", {class: "act", text: "Answer in terminal", disabled: st?.state === "busy" || null,
      title: `hage lets go, and ${x.agent} shows this ask at its own dialog`
        + (pane ? `; Herdr then jumps to pane ${pane}` : ""), onpointerdown: keep,
      onclick: () => handBack(x, a)})),
    pane ? null : askReach(x)];
}

async function handBack(draw, a) {
  const x = rowNow(draw);
  document.activeElement?.blur();
  const st = {sessionId: x.sessionId, title: a.name || a.kind, state: "busy", said: "Handing back…"};
  answering.set(a.askId, st);
  render();
  try {
    await rpc("ask.handBack", {askId: a.askId});
    Object.assign(st, {state: "done", said: a.agentPolicy ? `Left to ${x.agent}'s policy ✓`
      : `Handed back ✓ — answer it at ${x.agent}'s own dialog`});
  } catch (error) {
    Object.assign(st, {state: "failed", said: refusal(error)});
  }
  if (st.state === "done" && x.terminal?.pane) {
    try {
      st.said += `. ${(await focusPane(x))[1]}`;
    } catch (error) {
      st.said += `. Herdr did not focus pane ${x.terminal.pane}: ${error.message}`;
    }
  }
  ui.notice = `${st.title}: ${st.said}`;
  await poll();
  setTimeout(() => { if (answering.get(a.askId) === st) { answering.delete(a.askId); render(); } }, SAID_MS);
}

function refusal(error) {
  if (error.kind === "bridge-gone" || error.kind === "daemon-unreachable" || error.kind === "daemon-stopped") {
    return `Not sent: ${error.message}. The ask is still pending.`;
  }
  const name = REFUSED[error.code];
  return name ? `${name}: ${error.message}` : `Refused: ${error.message}`;
}

// ---------------------------------------------------------------- the context panel

function pick(id, e) {
  const was = ui.picked;
  ui.picked = ui.picked === id ? null : id;
  ui.preview = null;
  taskView = null;
  // A floating panel opens near the click once, then stays wherever it is left.
  if (panelPlace() === "floating" && ui.picked && !was && e) {
    ui.ctxPos = {x: e.clientX + 18, y: e.clientY - 40};
  }
  render();
  if (ui.picked && fleet?.windowed) poll();  // the panel's session may lie outside the window
}

function unpick() {
  if (!ui.picked && !taskView) return;
  ui.picked = null;
  taskView = null;
  render();
}

// Closes the panel only if it still shows this session.
function dismiss(id) {
  if (ui.picked !== id && ui.preview !== id) return;
  ui.picked = ui.preview = null;
  if (ui.ack?.id === id) ui.ack = null;
  render();
}

// The session row as the page holds it when a handler runs, not as the draw that made its button.
const rowAt = (id) => fleet?.list.sessions.find((r) => r.sessionId === id) || null;
const rowNow = (x) => rowAt(x.sessionId) || x;
// A panel part a redraw brings up in place: not a control, a link or an extension mount. Nor a
// resize grip: its pointerdown listener would stay on the part and capture the part's presses.
const panelPart = (el) => el.nodeType === 1 && !el.classList.contains("xmount")
  && !el.classList.contains("conv-grip") && !el.matches("button, input, select, textarea, a, label");

// The bar's words. A floating panel's move hint hides at 900 px or less (style.css): a bottom sheet cannot be moved.
function barWhere(label, place) {
  const sep = label ? " · " : "";
  if (place === "floating") return h("span", {class: "where"}, label, h("span", {class: "move-hint", text: `${sep}drag here to move`}));
  if (place === "sheet") return h("span", {class: "where", text: `${label}${sep}drag the bar up or down`});
  return h("span", {class: "where", text: label});
}

function panelBody(x, inline) {
  const place = inline ? "inline" : panelPlace();
  const bar = h("div", {class: "bar"},
    barWhere("", place),
    inline ? null : h("button", {class: "act plain locate", text: "locate", title: "scroll the session into view",
      onclick: () => locate()}),
    h("button", {class: "act plain x", text: "×", "aria-label": "close", title: "close (Esc)", onclick: unpick}));
  if (place === "floating") bar.addEventListener("pointerdown", dragCtx);
  if (place === "sheet") bar.addEventListener("pointerdown", Sheet.grab);
  // An extension tab shows the header and the asks, then only its own body: no section anchors.
  const tab = currentPanelTab(x.sessionId);
  if (tab !== "activity" && tab !== "conversation") {
    return [bar, h("div", {class: "cbody"}, panelHead(x), askBlocks(x),
      h("div", {class: "xpaneltab", dataset: {tab}}, Ext.panelTabBody(extForm(x), tab)))];
  }
  return [bar, h("div", {class: "cbody"}, facts(x, true), Ext.panelSections(extForm(x), "end"))];
}

// Opens a session's panel; with `tab`, at that tab. A tab that is not shown gives Activity.
function openPanel(id, e, tab) {
  if (tab !== undefined) showTab(id, tab);
  if (ui.picked !== id) pick(id, e);
  else if (tab !== undefined) render();
}

// A view's place for the panel of the picked session (the Ledger: a row under it), when anchored.
function panelHere(el) {
  const x = ui.picked && extRow(ui.picked);
  if (!x || panelPlace() !== "anchored") return false;
  const parts = panelBody(x, true);
  const wrap = el.querySelector(":scope > .ctx-inline");
  if (wrap?.dataset.key === x.sessionId) Keep.refresh(wrap, parts, panelPart);
  else el.append(h("div", {class: "ctx ctx-inline", role: "region", "aria-label": "selected session", dataset: {key: x.sessionId}}, parts));
  return true;
}

// The panel is redrawn on every poll; each part you scrolled stays where it was.
// A task in it keeps its form until TaskPanel.stale says otherwise.
function drawCtx(byId) {
  const el = document.getElementById("ctx");
  const shown = ui.preview || ui.picked;
  const key = taskView ? TaskPanel.key(taskView) : shown;
  const place = taskView ? taskPlace() : panelPlace();
  const x = !taskView && shown && byId.get(shown);
  const inline = document.querySelector("#root .ctx-inline");
  const before = el.hidden ? null : el.dataset.key;
  let ghost = null;
  if (!(x || taskView) || inline || place === "inline") {
    if (before) ghost = el.cloneNode(true);
    el.hidden = true;
    el.replaceChildren();
    delete el.dataset.key;
    delete el.dataset.place;
  } else {
    const kept = el.dataset.key === key ? ScrollKeep.take(el) : null;
    const want = {key, place, dirty: taskView?.dirty};
    if (!taskView || TaskPanel.stale(el.dataset, want)) {
      const parts = (taskView ? taskPanelBody(place) : panelBody(x, false)).flat(Infinity).filter(Boolean);
      // A redraw of the same session in the same place keeps its parts.
      if (!taskView && el.dataset.key === key && el.dataset.place === place) Keep.refresh(el, parts, panelPart);
      else el.replaceChildren(...parts);
      ScrollKeep.give(el, kept);
      if (taskView) taskView.dirty = false;
    }
    el.className = `ctx ctx-${place}`;
    el.style.cssText = "";
    el.hidden = false;
    Object.assign(el.dataset, {key, place});
    placeCtx();
  }
  document.body.classList.toggle("ctx-open", !el.hidden);
  document.body.classList.toggle("docked", !el.hidden && place === "docked");
  if (!Sheet.drawn(el, before, ghost, place === "sheet")) PanelMotion.drawn(el, before, ghost);
  PanelMotion.inline(inline, inline && key);
  Ext.sweep();
}

function pickedNode() {
  if (taskView) return taskAnchor();
  const key = CSS.escape(ui.preview || ui.picked || "");
  const node = document.querySelector(`#root g.leafg[data-key="${key}"] rect.plate`)
    || document.querySelector(`#root .xview [data-session="${key}"]`);
  return node && !node.closest("details:not([open])") ? node : null;
}

function locate() {
  const node = pickedNode();
  if (!node) {
    ui.notice = taskView ? "the task is not shown — choose a wider Show"
      : "the selected session is not shown — open its group, or choose a wider Show";
    render();
    return;
  }
  const field = node.closest(".scroller");
  if (!field) { node.scrollIntoView({block: "nearest"}); return; }
  // Scrolling the plate itself into view would scroll the field by "nearest", not to the centre.
  const r = node.getBoundingClientRect(), v = field.getBoundingClientRect();
  field.scrollBy(r.left + r.width / 2 - (v.left + v.width / 2), r.top + r.height / 2 - (v.top + v.height / 2));
  field.scrollIntoView({block: "nearest"});
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const narrow = () => matchMedia("(max-width: 900px)").matches;

function placeCtx() {
  const el = document.getElementById("ctx");
  if (el.hidden || narrow()) return;
  const w = el.offsetWidth, ht = el.offsetHeight;
  const at = (left, top) => { el.style.left = left + "px"; el.style.top = top + "px"; };
  if (panelPlace() === "floating") {
    const p = ui.ctxPos || {x: pageRight() - w - 24, y: 80};
    ui.ctxPos = {x: clamp(p.x, 8, pageRight() - w - 8), y: clamp(p.y, 8, Math.max(8, innerHeight - ht - 8))};
    at(ui.ctxPos.x, ui.ctxPos.y);
    return;
  }
  if (panelPlace() !== "anchored") return;
  const node = pickedNode();
  const r = node?.getBoundingClientRect();
  const field = node?.closest(".scroller");
  const v = field ? field.getBoundingClientRect() : {top: 0, bottom: innerHeight, left: 0, right: pageRight()};
  // A new task has no node yet: it shows where a panel without one does, with no pointer.
  const fresh = TaskPanel.isNew(taskView);
  const gone = !fresh && (!r || r.bottom < v.top || r.top > v.bottom || r.right < v.left || r.left > v.right);
  el.classList.toggle("detached", gone);
  const what = taskView ? "task · " : "";
  const where = el.querySelector(".bar .where");
  where.textContent = !gone ? what.slice(0, -3) : r ? `${what}out of view — locate brings it back` : `${what}not drawn in this view`;
  where.classList.toggle("gone", gone);
  if (!r) {
    el.dataset.side = "none";
    at(Math.max(8, pageRight() - w - 24), clamp(80, 8, Math.max(8, innerHeight - ht - 8)));
    return;
  }
  let side = "right", left = r.right + 14;
  if (left + w > pageRight() - 8) { side = "left"; left = r.left - w - 14; }
  if (left < 8) { side = "below"; left = clamp(r.left, 8, pageRight() - w - 8); }
  const top = clamp(side === "below" ? r.bottom + 12 : r.top + r.height / 2 - 34, 8, Math.max(8, innerHeight - ht - 8));
  el.dataset.side = side;
  at(left, top);
  el.style.setProperty("--arrow-y", clamp(r.top + r.height / 2 - top, 14, ht - 14) + "px");
  el.style.setProperty("--arrow-x", clamp(r.left + r.width / 2 - left, 14, w - 14) + "px");
}

let placing = false;
function placeSoon() {
  if (placing) return;
  placing = true;
  requestAnimationFrame(() => { placing = false; placeCtx(); });
}
addEventListener("scroll", placeSoon, true);
// The toolbar shows a soft edge only while the page runs under it.
addEventListener("scroll", () => document.body.classList.toggle("scrolled", scrollY > 4), {passive: true});
addEventListener("resize", placeSoon);

function dragCtx(e) {
  if (e.target.closest("button")) return;
  const el = document.getElementById("ctx");
  const from = [e.clientX, e.clientY], start = {...ui.ctxPos};
  const move = (m) => {
    ui.ctxPos = {x: start.x + m.clientX - from[0], y: start.y + m.clientY - from[1]};
    placeCtx();
  };
  const up = () => {
    removeEventListener("pointermove", move);
    removeEventListener("pointerup", up);
    el.classList.remove("moving");
  };
  el.classList.add("moving");
  addEventListener("pointermove", move);
  addEventListener("pointerup", up);
  e.preventDefault();
}

// Anchored, floating and the sheet close on a click into empty space; docked stays until × or Esc.
// Pointer capture retargets the click after a plate's pointerup to the whole field, which
// would read as empty space.
let swallowClick = false;
document.addEventListener("pointerdown", () => { swallowClick = false; }, true);
document.addEventListener("click", (e) => {
  if (swallowClick) { swallowClick = false; return; }
  if ((!ui.picked && !taskView) || panelPlace() === "docked") return;
  if (!e.target.closest("#root")) return;
  if (e.target.closest("tr, g.drag, .ctx, button, select, input, textarea, summary, label, a")) return;
  unpick();
});

// ---------------------------------------------------------------- what a view holds

// The task order you dragged, first; a task you never placed keeps its default spot after them.
function keepTaskOrder(keys) {
  ui.taskOrder = [...keys, ...ui.taskOrder.filter((k) => !keys.includes(k))];
  saved.set("taskOrder", JSON.stringify(ui.taskOrder));
}

// A view's drag holds the draw, as a plate drag does: a redraw would drop it.
function holdDraw(on) {
  ui.dragging = on;
  if (!on) render();
}

// ---------------------------------------------------------------- Constellation

// Plates go round the hub ring by ring, in rank order, each taking the first slot whose
// box clears every box already placed. Fixed slot counts let plates in neighbouring rings
// cover each other at the diagonals, and a covered plate hides its own tether.
// `em` is an average glyph width: 0.58 suits the monospace face, 0.5 the proportional one.
function fit(text, px, fontSize, em = 0.58) {
  const n = Math.max(4, Math.floor(px / (fontSize * em)));
  return text.length > n ? text.slice(0, n - 1) + "…" : text;
}

// ---------------------------------------------------------------- node text

// The agent's last words can run to 1001 characters, so "whole" still stops them here.
const QUOTE_CAP = 80;
const PH_BASE = 58;   // a session node's default height, before scaling
const NODE_W = 304;   // card G's width before scaling: 345 px at the default size

function cutAt(text, n) {
  if (!n || text.length <= n) return text;
  const head = text.slice(0, n - 1), sp = head.lastIndexOf(" ");
  return (sp > n * 0.6 ? head.slice(0, sp) : head).replace(/[\s,.;:]+$/, "") + "…";
}

// Subject and Activity cut to the Text length setting. A fallback line (the agent's title, the
// first message) is not cut here: it keeps to one line in both views.
function nodeProse(x) {
  const line = lineOf(x), said = saidOf(x), limit = settings.textLength ? +settings.textLength : null;
  const ownLine = Boolean(x.description || line.inf);
  const quote = Boolean(said.text) && !said.inf;
  return {line, said, ownLine, quote,
    lineText: ownLine ? cutAt(proseText(line), limit) : proseText(line),
    saidText: cutAt(proseText(said), quote ? limit ?? QUOTE_CAP : limit),
    quoteCut: quote && !limit && said.text.length > QUOTE_CAP};
}

const ruler = document.createElement("canvas").getContext("2d");
function textWidth(text, font) {
  ruler.font = font;
  return ruler.measureText(text).width;
}

// A word wider than `px` keeps a line of its own; the plate widens to hold it.
function wrapLines(text, px, font) {
  const lines = [];
  let line = "";
  for (const word of text.replace(/^≈ /, "≈\u00a0").split(" ")) {
    const next = line ? line + " " + word : word;
    if (!line || textWidth(next, font) <= px) line = next;
    else { lines.push(line); line = word; }
  }
  return line ? [...lines, line] : lines;
}

// A laid centre is the centre of the face + the room under it + the room on its right; lines
// and the drag meet the face's own centre: up by half the room, left by half the side room.
const lift = (L) => (L?.room || 0) / 2;
const shift = (L) => (L?.side || 0) / 2;

// Layout order changes only when a session changes tier. Ordering by last activity moved
// every plate on every poll, so nothing could be pointed at.
const tier = (x) => (waiting(x) ? 0 : x.liveness === "alive" ? 1 : 2);
const steady = (a, b) => tier(a) - tier(b) || (a.createdAt || 0) - (b.createdAt || 0);

// What waits on you is drawn last, on top; a plate you moved sits above the rest.
const layer = (x, hand) => (waiting(x) ? 2 : hand ? 1 : 0);

// Spots are saved only when one changed: a poll that moves nothing writes nothing.
let spotsSaved = null;
function keepSpots() {
  const text = Spots.dump(ui.spots);
  if (text !== spotsSaved) { saved.set("spots", text); spotsSaved = text; }
}

// Where this draw put each session's node, {x, y, w, h} about its centre: the ends of extension wires.
let nodeBoxes = new Map();
// Where this draw put each ghost (a forgotten parent), by its id: the top ends of its ghost edges.
let ghostBoxes = new Map();

// Each root and its drawn tree is one block, which the hub layout places and spaces like one plate.
function constellation(gs) {
  nodeBoxes = new Map();
  ghostBoxes = new Map();
  const sc = Math.max(ui.size, 12.5 / 11), sp = ui.spacing;   // text at the ledger's 12.5 px
  const PW = NODE_W * sc;
  const style = settings.lineage;
  const rows = gs.flatMap((g) => g.rows);
  // Per task: a child whose parent is in another group stands as a root there.
  const inGroup = new Map(gs.flatMap((g) => g.rows.map((x) => [x.sessionId, g.key])));
  // Children collapsed: a parent's strip stands for its children, which are not drawn.
  const folded = kidsSetting() === "collapsed";
  const vkids = (x) => (folded ? [] : kidsOf(x).filter((k) => inGroup.get(k.sessionId) === inGroup.get(x.sessionId)));
  const alone = (x) => folded && Lineage.alone(lin(), x, waiting);
  const isRoot = (x) => !(x.parentId && inGroup.get(x.parentId) === inGroup.get(x.sessionId)) || alone(x);
  const laid = new Map(rows.map((x) => [x.sessionId, Ext.measureNode(extForm(x), {width: PW, sc, under: !isRoot(x)})]));
  const size = (x) => laid.get(x.sessionId);
  rescaleKidSpots(sc, sp);
  // A forgotten parent is one ghost per group, carried in the block of its first child there.
  const ghostsIn = new Map(gs.map((g) => [g.key, Lineage.ghosts(g.rows)]));
  const carries = new Map([...ghostsIn.values()].flatMap((gh) => gh.map((g) => [g.rows[0].sessionId, g])));
  const geo = {sc, size, kids: vkids, waiting, spot: (id) => ui.kidSpots.at[id] || null, ghost: (x) => carries.get(x.sessionId) || null,
    badgeWidth: (b) => textWidth(badgeText(b), `400 ${10.5 * sc}px ${SANS}`) + 20 * sc};
  const blocks = new Map(rows.filter(isRoot).map((x) => [x.sessionId,
    Lineage.block(style, x, {...geo, trayOpen: ui.trayOpen.has(x.sessionId)})]));
  const PH = Math.max(PH_BASE * sc, ...[...laid.values()].map((l) => l.h));
  const gapR = PH + 30 * sp, inner = PW * 0.5 + PH;
  const rgs = gs.map((g) => ({...g, all: g.rows.length, rows: g.rows.filter(isRoot)}));
  Spots.rescale(ui.spots, sc, sp);
  // A change of the subagent settings resizes every plate's room: re-place all that now overlap.
  const restyled = ui.restyled = ui.roomStyle !== roomStyle();
  ui.roomStyle = roomStyle();
  const hubs = Spots.settle(ui.spots, Spots.layout(ui.spots, rgs,
    {sc, sp, PW, PH, inner, gapR, size: (x) => blocks.get(x.sessionId), order: steady}), sc, {all: restyled});
  keepSpots();
  // Sized from where each node is drawn, so a scroll bar reaches every one.
  const extent = Math.max(0, ...hubs.flatMap(({at, placed, hub}) => [
    Math.max(Math.abs(at.x) + hub.w / 2, Math.abs(at.y) + hub.h),
    ...placed.map((p) => Math.max(Math.abs(at.x + p.x) + p.w / 2, Math.abs(at.y + p.y) + p.h / 2))]));
  // The canvas only grows, so the centre stays put while the fleet changes underneath it.
  const need = Math.round(2 * (extent + 60 * sc));
  const same = ui.field && ui.field.sc === sc && ui.field.sp === sp;
  const W = same ? Math.max(ui.field.W, need) : need;
  // A grown canvas moves its centre; the scroll follows, so the view does not jump.
  ui.fieldShift = same ? (W - ui.field.W) / 2 : 0;
  ui.field = {W, sc, sp};
  const cx = W / 2, cy = W / 2;
  const field = s("svg", {class: "starfield", width: W, height: W, viewBox: `0 0 ${W} ${W}`,
    role: "img", "aria-label": `${hubs.length} task hubs, ${rows.length} sessions`});
  field.append(s("g", {class: "spawn-at fleetg", dataset: {spawn: "fleet"}},
    s("title", {text: "start a session from the fleet: it asks for a directory"}),
    s("circle", {cx, cy, r: 7 * sc, class: "node-obs"}),
    s("text", {x: cx, y: cy - 15 * sc, class: "hub", "font-size": 13 * sc, "text-anchor": "middle", text: "fleet"}),
    s("text", {x: cx, y: cy + 24 * sc, class: "plus", "font-size": 11.5 * sc, "text-anchor": "middle", text: "+ new session"})));

  // Each hub, each root's block and each ghost. A tree skips its own block: see orbitTree.
  const boxes = hubs.flatMap(({at, placed, hub}) => [{x: cx + at.x + hub.x, y: cy + at.y + hub.y, w: hub.w, h: hub.h},
    ...placed.flatMap((p) => {
      const B = blocks.get(p.it.sessionId), gi = B.items.find((i) => i.ghost);
      const x = cx + at.x + p.x, y = cy + at.y + p.y;
      return [{root: p.it.sessionId, x, y, w: B.w, h: B.h},
        ...(gi ? [{root: p.it.sessionId, ghost: true, x: x + gi.dx, y: y + gi.dy, w: gi.w, h: gi.h}] : [])];
    })]);
  const clusters = [];
  const defs = field.appendChild(s("defs", {}));
  hubs.forEach(({g, at, placed}, i) => {
    const hubKey = "hub:" + g.key, hue = `--hue:${TaskLines.colour(g.key)}`;
    const hx = cx + at.x, hy = cy + at.y;
    // Grey at the fleet, the task's colour at its hub.
    defs.append(s("linearGradient", {id: `trunk-${i}`, class: "trunk-grad", gradientUnits: "userSpaceOnUse", style: hue,
      x1: cx, y1: cy, x2: hx, y2: hy},
      s("stop", {offset: "0"}), s("stop", {offset: "1"})));
    field.append(edge("trunk" + (ui.held === hubKey ? " held" : ""), hubKey, cx, cy, hx, hy,
      {grad: `trunk-${i}`, stroke: `url(#trunk-${i})`}));
    // A hub and its plates move as one: dragging the hub carries the cluster.
    const cluster = s("g", {class: "cluster", style: hue});
    const tethers = s("g", {class: "tethers"});
    const trees = [];
    for (const {it, x: px, y: py, hand} of placed) {
      const B = blocks.get(it.sessionId), top = B.items[0];
      const bx = hx + px, by = hy + py;
      // A child alone (children folded) hangs on a dashed tether; a fork's is dotted.
      const lone = alone(it) && inGroup.get(it.parentId) === g.key ? (it.forked ? " alone fork" : " alone") : "";
      tethers.append(edge("tether" + lone + (waiting(it) ? " sig" : ""), it.sessionId, hx, hy, bx + top.dx - shift(size(it)), by + top.dy - lift(size(it))));
      const sig = [it, ...Lineage.descendants(lin(), it.sessionId)].some(waiting);
      trees.push([sig ? 2 : layer(it, hand), B.orbit
        ? orbitTree(it, bx, by, hx, hy, size, vkids, boxes, sc, B) : drawBlock(B, bx, by, sc, size)]);
    }
    trees.sort((a, b) => a[0] - b[0]);
    // The ghost's other children in this group hang on it from their own blocks.
    for (const gh of ghostsIn.get(g.key) || []) {
      tethers.append(...gh.rows.slice(1).map((k) => ghostEdge(ghostBoxes.get(gh.id), nodeBoxes.get(k.sessionId), gh.id, k.sessionId))
        .filter(Boolean));
    }
    tethers.append(...tethers.querySelectorAll(".sig"));
    cluster.append(tethers, ...trees.map(([, node]) => node));
    const label = fit(g.name, 300 * sc, 13.5 * sc);
    const labelW = textWidth(label, `600 ${13.5 * sc}px ${SANS}`);
    const open = taskView?.taskId === g.key;
    const task = g.task ? fleet.list.tasks.find((t) => t.taskId === g.key) : null;
    cluster.append(s("g", {class: open ? "hubg drag hub-picked" : "hubg drag", dataset: {key: hubKey}},
      open ? s("circle", {class: "hub-ring", cx: hx, cy: hy, r: 16 * sc}) : null,
      s("circle", {class: "node-obs", cx: hx, cy: hy, r: 11 * sc}),
      s("text", {class: "hub", x: hx, y: hy - 19 * sc, "font-size": 13.5 * sc, "text-anchor": "middle", text: label}),
      s("text", {class: "hub-reset", x: hx + labelW / 2 + 6 * sc, y: hy - 19 * sc, "font-size": 13.5 * sc,
        dataset: {task: g.key}, "aria-label": "reset this task's positions"}, s("title", {text: "reset this task"}), "↺"),
      s("text", {class: "spawn-at hub-plus", x: hx + labelW / 2 + 24 * sc, y: hy - 18 * sc, "font-size": 16 * sc,
        dataset: {spawn: "task", task: g.task ? g.key : ""}},
        s("title", {text: g.task ? `new session in ${g.name}` : "new session, unassigned"}), "+"),
      s("text", {class: "hubn", x: hx, y: hy + 28 * sc, "font-size": 11 * sc, "text-anchor": "middle",
        text: `${g.all} sessions`}),
      task ? Ext.hubBadges(extTaskForm(task), {x: hx + labelW / 2 + 38 * sc, y: hy - 23.5 * sc, sc}) : null));
    clusters.push([g.rows.some((x) => [x, ...Lineage.descendants(lin(), x.sessionId)].some(waiting)), cluster]);
  });

  clusters.sort((a, b) => a[0] - b[0]);
  field.append(...clusters.map(([, node]) => node));
  const wires = Ext.wires((id) => nodeBoxes.get(id) || null, {sc});
  if (wires) field.append(wires);
  const scroller = h("div", {class: "scroller"}, field);
  const legend = h("details", {class: "legend", open: ui.legendOpen},
      h("summary", {text: "Legend"}),
      h("div", {class: "legend-keys"},
      h("span", {}, edgeKey("trunk"), " fleet → task"),
      h("span", {}, edgeKey("tether"), " task → session"),
      h("span", {}, h("i", {class: "dot sig"}), " waiting on you"),
      h("span", {}, h("i", {class: "dot obs"}), " running — a pid answered"),
      h("span", {}, h("i", {class: "dot unk"}), " unknown — nobody watched it end"),
      h("span", {}, AGENTS.map((a) => [agentIcon(a, "chip"), ` ${a} `])),
      style !== "tray" ? Object.keys(START_MARK).map((start) =>
        h("span", {class: "lin-key"}, h("i", {}), startIcon(start), ` ${start}`)) : null,
      SubagentNodes.legend(),
      ui.pulled.size ? h("span", {text: "dimmed: drawn only because a session spawned from it is shown"}) : null,
      ghostBoxes.size ? h("span", {class: "ghost-key"}, h("i", {}), " missing node: a forgotten parent, a reference only") : null,
      h("span", {text: "position says nothing about progress"})));
  // A legend drawn open fires a toggle too; only a change by hand counts.
  legend.addEventListener("toggle", () => {
    if (legend.open === ui.legendOpen) return;
    ui.legendOpen = legend.open;
    saved.set("legendOpen", legend.open ? "1" : "0");
    fitField();
  });
  return [scroller, legend];
}

// The field's containers are brought up to a redraw in place, so a plate keeps its element. The field is
// wired once, when it is made; its handlers read the rows at each event.
const FIELD_BOX = ".scroller, .starfield, .cluster, .lineage, .leafg, .kids";
function keepField(wrap, [scroller, legend]) {
  const old = wrap.querySelector(":scope > .scroller");
  if (old) return [Keep.morph(old, scroller, (el) => el.matches?.(FIELD_BOX)), legend];
  wireField(scroller.querySelector(".starfield"));
  return [scroller, legend];
}

// A fleet → task or task → session line: a curve that keeps its ends, so a drag can bend it again.
function edge(kind, end, x1, y1, x2, y2, {grad, stroke} = {}) {
  const path = s("path", {class: `edge ${kind}`, style: stroke && `stroke:${stroke}`, dataset: {end, x1, y1, x2, y2, grad}});
  drawEdge(path);
  return path;
}

function drawEdge(path) {
  const [x1, y1, x2, y2] = ["x1", "y1", "x2", "y2"].map((k) => +path.dataset[k]);
  const bend = path.classList.contains("trunk") ? TaskLines.TRUNK_BEND : TaskLines.TETHER_BEND;
  path.setAttribute("d", TaskLines.curve(x1, y1, x2, y2, bend));
  const grad = path.dataset.grad && path.ownerSVGElement?.getElementById(path.dataset.grad);
  if (grad) for (const [k, v] of Object.entries({x1, y1, x2, y2})) grad.setAttribute(k, v);
}

// A lineage line is a <line>; a task's lines are curves.
function moveEnd(el, x2, y2) {
  if (el.tagName !== "path") { el.setAttribute("x2", x2); el.setAttribute("y2", y2); return; }
  Object.assign(el.dataset, {x2, y2});
  drawEdge(el);
}

const edgeKey = (kind) => s("svg", {class: "edge-key", width: 28, height: 10, "aria-hidden": "true"},
  s("path", {class: `edge ${kind}`, d: "M2 5 H26"}));

// "On press": a task's line to the fleet shows while its hub is held, through a drag.
function letGo() {
  if (!ui.held) return;
  ui.held = null;
  // A frame later, so a line just redrawn as held fades out rather than vanishing.
  requestAnimationFrame(() => document.querySelectorAll("#root .trunk.held").forEach((p) => p.classList.remove("held")));
}
addEventListener("pointerup", letGo);
addEventListener("pointercancel", letGo);

// Orbit keeps a child's spot relative to its parent, so it scales with the field as spots do.
function rescaleKidSpots(sc, sp) {
  const k = ui.kidSpots;
  if (k.sc && k.sp && (k.sc !== sc || k.sp !== sp)) {
    const f = (sc * sp) / (k.sc * k.sp);
    for (const v of Object.values(k.at)) { v[0] *= f; v[1] *= f; }
  }
  if (k.sc !== sc || k.sp !== sp) { Object.assign(k, {sc, sp}); keepKidSpots(); }
}

const lineClass = (x) => `lin${waiting(x) ? " sig" : ""}`;

// Every lineage line is solid: a broken line would read as a parent that is gone. How the child
// started is a badge on the top-left corner of its plate. Icons are drawn in a 12-unit box.
const START_MARK = {
  fork: ["a fork: it began with its parent's conversation", () => [
    s("circle", {cx: 3.5, cy: 2.5, r: 1.5}), s("circle", {cx: 3.5, cy: 9.5, r: 1.5}),
    s("circle", {cx: 8.5, cy: 4.5, r: 1.5}), s("path", {d: "M3.5 4V8M8.5 6c0 2-5 1.5-5 2"})]],
  seeded: ["seeded: its first prompt carried its parent's context as text", () => [
    s("path", {d: "M3 1.5h4.2L9.5 3.8v6.7H3z"}), s("path", {d: "M4.6 5.3h3.3M4.6 7.1h3.3M4.6 8.9h2.2"})]],
  blank: ["blank: it began with no conversation", () => [
    s("circle", {cx: 6, cy: 6, r: 3.6, "stroke-dasharray": "1.6 1.4"})]],
};

function startBadge(x, cx, cy, sc) {
  const start = startOf(x), [says, icon] = START_MARK[start], k = sc * 0.95;
  return s("g", {class: `start-mark ${start}${waiting(x) ? " sig" : ""}`},
    s("title", {text: says}),
    s("circle", {cx, cy, r: 7.5 * sc}),
    s("g", {class: "icon", transform: `translate(${cx - 6 * k} ${cy - 6 * k}) scale(${k})`}, icon()));
}

const startIcon = (start) => s("svg", {class: "start-icon", viewBox: "0 0 12 12", width: 13, height: 13,
  "aria-hidden": "true"}, START_MARK[start][1]());

function lineagePlate(x, px, py, w, ht, sc, L) {
  const pulled = ui.pulled.has(x.sessionId);
  nodeBoxes.set(x.sessionId, {x: px - (L?.side || 0) / 2, y: py, w: w - (L?.side || 0), h: ht});
  const g = Ext.drawNode(extForm(x), {x: px - w / 2, y: py - ht / 2, w, h: ht}, {width: w, sc, measured: L,
    picked: ui.picked === x.sessionId, halo: haloStyle(x.sessionId), glow: glowOf(x), pulled: pulled ? pulledWhy(x) : null});
  if (pulled) g.classList.add("dimmed");
  if (parentOf(x)) g.append(startBadge(x, px - w / 2 + 2 * sc, py - ht / 2 + 2 * sc, sc));
  return g;
}

// The session node for a view that draws HTML (Lanes, the Ledger): its face, with its status
// glow unless `glow` is false. With `plain` (the default) the view shows the badges, the lines and
// the subagents in its own columns and rows; with `plain: false` the node is whole: badges, edges,
// side room and the start badge, and it routes its own part presses (`wireNodeParts`).
// `under`: the view draws it under its parent; `folded`: its children are folded there; `width`: the
// card's width in px (default 345), with its text wrapped to it. The plate is at the svg's top left,
// `data-plate-h` tall; the room under it holds the node's strip.
function viewNode(id, {under = false, folded, view = null, glow = true, plain = true, width: cardWidth = null} = {}) {
  const x = extRow(id);
  if (!x) return null;
  const sc = 12.5 / 11, form = extForm(x), width = cardWidth ?? NODE_W * sc;
  const L = Ext.measureNode(form, {width, sc, plain, under, folded, view});
  const g = Ext.drawNode(form, {x: 0, y: 0, w: L.w, h: L.h}, {width, sc, measured: L, plain, glow: glow ? glowOf(x) : null, under, folded, view});
  if (!plain && parentOf(x)) g.append(startBadge(x, 2 * sc, 2 * sc, sc));
  const svg = s("svg", {class: "view-node", width: L.w, height: L.h, viewBox: `0 0 ${L.w} ${L.h}`, "aria-hidden": "true",
    dataset: {plateH: L.h - L.room}}, g);
  if (!plain) wireNodeParts(svg);
  return svg;
}

// A node outside the field: a press on an edge part or a pressable badge is its own, not a pick or
// a drag of the view; a part's hover card shows as it does in the field.
function wireNodeParts(svg) {
  const card = () => document.getElementById("card");
  svg.addEventListener("pointerdown", (e) => {
    const part = Ext.edgePart(e.target);
    if (part) {
      e.stopPropagation();
      e.preventDefault();
      card().hidden = true;
      if (part.press(e)) render();
    } else if (e.target.closest(".xpress")) e.stopPropagation();
  });
  svg.addEventListener("click", (e) => {
    if (Ext.edgePart(e.target)) e.stopPropagation();
  });
  svg.addEventListener("pointermove", (e) => {
    const said = settings.hover !== "off" && Ext.edgePart(e.target)?.card();
    if (said) showCardWith(card(), said, e); else card().hidden = true;
  });
  svg.addEventListener("pointerover", (e) => Ext.hover(e.target, true));
  svg.addEventListener("pointerout", (e) => Ext.hover(e.target, false, e.relatedTarget));
  svg.addEventListener("pointerleave", () => { card().hidden = true; });
}

function trayRow(x, px, py, w, ht, sc) {
  const st = stateOf(x);
  nodeBoxes.set(x.sessionId, {x: px, y: py, w, h: ht});
  const cls = {sig: "plate-sig", obs: "plate-obs"}[st.mark] || "plate-unk";
  const r = ht * 0.32, right = `${startOf(x)} · ${st.text} · ${ago(x.lastActivityAt)}`;
  const line = nodeProse(x).lineText || shortCwd(x.cwd);
  const rightW = textWidth(right, `400 ${10.5 * sc}px ${SANS}`), lineX = px - w / 2 + 6 * sc + 2 * r + 6 * sc;
  const marks = SubagentNodes.trayMarks(x, py, px + w / 2 - 8 * sc - rightW - 10 * sc, sc);
  const lineRoom = marks ? marks.start - lineX - 6 * sc : w - 2 * r - 26 * sc - rightW;
  const glow = glowOf(x);
  return s("g", {class: `leafg drag tray-row ${cls}${ui.picked === x.sessionId ? " plate-picked" : ""}`,
    dataset: {key: x.sessionId}},
    glow ? StatusGlow.bloom(s, glow, {x: px - w / 2, y: py - ht / 2, w, h: ht}, {pad: 4 * sc, blur: 6 * sc, rx: 10 * sc}) : null,
    s("rect", {class: "under", x: px - w / 2, y: py - ht / 2, width: w, height: ht, rx: 10 * sc}),
    s("rect", {class: "plate", x: px - w / 2, y: py - ht / 2, width: w, height: ht, rx: 10 * sc}),
    s("image", {class: "agimg", href: iconUrl(x.agent), x: px - w / 2 + 6 * sc, y: py - r, width: 2 * r, height: 2 * r}),
    s("text", {class: "l1 line-text", x: lineX, y: py + 4 * sc, "font-size": 11 * sc, text: fit(line, lineRoom, 11 * sc, 0.5)}),
    s("text", {class: "l2", x: px + w / 2 - 8 * sc, y: py + 4 * sc, "text-anchor": "end", "font-size": 10.5 * sc, text: right}),
    marks?.g);
}

const badgeText = (b) => `⑂ ${b.n} spawned ${b.open ? "▾" : "▸"}` + (b.sig ? " · waiting on you" : "");

function trayBadge(b, px, py, w, ht, sc) {
  return s("g", {class: "tray-badge" + (b.sig ? " sig" : ""), dataset: {root: b.root}},
    s("title", {text: (b.open ? "fold the tray" : "open the tray") + (b.sig ? "; a session in it waits on you" : "")}),
    s("rect", {x: px - w / 2, y: py - ht / 2, width: w, height: ht, rx: ht / 2}),
    s("text", {x: px, y: py + 3.8 * sc, "text-anchor": "middle", "font-size": 10.5 * sc, text: badgeText(b)}));
}

// A ghost, the glossary's missing node: a forgotten parent as a plate nobody can open, drag or
// pick, so no key and no drag class. It says the saved label and that it is a reference only.
function ghostPlate(ref, px, py, w, ht, sc) {
  const {title, says, hint} = Lineage.words(ref), r = ht * 0.3, left = px - w / 2 + 8 * sc;
  const agent = ref.label.agent, lineX = agent ? left + 2 * r + 6 * sc : left;
  ghostBoxes.set(ref.id, {x: px, y: py, w, h: ht});
  return s("g", {class: "ghost", role: "img", "aria-label": hint, dataset: {ghost: ref.id}},
    s("title", {text: hint}),
    s("rect", {class: "plate", x: px - w / 2, y: py - ht / 2, width: w, height: ht, rx: 10 * sc}),
    agent ? s("image", {class: "agimg", href: iconUrl(agent), x: left, y: py - r, width: 2 * r, height: 2 * r}) : null,
    s("text", {class: "l1", x: lineX, y: py - 1 * sc, "font-size": 11 * sc, text: fit(title, px + w / 2 - 8 * sc - lineX, 11 * sc, 0.5)}),
    s("text", {class: "l2", x: lineX, y: py + 11 * sc, "font-size": 10 * sc, text: says}));
}

// Its ends are kept, so a drag of either block can redraw it (wireField).
function ghostEdge(from, to, ghost, kid) {
  if (!from || !to) return null;
  const e = s("path", {class: "lin ghost", d: Lineage.ghostPath(from, to), dataset: {ghost, kid}});
  e.ends = {from, to, ghost, kid};
  return e;
}

// The ghost item of a block, drawn in the block so a drag carries it, with its edge to the root.
function ghostOf(B, at, sc, size) {
  const i = B.items.find((it) => it.ghost);
  if (!i) return null;
  const [x, y] = at(i), top = B.items[0], [tx, ty] = at(top);
  const plate = ghostPlate(i.ghost, x, y, i.w, i.h, sc);
  return [ghostEdge(ghostBoxes.get(i.ghost.id), {x: tx - shift(size(top.row)), y: ty, h: top.h}, i.ghost.id, top.row.sessionId), plate]
    .filter(Boolean);
}

// Stack, Branch and Tray: the block moves as one, whichever of its plates is dragged.
function drawBlock(B, bx, by, sc, size) {
  const g = s("g", {class: "lineage", dataset: {root: B.items[0].row.sessionId}});
  const at = (i) => [bx + i.dx, by + i.dy];
  for (const e of B.edges) {
    const la = size(e.a.row), lb = size(e.b.row);
    const [ax, ay] = at(e.a).map((v, k) => (k ? v - lift(la) : v)), [kx, ky] = at(e.b).map((v, k) => (k ? v - lift(lb) : v));
    const x1 = ax + e.a.w / 2 - (la.side || 0), x2 = kx - e.b.w / 2, mx = (x1 + x2) / 2;
    g.append(s("path", {class: lineClass(e.b.row), d: e.elbow
      ? `M${ax - e.a.w / 2 + 13 * sc} ${ay + (e.a.h - la.room) / 2} V${ky} H${x2}`
      : `M${x1} ${ay} C${mx} ${ay} ${mx} ${ky} ${x2} ${ky}`}));
  }
  const rowsIn = B.items.filter((i) => i.chip);
  if (rowsIn.length) {
    const top = B.items[0], [tx, ty] = at(top), last = rowsIn[rowsIn.length - 1], [, ly] = at(last);
    g.append(s("path", {class: "lin tray", d: `M${tx - top.w / 2 + 4 * sc} ${ty + top.h / 2 - size(top.row).room} V${ly + last.h / 2}`}));
  }
  g.append(...(ghostOf(B, at, sc, size) || []));
  for (const i of B.items) {
    const [x, y] = at(i);
    if (i.badge) g.append(trayBadge(i.badge, x, y, i.w, i.h, sc));
    else if (i.chip) g.append(trayRow(i.row, x, y, i.w, i.h, sc));
    else if (!i.ghost) g.append(lineagePlate(i.row, x, y, i.w, i.h, sc, size(i.row)));
  }
  return g;
}

// Orbit: children round the parent as sessions round a hub. A child with no spot takes the
// nearest free one facing away from the parent's own parent (the hub, for a root).
function orbitTree(root, rx, ry, hx, hy, size, vkids, boxes, sc, B) {
  const rl = size(root), gi = B.items.find((i) => i.ghost);
  const own = [{x: rx, y: ry, w: rl.w, h: rl.h}, ...(gi ? [{x: rx + gi.dx, y: ry + gi.dy, w: gi.w, h: gi.h, ghost: true}] : [])];
  const avoid = [...boxes.filter((c) => c.root !== root.sessionId), ...own];
  const ghosts = avoid.filter((c) => c.ghost);
  const kids = (r, x, y, dir) => s("g", {class: "kids", dataset: {of: r.sessionId}}, vkids(r).map((k) => {
    const kl = size(k), pl = size(r);
    let at = ui.kidSpots.at[k.sessionId];
    // A parent whose room grew must not cover a child, nor a ghost, nor, after a change of the
    // subagent settings, any other plate: the child takes a new spot.
    const covered = (c) => Math.abs(x + at[0] - c.x) * 2 < kl.w + c.w && Math.abs(y + at[1] - c.y) * 2 < kl.h + c.h;
    if (at && ((pl.room && covered({x, y, w: pl.w, h: pl.h})) || (ui.restyled ? avoid : ghosts).some(covered))) at = null;
    if (!at) {
      const b = Lineage.orbitSpot(x, y, size(r), kl, dir, avoid, sc);
      at = ui.kidSpots.at[k.sessionId] = [b.x - x, b.y - y];
      keepKidSpots();
    }
    const kx = x + at[0], ky = y + at[1];
    const box = {x: kx, y: ky, w: kl.w, h: kl.h};
    avoid.push(box);
    boxes.push(box);
    return [s("line", {class: lineClass(k), dataset: {to: k.sessionId}, x1: x - shift(pl), y1: y - lift(pl), x2: kx - shift(kl), y2: ky - lift(kl)}),
      kids(k, kx, ky, Math.atan2(at[1], at[0])), s("g", {}, lineagePlate(k, kx, ky, kl.w, kl.h, sc, kl))];
  }));
  // Lines first, then each child's own tree, then the child: a plate covers the ends of its lines.
  const g = kids(root, rx, ry, Math.atan2(ry - hy, rx - hx));
  for (const sub of [g, ...g.querySelectorAll("g.kids")]) sub.prepend(...[...sub.children].filter((n) => n.tagName === "line"));
  // Each plate in a group of its own: a drag lifts a plate above its siblings' .plate-sig. The
  // root's ghost is in its group, so a drag of the root carries it.
  return s("g", {class: "lineage"}, g, s("g", {}, ghostOf(B, (i) => [rx + i.dx, ry + i.dy], sc, size), lineagePlate(root, rx, ry, rl.w, rl.h, sc, rl)));
}

function toggleTray(id) {
  if (ui.trayOpen.has(id)) ui.trayOpen.delete(id); else ui.trayOpen.add(id);
  keepSet("trayOpen");
  render();
}

function resetTaskSpots(key) {
  Spots.resetTask(ui.spots, key);
  for (const x of fleet.list.sessions) if (x.taskId === key || (key === "unassigned" && !x.taskId)) delete ui.kidSpots.at[x.sessionId];
  keepKidSpots();
}

// a preview closes a moment after the pointer leaves its node, unless the
// pointer has gone into the panel, which pins it.
let previewTimer = null;
// True while the panel holds something a hover would end, such as an open conversation (conversation.js).
let holdsPanel = () => false;
// Starts the picked session's Conversation as soon as its row is known, before the page draws (conversation.js).
let openPicked = () => {};
// Puts the panel of a session on a tab: `activity`, `conversation` or an extension tab (conversation.js).
let showTab = () => {};
// The tab the panel of a session shows: `activity`, `conversation` or an extension tab `<id>.<key>`
// (conversation.js).
let currentPanelTab = () => "activity";

function previewSoon(id) {
  clearTimeout(previewTimer);
  if (!ui.preview) return;
  previewTimer = setTimeout(() => {
    if (document.getElementById("ctx").matches(":hover")) return;
    ui.preview = id;
    drawCtx(lin().byId);
  }, 350);
}
document.getElementById("ctx").addEventListener("pointerenter", () => {
  clearTimeout(previewTimer);
  if (!ui.preview) return;
  ui.picked = ui.preview;
  ui.preview = null;
  render();
});

function showCard(card, x, e) {
  showCardWith(card, facts(x), e);
}

function showCardWith(card, kids, e) {
  card.replaceChildren(...kids.flat(Infinity).filter(Boolean));
  card.hidden = false;
  const w = card.offsetWidth || 380, ht = card.offsetHeight || 200;
  let left = e.clientX + 18, top = e.clientY + 18;
  if (left + w > innerWidth - 10) left = Math.max(10, e.clientX - w - 18);
  if (top + ht > innerHeight - 10) top = Math.max(10, e.clientY - ht - 18);
  card.style.left = left + "px";
  card.style.top = top + "px";
}

let releaseField = null;
addEventListener("pointerup", (e) => releaseField?.(e));

function wireField(field) {
  const card = document.getElementById("card");
  const rows = () => lin().byId;
  const point = (e) => {
    const r = field.getBoundingClientRect();
    return [(e.clientX - r.left) * (field.viewBox.baseVal.width / r.width),
      (e.clientY - r.top) * (field.viewBox.baseVal.height / r.height)];
  };
  let drag = null;
  field.addEventListener("pointerdown", (e) => {
    // A part on a node's edge (an extension's subagent marks) takes its own press; no drag.
    const part = Ext.edgePart(e.target);
    if (part) {
      swallowClick = true;
      e.preventDefault();
      card.hidden = true;
      if (part.press(e)) render();
      return;
    }
    // A pressable badge takes its own click; it does not start a drag.
    if (e.target.closest(".xpress")) return;
    const reset = e.target.closest(".hub-reset");
    const at = e.target.closest(".spawn-at, .tray-badge");
    if (reset || at) {
      swallowClick = true;
      e.preventDefault();
      if (reset) resetTaskSpots(reset.dataset.task);
      else if (at.classList.contains("tray-badge")) toggleTray(at.dataset.root);
      else openSpawn(at.dataset.spawn === "task" ? {kind: "task", taskId: at.dataset.task} : {kind: "fleet"}, e);
      if (!at) render();
      return;
    }
    const g = e.target.closest("g.drag");
    if (!g) return;
    // A block moves as one, by its root; in Orbit a plate carries its own tree.
    const block = g.classList.contains("hubg") ? null : g.closest("g.lineage[data-root]");
    const key = block ? block.dataset.root : g.dataset.key;
    const moving = g.classList.contains("hubg") ? g.parentNode : block || g.parentNode;
    const end = field.querySelector(`.edge[data-end="${CSS.escape(key)}"]`)
      || field.querySelector(`line.lin[data-to="${CSS.escape(key)}"]`);
    const carried = field.querySelector(`g.kids[data-of="${CSS.escape(key)}"]`);
    if (g.classList.contains("hubg")) { ui.held = key; end?.classList.add("held"); }
    // A ghost edge outside the moving group has an end in it: the edge is redrawn as it moves.
    const moves = (n) => Boolean(n) && (moving.contains(n) || Boolean(carried?.contains(n)));
    const ghostEdges = [...field.querySelectorAll("path.lin.ghost")].filter((p) => p.ends && !moves(p)).map((p) => ({p,
      ghost: moves(field.querySelector(`g.ghost[data-ghost="${CSS.escape(p.ends.ghost)}"]`)),
      kid: moves(field.querySelector(`g.leafg[data-key="${CSS.escape(p.ends.kid)}"]`))})).filter((e) => e.ghost || e.kid);
    // A moved plate is drawn above the rest. Not at the press: a DOM move there would move the click's target.
    const raise = () => {
      if (g.classList.contains("hubg") || waiting(rows().get(key) || {})) return;
      const layerOf = moving.closest("g.cluster > *") || moving;
      const sig = [...layerOf.parentNode.children].find((c) => c !== layerOf
        && (c.matches(".plate-sig") || c.querySelector(".plate-sig")));
      layerOf.parentNode.insertBefore(layerOf, sig || null);
    };
    drag = {g, moving, key, end, carried, moves, ghostEdges,
      end0: end && [+(end.dataset.x2 ?? end.getAttribute("x2")), +(end.dataset.y2 ?? end.getAttribute("y2"))],
      from: point(e), start: Spots.get(ui.spots, key), d: [0, 0], moved: false, raise};
    ui.dragging = true;
    g.classList.add("dragging");
  });
  // A press is not cancelled, so its click lands on the plate; the text under a held press is kept from selection.
  field.addEventListener("mousedown", (e) => { if (drag) e.preventDefault(); });
  field.addEventListener("pointermove", (e) => {
    if (drag) {
      const [x, y] = point(e), dx = x - drag.from[0], dy = y - drag.from[1];
      drag.d = [dx, dy];
      drag.moving.setAttribute("transform", `translate(${dx} ${dy})`);
      drag.carried?.setAttribute("transform", `translate(${dx} ${dy})`);
      if (drag.end) moveEnd(drag.end, drag.end0[0] + dx, drag.end0[1] + dy);
      for (const e of drag.ghostEdges) {
        e.p.setAttribute("d", Lineage.ghostPath(e.p.ends.from, e.p.ends.to, e.ghost ? [dx, dy] : [0, 0], e.kid ? [dx, dy] : [0, 0]));
      }
      Ext.moveWires((id) => (drag.moves(field.querySelector(`g.leafg[data-key="${CSS.escape(id)}"]`)) ? [dx, dy] : null));
      if (!drag.moved && Math.abs(dx) + Math.abs(dy) > 3) { field.setPointerCapture(e.pointerId); drag.raise(); }
      drag.moved = drag.moved || Math.abs(dx) + Math.abs(dy) > 3;
      card.hidden = true;
      placeSoon();
      return;
    }
    const part = settings.hover !== "off" && Ext.edgePart(e.target);
    const said = part && part.card();
    if (said) { previewSoon(null); showCardWith(card, said, e); return; }
    const g = e.target.closest("g.leafg");
    const x = g && rows().get(g.dataset.key);
    card.hidden = true;
    if (settings.hover === "card" && x && x.sessionId !== ui.picked) { showCard(card, x, e); return; }
    if (settings.hover !== "panel" || !x || x.sessionId === ui.picked || taskView || holdsPanel()) { previewSoon(null); return; }
    clearTimeout(previewTimer);
    if (ui.preview === x.sessionId) return;
    ui.preview = x.sessionId;
    if (panelPlace() === "floating" && !ui.ctxPos) ui.ctxPos = {x: e.clientX + 18, y: e.clientY - 40};
    drawCtx(rows());
  });
  // A pressable part on a node grows under the pointer (the host's spring).
  field.addEventListener("pointerover", (e) => Ext.hover(e.target, true));
  field.addEventListener("pointerout", (e) => Ext.hover(e.target, false, e.relatedTarget));
  field.addEventListener("pointerleave", () => { if (!drag) { card.hidden = true; previewSoon(null); } });
  // A release off the field (no capture before a move) ends the drag here, after the field's own release.
  releaseField = (e) => {
    if (!drag) return;
    const {g, key, moved, start, d} = drag;
    drag = null;
    ui.dragging = false;
    swallowClick = true;
    const kid = ui.kidSpots.at[key];
    if (moved && kid) {
      ui.kidSpots.at[key] = [kid[0] + d[0], kid[1] + d[1]];
      keepKidSpots();
    } else if (moved && start) {
      Spots.put(ui.spots, key, [start[0] + d[0], start[1] + d[1]]);
      keepSpots();
    }
    // A block drags by its root, but a click opens the plate it landed on.
    if (!moved && g.classList.contains("leafg")) pick(g.dataset.key, e);
    else render();
    if (!moved && g.classList.contains("hubg") && key !== "hub:unassigned") openTask(key.slice(4), e);
  };
  field.addEventListener("pointerup", releaseField);
  // A drag that is cancelled, or loses its pointer capture, ends where it was: nothing moves.
  const cancelDrag = () => {
    if (!drag) return;
    drag = null;
    ui.dragging = false;
    letGo();
    render();
  };
  field.addEventListener("pointercancel", cancelDrag);
  field.addEventListener("lostpointercapture", cancelDrag);
}

// ---------------------------------------------------------------- one task, edited
// A task opens in the session panel, in place of the selected session.

let taskView = null;   // {mode: "task"|"new", taskId, task, preview, removing, renaming, error, dirty}

// One selection at a time, so a task takes the place of the session; a second click closes it.
async function openTask(taskId, e) {
  if (taskView?.taskId === taskId) { if (e) unpick(); return; }
  selectTask({mode: "task", taskId}, e);
  await reloadTask();
}

function openNew(e) {
  selectTask({mode: "new", description: "", roots: ""}, e);
}

function selectTask(view, e) {
  // A floating panel opens near the click once, then stays wherever it is left.
  if (panelPlace() === "floating" && !ui.picked && !taskView && e) ui.ctxPos = {x: e.clientX + 18, y: e.clientY - 40};
  ui.picked = ui.preview = null;
  taskView = {...view, dirty: true};
  render();
  poll();  // a task panel reads every row of its task
}

async function reloadTask() {
  try {
    taskView.task = await rpc("task.show", {task: taskView.taskId});
  } catch (error) {
    taskView.error = error.message;
  }
  redrawTask();
}

// Every write from the task panel: the daemon's refusal is shown in its own words, in place.
async function taskWrite(method, params, after) {
  taskView.error = null;
  try {
    const result = await rpc(method, params);
    if (after) await after(result);
  } catch (error) {
    taskView.error = `${method} refused: ${error.message}`;
  }
  if (taskView && taskView.mode === "task") await reloadTask(); else redrawTask();
  poll();
}

const lines = (text) => text.split("\n").map((l) => l.trim()).filter(Boolean);

function sessionLine(id) {
  const x = rowAt(id);
  return h("li", {},
    h("span", {class: "mono", text: id.slice(2, 10)}),
    x ? h("span", {class: "p mono", title: x.cwd, text: shortCwd(x.cwd)}) : null);
}

// What a root would do, from the daemon's own dry run, before anything is written.
function previewBox(pv, confirmLabel, onConfirm) {
  const filed = pv.result.filed, ties = pv.result.ties;
  return h("div", {class: "preview"},
    h("b", {text: filed.length
      ? `${pv.label} would file ${filed.length} unassigned session${filed.length === 1 ? "" : "s"}:`
      : `${pv.label} would file no session now.`}),
    filed.length ? h("ul", {}, filed.slice(0, 40).map(sessionLine),
      filed.length > 40 ? h("li", {text: `… and ${filed.length - 40} more`}) : null) : null,
    ties.length ? [
      h("div", {class: "tie", text: `${ties.length} session${ties.length === 1 ? "" : "s"} stay Unassigned:`
        + " an equally deep root of another task claims them, and hage does not pick."}),
      h("ul", {}, ties.slice(0, 20).map((t) => h("li", {},
        h("span", {class: "mono", text: t.sessionId.slice(2, 10)}),
        h("span", {text: t.tasks.join(" = ")})))),
    ] : null,
    h("div", {class: "nowords", text: "A root never moves a session someone placed, or one kept out by hand."}),
    h("div", {class: "row"},
      h("button", {class: "act fill", text: confirmLabel, onclick: onConfirm}),
      h("button", {class: "act", text: "Cancel", onclick: () => { taskView.preview = null; redrawTask(); }})));
}

// Only the panel's own writes build the form again (see TaskPanel.stale).
function redrawTask() {
  if (taskView) taskView.dirty = true;
  render();
}

const taskPlace = () => TaskPanel.place(panelPlace(), Boolean(document.querySelector("#root .ctx-inline")));

function taskPanelBody(place) {
  const fresh = TaskPanel.isNew(taskView);
  const bar = h("div", {class: "bar"},
    barWhere("task", place),
    place === "inline" || fresh ? null : h("button", {class: "act plain locate", text: "locate",
      title: "scroll the task into view", onclick: () => locate()}),
    h("button", {class: "act plain x", text: "×", "aria-label": "close", title: "close (Esc)", onclick: unpick}));
  if (place === "floating") bar.addEventListener("pointerdown", dragCtx);
  if (place === "sheet") bar.addEventListener("pointerdown", Sheet.grab);
  const head = (title, ...rest) => h("div", {class: "sh"},
    fresh ? null : h("i", {class: "hue", "aria-hidden": "true", style: `--hue:${TaskLines.colour(taskView.taskId)}`}),
    h("h2", {text: title}), ...rest);
  const error = taskView.error ? h("div", {class: "warn sig", role: "alert", text: taskView.error}) : null;
  const kids = fresh ? newTaskForm(head, error) : taskForm(head, error);
  return [bar, h("div", {class: "cbody task-form"}, ...kids.flat(Infinity).filter(Boolean))];
}

// A view's place for the task panel (the Ledger: under the task's header), when anchored.
// #root is rebuilt on every poll, so the same element is put back.
let taskInline = null;
function taskPanelHere(el, taskId) {
  if (!taskView || taskView.taskId !== taskId || TaskPanel.place(panelPlace(), true) !== "inline") return false;
  const want = {key: TaskPanel.key(taskView), place: "inline", dirty: taskView.dirty};
  if (!taskInline || TaskPanel.stale(taskInline.dataset, want)) {
    taskInline = h("div", {class: "ctx ctx-inline", role: "region", "aria-label": "task"}, taskPanelBody("inline"));
    Object.assign(taskInline.dataset, {key: want.key, place: "inline"});
    taskView.dirty = false;
  }
  el.append(taskInline);
  return true;
}

function taskAnchor() {
  const id = CSS.escape(taskView?.taskId || "");
  return document.querySelector(`#root g.hubg[data-key="hub:${id}"] circle.node-obs`)
    || document.querySelector(`#root .xview [data-task="${id}"]`);
}

function newTaskForm(head, error) {
  const desc = h("textarea", {rows: "3", placeholder: "What is this work? In your own words."});
  desc.value = taskView.description;
  const roots = h("textarea", {rows: "3", class: "mono", placeholder: "/path/to/repo — one per line, optional"});
  roots.value = taskView.roots;
  const params = () => ({description: desc.value, roots: lines(roots.value)});
  return [
    head("New task"),
    h("label", {class: "field"}, "Description", desc),
    h("label", {class: "field"}, "Roots — a session inside one is filed here by rule", roots),
    h("div", {class: "nowords", text: "hage derives the handle from the description and freezes it."}),
    error,
    taskView.preview
      ? [h("div", {class: "handle"}, "handle ", h("b", {class: "mono", text: taskView.preview.result.name})),
         previewBox(taskView.preview, "Create", () => taskWrite("task.new", taskView.preview.params,
           async (made) => { taskView = {mode: "task", taskId: made.taskId}; ui.notice = `created ${made.name}`
             + (made.filed.length ? `, filed ${made.filed.length} by its roots` : ""); }))]
      : h("div", {class: "row"}, h("button", {class: "act fill", text: "Preview", onclick: () => {
          taskView.description = desc.value; taskView.roots = roots.value;
          const p = params();
          taskWrite("task.new", {...p, dryRun: true}, (result) => {
            taskView.preview = {params: p, result, label: p.roots.length ? "Its roots" : "It"};
          });
        }})),
  ];
}

function taskForm(head, error) {
  const t = taskView.task;
  if (!t) return [head("Task"), error || h("div", {class: "nowords", text: "Reading the task…"})];
  const name = t.name;
  const renameBox = h("input", {class: "mono", value: name, "aria-label": "new handle"});
  const desc = h("textarea", {rows: "3"});
  desc.value = t.description;
  const addRoot = h("input", {class: "mono", placeholder: "/path/to/add", "aria-label": "root to add"});
  return [
    head(name, t.archived ? h("span", {class: "flag", text: "archived"}) : null),
    h("div", {class: "nowords mono", text: `id ${t.taskId} — never changes`}),
    h("div", {class: "row"},
      h("button", {class: "act fill", text: "New session in this task", onclick: (e) => {
        unpick();
        openSpawn({kind: "task", taskId: t.taskId}, e);
      }}),
      h("span", {class: "hint", text: Lineage.taskDir(t, fleet.list.sessions)
        ? `starts in ${shortCwd(Lineage.taskDir(t, fleet.list.sessions).cwd)}` : "no directory known: it asks for one"})),
    taskView.renaming
      ? h("div", {class: "row"}, renameBox,
          h("button", {class: "act fill", text: "Rename", onclick: () =>
            taskWrite("task.rename", {task: t.taskId, name: renameBox.value}, () => { taskView.renaming = false; })}),
          h("button", {class: "act", text: "Cancel", onclick: () => { taskView.renaming = false; redrawTask(); }}))
      : h("div", {class: "row"}, h("button", {class: "act", text: "Rename the handle…",
          onclick: () => { taskView.renaming = true; redrawTask(); }})),
    h("label", {class: "field"}, "Description — your words; editing it never changes the handle", desc),
    h("div", {class: "row"}, h("button", {class: "act", text: "Save description", onclick: () =>
      taskWrite("task.set", {task: t.taskId, description: desc.value})})),
    h("div", {class: "field"}, "Roots",
      t.roots.length ? h("ul", {class: "roots"}, t.roots.map((r) => h("li", {},
        h("span", {class: "mono", text: r}),
        h("button", {class: "act stop", text: "remove", title: "sessions it already filed stay where they are",
          onclick: () => taskWrite("task.set", {task: t.taskId, rmRoots: [r]})}))))
        : h("div", {class: "nowords", text: "No root: nothing is filed here by rule."})),
    taskView.preview
      ? previewBox(taskView.preview, "Add the root", () => taskWrite("task.set", taskView.preview.params,
          (done) => { taskView.preview = null; ui.notice = `filed ${done.filed.length} by the new root`; }))
      : h("div", {class: "row"}, addRoot, h("button", {class: "act", text: "Preview", onclick: () => {
          const p = {task: t.taskId, addRoots: lines(addRoot.value)};
          if (!p.addRoots.length) return;
          taskWrite("task.set", {...p, dryRun: true}, (result) => {
            taskView.preview = {params: p, result, label: "The root"};
          });
        }})),
    h("div", {class: "nowords", text: `${t.sessions.length} session${t.sessions.length === 1 ? "" : "s"} in this task.`
      + (t.archived ? " Archived: it stops collecting by rule." : "")}),
    Ext.taskSections(extTaskForm(t), "sessions"),
    error,
    taskView.removing
      ? h("div", {class: "preview danger"},
          h("b", {text: `Remove ${name}?`}),
          h("div", {text: `Its ${t.sessions.length} session${t.sessions.length === 1 ? "" : "s"} become Unassigned.`
            + " No session is touched, and rules may file them again."}),
          h("div", {class: "row"},
            h("button", {class: "act stop", text: "Remove the task", onclick: () =>
              taskWrite("task.remove", {task: t.taskId}, (r) => {
                ui.notice = `${r.task} removed; ${r.unassigned.length} session(s) unassigned, none touched`;
                taskView = null;
              })}),
            h("button", {class: "act", text: "Cancel", onclick: () => { taskView.removing = false; redrawTask(); }})))
      : h("div", {class: "row foot"},
          h("button", {class: "act", text: t.archived ? "Unarchive" : "Archive",
            onclick: () => taskWrite("task.archive", TaskPanel.archive(taskView))}),
          h("button", {class: "act stop", text: "Remove…", onclick: () => { taskView.removing = true; redrawTask(); }})),
  ];
}

// An extension's layer is on top: Esc closes it before any other Esc handler (spawn.js and
// drive.js add theirs after this script).
addEventListener("keydown", (e) => { if (typeof Ext !== "undefined" && Ext) Ext.escape(e); }, true);
// A page half's shortcut (⌘K) runs before the browser or any field handler takes the key.
addEventListener("keydown", (e) => { if (typeof Ext !== "undefined" && Ext) Ext.shortcut(e); }, true);
// A redraw between the press and the click builds a new header, so the Settings button (and the
// other controls) leave the page and the click never lands. Hold the redraw until the click has run.
const presses = new Set();
const pressHeld = (el) => !el?.closest?.(".drive") && !el?.matches?.("input[type=range]");
const endPress = (id) => {
  if (presses.delete(id) && !presses.size && ui.renderWaiting) render();
};
addEventListener("pointerdown", (e) => { if (pressHeld(e.target)) presses.add(e.pointerId); }, true);
addEventListener("pointerup", (e) => setTimeout(() => endPress(e.pointerId)), true);
addEventListener("pointercancel", (e) => setTimeout(() => endPress(e.pointerId)), true);
const dropPresses = () => { presses.clear(); if (ui.renderWaiting) render(); };
addEventListener("blur", dropPresses);
document.addEventListener("visibilitychange", () => { if (document.hidden) dropPresses(); });
// A press outside an extension's popover closes it, before the press does anything else.
addEventListener("pointerdown", (e) => { if (typeof Ext !== "undefined" && Ext) Ext.pressed(e); }, true);
// A popover that follows its anchor moves with a scroll or a resize.
addEventListener("scroll", () => { if (typeof Ext !== "undefined" && Ext) Ext.follow(); }, true);
addEventListener("resize", () => { if (typeof Ext !== "undefined" && Ext) Ext.follow(); });

// Esc closes the nearest thing: an open Needs you badge, then the panel (a box in it closes itself first).
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (ui.needsOpen && settings.waitsBar === "badge") { foldWaits(false); return; }
  // A caret in the panel holds the render (holding()), and so the close.
  if (document.getElementById("ctx").contains(document.activeElement)) document.activeElement.blur();
  unpick();
});

// ---------------------------------------------------------------- render

// A glow or halo that a change of the page adds takes the clock before the page paints.
new MutationObserver(() => StatusGlow.align(document.getAnimations(), performance.timeOrigin))
  .observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["class", "style", "data-glow"]});

function render() {
  // A poll that lands mid-drag, or between a press and its click, would rebuild the node under the pointer.
  if (ui.dragging || holding() || presses.size) { ui.renderWaiting = true; return; }
  ui.renderWaiting = false;
  Object.assign(document.documentElement.dataset, settings);
  for (const [name, value] of Object.entries(StatusGlow.rootVars(settings))) document.documentElement.style.setProperty(name, value);
  document.body.dataset.view = shownView();
  const root = document.getElementById("root");
  document.body.classList.toggle("stale", Boolean(trouble && fleet));
  if (!fleet) {
    root.replaceChildren(h("div", {class: "top"}, h("h1", {text: "hage"})),
      h("div", {class: "wrap"}, troubleBox() || h("div", {class: "quiet-box", text: "Reading the fleet…"})));
    return;
  }
  if (!halvesReady) return;
  const old = root.querySelector(".scroller");
  const scroll = old ? [old.scrollLeft, old.scrollTop, old.style.height] : ui.scroll;
  const kept = ScrollKeep.take(root);

  const all = fleet.list.sessions;
  // A windowed list lacks the rows outside it: their spots and tray states stay until a full list.
  if (SessionList.shouldPrune(fleet)) {
    Spots.prune(ui.spots, new Set(all.map((x) => x.sessionId)), new Set(fleet.list.tasks.map((t) => t.taskId)));
    pruneLineage(all);
  }
  keepSpots();
  const drawn = Lineage.drawn(lin(), all, shown);
  const visible = drawn.rows;
  ui.pulled = drawn.pulled;
  ui.shown = visible;
  const byId = new Map(all.map((x) => [x.sessionId, x]));
  const gs = groups(visible);
  const panes = settings.layout === "panes", under = settings.layout === "focus";
  const folded = ui.topFolded && !panes;
  const ctl = folded ? null : controls(visible, all);
  noteWaits(all);
  const items = needsOf(all);
  shownNeeds = items;
  const top = chrome(all, visible, panes || under ? null : ctl, items);
  const wrap = root.querySelector(":scope > .wrap") || h("div", {class: "wrap"});
  let view;
  if (shownView() === "constellation") view = keepField(wrap, constellation(gs));
  else {
    view = wrap.querySelector(":scope > .xview") || h("div", {class: "xview"});
    Keep.place(view, [Ext.view(shownView())]);
  }
  Keep.place(wrap, [
    troubleBox(),
    panes || settings.waitsBar === "badge" ? null : needsStrip(all, items),
    under ? ctl : null,
    folded ? null : settingsStrip(),
    view]);
  Keep.place(root, [panes ? sidebar(top, needsBlocks(all, items, "sidebar"), gs, ctl) : top, wrap]);
  fitField();
  ScrollKeep.give(root, kept);
  NodeFlight.marked(root);

  const scroller = root.querySelector(".scroller");
  if (scroller) {
    if (scroll) {
      [scroller.scrollLeft, scroller.scrollTop] = [scroll[0] + (ui.fieldShift || 0), scroll[1] + (ui.fieldShift || 0)];
      if (scroll[2]) scroller.style.height = scroll[2];
    } else {
      const focus = scroller.querySelector(".plate-sig rect.plate")
        || scroller.querySelector("g.hubg circle");
      const box = focus ? focus.getBBox() : {x: 0, y: 0, width: 0, height: 0};
      scroller.scrollLeft = box.x + box.width / 2 - scroller.clientWidth / 2;
      scroller.scrollTop = box.y + box.height / 2 - scroller.clientHeight / 2;
    }
    ui.scroll = [scroller.scrollLeft, scroller.scrollTop, scroller.style.height];
  }
  fitField();
  drawCtx(byId);
  setTitle();
}

// A saved view whose extension is gone falls back to the Constellation, and comes back with it.
const shownView = () => (VIEWS.some(([key]) => key === ui.view) || Ext.views().some(([key]) => key === ui.view)
  ? ui.view : "constellation");

// The field's height, where the layout fits it to the window: what is left under its top,
// less the legend and the gap under the field.
function fitField() {
  const field = document.querySelector("#root .scroller");
  const legend = document.querySelector("#root .legend");
  if (!field) {
    document.documentElement.style.removeProperty("--field-h");
    return;
  }
  const box = field.getBoundingClientRect();
  const below = (legend ? legend.getBoundingClientRect().bottom - box.bottom : 0) + 14;
  document.documentElement.style.setProperty("--field-h", `${Layouts.fieldHeight(innerHeight, box.top + scrollY, below)}px`);
}
addEventListener("resize", fitField);

// A forgotten session takes its tray and its Orbit spot with it; a child whose
// parent was forgotten is a root now, placed by Spots.
function pruneLineage(all) {
  const ids = new Set(all.map((x) => x.sessionId));
  const gone = [...ui.trayOpen].filter((id) => !ids.has(id));
  gone.forEach((id) => ui.trayOpen.delete(id));
  if (gone.length) keepSet("trayOpen");
  const stale = Object.keys(ui.kidSpots.at).filter((id) => !ids.has(id) || !parentOf(lin().byId.get(id)));
  stale.forEach((id) => delete ui.kidSpots.at[id]);
  if (stale.length) keepKidSpots();
}

// An open picker would close, and a box being typed in would lose its caret, under a
// poll's rebuild, so render waits until it lets go. A prompt box is kept across renders
// (drive.js), and its controls must follow the turn while you write.
function holding() {
  const el = document.activeElement;
  return Boolean(el && el.matches("select, textarea, input") && !el.closest(".drive")
    && (document.getElementById("root").contains(el) || document.getElementById("ctx").contains(el)));
}
document.addEventListener("focusout", () => setTimeout(() => {
  if (ui.renderWaiting && !holding()) render();
}));

// After every script ran (ext-host.js is the last). The first list is asked for at once; the first
// render waits for the page halves, so their wraps and columns are in it (a boot that breaks still renders).
document.addEventListener("DOMContentLoaded", () => {
  Promise.all([refreshAskTools(), refreshDismissed()])
    .then(() => Ext.boot()).catch((error) => console.warn("extensions:", error))
    .then(() => { halvesReady = true; render(); });
  poll();
});
