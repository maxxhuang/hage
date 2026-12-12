"use strict";
// Core's session picker: what `hage.pickSession` shows when no extension draws one. A session's
// prompt state comes from its form's facts; the list keeps the sessions that can take a prompt.

const SessionPick = (() => {
  const TERMINAL = "runs in a terminal";
  const NO_CONVERSATION = "saved no conversation";

  // What a prompt can do with a session form. `can`: it takes one, now or after a step; `now`: it
  // takes one at this moment; `reason` says why a session cannot.
  function promptState(f) {
    if (f.drives) return {state: "driven", can: true, now: true, label: "Driven", reason: null};
    if (f.resumable) return {state: "resumable", can: true, now: true, label: "Can resume", reason: null};
    if (f.notResumableReason === TERMINAL) {
      return {state: "terminal", can: true, now: false, label: "Live in a terminal · not now", reason: null};
    }
    const why = f.notResumableReason || "hage does not drive it";
    const reason = why.includes(NO_CONVERSATION) ? "transcript gone" : why;
    return {state: "never", can: false, now: false, label: "Cannot be prompted", reason};
  }

  // The layer's body: a filter, the sessions that can take a prompt, and Show all for the rest.
  function mount(el, ctx) {
    const h = ctx.html, args = ctx.args;
    const sessions = ctx.sessions();
    let all = false, filter = "", said = null;
    const rowsOf = () => sessions.map((f) => ({f, state: promptState(f)}))
      .filter(({f, state}) => (all || state.can) && `${f.name || f.line || f.id} ${f.cwd || ""}`.toLowerCase().includes(filter.toLowerCase()));
    const hidden = () => sessions.filter((f) => !promptState(f).can).length;

    function press(f) {
      const state = args.promptable(f);
      if (!state.can) {
        said = `Cannot be prompted: ${state.reason}`;
        paint();
        return;
      }
      args.done(f);
      ctx.close();
    }

    const q = h("input", {class: "xpick-q", type: "search", placeholder: "Filter sessions", "aria-label": "Filter sessions",
      dataset: {autofocus: ""}, oninput: (e) => { filter = e.target.value; paint(); }});
    const toggle = h("span", {class: "xpick-tog"});
    const note = h("div", {class: "xpick-said", role: "status"});
    const list = h("div", {class: "xpick-list", role: "listbox", "aria-label": "Sessions"});
    el.append(h("div", {class: "xpick"},
      h("div", {class: "xpick-head"}, h("span", {class: "xpick-title", text: String(args.title || "Pick a session")}), toggle),
      q, note, list));

    function paint() {
      const n = hidden();
      toggle.replaceChildren(...(n || all ? [h("button", {class: "act plain xpick-all", type: "button",
        text: all ? "Show only what can take a prompt" : `Show all (${n})`, onclick: () => { all = !all; paint(); }})] : []));
      note.replaceChildren(...(said ? [said] : []));
      const shown = rowsOf();
      list.replaceChildren(...(shown.length ? shown.map(({f, state}) => h("button", {class: "xpick-row", type: "button",
        role: "option", dataset: {id: f.id}, onclick: () => press(f)},
      h("span", {class: "xpick-name", text: f.name || f.line || f.id}),
      h("span", {class: `xpick-state state-${state.state}`, text: state.can ? state.label : `${state.label}: ${state.reason}`}))) : [
        h("div", {class: "xpick-empty", text: "No session matches."})]));
    }
    paint();
    return {};
  }

  return {promptState, mount};
})();

if (typeof module !== "undefined") module.exports = SessionPick;
