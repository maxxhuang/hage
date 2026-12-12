// The Palette's state and the calls it makes: the search, the On disk picker and the Resume sheet,
// and what a press on a hit does. No drawing here: `view.js` draws it.

import {ACTION_LABEL, LIMIT, actionsFor, effortChoices, failedChecks, hitKey, parse, pick, pickSummary, refusalActions, request,
  stateCounts, takeField, tokensOf, windowOf, withFilters, undoText} from "./rows.js";
import {pickRequest} from "./pick.js";
import {timers} from "./timers.js";

const DEBOUNCE_MS = 180;
const POLL_MS = 1000;
const UNDO_MS = 10000;
const NO_CONTEXT = {key: null, above: 0, below: 0, fresh: null, data: null, error: null, busy: false};

export function createPalette(hage) {
  const call = (method, params) => hage.call(method, params);
  const core = (method, params) => hage.core.call(method, params);
  const st = {
    open: false, text: "", field: "", parsed: parse(""), result: null, error: null, seq: 0, sel: null, scope: null,
    // `sent` is the text of the last search sent; `shown` the text the result answers, and `asked` its request.
    // A search runs from `startedAt`.
    sent: null, shown: null, asked: null, running: false, startedAt: null, took: null, stopped: false,
    context: {...NO_CONTEXT},
    disk: {view: null, error: null}, reveal: null,
    indexed: new Set(), busy: new Set(), said: null,
    picker: null, resume: null, catalogs: new Map(), filtersOpen: false,
    // Level 118: a pick for one session: {title, promptable, done, form, showAll}; null otherwise.
    pick: null,
    // The order of each kind (best | recent), and the kind whose page is loading.
    sort: "best", paging: null,
  };
  const names = new Map();
  // Each session's model and effort as it last reported them (the page form's shown model).
  const reported = new Map();
  const listeners = new Set();
  const ui = {close: () => {}};
  let undo = null;

  const changed = () => listeners.forEach((fn) => fn());
  const say = (text, tone = "failure") => { st.said = {text, tone}; };

  // ------------------------------------------------------------ search

  async function run() {
    const mine = ++st.seq;
    const text = st.sent ?? st.text;
    const req = st.pick ? pickRequest(parse(text)) : request(parse(text), {picked: st.scope, sort: st.sort});
    const startedAt = Date.now();
    Object.assign(st, {running: true, startedAt});
    changed();
    try {
      const result = await call("search", req);
      if (mine !== st.seq) return;
      Object.assign(st, {result, error: null, shown: text, asked: req, took: Date.now() - startedAt, running: false});
      selectFirst();
      loadContext(true);
    } catch (error) {
      if (mine !== st.seq) return;
      Object.assign(st, {error: error.message, running: false});
    }
    changed();
  }

  // Enter: search the words in the field now.
  function submit() {
    st.sent = st.text;
    st.stopped = false;
    st.sel = null;
    st.context = {...NO_CONTEXT};
    return run();
  }

  // Esc while a search runs: drop its answer, and keep the hits on show; its words are not searched.
  function stop() {
    if (!st.running) return;
    st.seq += 1;
    st.running = false;
    st.stopped = true;
    st.sent = st.shown ?? "";
    selectFirst();
    loadContext(true);
    changed();
  }

  function selectFirst() {
    const all = hits();
    if (!all.some((h) => hitKey(h) === st.sel)) st.sel = all[0] ? hitKey(all[0]) : null;
  }

  // The field holds words that are not searched yet.
  const dirty = () => st.sent !== null && st.text !== st.sent;

  // The Filters popover's counts per state: the daemon's whole match, with no State filter.
  const countsNow = () => (st.result ? stateCounts(st.result) : null);

  // After a change to the store: the last search again.
  function search() {
    timers.later(() => run(), DEBOUNCE_MS);
  }

  // `text` is what Enter searches: the words, then a token per filter. `field` is what the search field shows.
  function setText(text, field = parse(text).query) {
    st.text = text;
    st.field = field;
    st.stopped = false;
    st.parsed = parse(text);
    changed();
  }

  // Typed words wait for Enter; a word that becomes a filter chip searches at once, as a filter press does.
  function setField(value) {
    const before = tokensOf(st.parsed.filters).join(" ");
    const {field, text} = takeField(value, st.parsed.filters);
    setText(text, field);
    if (tokensOf(st.parsed.filters).join(" ") !== before) submit();
  }

  function setFilters(filters) {
    setText(withFilters(st.text, filters), st.field);
    submit();
  }

  function toggleToken(name, value) {
    const f = {...st.parsed.filters};
    if (name === "kind" || name === "state" || name === "task") {
      const list = new Set(f[name] || []);
      if (list.has(value)) list.delete(value);
      else list.add(value);
      f[name] = list.size ? [...list] : null;
    } else if (name === "since") {
      f.since = f.since === value ? null : value;
    } else if (name === "scope") {
      f.scope = f.scope === "session" ? "all" : "session";
    }
    setFilters(f);
  }

  function setKind(kind) {
    if (kind === "all") setFilters({...st.parsed.filters, kind: null});
    else toggleToken("kind", kind);
  }

  function select(key) {
    st.sel = key;
    st.context = {...NO_CONTEXT};
    loadContext(true);
    changed();
  }

  function hits() {
    const r = st.result;
    if (!r) return [];
    if (st.pick) return (r.sessions?.hits || []).filter((h) => {
      const found = pickOf(h);
      return Boolean(found && (found.state.can || st.pick.showAll));
    });
    return [...(r.sessions?.hits || []), ...(r.tasks?.hits || []), ...(r.messages?.hits || []), ...(r.artifacts?.hits || [])];
  }

  function selected() {
    return hits().find((h) => hitKey(h) === st.sel) || null;
  }

  // Another page of one kind: the shown search's request from `offset`, so every page has its
  // Last activity border; the answer replaces that kind only. A newer search drops the answer.
  async function loadPage(kind, page) {
    const r = st.result;
    if (!r?.[kind] || !st.asked || st.paging) return;
    const mine = st.seq;
    st.paging = kind;
    changed();
    try {
      const answer = await call("search", {...st.asked, offset: (page - 1) * LIMIT});
      if (mine === st.seq) {
        r[kind] = answer[kind];
        st.error = null;
        if (r[kind].hits[0]) select(hitKey(r[kind].hits[0]));
      }
    } catch (error) {
      if (mine === st.seq) st.error = error.message;
    }
    if (st.paging === kind) st.paging = null;
    changed();
  }

  function setSort(sort) {
    if (st.sort === sort) return;
    st.sort = sort;
    submit();
  }

  function move(delta) {
    const all = hits();
    if (!all.length) return;
    const at = all.findIndex((h) => hitKey(h) === st.sel);
    const next = all[Math.min(all.length - 1, Math.max(0, at + delta))];
    select(hitKey(next));
  }

  // ------------------------------------------------------------ the preview's context

  async function loadContext(quiet = false) {
    const hit = selected();
    if (!hit) {
      st.context = {...NO_CONTEXT};
      if (!quiet) changed();
      return;
    }
    const want = {key: hitKey(hit), ...windowOf(hit.kind, st.context)};
    st.context = {...st.context, key: want.key, busy: true, error: null};
    if (!quiet) changed();
    try {
      const data = await call("context", {hit: {key: hit.key, kind: hit.kind}, query: parse(st.shown ?? st.text).query,
        before: want.before, after: want.after});
      if (st.context.key === want.key) st.context = {...st.context, data, busy: false};
    } catch (error) {
      if (st.context.key === want.key) st.context = {...st.context, error: error.message, busy: false};
    }
    changed();
  }

  // Earlier / ▲ (`above`) or Later / ▼ (`below`): one more step of context on that side.
  function more(side) {
    st.context = {...st.context, [side]: st.context[side] + 1, fresh: side};
    loadContext();
  }

  // ------------------------------------------------------------ On disk

  async function loadDisk() {
    try {
      st.disk = {view: await call("disk"), error: null};
      st.indexed = new Set(st.disk.view.indexSet.map((e) => e.key));
    } catch (error) {
      st.disk = {...st.disk, error: error.message};
    }
    changed();
    if (st.disk.view?.snapshot.scanning) timers.later(loadDisk, POLL_MS);
  }

  async function rescan() {
    try {
      await call("rescan");
    } catch (error) {
      st.disk = {...st.disk, error: error.message};
    }
    await loadDisk();
  }

  async function indexTargets(targets) {
    const out = await call("index", {targets});
    await loadDisk();
    search();
    return out;
  }

  async function unindexTargets(targets) {
    await call("unindex", {targets});
    await loadDisk();
    search();
  }

  // ------------------------------------------------------------ the picker

  function openPicker() {
    const agents = st.disk.view?.agents || [];
    st.picker = {agent: agents[0]?.agent ?? null, filter: "", showIndexed: false, picked: new Set(), open: new Set(), busy: false,
      error: null};
    loadDisk();
    changed();
  }

  function closePicker() {
    st.picker = null;
    changed();
  }

  async function pickerIndex() {
    const picker = st.picker;
    const targets = [...picker.picked];
    picker.busy = true;
    changed();
    try {
      const out = await indexTargets(targets);
      if (st.picker !== picker) return;
      say(`Indexed ${out.picked.length} sessions. Nothing is adopted.`, "ok");
      st.picker = null;
    } catch (error) {
      if (st.picker === picker) Object.assign(picker, {busy: false, error: error.message});
    }
    changed();
  }

  function pickerView() {
    return st.picker ? {...st.picker, summary: pickSummary(st.picker.picked, st.disk.view)} : null;
  }

  // ------------------------------------------------------------ the Resume sheet

  async function loadCatalog(agent) {
    if (!agent) return null;
    try {
      const reply = await core("agent.models", {agent});
      st.catalogs.set(agent, reply);
      return reply;
    } catch {
      return null;
    }
  }

  async function openResume(hit) {
    st.resume = {hit, key: hit.key, agent: hit.agent, where: hit.place, model: null, effort: null, checks: null,
      failed: [], busy: false, error: null, lastUsed: null};
    changed();
    const [checks, catalog] = await Promise.all([
      call("check", {key: hit.key}).catch((error) => ({error: error.message})),
      loadCatalog(hit.agent),
    ]);
    if (st.resume?.key !== hit.key) return;
    const last = checks?.lastUsed ?? (hit.sessionId ? reported.get(hit.sessionId) : null) ?? null;
    const usable = last && (catalog?.models || []).some((m) => m.id === last.model);
    const lastUsed = usable ? last : null;
    const effort = lastUsed?.effort && effortChoices(catalog, lastUsed.model).list.includes(lastUsed.effort)
      ? lastUsed.effort : null;
    st.resume = {...st.resume, catalog, lastUsed, model: lastUsed?.model ?? null, effort};
    if (checks?.error) st.resume = {...st.resume, error: checks.error};
    else if (checks) st.resume = {...st.resume, checks: checks.checks, failed: failedChecks(checks.checks)};
    changed();
  }

  // The refusal's other buttons: leave the sheet and do the other act, with the palette closing as it does.
  async function leaveResume(act) {
    const hit = st.resume?.hit;
    if (!hit) return;
    st.resume = null;
    try {
      await act(hit);
      ui.close();
    } catch (error) {
      say(`${ACTION_LABEL[hit.place === "disk" ? "adopt" : "restore"]} failed: ${error.message}`);
    }
    changed();
  }

  function chooseModel(model) {
    st.resume = {...st.resume, model, effort: null};
    changed();
  }

  function chooseEffort(effort) {
    st.resume = {...st.resume, effort};
    changed();
  }

  function closeResume() {
    st.resume = null;
    changed();
  }

  async function confirmResume() {
    const r = st.resume;
    if (!r || r.busy || r.failed.length) return;
    const choice = {};
    if (r.model) choice.model = r.model;
    if (r.effort) choice.effort = r.effort;
    st.resume = {...r, busy: true, error: null};
    changed();
    try {
      let sessionId;
      if (r.where === "disk" || r.where === "exited") {
        const out = await call("resume", {key: r.key, ...choice});
        sessionId = out.sessionId;
      } else {
        sessionId = r.hit.sessionId;
        if (r.where === "forgotten") await core("session.unforget", {sessionId});
        if (r.where === "archived") await core("session.archive", {sessionId, undo: true});
        await core("session.resume", {sessionId, ...choice});
      }
      st.resume = null;
      await hage.panel.go(sessionId);
      ui.close();
    } catch (error) {
      if (st.resume?.key === r.key) st.resume = {...st.resume, busy: false, error: error.message};
    }
    changed();
  }

  // ------------------------------------------------------------ the pick state

  // A session hit's form and its prompt state, when the pick can use it.
  function pickOf(hit) {
    if (!st.pick || hit.kind !== "sessions" || !hit.sessionId) return null;
    const form = st.pick.form(hit.sessionId) ?? null;
    return form ? {form, state: st.pick.promptable(form)} : null;
  }

  function hiddenCount() {
    if (!st.pick) return 0;
    return (st.result?.sessions?.hits || []).filter((h) => {
      const found = pickOf(h);
      return !found || !found.state.can;
    }).length;
  }

  function pickHit(hit) {
    const found = pickOf(hit);
    if (!found) return say("That session is not in the fleet, so it cannot be picked.");
    if (!found.state.can) return say(`Cannot be prompted: ${found.state.reason}`, "caution");
    st.pick.done(found.form);
    ui.close();
  }

  // ------------------------------------------------------------ what a press does

  const DO = {
    pick: {run: (h) => pickHit(h)},
    go: {run: (h) => hage.panel.go(h.sessionId), leaves: true},
    open: {run: (h) => hage.panel.go(h.sessionId), leaves: true},
    goOwner: {run: (h) => hage.panel.go(h.sessionId), leaves: true},
    unarchive: {run: async (h) => {
      await core("session.archive", {sessionId: h.sessionId, undo: true});
      await run();
    }},
    restore: {run: async (h) => {
      const out = await core("session.unforget", {sessionId: h.sessionId});
      await hage.panel.go(out.sessionId ?? h.sessionId);
    }, leaves: true},
    adopt: {run: async (h) => {
      const inv = st.disk.view?.snapshot.inventoryId;
      const [agent, ...rest] = h.key.split("/");
      const out = await core("session.inventoryAdopt", {inventoryId: inv, agent, agentSessionId: rest.join("/")});
      await loadDisk();
      await run();
      await hage.panel.go(out.sessionId);
    }, leaves: true},
    openFile: {run: (h) => openArtifact(h.artifactId, false)},
    reveal: {run: (h) => openArtifact(h.artifactId, true)},
    index: {run: (h) => indexTargets([h.key])},
    unindex: {run: (h) => unindexTargets([h.key])},
    filterTask: {run: (h) => { toggleToken("task", h.title); }},
  };

  async function act(id, hit) {
    const label = ACTION_LABEL[id];
    const key = `${id}:${hitKey(hit)}`;
    if (st.busy.has(key)) return;
    st.busy.add(key);
    st.said = null;
    changed();
    try {
      if (id === "resume") openResume(hit);
      else {
        await DO[id].run(hit);
        if (DO[id].leaves) ui.close();
      }
    } catch (error) {
      say(`${label} failed: ${error.message}`);
    }
    st.busy.delete(key);
    changed();
  }

  // ------------------------------------------------------------ an artifact's file

  async function openArtifact(id, reveal) {
    const out = await hage.ext("artifacts").call("open", {id, reveal});
    if (out.refused) throw new Error(out.refused);
  }

  async function loadRevealLabel() {
    try {
      st.reveal = (await hage.ext("artifacts").call("opener", {})).reveal;
    } catch {
      st.reveal = null;
    }
  }

  // ------------------------------------------------------------ the panel's own actions

  async function resumeSession(sessionId) {
    return core("session.resume", {sessionId});
  }

  function archive(sessionId, unarchive = false) {
    return core("session.archive", unarchive ? {sessionId, undo: true} : {sessionId});
  }

  // ------------------------------------------------------------ Undo after a forget

  function onForgotten({sessionId, restorable}) {
    if (!restorable) return;
    const mine = undo = {sessionId, name: names.get(sessionId) ?? sessionId};
    timers.later(() => { if (undo === mine) { undo = null; changed(); } }, UNDO_MS);
    search();
  }

  async function undoClose() {
    if (!undo) return;
    const {sessionId} = undo;
    undo = null;
    try {
      await core("session.unforget", {sessionId});
      search();
    } catch (error) {
      say(`Undo failed: ${error.message}`);
    }
    changed();
  }

  // ------------------------------------------------------------ open and close

  function openPalette(picked, pickArgs = null) {
    st.open = true;
    st.pick = pickArgs ? {...pickArgs, showAll: false} : null;
    st.scope = pickArgs ? null : picked ?? null;
    if (!pickArgs) {
      loadDisk();
      loadRevealLabel();
    }
    submit();
  }

  function closePalette() {
    st.open = false;
    st.pick = null;
    st.picker = null;
    st.resume = null;
    st.filtersOpen = false;
    changed();
  }

  hage.on("sessions", (forms) => {
    for (const f of forms) {
      names.set(f.id, f.name || f.line);
      reported.set(f.id, f.model ? {model: f.model.model ?? null, effort: f.model.effort ?? null} : null);
    }
  });
  hage.core.on("session.forgotten", onForgotten);

  return {
    st, ui, undoable: () => undo, undoText: () => (undo ? undoText(undo.name) : null),
    stateCounts: countsNow,
    filtersLayout: () => hage.settings?.get("filtersLayout") || "fold",
    chipsSide: () => hage.settings?.get("chipsSide") || "left",
    toggleFilters: (open = !st.filtersOpen) => { st.filtersOpen = open; changed(); },
    setText, setField, setFilters, submit, stop, dirty, setKind, toggleToken, select, move, selected, hits, more, loadContext,
    setSort, loadPage,
    loadDisk, rescan, openPicker, closePicker, pickerView, pickerIndex,
    picker: () => st.picker,
    togglePick: (key, on) => { st.picker = {...st.picker, picked: pick2(st.picker.picked, key, on)}; changed(); },
    tickGroup: (group, on) => { st.picker = {...st.picker, picked: pick(st.picker.picked, group, on)}; changed(); },
    setPicker: (patch) => { st.picker = {...st.picker, ...patch}; changed(); },
    openResume, chooseModel, chooseEffort, closeResume, confirmResume,
    restoreOnly: () => leaveResume(DO.restore.run), adoptResume: () => leaveResume(DO.adopt.run),
    refusalButtons: () => refusalActions(st.resume?.where, st.resume?.failed),
    act, undoClose, resumeSession, archive, openPalette, closePalette, revealLabel: () => st.reveal,
    pickOf, hiddenCount, primary: (hit) => (st.pick ? "pick" : hit ? actionsFor(hit, {indexed: st.indexed})[0] ?? null : null),
    togglePickAll: () => { if (st.pick) { st.pick.showAll = !st.pick.showAll; changed(); } },
    cancelPick: () => ui.close(),
    onChange: (fn) => { listeners.add(fn); return () => listeners.delete(fn); },
    catalog: (agent) => st.catalogs.get(agent) ?? null,
    tokens: () => tokensOf(st.parsed.filters),
  };
}

function pick2(picked, key, on) {
  const next = new Set(picked);
  if (on) next.add(key);
  else next.delete(key);
  return next;
}
