// The Agenda look's form: one sentence, each bracket a value. A bracket opens a popover with its
// picker. Typing patches the brackets in place; only a change of shape (a kind, a preset) redraws.

import {h} from "../dom.js";
import {clip} from "../time.js";
import * as core from "./core.js";
import {ACTION_KINDS, END, EFFORT, MISSED, UNITS, forkItems, keptWords, modeItems, previewNode, previewer, saveDraft,
  sessionItems, targetButton, zoneItems} from "./shared.js";

const KIND_WORD = {prompt: "prompt", message: "message", spawn: "prompt a new session", kept: "prompt a kept session",
  command: "run"};
const END_WORD = {forget: "forget", archive: "archive", leave: "leave open"};
const BRACKET_OF = {at: "value", every: "value", cron: "value"};
const LABEL = {preset: "When", value: "Time", zone: "Zone", kind: "Do", target: "Session", text: "Text", agent: "Agent",
  start: "Start", cwd: "Folder", prompt: "First prompt", options: "Options", command: "Command", env: "Environment",
  end: "End", owner: "Owner", name: "Name", ends: "Ends on", maxRuns: "Most runs", missed: "Missed slots",
  grace: "Grace window (min)", timeout: "Timeout (min)"};

// What a bracket shows. `d` is the draft; `names` resolves a session or task id.
export function valueText(field, d, names) {
  const w = d.when, a = d.action;
  switch (field) {
    case "preset": return core.PRESETS.find(([k]) => k === core.presetOf(w))[1];
    case "value":
      if (w.kind === "once") return w.at ? w.at.replace("T", " ") : "pick a time";
      if (w.kind === "interval") return `${w.every} ${w.unit}`;
      return core.presetOf(w) === "cron" ? w.cron.trim() : core.cronTime(w.cron);
    case "zone": return w.zone;
    case "kind": return KIND_WORD[a.kind];
    case "target": return a.target ? (a.targetName || names.session(a.target)) : "pick a session";
    case "text": return clip(a.text, 36) || "write the text";
    case "agent": return a.agent || "claude";
    case "start": return a.forkOf ? `fork of ${names.session(a.forkOf)}` : "a blank session";
    case "cwd": return a.cwd || "a folder";
    case "prompt": return clip(a.prompt, 36) || "write the first prompt";
    case "options": {
      const set = [a.model, a.effort, a.mode, a.sessionName].filter((v) => String(v || "").trim());
      return set.length ? set.join(", ") : "defaults";
    }
    case "command": return clip(a.command, 36) || "write the command";
    case "end": return END_WORD[a.end || "forget"];
    case "env": {
      const n = a.env.filter(([k]) => String(k).trim()).length;
      return n ? `${n} variable${n === 1 ? "" : "s"}` : "no variables";
    }
    case "owner": return core.ownerWords(d.owner, names);
    case "name": return d.name || "unnamed";
    case "ends": return w.ends || "no end date";
    case "maxRuns": return w.maxRuns || "no limit";
    case "missed": return d.missed === "skip" ? "skip" : "catch up";
    case "grace": return d.grace ? `${d.grace} min` : "auto";
    case "timeout": return d.timeout ? `${d.timeout} min` : "auto";
    default: return "";
  }
}

const field = (label, control) => h("label", {class: "sc-pick-row"}, h("span", {class: "sc-fl", text: label}), control);

