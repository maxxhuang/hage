// The state of the schedules page, shared by its looks, forms and the session tab.
//
// `create(hage)` returns one `base` per page half:
//   base.model()            the schedules (hage's), the agents' schedules, the switch, the caps
//   base.refresh(redraw)    reads overview and the agents' schedules; calls redraw when done
//   base.verb(name, params, {text, undo})  one daemon verb: a toast on success or failure
//   base.byId(id)           one hage schedule from the last read, or null
//   base.look() / setLook   Table, Agenda or Cards, kept per browser
//   base.filter             {done, agentStates} for the view header; {tabDone} for the session tab
//   base.paintKey(...more)  changes only when what a paint shows can change: the read's data, the
//                           look, the filters, or the clock's TICK_MS step
//   base.openForm({draft}, from)     the form layer (page.js); `from` is the trigger element
//   base.openConfirm({schedule}, from)  the Delete confirmation layer
//   base.openSession(id, tab)        the session's panel, at a tab
//   base.openTurn(id, turnId)        the session's panel on Activity, at that turn
// A look reads only `model()`; it changes the daemon through `verb` and then `refresh`.

import {h} from "./dom.js";

export const LOOKS = [["table", "Table"], ["agenda", "Agenda"], ["cards", "Cards"]];
export const AGENT_STATES = [["active", "Active"], ["paused", "Paused"], ["asleep", "Asleep"], ["ended", "Ended"]];
const LOOK_KEY = "hage.schedules.look";
const FRESH_MS = 3000;
// A host poll redraws every 2 s. A paint that builds its rows again replaces the element under the
// pointer: its hover drops, and a press on it gives no click. So a paint runs only when its key
// changes; the clock step keeps the relative times ("in 5 min") current.
const TICK_MS = 15000;

function readLook() {
  try {
    const v = localStorage.getItem(LOOK_KEY);
    return LOOKS.some(([k]) => k === v) ? v : "table";
  } catch {
    return "table";
  }
}

const message = (e) => (e && e.message) || String(e);

// The read's error, shown above the rows of every view and of the session tab.
export const readErrorNotes = (model) =>
  (model.error ? [h("p", {class: "sc-note", text: `Could not read schedules: ${model.error}`})] : []);

export function create(hage) {
  const state = {
    overview: null,
    agents: [],
    error: null,
    loadedAt: 0,
    inflight: null,
    again: false,
    redraw: null,
    look: readLook(),
    data: "",
    version: 0,
  };
  const filter = {done: false, tabDone: false, agentStates: ["active", "paused"]};

  const base = {
    hage,
    filter,
    LOOKS,
    AGENT_STATES,

    look: () => state.look,
    setLook(look) {
      if (!LOOKS.some(([k]) => k === look) || look === state.look) return;
      state.look = look;
      try { localStorage.setItem(LOOK_KEY, look); } catch { /* a private window keeps no choice */ }
    },

    // The session's conversation, in its panel (a turn of a run, or an agent schedule's fire).
    openSession(sessionId, tab = "conversation") {
      hage.panel.open(sessionId, {tab});
    },

    openTurn(sessionId, turnId) {
      hage.panel.open(sessionId, {turn: turnId});
    },

    paintKey(...more) {
      return JSON.stringify([state.version, state.error, state.look, filter, Math.floor(Date.now() / TICK_MS), ...more]);
    },

    byId(id) {
      return state.overview?.schedules.find((s) => s.id === id) || null;
    },

    model() {
      const o = state.overview;
      const schedules = o ? o.schedules : [];
      const agents = withAsks(state.agents, o?.agentAsks || []);
      return {
        loaded: Boolean(o),
        error: state.error,
        now: o?.now ?? Date.now() / 1000,
        zone: o?.zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone,
        switch: o ? o.switch : true,
        caps: o?.caps ?? {runs: {running: 0, max: 0}, spawned: {live: 0, max: 0}},
        agentModes: o?.agents ?? {},
        keptUp: o?.keptUp ?? {ok: true, text: ""},
        schedules,
        shownSchedules: filter.done ? schedules : schedules.filter((s) => s.state !== "done"),
        agents,
        shownAgents: agents.filter((a) => filter.agentStates.includes(a.state)),
      };
    },

    // Reads at most every FRESH_MS unless `force`; a read asked for while one runs runs again
    // after it. `redraw` (kept) runs when new data arrived.
    refresh(redraw, {force = false} = {}) {
      if (redraw) state.redraw = redraw;
      if (state.inflight) {
        state.again = true;
        return state.inflight;
      }
      if (!force && Date.now() - state.loadedAt < FRESH_MS) return Promise.resolve();
      state.inflight = Promise.all([
        hage.call("overview", {}).then((o) => { state.overview = o; state.error = null; },
          (e) => { state.error = message(e); }),
        hage.core.call("session.list", {schedules: true, window: "all"}).then((r) => {
          state.agents = agentRows(r?.sessions || []);
        }, () => { state.agents = []; }),
      ]).then(() => {
        const {now: _now, ...rest} = state.overview || {};
        const data = JSON.stringify([rest, state.agents]);
        if (data !== state.data) {
          state.data = data;
          state.version += 1;
        }
        state.loadedAt = Date.now();
        state.inflight = null;
        state.redraw?.();
        if (state.again) {
          state.again = false;
          base.refresh(null, {force: true});
        }
      });
      return state.inflight;
    },

    // A daemon verb. Success and failure both say something: a toast, with `undo` (a function) when given.
    async verb(name, params = {}, {text = null, undo = null} = {}) {
      try {
        const out = await hage.call(name, params);
        const said = typeof text === "function" ? text(out) : text;
        if (said) hage.toast({text: said, kind: "done", undo: undo ? {label: "Undo", run: undo} : null});
        return out;
      } catch (e) {
        hage.toast({text: message(e), kind: "error"});
        throw e;
      } finally {
        base.refresh(null, {force: true});
      }
    },
  };
  return base;
}

// One row per agent schedule of each session that has any, as the read gives it.
export function agentRows(sessions) {
  const rows = [];
  for (const s of sessions) {
    for (const item of s.schedules || []) {
      rows.push({
        ...item,
        key: `${s.sessionId}:${item.id}`,
        sessionId: s.sessionId,
        sessionName: s.name || s.line || s.sessionId,
        agent: s.agent,
        live: Boolean(s.live),
        drives: Boolean(s.drives),
        turnState: item.turnState ?? null,
      });
    }
  }
  return rows.sort((a, b) => (a.nextFireAt ?? Infinity) - (b.nextFireAt ?? Infinity));
}

// Each agent row with the ask to cancel it that the daemon holds (`overview.agentAsks`), as `ask`.
export function withAsks(agents, asks) {
  return agents.map((a) => {
    const ask = asks.find((k) => k.sessionId === a.sessionId && k.scheduleId === a.id);
    return ask ? {...a, ask: {answered: ask.answered}} : a;
  });
}

export const sessionLabel = (name, line, id) => name || line || id;
export const note = (text) => h("span", {class: "sc-note", text});
