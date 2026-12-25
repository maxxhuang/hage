// The inspector of one schedule: its facts, its runs, the live run and its verbs.
// A hage schedule (from `overview`) or an agent's schedule row (from `session.list`).
// Daemon times are epoch seconds; time.js takes milliseconds, so `ms` converts.

import {h, svg} from "./dom.js";
import {actionsOf, envLines} from "./actions.js";
import * as form from "./form/index.js";
import {endLabel} from "./form/shared.js";
import {clip, elapsed, rel, span, stamp} from "./time.js";

const POLL_MS = 1500;
const RUNS_SHOWN = 20;
const OUTPUT_LINES = 8;
const LIVE = new Set(["running", "waiting"]);
const RUN_TONE = {running: "run", waiting: "caution", succeeded: "ok", failed: "fail", cancelled: "soft",
  interrupted: "faint", skipped: "faint", missed: "faint"};
const SOURCE_WORDS = {"session-cron": "session cron", wakeup: "one wakeup", "durable-cron": "durable cron",
  "agy-cron": "agy cron", "agy-timer": "agy timer",
  "opencode-automation": "opencode automation"};

const ms = (sec) => sec * 1000;
export const isHage = (x) => Boolean(x.when);

export function runTone(r) {
  return r.waitingOnYou ? "signal" : RUN_TONE[r.state] || "soft";
}

export function stateTone(x) {
  if (x.state === "active") return "ok";
  if (x.state === "paused") return x.paused?.by?.kind === "hage" ? "caution" : "soft";
  return "faint";
}

const badge = (text, tone) => h("span", {class: `flag sc-st st-${tone}`, text});

// The trigger of an agent row as words: its cron (with its zone, which sets when it fires),
// "every <interval>" or "at <time>".
export function agentTrigger(x, zone) {
  if (x.cron) return x.tz ? `${x.cron} (${x.tz})` : x.cron;
  return (x.every && `every ${x.every}`) || (x.at && `at ${atText(x.at, zone)}`) || "";
}

// An `at` time in the page's zone; the agent's own text when it is no time.
function atText(at, zone) {
  const t = Date.parse(at);
  return Number.isNaN(t) ? at : stamp(t, zone);
}

export function agentWhen(x, zone) {
  const word = SOURCE_WORDS[x.source] || x.source;
  const t = agentTrigger(x, zone);
  return t ? `${word}: ${t}` : word;
}

export function label(x) {
  return isHage(x) ? x.name : clip(x.prompt || x.command || x.name || x.sessionName || x.source, 60);
}

// The name and command rows of an agent row's facts, when it has them.
export const agentFactRows = (x) => [x.name && ["name", x.name], x.command && ["command", x.command]].filter(Boolean);

// An active schedule that its agent can cancel (`cancellable`, from the agent's cancel prompt), in
// a session hage drives, can be asked to cancel (#767, #768).
const isOpen = (x) => x.state === "active" || x.state === "paused";
export const canAsk = (x) => Boolean(x.cancellable) && isOpen(x) && Boolean(x.drives);
// An ask whose turn has not ended: the row reads "cancel asked" until the reader sees the end.
export const askOpen = (x) => Boolean(x.ask && !x.ask.answered && isOpen(x));

// What an ask says while it is open, and once its turn ended with the schedule still running.
export function askWords(x) {
  if (askOpen(x)) return "asked: the agent's turn runs; the row ends when its record shows the cancel";
  if (x.state === "active") return "asked; the turn ended and the schedule still runs";
  return x.state === "paused" ? "asked; the turn ended and the schedule is still paused" : "asked earlier";
}

// An agent row's state as it reads: an open ask to cancel, else the schedule's own state.
export function agentState(x) {
  if (askOpen(x)) return {text: "cancel asked", tone: "caution"};
  return {text: x.state, tone: x.state === "active" ? "ok" : x.state === "paused" ? "caution" : "faint"};
}

// The hage mark: a clock face, drawn inline.
export function hageMark() {
  return svg("svg", {class: "sc-mark", viewBox: "0 0 16 16", "aria-hidden": "true"},
    svg("circle", {cx: 8, cy: 8, r: 6.5, fill: "none", stroke: "currentColor", "stroke-width": 1.3}),
    svg("path", {d: "M8 4.5V8l2.5 1.5", fill: "none", stroke: "currentColor", "stroke-width": 1.3, "stroke-linecap": "round"}));
}