// The picker of each bracket. `a.refresh()` patches the words; `a.shape()` redraws the sentence;
// `close()` ends the popover.
const EDITORS = {
  preset: (a, close) => {
    const w = a.draft.when;
    return field("Repeat", h("select", {onchange: (e) => {
      core.applyPreset(w, e.target.value);
      a.shape();
      close();
    }}, core.PRESETS.map(([v, t]) => h("option", {value: v, text: t, selected: core.presetOf(w) === v}))));
  },
  value: (a) => {
    const w = a.draft.when, preset = core.presetOf(w);
    if (w.kind === "once") {
      return field("At", h("input", {type: "datetime-local", value: w.at, onchange: (e) => { w.at = e.target.value; a.shape(); },
        oninput: (e) => { w.at = e.target.value; a.refresh(); }}));
    }
    if (w.kind === "interval") {
      return [field("Every", h("input", {type: "number", min: 1, value: w.every, oninput: (e) => { w.every = e.target.value; a.refresh(); }})),
        field("Unit", h("select", {onchange: (e) => { w.unit = e.target.value; a.refresh(); }},
          UNITS.map(([v, t]) => h("option", {value: v, text: t, selected: w.unit === v}))))];
    }
    if (preset === "cron") {
      return field("Cron", h("input", {type: "text", value: w.cron, spellcheck: "false", class: "sc-mono",
        oninput: (e) => { w.cron = e.target.value; a.refresh(); }}));
    }
    return field("Time", h("input", {type: "time", value: core.cronTime(w.cron), onchange: (e) => {
      w.cron = core.setCronTime(w.cron, e.target.value);
      a.refresh();
    }}));
  },
  zone: (a, close) => field("Zone", h("select", {onchange: (e) => { a.draft.when.zone = e.target.value; a.refresh(); close(); }},
    zoneItems(a.draft).map(([v, t]) => h("option", {value: v, text: t, selected: a.draft.when.zone === v})))),
  kind: (a, close) => field("Do", h("select", {disabled: Boolean(a.draft.id), onchange: (e) => {
    a.draft.action = core.blankAction(e.target.value, a.draft.action.target);
    a.shape();
    close();
  }}, ACTION_KINDS.map(([v, t]) => h("option", {value: v, text: t, selected: a.draft.action.kind === v})))),
  target: (a, close) => field("Session", targetButton(a.hage, a.draft.action, {sessions: a.sessions,
    before: close, after: () => a.refresh()})),
  text: (a) => field("Text", h("textarea", {rows: 3, value: a.draft.action.text,
    oninput: (e) => { a.draft.action.text = e.target.value; a.refresh(); }})),
  agent: (a) => field("Agent", h("input", {type: "text", value: a.draft.action.agent, placeholder: "claude",
    oninput: (e) => { a.draft.action.agent = e.target.value; a.refresh(); }})),
  start: (a, close) => field("Start", h("select", {onchange: (e) => { a.draft.action.forkOf = e.target.value; a.refresh(); close(); }},
    forkItems(a.sessions).map(([v, t]) => h("option", {value: v, text: t, selected: a.draft.action.forkOf === v})))),
  cwd: (a) => field("Folder", h("input", {type: "text", value: a.draft.action.cwd, disabled: Boolean(a.draft.id),
    placeholder: "/path/to/folder", oninput: (e) => { a.draft.action.cwd = e.target.value; a.refresh(); }})),
  prompt: (a) => field("First prompt", h("textarea", {rows: 3, value: a.draft.action.prompt,
    oninput: (e) => { a.draft.action.prompt = e.target.value; a.refresh(); }})),
  options: (a) => {
    const x = a.draft.action;
    return [
      field("Model", h("input", {type: "text", value: x.model, placeholder: "agent default",
        oninput: (e) => { x.model = e.target.value; a.refresh(); }})),
      field("Effort", h("select", {onchange: (e) => { x.effort = e.target.value; a.refresh(); }},
        EFFORT.map(([v, t]) => h("option", {value: v, text: t, selected: x.effort === v})))),
      field("Mode", h("select", {disabled: core.fieldLocked(a.draft, "mode"), onchange: (e) => { x.mode = e.target.value; a.refresh(); }},
        modeItems(a.modes, x.agent, x.mode).map(([v, t]) => h("option", {value: v, text: t, selected: x.mode === v})))),
      field("Session name", h("input", {type: "text", value: x.sessionName, placeholder: "optional", disabled: Boolean(a.draft.id),
        oninput: (e) => { x.sessionName = e.target.value; a.refresh(); }})),
    ];
  },
  end: (a, close) => field("End", h("select", {onchange: (e) => { a.draft.action.end = e.target.value; a.refresh(); close(); }},
    END.map(([v, t]) => h("option", {value: v, text: t, selected: (a.draft.action.end || "forget") === v})))),
  command: (a) => field("Command", h("input", {type: "text", value: a.draft.action.command, class: "sc-mono",
    placeholder: "one shell string", oninput: (e) => { a.draft.action.command = e.target.value; a.refresh(); }})),
  env: (a) => {
    const pairs = a.draft.action.env, locked = Boolean(a.draft.id);
    return h("div", {class: "sc-env"}, pairs.map(([k, v], i) => h("div", {class: "sc-env-row"},
      h("input", {type: "text", value: k, placeholder: "NAME", class: "sc-mono", disabled: locked, "aria-label": "Variable name",
        oninput: (e) => { pairs[i][0] = e.target.value; a.refresh(); }}),
      h("input", {type: "text", value: v, placeholder: "value", class: "sc-mono", disabled: locked, "aria-label": "Variable value",
        oninput: (e) => { pairs[i][1] = e.target.value; a.refresh(); }}))),
    locked ? h("span", {class: "sc-note", text: "Edit keeps the environment; a new schedule takes its own."})
      : h("button", {class: "act", type: "button", text: "Add variable", onclick: () => { pairs.push(["", ""]); a.shape(); }}));
  },
  owner: (a, close) => field("Owner", h("select", {onchange: (e) => {
    a.draft.owner = core.ownerFromKey(e.target.value);
    a.refresh();
    close();
  }}, core.ownerOptions(a.tasks, a.sessions).map(([v, t]) => h("option", {value: v, text: t, selected: core.ownerKey(a.draft.owner) === v})))),
  name: (a) => field("Name", h("input", {type: "text", value: a.draft.name, placeholder: "nightly tidy",
    oninput: (e) => { a.draft.name = e.target.value; a.refresh(); }})),
  ends: (a) => field("Ends on", h("input", {type: "date", value: a.draft.when.ends,
    oninput: (e) => { a.draft.when.ends = e.target.value; a.refresh(); }})),
  maxRuns: (a) => field("Most runs", h("input", {type: "number", min: 1, value: a.draft.when.maxRuns, placeholder: "no limit",
    oninput: (e) => { a.draft.when.maxRuns = e.target.value; a.refresh(); }})),
  missed: (a, close) => field("Missed slots", h("select", {onchange: (e) => { a.draft.missed = e.target.value; a.refresh(); close(); }},
    MISSED.map(([v, t]) => h("option", {value: v, text: t, selected: a.draft.missed === v})))),
  grace: (a) => field("Grace (min)", h("input", {type: "number", min: 2, max: 120, value: a.draft.grace, placeholder: "auto",
    oninput: (e) => { a.draft.grace = e.target.value; a.refresh(); }})),
  timeout: (a) => field("Timeout (min)", h("input", {type: "number", min: 1, max: 1440, value: a.draft.timeout, placeholder: "auto",
    oninput: (e) => { a.draft.timeout = e.target.value; a.refresh(); }})),
};

