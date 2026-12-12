"use strict";
// The panel header's rename control: set or clear a session name through `session.name`. A new
// name for a named session first shows the daemon's warning, and is saved only on confirm.
// A session with no name gets the daemon's advice as ghost text; it is saved only when taken.

const SessionNaming = (() => {
  const TAKEN = -32011;

  const SOURCES = {description: "Description", subject: "Subject", reportedTitle: "Reported title",
    firstMessage: "First message", directory: "Directory"};

  const open = (x) => ({id: x.sessionId, had: x.name || null, value: x.name || "", step: "edit",
    warning: null, error: null, holder: null, busy: false, advice: null, canSuggest: false, suggesting: null});

  async function advise(st, rpc) {
    if (st.had) return st;
    try {
      const r = await rpc("session.name", {sessionId: st.id, advise: true});
      if (r.current || !r.name) return st;
      return {...st, advice: {name: r.name, source: r.source, from: r.from}};
    } catch {
      return st;
    }
  }

  async function suggestable(st, rpc) {
    if (st.had) return false;
    try {
      return (await rpc("ext.inferred.canSuggest", {})).ok === true;
    } catch {
      return false;
    }
  }

  // A patch for the state: the model's name as the new advice, or the error. It never touches `value`.
  async function suggest(st, rpc) {
    try {
      const r = await rpc("ext.inferred.suggestName", {sessionId: st.id});
      return r.name ? {advice: {name: r.name, source: "model", from: null}} : {error: r.error};
    } catch (error) {
      return {error: error.message};
    }
  }

  const suggestButton = (st) => ({hidden: !!st.had || !st.canSuggest, disabled: !!st.suggesting || st.busy,
    text: st.suggesting ? "Suggesting…" : "Suggest with a model"});

  // The part of the advice not yet typed; "" when the typed text is not a prefix of it.
  function ghost(st) {
    const a = st.advice;
    if (!a || st.value.length >= a.name.length || !a.name.startsWith(st.value.toLowerCase())) return "";
    return a.name.slice(st.value.length);
  }

  const take = (st) => ({...st, value: st.advice.name, error: null, holder: null});

  // The state after a key that takes the advice, or null: then the key does what it does.
  function key(st, {key, atEnd}) {
    if (!ghost(st)) return null;
    if (key === "Tab" || (key === "ArrowRight" && atEnd)) return take(st);
    return null;
  }

  // The input's placeholder would draw over the ghost text, so it shows only without one.
  const placeholder = (st) => ghost(st) ? "" : "docs-refresh";

  const adviceLine = (st) => !ghost(st) ? ""
    : st.advice.source === "model" ? "Suggested by a model."
    : `Advised from ${SOURCES[st.advice.source] || st.advice.source} "${st.advice.from}".`;

  const refused = (st, error) => ({...st, step: "edit", busy: false, error: error.message,
    holder: error.code === TAKEN ? error.data?.holder || null : null});

  async function send(st, rpc, params) {
    try {
      const result = await rpc("session.name", {sessionId: st.id, ...params});
      return {...st, step: "done", busy: false, result};
    } catch (error) {
      return refused(st, error);
    }
  }

  async function save(st, rpc) {
    const name = st.value.trim();
    if (!name) return {...st, error: "Give a name, or use Clear to drop it.", holder: null};
    if (name.toLowerCase() === st.had) return {...st, step: "done"};
    if (!st.had) return send(st, rpc, {name});
    try {
      const asked = await rpc("session.name", {sessionId: st.id, name, dryRun: true});
      if (!asked.warning) return send(st, rpc, {name});
      return {...st, step: "confirm", warning: asked.warning, error: null, holder: null, busy: false};
    } catch (error) {
      return refused(st, error);
    }
  }

  const confirm = (st, rpc) => send(st, rpc, {name: st.value.trim()});
  const clear = (st, rpc) => send(st, rpc, {clear: true});
  const back = (st) => ({...st, step: "edit", warning: null});
  const renamable = (x) => !x.nameFixed;

  return {open, advise, suggestable, suggest, suggestButton, ghost, key, placeholder, adviceLine, save, confirm, clear, back, renamable};
})();

if (typeof module !== "undefined") module.exports = SessionNaming;