// The source column: hage's mark for a hage schedule; the agent's own icon otherwise.
export function sourceMark(x, icon) {
  if (isHage(x)) return h("span", {class: "sc-src"}, hageMark(), "hage");
  const a = icon ? icon(x.agent) : null;
  const disc = () => h("span", {class: "agicon glyph-disc", style: a?.color ? `background:${a.color}` : null,
    text: a?.glyph || "?"});
  const img = a?.href ? h("img", {class: "agicon", src: a.href, alt: "", onerror: (e) => e.currentTarget.replaceWith(disc())})
    : disc();
  return h("span", {class: "sc-src", title: x.agent}, img, x.agent);
}

function envBlock(env) {
  const lines = envLines(env);
  return lines.length ? h("pre", {class: "sc-env", text: lines.join("\n")}) : "none";
}

function dl(rows) {
  return h("dl", {class: "sc-dl"}, rows.filter(Boolean).map(([k, v]) => [h("dt", {text: k}), h("dd", {}, v)]));
}

function sessionLink(base, id) {
  return h("a", {class: "sc-sess", href: "#", text: id, onclick: (e) => {
    e.preventDefault();
    base.openSession(id);
  }});
}

const TURN_TONE = {running: "run", completed: "ok", interrupted: "faint", error: "fail"};

// A fire's turn: the hage turn it started (#736), with that turn's state, or none.
export function fireTurn(f) {
  if (!f.hageTurnId) return {linked: false, text: "no turn linked", tone: "faint"};
  return {linked: true, text: f.turnState || "turn", tone: TURN_TONE[f.turnState] || "soft"};
}

function fireLink(base, x, f) {
  const turn = fireTurn(f);
  if (!turn.linked) return h("span", {class: "sc-note", text: turn.text});
  return h("span", {}, badge(turn.text, turn.tone), " ", h("button", {class: "act", type: "button", text: "Open turn",
    onclick: () => base.openTurn(x.sessionId, f.hageTurnId)}));
}

function actionRows(base, x) {
  const a = x.action, kind = form.actionKindOf(a);
  if (kind === "prompt") return [["target", sessionLink(base, a.sessionId)], ["text", a.text]];
  if (kind === "message") return [["to", a.to === "assistant" ? "assistant" : sessionLink(base, a.to)], ["text", a.text]];
  if (kind === "spawn" || kind === "kept") {
    const rows = [["do", x.actionWords], ["start", a.forkOf ? h("span", {}, "fork of ", sessionLink(base, a.forkOf)) : "blank"],
      ["first prompt", a.text ?? a.prompt], ["end", endLabel(a.end)]];
    for (const k of ["model", "effort", "mode", "sessionName"]) if (a[k]) rows.push([k, a[k]]);
    if (kind === "kept") rows.push(["session", a.sessionId ? sessionLink(base, a.sessionId) : "not started yet"]);
    return rows;
  }
  return [["command", h("code", {text: a.command})], ["cwd", h("code", {text: a.cwd})], ["env", envBlock(a.env)]];
}

