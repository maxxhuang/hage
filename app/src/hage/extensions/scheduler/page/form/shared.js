// What the three forms share on the page: the save, the daemon's next fires, the preview block and
// the option lists. No look is drawn here.

import {h} from "../dom.js";
import {stamp} from "../time.js";
import * as core from "./core.js";

export const ACTION_KINDS = [["prompt", "Prompt a session"], ["message", "Message a session"],
  ["spawn", "Prompt a new session each run"], ["kept", "Prompt a kept session"], ["command", "Run a command"]];
export const MISSED = [["catchUp", "Catch up once"], ["skip", "Skip"]];
export const UNITS = [["h", "hours"], ["min", "minutes"]];

export const EFFORT = [["", "agent default"], ["low", "low"], ["medium", "medium"], ["high", "high"], ["xhigh", "xhigh"]];

export const END = [["forget", "Forget the session when it succeeds"], ["archive", "Archive it"], ["leave", "Leave it open"]];
export const endLabel = (end) => (END.find(([v]) => v === (end || "forget")) || END[0])[1];

// The mode choices of an agent: its modes, its default first, and "agent default" as the empty
// choice. A saved mode the agent no longer lists stays as a choice, so it is not lost on save.
export function modeItems(agents, agent, current = "") {
  const info = agents?.[agent];
  const modes = info ? info.modes.filter((m) => m !== info.default) : [];
  if (info?.modes.includes(info.default)) modes.unshift(info.default);
  if (current && !modes.includes(current)) modes.push(current);
  return [["", "agent default"], ...modes.map((m) => [m, m])];
}

export const sessionItems = (sessions) => [["", "Pick a session"], ...sessions.map((s) => [s.id, core.sessionLabel(s)])];
export const forkItems = (sessions) => [["", "A blank session"],
  ...sessions.map((s) => [s.id, `fork of ${core.sessionLabel(s)}`])];

// The words under a kept session's fields: it lasts until the schedule is deleted or done.
export const keptWords = (d) => {
  if (d.action.kind !== "kept") return null;
  return core.sessionStarted(d)
    ? "Kept until this schedule is deleted or done. It has started, so its agent, model, effort, mode and start are fixed."
    : "Kept until this schedule is deleted or done. Its first run starts it.";
};


// The Session field of a prompt or a message: a button that asks hage for a session (level 118).
// `before` runs at the press, `after` once a session is picked.
export function targetButton(hage, a, {disabled = false, sessions = [], before = null, after = null} = {}) {
  return h("button", {class: "act", type: "button", disabled, text: core.targetLabel(a, sessions),
    onclick: () => {
      if (before) before();
      core.pickTarget(hage, a).then((picked) => { if (picked && after) after(); });
    }});
}

export function zoneItems(d) {
  const zones = [...new Set([d.when.zone, core.machineZone(), "UTC", "Asia/Taipei", "Europe/London", "America/Los_Angeles"])];
  return zones.map((z) => [z, z]);
}

// The daemon takes the draft's `add` or `edit`; the promise rejects with the daemon's refusal.
export function save(d, base) {
  return d.id
    ? base.verb("edit", {schedule: d.id, changes: core.editChanges(d)}, {text: "Schedule saved."})
    : base.verb("add", {spec: core.addSpec(d)}, {text: (s) => `Schedule ${s.name} added.`});
}

// A form's save: the draft's problems stop it; the daemon's refusal comes with the field it names
// (`fieldOfRefusal`), when it names one.
export function saveDraft(d, base, ctx, {invalid, sending, refused}) {
  const problems = core.problems(d);
  if (problems.length) return invalid(problems);
  sending();
  save(d, base).then(() => ctx.close(), (e) => {
    const text = e.message || String(e);
    refused(text, core.fieldOfRefusal(text));
  });
}

const option = (value, text, current) => h("option", {value, text, selected: String(current) === String(value)});

export function select(items, value, onchange, props = {}) {
  return h("select", {...props, onchange: (e) => onchange(e.target.value)}, items.map(([v, t]) => option(v, t, value)));
}

// One labelled row of a form: its control, a hint, and the problem shown under it.
export function field(f, label, control, hint = null, err = null) {
  return h("div", {class: "sc-field", dataset: {f}},
    h("label", {class: "sc-lab"}, label, control),
    hint ? h("span", {class: "sc-note", text: hint}) : null,
    err ? h("span", {class: "sc-err", role: "alert", text: err}) : null);
}

// The inputs both looks draw. A value is written as it is typed, and a change repaints the form.
export function controls(paint) {
  const text = (obj, key, props = {}) => h("input", {type: "text", value: obj[key] ?? "", ...props,
    oninput: (e) => { obj[key] = e.target.value; }, onchange: () => paint()});
  const number = (obj, key, props = {}) => h("input", {type: "number", value: obj[key] ?? "", ...props,
    oninput: (e) => { obj[key] = e.target.value; }, onchange: () => paint()});
  const area = (obj, key, props = {}) => h("textarea", {rows: 3, value: obj[key] ?? "", ...props,
    oninput: (e) => { obj[key] = e.target.value; }, onchange: () => paint()});
  const choose = (obj, key, items, props = {}) => select(items, obj[key], (v) => { obj[key] = v; paint(); }, props);
  return {text, number, area, choose};
}

// The command's environment, one NAME and value per row. Edit keeps it (the daemon takes none).
export function envField(pairs, locked, paint) {
  const rows = pairs.map(([k, v], i) => h("div", {class: "sc-env-row"},
    h("input", {type: "text", value: k, placeholder: "NAME", class: "sc-mono", disabled: locked, "aria-label": "Variable name",
      oninput: (e) => { pairs[i][0] = e.target.value; }, onchange: () => paint()}),
    h("input", {type: "text", value: v, placeholder: "value", class: "sc-mono", disabled: locked, "aria-label": "Variable value",
      oninput: (e) => { pairs[i][1] = e.target.value; }, onchange: () => paint()}),
    locked ? null : h("button", {class: "act", type: "button", text: "Remove", onclick: () => {
      pairs.splice(i, 1);
      if (!pairs.length) pairs.push(["", ""]);
      paint();
    }})));
  return h("div", {class: "sc-field", dataset: {f: "env"}},
    h("span", {class: "sc-lab", text: "Environment"}), rows,
    locked ? h("span", {class: "sc-note", text: "Edit keeps the environment; a new schedule takes its own."})
      : h("button", {class: "act", type: "button", text: "Add variable", onclick: () => { pairs.push(["", ""]); paint(); }}));
}

// The next fires of a draft's when, asked of the daemon only when the when changes. `value()` is
// {times}, {error}, or null while it has no answer; `onChange` runs when an answer arrives.
export function previewer(base, onChange) {
  let key = null, answer = null;
  return {
    value: () => answer,
    refresh(d) {
      const when = core.whenPayload(d);
      const next = when ? JSON.stringify(when) : null;
      if (next === key) return;
      key = next;
      answer = null;
      if (!when) return;
      const asked = next;
      const late = (value) => {
        if (key !== asked) return;
        answer = value;
        onChange();
      };
      base.hage.call("preview", {when}).then(late, (e) => late({error: e.message || String(e)}));
    },
  };
}

export function previewNode(d, answer) {
  return h("div", {class: "sc-preview"},
    h("div", {class: "sc-words", text: core.whenWords(d.when)}),
    answer && !answer.error
      ? h("ol", {class: "sc-times"}, answer.times.map((t) => h("li", {text: stamp(t * 1000, d.when.zone)})))
      : h("span", {class: "sc-note", text: answer?.error || "Set a time to see the next fires."}));
}