// The popover of one bracket. Its args come from the form (see `openPick` in page.js).
export function mountPick(el, ctx) {
  const a = ctx.args;
  el.replaceChildren(h("div", {class: "sc-pick"}, h("h4", {text: LABEL[a.field]}),
    EDITORS[a.field](a, () => ctx.close())));
  return {dispose() {}};
}

export function mountForm(el, ctx, base) {
  const d = ctx.args.draft;
  const sessions = ctx.sessions(), tasks = ctx.tasks(), names = core.namesOf(tasks, sessions);
  let brackets = new Map(), wordsEl = null, problemsEl = null, saveBtn = null, banner = "", saving = false, tried = false;
  const preview = previewer(base, () => refresh());

  const pick = (key, anchor) => base.openPick({field: key, draft: d, sessions, tasks, hage: base.hage, modes: base.model().agentModes,
    refresh, shape: () => paint()}, anchor);
  const bracket = (key, locked = false) => {
    const b = h("button", {class: "sc-br", type: "button", disabled: locked, dataset: {field: key},
      onclick: (e) => pick(key, e.currentTarget)});
    brackets.set(key, b);
    return b;
  };

  function sentences() {
    const w = d.when, a = d.action;
    const when = [bracket("preset"), " ", w.kind === "once" || w.kind === "interval" || core.presetOf(w) === "cron"
      ? bracket("value") : [" at ", bracket("value")], ", ", bracket("zone")];
    const act = [bracket("kind")];
    if (a.kind === "prompt" || a.kind === "message") {
      act.push(" ", bracket("target"), " with “", bracket("text"), "”");
    } else if (core.isSession(a)) {
      act.push(" ", bracket("agent", core.fieldLocked(d, "agent")), " ", bracket("start", core.fieldLocked(d, "fork")),
        " in ", bracket("cwd"), " with “", bracket("prompt"), "” ", bracket("options", core.fieldLocked(d, "mode")),
        ", end ", bracket("end"));
    } else {
      act.push(" “", bracket("command"), "” in ", bracket("cwd"), ", ", bracket("env"));
    }
    const limits = [h("span", {}, "Owned by ", bracket("owner"), ", named ", bracket("name"), ". "),
      w.kind !== "once" ? h("span", {}, "Ends ", bracket("ends"), " or after ", bracket("maxRuns"), " runs. ") : null,
      h("span", {}, "If missed, ", bracket("missed"), "; wait up to ", bracket("grace"), " min to start; stop after ",
        bracket("timeout"), " min.")];
    const kept = keptWords(d);
    return [h("p", {class: "sc-sentence"}, when, ". ", act, "."), h("p", {class: "sc-sentence small"}, limits),
      kept ? h("p", {class: "sc-sentence small"}, kept) : null];
  }

  function refresh() {
    const bad = new Set(core.problems(d).map((p) => BRACKET_OF[p.f] || p.f));
    for (const [key, b] of brackets) {
      b.textContent = valueText(key, d, names);
      b.toggleAttribute("data-invalid", bad.has(key));
    }
    preview.refresh(d);
    if (wordsEl) wordsEl.replaceChildren(previewNode(d, preview.value()));
    const probs = core.problems(d);
    if (problemsEl) {
      problemsEl.replaceChildren(...(tried ? probs.map((p) => h("li", {text: p.text})) : []));
    }
    if (saveBtn) saveBtn.title = probs.length ? `First: ${probs[0].text}` : "";
  }

  function submit() {
    tried = true;
    saveDraft(d, base, ctx, {
      invalid: () => refresh(),
      sending: () => {
        saving = true;
        banner = "";
        paint();
      },
      refused: (text) => {
        saving = false;
        banner = text;
        paint();
      },
    });
  }

  function paint() {
    brackets = new Map();
    wordsEl = h("div", {class: "sc-form-words"});
    problemsEl = h("ul", {class: "sc-probs", "aria-live": "polite"});
    saveBtn = h("button", {class: "act fill", type: "button", disabled: saving, text: d.id ? "Save" : "Add schedule", onclick: submit});
    el.replaceChildren(h("div", {class: "sc-form sc-form-agenda"},
      h("div", {class: "sc-formh"}, h("h3", {text: d.id ? `Edit “${d.name}”` : "New schedule"})),
      banner ? h("div", {class: "sc-banner", role: "alert", text: banner}) : null,
      h("div", {class: "sc-fbody"}, h("div", {class: "sc-fields"}, sentences(), wordsEl, problemsEl)),
      h("div", {class: "sc-foot"},
        h("span", {class: "sc-grow"}),
        h("button", {class: "act", type: "button", text: "Cancel", onclick: () => ctx.close()}),
        saveBtn)));
    refresh();
  }

  paint();
  return {update() {}, escape() { return false; }, dispose() {}};
}
