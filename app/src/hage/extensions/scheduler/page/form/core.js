// The schedule form's logic: the draft, its payloads for the daemon, and the checks. No DOM.
// Units: the daemon takes seconds and epoch seconds; the draft keeps what the person types.

import {clock, day, span} from "../time.js";

export const MIN = 60;
export const HOUR = 3600;
export const DAY = 86400;

const pad = (n) => String(n).padStart(2, "0");
const has = (v) => String(v ?? "").trim() !== "";

export const machineZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

const zoneFormats = new Map();
function zoneParts(sec, zone) {
  if (!zoneFormats.has(zone)) {
    zoneFormats.set(zone, new Intl.DateTimeFormat("en-GB", {timeZone: zone, hourCycle: "h23", year: "numeric",
      month: "numeric", day: "numeric", hour: "numeric", minute: "numeric"}));
  }
  const o = {};
  for (const p of zoneFormats.get(zone).formatToParts(new Date(sec * 1000))) o[p.type] = p.value;
  return {y: +o.year, mo: +o.month, d: +o.day, hh: +o.hour % 24, mi: +o.minute};
}
const asUtc = (y, mo, d, hh, mi) => Date.UTC(y, mo - 1, d, hh, mi) / 1000;
// The zone's offset from UTC, in seconds, at `sec`.
function offsetAt(sec, zone) {
  const p = zoneParts(sec, zone);
  return asUtc(p.y, p.mo, p.d, p.hh, p.mi) - Math.floor(sec / 60) * 60;
}

// Epoch seconds as "YYYY-MM-DDTHH:MM" wall time in `zone`.
export function wallOf(sec, zone) {
  const p = zoneParts(sec, zone);
  return `${p.y}-${pad(p.mo)}-${pad(p.d)}T${pad(p.hh)}:${pad(p.mi)}`;
}

// The epoch seconds of a "YYYY-MM-DDTHH:MM" wall time in `zone`; null when it is not one.
export function epochOf(wall, zone) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(wall || "");
  if (!m) return null;
  const guess = asUtc(...m.slice(1).map(Number));
  return guess - offsetAt(guess - offsetAt(guess, zone), zone);
}

const dateOf = (sec, zone) => wallOf(sec, zone).slice(0, 10);
const endOfDay = (date, zone) => (date ? epochOf(`${date}T23:59`, zone) : null);
export const everySeconds = (w) => Math.round((Number(w.every) || 0) * (w.unit === "h" ? HOUR : MIN));

export const sessionLabel = (s) => s.name || s.line || s.id;

// Level 118: the Session field asks hage for a session. The picked one's id and name go in the action.
export const targetLabel = (a, sessions = []) => {
  if (!a.target) return "Pick a session…";
  if (a.targetName) return a.targetName;
  const s = sessions.find((x) => x.id === a.target);
  return s ? sessionLabel(s) : a.target;
};
export async function pickTarget(hage, a) {
  const s = await hage.pickSession({title: "Pick a session for this schedule"});
  if (!s) return false;
  a.target = s.id;
  a.targetName = sessionLabel(s);
  return true;
}
export const ownerKey = (o) => (o.kind === "global" ? "global" : `${o.kind}:${o.id}`);
export function ownerFromKey(key) {
  if (key === "global") return {kind: "global", id: null};
  const i = key.indexOf(":");
  return {kind: key.slice(0, i), id: key.slice(i + 1)};
}

export function blankAction(kind = "prompt", target = "") {
  return {kind, target, sessionId: null, text: "", agent: "claude", cwd: "", prompt: "", model: "", effort: "", mode: "",
    sessionName: "", forkOf: "", end: "forget", command: "", env: [["", ""]]};
}

// The draft kind of a stored action: a prompt to a new or kept session reads as spawn or kept.
export function actionKindOf(a) {
  if (a.kind !== "prompt") return a.kind;
  const target = a.target ?? "existing";
  return target === "new" ? "spawn" : target === "kept" ? "kept" : "prompt";
}

// A draft action that runs a schedule session: a prompt to a new session, or to a kept one.
export const isSession = (a) => a.kind === "spawn" || a.kind === "kept";

// A kept session the first run has started: its agent, model, effort, mode and fork are fixed.
export const sessionStarted = (d) => Boolean(d.id) && d.action.kind === "kept" && Boolean(d.action.sessionId);

const SESSION_EDIT = ["text", "agent", "model", "effort", "mode", "fork", "end"];
const STARTED_FIXED = ["agent", "model", "effort", "mode", "fork"];

// Which fields a stored schedule's edit may change. The rest show read-only.
export function editableOf(d) {
  const fields = EDITABLE[d.action.kind];
  return sessionStarted(d) ? fields.filter((f) => !STARTED_FIXED.includes(f)) : fields;
}

