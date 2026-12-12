// The Cards look's form: four steps, When, Do, Owner & limits, and a Review in plain words. Next
// stops on a step with a problem and shows it; Save waits for the last problem to go.

import {h} from "../dom.js";
import * as core from "./core.js";
import {ACTION_KINDS, END, EFFORT, MISSED, UNITS, controls, endLabel, envField, field, forkItems, keptWords, modeItems,
  previewNode, previewer, saveDraft, select, sessionItems, targetButton, zoneItems} from "./shared.js";

const STEPS = ["When", "Do", "Owner & limits", "Review"];
const SLIDE = 40;

// The Review's rows in plain words. A new or kept session shows its end of run after its action.
export function reviewRows(d, names) {
  const a = d.action;
  const rows = [["Name", d.name || "—"], ["When", core.whenWords(d.when)], ["Do", core.actionWords(a, names)]];
  if (core.isSession(a)) rows.push(["End", endLabel(a.end)]);
  return [...rows, ["Owner", core.ownerWords(d.owner, names)], ["Missed", d.missed === "skip" ? "skip" : "catch up"],
    ["Grace", d.grace ? `${d.grace} min` : "default"], ["Timeout", d.timeout ? `${d.timeout} min` : "default"]];
}

export function mountForm(el, ctx, base) {
  const d = ctx.args.draft;
  const sessions = ctx.sessions(), tasks = ctx.tasks(), names = core.namesOf(tasks, sessions);
  const preview = previewer(base, () => paint());
  let step = 0, showErrors = false, banner = "", saving = false, refused = null, fields = null;
  const slide = base.hage.motion.spring((v) => {
    if (!fields) return;
    fields.style.transform = Math.abs(v) < 0.05 ? "" : `translateX(${v.toFixed(2)}px)`;
    fields.style.opacity = String(Math.max(0, 1 - Math.abs(v) / 60));
  });

  const fieldErr = (f) => {
    if (refused && refused.f === f) return refused.text;
    return showErrors ? core.problems(d).find((p) => p.f === f)?.text ?? null : null;
  };
  const row = (f, label, control, hint = null) => field(f, label, control, hint, fieldErr(f));
  const {text, number, area, choose} = controls(paint);

  function whenStep() {
    const w = d.when, preset = core.presetOf(w);
    const out = [row("kind", "Repeat", select(core.PRESETS, preset, (v) => { core.applyPreset(w, v); paint(); }))];
    if (w.kind === "once") {
      out.push(row("at", "At", h("input", {type: "datetime-local", value: w.at ?? "", onchange: (e) => { w.at = e.target.value; paint(); }})));
    } else if (w.kind === "interval") {
      out.push(row("every", "Every", h("span", {class: "sc-inline"}, number(w, "every", {min: 1}), choose(w, "unit", UNITS))));
    } else if (preset === "cron") {
      out.push(row("cron", "Cron", text(w, "cron", {spellcheck: "false"}), "minute hour day month weekday"));
    } else {
      out.push(row("cron", "At", h("input", {type: "time", value: core.cronTime(w.cron), onchange: (e) => {
        w.cron = core.setCronTime(w.cron, e.target.value);
        paint();
      }})));
    }
    out.push(row("zone", "Zone", choose(w, "zone", zoneItems(d))));
    if (w.kind !== "once") {
      out.push(row("ends", "Ends on", h("input", {type: "date", value: w.ends ?? "", onchange: (e) => { w.ends = e.target.value; paint(); }})));
      out.push(row("maxRuns", "Most runs", number(w, "maxRuns", {min: 1, placeholder: "no limit"})));
    }
    return out;
  }

  function doStep() {
    const a = d.action;
    const out = [row("kind", "Do", choose(a, "kind", ACTION_KINDS, {disabled: Boolean(d.id)}))];
    if (a.kind === "prompt" || a.kind === "message") {
      out.push(row("target", a.kind === "prompt" ? "Session" : "To", targetButton(base.hage, a,
        {sessions, after: paint})));
      out.push(row("text", a.kind === "prompt" ? "Prompt" : "Message", area(a, "text")));
    } else if (core.isSession(a)) {
      out.push(row("agent", "Agent", text(a, "agent", {placeholder: "claude", disabled: core.fieldLocked(d, "agent")})));
      out.push(row("cwd", "Folder", text(a, "cwd", {disabled: Boolean(d.id), placeholder: "/path/to/folder"})));
      out.push(row("model", "Model", text(a, "model", {placeholder: "agent default", disabled: core.fieldLocked(d, "model")})));
      out.push(row("effort", "Effort", select(EFFORT, a.effort, (v) => { a.effort = v; paint(); },
        {disabled: core.fieldLocked(d, "effort")})));
      out.push(row("mode", "Mode", choose(a, "mode", modeItems(base.model().agentModes, a.agent, a.mode),
        {disabled: core.fieldLocked(d, "mode")})));
      out.push(row("start", "Start", choose(a, "forkOf", forkItems(sessions), {disabled: core.fieldLocked(d, "fork")})));
      out.push(row("end", "End", choose(a, "end", END), keptWords(d)));
      out.push(row("prompt", "First prompt", area(a, "prompt")));
    } else {
      out.push(row("command", "Command", text(a, "command", {class: "sc-mono", placeholder: "one shell string"})));
      out.push(row("cwd", "Folder", text(a, "cwd", {placeholder: "/path/to/folder"})));
      out.push(envField(a.env, Boolean(d.id), paint));
    }
    return out;
  }

  function limitsStep() {
    return [row("owner", "Owner", select(core.ownerOptions(tasks, sessions), core.ownerKey(d.owner),
      (v) => { d.owner = core.ownerFromKey(v); paint(); })),
    row("name", "Name", text(d, "name", {placeholder: "nightly tidy"})),
    row("missed", "Missed slots", choose(d, "missed", MISSED)),
    row("grace", "Grace window (min)", number(d, "grace", {min: 2, max: 120, placeholder: "default"}), "from 2 to 120"),
    row("timeout", "Timeout (min)", number(d, "timeout", {min: 1, max: 1440, placeholder: "default"}), "from 1 to 1440")];
  }

  function reviewStep() {
    return [h("dl", {class: "sc-review"}, reviewRows(d, names).flatMap(([k, v]) => [h("dt", {text: k}), h("dd", {text: v})])),
      previewNode(d, preview.value())];
  }

  const bodies = [whenStep, doStep, limitsStep, reviewStep];

  // Forward stops at the first step with a problem, and shows it there.
  function goTo(i) {
    const probs = core.problemsByStep(d);
    let target = i;
    for (let s = step; s < i; s++) if (probs[s].length) { target = s; break; }
    const blocked = target !== i;
    if (target === step) {
      showErrors = showErrors || blocked;
      return paint();
    }
    const dir = target > step ? 1 : -1;
    step = target;
    showErrors = blocked;
    refused = null;
    paint();
    if (!base.hage.motion.reduced()) {
      slide.set(Math.max(-SLIDE, Math.min(SLIDE, slide.value + dir * SLIDE)));
      slide.to(0, {response: 0.34});
    }
  }

  function submit() {
    showErrors = true;
    saveDraft(d, base, ctx, {
      invalid: () => paint(),
      sending: () => {
        saving = true;
        banner = "";
        paint();
      },
      refused: (text, f) => {
        saving = false;
        banner = text;
        refused = f ? {f, text} : null;
        if (f && core.STEP_OF[f] !== undefined) step = core.STEP_OF[f];
        paint();
      },
    });
  }

  function paint() {
    const last = STEPS.length - 1;
    const all = core.problems(d);
    const footer = h("div", {class: "sc-foot"},
      h("span", {class: "sc-grow"}),
      step ? h("button", {class: "act", type: "button", text: "Back", onclick: () => goTo(step - 1)}) : null,
      h("button", {class: "act", type: "button", text: "Cancel", onclick: () => ctx.close()}),
      step < last
        ? h("button", {class: "act fill", type: "button", text: "Next", onclick: () => goTo(step + 1)})
        : h("button", {class: "act fill", type: "button", disabled: saving || all.length > 0,
          title: all.length ? `First: ${all[0].text}` : "", text: d.id ? "Save" : "Add schedule", onclick: submit}));
    const reviewProblems = step === last && all.length
      ? h("ul", {class: "sc-probs", role: "alert"}, all.map((p) => h("li", {text: p.text}))) : null;
    el.replaceChildren(h("div", {class: "sc-form sc-form-cards"},
      h("div", {class: "sc-formh"}, h("h3", {text: d.id ? `Edit “${d.name}”` : "New schedule"}),
        h("span", {class: "sc-quiet sc-num", text: `Step ${step + 1} of ${STEPS.length}`})),
      h("div", {class: "ctl sc-ctl sc-steps"}, h("div", {class: "grp", role: "tablist", "aria-label": "Steps"},
        STEPS.map((t, i) => h("button", {type: "button", role: "tab", "aria-selected": String(i === step),
          class: `${i === step ? "on" : ""}${i < step ? " past" : ""}`, onclick: () => goTo(i)},
        h("span", {class: "sc-sn", text: i < step ? "✓" : String(i + 1)}), t)))),
      banner ? h("div", {class: "sc-banner", role: "alert", text: banner}) : null,
      h("div", {class: "sc-fbody"},
        h("div", {class: "sc-fields"}, bodies[step](), reviewProblems),
        step === last ? null : h("aside", {class: "sc-prevbox"}, previewNode(d, preview.value()))),
      footer));
    fields = el.querySelector(".sc-fields");
    preview.refresh(d);
  }

  paint();
  return {update() {}, escape() { return false; }, dispose() {}};
}