// The inspector. `update(item, model, icon)` runs on each read; `dispose()` stops the live poll.
export function mount(base, item, model, icon, onClose = () => {}, names = () => form.namesOf()) {
  const hage = base.hage;
  const root = h("section", {class: "sc-insp", role: "region", "aria-label": label(item)});
  const slot = {head: h("div"), verbs: h("div"), live: h("div"), facts: h("div"), runs: h("div")};
  root.append(slot.head, slot.verbs, slot.live, slot.facts, slot.runs);

  let cur = item, m = model, ic = icon;
  let runs = null, runsError = null, verbsKey = null, runsKey = null, liveKey = null;
  let openRun = null;
  const full = new Map();      // run id -> the run with its output, from `run`
  let timer = null, inflight = false, disposed = false;

  const zone = () => (isHage(cur) ? cur.when.zone : m.zone);
  const now = () => m.now;

  function liveRun() {
    const listed = (runs || []).filter((r) => LIVE.has(r.state)).pop();
    if (listed) return {...listed, ...(full.get(listed.id) || {})};
    return isHage(cur) && cur.lastRun && LIVE.has(cur.lastRun.state) ? cur.lastRun : null;
  }

  function stopPoll() {
    if (timer) clearInterval(timer);
    timer = null;
  }
  function syncPoll() {
    if (liveRun() && !timer) timer = setInterval(tick, POLL_MS);
    if (!liveRun()) stopPoll();
  }

  function tick() {
    const r = liveRun();
    if (!r || inflight) return;
    inflight = true;
    hage.call("run", {run: r.id}).then((out) => {
      if (disposed) return;
      full.set(r.id, out);
      if (!LIVE.has(out.state)) loadRuns();
      else paintLive();
    }, () => {}).finally(() => { inflight = false; });
  }

  function loadRuns() {
    if (!isHage(cur)) return;
    hage.call("runs", {schedule: cur.id}).then((res) => {
      if (disposed) return;
      runs = res.items;
      runsError = null;
      paintRuns();
      paintLive();
      syncPoll();
    }, (e) => {
      if (disposed) return;
      runsError = (e && e.message) || String(e);
      paintRuns();
    });
  }

  function openOne(id) {
    openRun = openRun === id ? null : id;
    paintRuns();
    if (openRun && !full.has(id)) {
      hage.call("run", {run: id}).then((out) => {
        if (disposed) return;
        full.set(id, out);
        paintRuns();
      }, () => {});
    }
  }

  function act(btn, fn) {
    btn.disabled = true;
    return Promise.resolve().then(fn).catch(() => {}).finally(() => { btn.disabled = false; });
  }

  function paintHead() {
    const x = cur;
    const title = h("h3", {text: label(x)});
    const close = h("button", {class: "act sc-x", type: "button", "aria-label": "Close", title: "Close (Esc)", text: "×",
      onclick: (e) => { e.stopPropagation(); onClose(); }});
    slot.head.replaceChildren(h("div", {class: "sc-insph"}, sourceMark(x, ic), title, close));
  }

  function verbsFor(x) {
    if (!isHage(x)) {
      return [h("button", {class: "act", type: "button", text: "Open session",
        onclick: () => base.openSession(x.sessionId)}),
      h("span", {class: "sc-note", text: "read only: the agent keeps this schedule"}),
      ...(canAsk(x) ? [h("button", {class: "act stop", type: "button", text: askOpen(x) ? "Cancel asked" : "Ask to cancel",
        disabled: askOpen(x), onclick: (e) => act(e.currentTarget, () => base.verb("ask-cancel",
          {session: x.sessionId, schedule: x.id}, {text: "Asked the agent to cancel it. The row ends when its record shows the cancel."}))})] : [])];
    }
    const live = liveRun();
    const handlers = {
      "run-now": () => base.verb("run-now", {schedule: x.id}, {text: "Run started."}),
      cancel: () => base.verb("cancel", {run: live.id}, {text: (out) => out.text}),
      pause: () => base.verb("pause", {schedule: x.id, reason: "paused by the human"}, {
        text: "Paused.", undo: () => base.verb("resume", {schedule: x.id}, {text: "Resumed."}),
      }),
      resume: () => base.verb("resume", {schedule: x.id}, {text: "Resumed."}),
      edit: (el) => base.openForm({draft: form.draftOf(x)}, el),
      duplicate: (el) => base.openForm({draft: form.draftOf(x, {duplicate: true})}, el),
      delete: (el) => base.openConfirm({schedule: x}, el),
    };
    return actionsOf(x, live).map((a) => h("button", {class: a.cls || "act", type: "button", text: a.label,
      onclick: (e) => act(e.currentTarget, () => handlers[a.id](e.currentTarget))}));
  }

  function paintVerbs() {
    const key = `${cur.state}|${cur.live}|${JSON.stringify(cur.ask || null)}|${liveRun()?.id || ""}`;
    if (key === verbsKey) return;
    verbsKey = key;
    slot.verbs.replaceChildren(h("div", {class: "sc-verbs"}, verbsFor(cur)));
  }

  function paintLive() {
    const r = isHage(cur) ? liveRun() : null;
    if (!r) {
      liveKey = null;
      slot.live.replaceChildren();
      return;
    }
    const tail = full.get(r.id)?.output;
    const lines = tail ? String(tail).split("\n").filter(Boolean).slice(-OUTPUT_LINES).join("\n") : "";
    const sig = Boolean(r.waitingOnYou);
    const sessionId = r.sessionId || (cur.action.kind === "prompt" ? cur.action.sessionId : null);
    const clockText = r.startedAt ? `elapsed ${elapsed(Date.now() - ms(r.startedAt))}` : "";
    // Each poll moves only the elapsed time; the rest, the Open session button too, stays put.
    const key = JSON.stringify([r.id, r.state, sig, r.trigger, sessionId, cur.action.kind, lines, Boolean(r.startedAt)]);
    if (key === liveKey) {
      const clock = slot.live.querySelector(".sc-elapsed");
      if (clock) clock.textContent = clockText;
      return;
    }
    liveKey = key;
    slot.live.replaceChildren(h("div", {class: `sc-live${sig ? " sig" : ""}`},
      h("div", {class: "sc-liveh"},
        badge(sig ? "waiting on you" : r.state, runTone(r)),
        r.startedAt ? h("span", {class: "sc-num sc-elapsed", text: clockText}) : null,
        r.trigger ? h("span", {class: "sc-note", text: `trigger: ${r.trigger}`}) : null,
        sessionId && cur.action.kind !== "command" ? h("button", {class: "act", type: "button", text: "Open session",
          onclick: () => base.openSession(sessionId)}) : null),
      lines ? h("pre", {class: "sc-tail", text: lines}) : null));
  }

  function nextText(x) {
    if (x.state === "done") return "none: done";
    if (x.state === "paused") return "none while paused";
    if (!x.next) return "none";
    return `${stamp(ms(x.next), zone())} · ${rel(ms(x.next), ms(now()))}`;
  }

  function paintFacts() {
    if (!isHage(cur)) {
      const x = cur;
      slot.facts.replaceChildren(dl([
        ["source", sourceMark(x, ic)],
        ["schedule", h("code", {text: agentWhen(x, zone())})],
        ...agentFactRows(x).map(([k, v]) => [k, k === "command" ? h("code", {text: v}) : v]),
        ["session", h("button", {class: "act", type: "button", text: x.sessionName || x.sessionId,
          onclick: () => base.openSession(x.sessionId)})],
        ["state", badge(agentState(x).text, agentState(x).tone)],
        x.ask ? ["cancel", askWords(x)] : null,
        ["next", x.nextFireAt ? `${x.nextFireApprox ? "about " : ""}${stamp(ms(x.nextFireAt), zone())} · ${rel(ms(x.nextFireAt), ms(now()))}`
          : x.state === "paused" ? "none while paused" : x.resumeNote || "none"],
        x.expiresAt ? ["expires", stamp(ms(x.expiresAt), zone())] : null,
        x.fires?.length ? ["past fires", h("ul", {class: "sc-fires"}, x.fires.map((f) => h("li", {},
          f.at ? stamp(ms(f.at), zone()) : "time unknown", " ",
          fireLink(base, x, f))))] : ["past fires", "none yet"],
      ]));
      return;
    }
    const x = cur;
    slot.facts.replaceChildren(dl([
      ["when", x.whenWords],
      ["next", nextText(x)],
      ...actionRows(base, x),
      ["owner", form.ownerWords(x.owner, names())],
      ["if missed", x.missed?.policy === "skip" ? "skip: recorded as skipped" : "catch up: one run at the next start"],
      ["grace window", x.missed?.grace ? span(x.missed.grace) : "default (half the period, 2 min to 2 h)"],
      ["timeout", x.timeout ? span(x.timeout) : "default"],
      ["created", stamp(ms(x.createdAt), zone())],
      ["runs", String(x.runCount ?? 0)],
      ["state", badge(x.state, stateTone(x))],
      x.paused ? ["paused", `${x.paused.reason}, by ${x.paused.by?.kind || "?"}, ${stamp(ms(x.paused.at), zone())}`] : null,
      x.done ? ["done", `${x.done.reason}, ${stamp(ms(x.done.at), zone())}`] : null,
    ]));
  }

  function runDetail(r) {
    const kind = cur.action.kind;
    const sessionId = r.sessionId || (kind === "prompt" ? cur.action.sessionId : null);
    const output = (full.get(r.id) || r).output;
    return h("div", {class: "sc-run"}, dl([
      ["ran as", r.name],
      ["trigger", r.trigger],
      r.fireTime ? ["fire time", stamp(ms(r.fireTime), zone())] : null,
      r.startedAt ? ["start", stamp(ms(r.startedAt), zone())] : null,
      r.endedAt ? ["end", r.startedAt ? `${stamp(ms(r.endedAt), zone())} (${span(r.endedAt - r.startedAt)})` : stamp(ms(r.endedAt), zone())] : null,
      ["state", badge(r.waitingOnYou ? "waiting on you" : r.state, runTone(r))],
      r.reason ? ["reason", r.reason] : null,
      sessionId && kind !== "command" ? ["session", h("span", {}, sessionLink(base, sessionId), " ",
        h("button", {class: "act", type: "button", text: "Open turn",
          onclick: () => (r.turnId ? base.openTurn(sessionId, r.turnId) : base.openSession(sessionId, "conversation"))}))] : null,
      r.excerpt && kind !== "command" ? ["reply", h("div", {class: "sc-excerpt", text: r.excerpt})] : null,
      kind === "command" && r.exitCode !== null && r.exitCode !== undefined ? ["exit code", String(r.exitCode)] : null,
      r.error ? ["error", r.error] : null,
      kind === "command" && r.action?.env ? ["env", envBlock(r.action.env)] : null,
      kind === "command" && output && !LIVE.has(r.state) ? ["output", h("pre", {class: "sc-out", text: String(output)})] : null,
    ]));
  }

  function paintRuns() {
    if (!isHage(cur)) {
      slot.runs.replaceChildren();
      return;
    }
    const list = runs ? runs.slice().reverse().slice(0, RUNS_SHOWN) : [];
    const head = h("h4", {text: `Runs · ${runs ? runs.length : "…"}`});
    const err = runsError ? h("p", {class: "sc-err", text: `Could not read the runs: ${runsError}`}) : null;
    const rows = h("ol", {class: "sc-runs"}, list.map((r) => {
      const open = openRun === r.id;
      const when = r.state === "missed" && r.firstFireTime ? `${stamp(ms(r.firstFireTime), zone())} … ${stamp(ms(r.lastFireTime || r.firstFireTime), zone())}`
        : r.fireTime ? stamp(ms(r.fireTime), zone()) : r.startedAt ? stamp(ms(r.startedAt), zone()) : "—";
      return h("li", {class: `sc-row${open ? " on" : ""}`, tabindex: "0", "aria-expanded": String(open),
        onclick: (e) => { if (!e.target.closest(".sc-run")) openOne(r.id); },
        onkeydown: (e) => { if (e.key === "Enter" && e.target === e.currentTarget) openOne(r.id); }},
      h("span", {class: "sc-num", text: when}),
      badge(r.state === "missed" && r.count > 1 ? `missed ×${r.count}` : r.state, runTone(r)),
      r.trigger && r.trigger !== "clock" ? h("span", {class: "sc-note", text: r.trigger}) : null,
      open ? runDetail(r) : null);
    }));
    slot.runs.replaceChildren(head, ...(err ? [err] : []), rows);
  }

  // The run list repaints on its own reads only, so a focused row keeps its focus across reads.
  function paintAll() {
    paintHead();
    paintVerbs();
    paintFacts();
    paintLive();
  }

  // The run list reloads only when a run or the schedule changed, not on every read.
  const keyOf = (x) => `${x.state}|${x.lastRun?.id || ""}|${x.lastRun?.state || ""}|${x.runCount}|${x.updatedAt}`;

  paintAll();
  if (isHage(cur)) {
    runsKey = keyOf(cur);
    paintRuns();
    loadRuns();
  }

  return {
    el: root,
    update(next, nextModel, nextIcon) {
      cur = next;
      m = nextModel;
      ic = nextIcon;
      paintAll();
      if (isHage(cur) && keyOf(cur) !== runsKey) {
        runsKey = keyOf(cur);
        loadRuns();
      }
      syncPoll();
    },
    dispose() {
      disposed = true;
      stopPoll();
    },
  };
}