// A field a saved schedule may not change: the daemon refuses it, so the form shows it locked.
export const fieldLocked = (d, field) => Boolean(d.id) && !editableOf(d).includes(field);

// A new schedule: once, ten minutes ahead to the minute, prompting `sessionId` when given.
export function newDraft(sessionId = null, nowMs = Date.now()) {
  const zone = machineZone();
  const at = Math.round(nowMs / 1000 / MIN + 10) * MIN;
  return {
    id: null,
    name: "",
    when: {kind: "once", zone, at: wallOf(at, zone), every: 1, unit: "h", cron: "0 9 * * 1-5", ends: "", maxRuns: ""},
    action: blankAction("prompt", sessionId || ""),
    owner: {kind: "global", id: null},
    missed: "catchUp",
    grace: "",
    timeout: "",
  };
}

// A stored schedule as a draft. `duplicate` gives a new one: no id, the name with " copy".
export function draftOf(s, {duplicate = false} = {}) {
  const w = s.when, zone = w.zone, a = s.action;
  const when = {kind: w.kind, zone, at: w.kind === "once" ? wallOf(w.at, zone) : "", every: 1, unit: "h",
    cron: w.cron || "0 9 * * 1-5", ends: w.ends ? dateOf(w.ends, zone) : "", maxRuns: w.maxRuns ? String(w.maxRuns) : ""};
  if (w.kind === "interval") {
    Object.assign(when, w.every % HOUR === 0 ? {every: w.every / HOUR, unit: "h"} : {every: w.every / MIN, unit: "min"});
  }
  const kind = actionKindOf(a);
  const action = blankAction(kind);
  if (kind === "prompt") Object.assign(action, {target: a.sessionId, text: a.text});
  if (kind === "message") Object.assign(action, {target: a.to, text: a.text});
  if (kind === "spawn" || kind === "kept") {
    Object.assign(action, {agent: a.agent, cwd: a.cwd, prompt: a.text ?? a.prompt, model: a.model || "",
      effort: a.effort || "", mode: a.mode || "", sessionName: a.sessionName || "", forkOf: a.forkOf || "",
      end: a.end || "forget", sessionId: duplicate ? null : a.sessionId ?? null});
  }
  if (kind === "command") {
    Object.assign(action, {command: a.command, cwd: a.cwd, env: Object.entries(a.env || {})});
    if (!action.env.length) action.env = [["", ""]];
  }
  return {
    id: duplicate ? null : s.id,
    name: duplicate ? `${s.name} copy` : s.name,
    when,
    action,
    owner: {kind: s.owner.kind, id: s.owner.id ?? null},
    missed: s.missed?.policy === "skip" ? "skip" : "catchUp",
    grace: s.missed?.grace ? String(s.missed.grace / MIN) : "",
    timeout: s.timeout ? String(s.timeout / MIN) : "",
  };
}

// The `when` the daemon takes, or null while a once has no time.
export function whenPayload(d) {
  const w = d.when;
  if (w.kind === "once") {
    const at = epochOf(w.at, w.zone);
    return at === null ? null : {kind: "once", zone: w.zone, at};
  }
  const bounds = {ends: endOfDay(w.ends, w.zone), maxRuns: has(w.maxRuns) ? Number(w.maxRuns) : null};
  if (w.kind === "interval") return {kind: "interval", zone: w.zone, every: everySeconds(w), ...bounds};
  return {kind: "cron", zone: w.zone, cron: w.cron.trim(), ...bounds};
}

const envOf = (pairs) => Object.fromEntries(pairs.filter(([k]) => has(k)).map(([k, v]) => [k.trim(), v]));

// The action of an `add`: session handles, not ids (the daemon resolves them).
export function actionSpec(d) {
  const a = d.action;
  if (a.kind === "prompt") return {kind: "prompt", target: "existing", session: a.target, text: a.text.trim()};
  if (a.kind === "message") return {kind: "message", to: a.target, text: a.text.trim()};
  if (isSession(a)) {
    return {kind: "prompt", target: a.kind === "kept" ? "kept" : "new", text: a.prompt.trim(), agent: a.agent,
      cwd: a.cwd.trim(), model: a.model.trim() || null, effort: a.effort || null, mode: a.mode || null,
      sessionName: a.sessionName.trim() || null, forkOf: a.forkOf || null, end: a.end};
  }
  return {kind: "command", command: a.command.trim(), cwd: a.cwd.trim(), env: envOf(a.env)};
}

const ownerPayload = (o) => ({kind: o.kind, id: o.kind === "global" ? null : o.id});
const missedPayload = (d) => ({policy: d.missed === "skip" ? "skip" : "catchUp",
  grace: has(d.grace) ? Math.round(Number(d.grace) * MIN) : null});
const timeoutPayload = (d) => (has(d.timeout) ? Math.round(Number(d.timeout) * MIN) : null);

export function addSpec(d) {
  return {when: whenPayload(d), action: actionSpec(d), name: d.name.trim(), owner: ownerPayload(d.owner),
    missed: missedPayload(d), timeout: timeoutPayload(d)};
}

// The `changes` of an `edit`. Only the keys the daemon takes for this kind of action: it refuses others.
export function editChanges(d) {
  const a = d.action;
  const changes = {name: d.name.trim(), when: whenPayload(d), missed: missedPayload(d), timeout: timeoutPayload(d),
    owner: ownerPayload(d.owner)};
  if (a.kind === "prompt" || a.kind === "message") Object.assign(changes, {text: a.text.trim(), session: a.target});
  if (isSession(a)) {
    changes.text = a.prompt.trim();
    changes.end = a.end;
    if (!sessionStarted(d)) {
      Object.assign(changes, {agent: a.agent, model: a.model.trim(), effort: a.effort, mode: a.mode, fork: a.forkOf});
    }
  }
  if (a.kind === "command") Object.assign(changes, {command: a.command.trim(), cwd: a.cwd.trim()});
  return changes;
}

// Which fields a daemon kind lets an edit change, before a kept session starts (see editableOf).
export const EDITABLE = {
  prompt: ["text", "target"],
  message: ["text", "target"],
  spawn: SESSION_EDIT,
  kept: SESSION_EDIT,
  command: ["command", "cwd"],
};

export const WHEN_FIELD = {once: "at", interval: "every", cron: "cron"};

// Each problem names its field. Only the client's own checks; the daemon's come back on save.
export function problems(d, nowSec = Date.now() / 1000) {
  const out = [];
  const say = (f, text) => out.push({f, text});
  const w = d.when, a = d.action;
  if (!has(d.name)) say("name", "Give the schedule a name.");
  if (w.kind === "once") {
    const at = epochOf(w.at, w.zone);
    if (at === null) say("at", "Give a date and time.");
    else if (at <= nowSec) say("at", "That time is in the past.");
  }
  if (w.kind === "interval" && !(everySeconds(w) >= MIN)) say("every", "An interval is 1 minute or more.");
  if (w.kind === "cron" && !has(w.cron)) say("cron", "Give a cron: 5 fields.");
  if (has(w.maxRuns) && !(Number.isInteger(Number(w.maxRuns)) && Number(w.maxRuns) >= 1)) say("maxRuns", "At least 1 run.");
  if (a.kind === "prompt" || a.kind === "message") {
    if (!has(a.target)) say("target", "Pick a session.");
    if (!has(a.text)) say("text", `Write the ${a.kind} text.`);
  }
  if (isSession(a)) {
    if (!has(a.agent)) say("agent", "Pick an agent.");
    if (!has(a.cwd)) say("cwd", "Give a folder.");
    if (!has(a.prompt)) say("prompt", "Write the first prompt.");
  }
  if (a.kind === "command") {
    if (!has(a.command)) say("command", "Write the command.");
    if (!has(a.cwd)) say("cwd", "Give a folder.");
  }
  if (has(d.grace) && !(Number(d.grace) >= 2 && Number(d.grace) <= 120)) say("grace", "From 2 to 120 minutes.");
  if (has(d.timeout)) {
    if (a.kind === "message") say("timeout", "A message has no timeout.");
    else if (!(Number(d.timeout) >= 1 && Number(d.timeout) <= 1440)) say("timeout", "From 1 minute to 24 hours.");
  }
  return out;
}

// The field a daemon refusal is about, or null: it then shows as the form's banner.
const REFUSAL_FIELDS = [[/folder/i, "cwd"], [/grace/i, "grace"], [/timeout/i, "timeout"], [/cron/i, "cron"],
  [/every|interval/i, "every"], [/name/i, "name"]];
export function fieldOfRefusal(text) {
  const hit = REFUSAL_FIELDS.find(([rx]) => rx.test(String(text)));
  return hit ? hit[1] : null;
}

export const PRESETS = [["once", "Once on"], ["interval", "Every"], ["day", "Every day"], ["weekday", "Every weekday"],
  ["mon", "Every Monday"], ["fri", "Every Friday"], ["cron", "On the cron"]];

export function presetOf(w) {
  if (w.kind === "once" || w.kind === "interval") return w.kind;
  const f = String(w.cron || "").trim().split(/\s+/);
  if (f.length !== 5 || !/^\d+$/.test(f[0]) || !/^\d+$/.test(f[1]) || f[2] !== "*" || f[3] !== "*") return "cron";
  return {"*": "day", "1-5": "weekday", 1: "mon", 5: "fri"}[f[4]] || "cron";
}

export function cronTime(cron) {
  const f = String(cron || "").trim().split(/\s+/);
  if (f.length === 5 && /^\d+$/.test(f[0]) && /^\d+$/.test(f[1])) return `${pad(+f[1])}:${pad(+f[0])}`;
  return "09:00";
}

export function setCronTime(cron, hhmm) {
  const f = String(cron || "").trim().split(/\s+/);
  const [hh, mi] = String(hhmm).split(":").map(Number);
  if (f.length !== 5 || !Number.isInteger(hh) || !Number.isInteger(mi)) return cron;
  f[0] = String(mi);
  f[1] = String(hh);
  return f.join(" ");
}

// A sentence's "Every day" and friends: the when's kind, and for a day preset a cron at the same time.
export function applyPreset(w, preset, nowSec = Date.now() / 1000) {
  if (preset === "once") {
    w.kind = "once";
    if (!w.at) w.at = wallOf(Math.round(nowSec / MIN) * MIN + DAY, w.zone);
  } else if (preset === "interval" || preset === "cron") {
    w.kind = preset;
  } else {
    const dow = {day: "*", weekday: "1-5", mon: "1", fri: "5"}[preset];
    const [hh, mm] = cronTime(w.cron).split(":").map(Number);
    w.kind = "cron";
    w.cron = `${mm} ${hh} * * ${dow}`;
  }
}

export function namesOf(tasks = [], sessions = []) {
  return {
    session: (id) => {
      const s = sessions.find((x) => x.id === id);
      return s ? sessionLabel(s) : id || "…";
    },
    task: (id) => tasks.find((t) => t.id === id)?.name || id,
  };
}

export function ownerOptions(tasks = [], sessions = []) {
  return [["global", "Global"],
    ...tasks.filter((t) => !t.archived).map((t) => [`task:${t.id}`, `task ${t.name}`]),
    ...sessions.map((s) => [`session:${s.id}`, `session ${sessionLabel(s)}`])];
}

export function actionWords(a, names) {
  const target = a.targetName || names.session(a.target);
  if (a.kind === "prompt") return `prompt ${target}`;
  if (a.kind === "message") return `message ${target}`;
  if (a.kind === "spawn" || a.kind === "kept") {
    const words = `prompt ${a.kind === "kept" ? "the kept" : "a new"} ${a.agent} session in ${a.cwd}`;
    return a.forkOf ? `${words}, a fork of ${names.session(a.forkOf)}` : words;
  }
  return `run ${a.command}`;
}

export function ownerWords(o, names) {
  if (!o || o.kind === "global") return "Global";
  if (o.kind === "task") return `task ${names.task(o.id)}`;
  return `session ${names.session(o.id)}`;
}

const PRESET_WORDS = {day: "Every day", weekday: "Every weekday", mon: "Every Monday", fri: "Every Friday"};
function cronWords(cron) {
  const p = presetOf({kind: "cron", cron});
  return p === "cron" ? `On cron “${String(cron || "").trim()}”` : `${PRESET_WORDS[p]} at ${cronTime(cron)}`;
}

// A draft's when in plain words: "Every weekday at 09:00, UTC; until 2027-01-31".
export function whenWords(w) {
  let base;
  if (w.kind === "once") {
    const at = epochOf(w.at, w.zone);
    base = at === null ? "Once (no time yet)" : `Once on ${day(at * 1000, w.zone)} ${clock(at * 1000, w.zone)}`;
  } else if (w.kind === "interval") {
    base = `Every ${span(everySeconds(w))}`;
  } else {
    base = cronWords(w.cron);
  }
  const more = [];
  if (w.kind !== "once" && has(w.ends)) more.push(`until ${w.ends}`);
  if (w.kind !== "once" && has(w.maxRuns)) more.push(`at most ${w.maxRuns} runs`);
  return [`${base}, ${w.zone}`, ...more].join("; ");
}

// The Cards look's steps: When, Do, and Owner & limits. Review checks nothing of its own.
export const STEP_OF = {at: 0, every: 0, cron: 0, maxRuns: 0, target: 1, text: 1, agent: 1, cwd: 1, prompt: 1,
  command: 1, name: 2, grace: 2, timeout: 2};
export function problemsByStep(d, nowSec = Date.now() / 1000) {
  const out = [[], [], []];
  for (const p of problems(d, nowSec)) out[STEP_OF[p.f]].push(p);
  return out;
}
export function firstStepWithProblem(d, nowSec = Date.now() / 1000) {
  return problemsByStep(d, nowSec).findIndex((list) => list.length > 0);
}
