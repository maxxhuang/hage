// The Table look's form: one sheet with When, Action, Owner and Limits. It saves on Add or Save.

import {h} from "../dom.js";
import * as core from "./core.js";
import {ACTION_KINDS, END, MISSED, UNITS, controls, envField, field, forkItems, keptWords, modeItems, previewNode,
  previewer, saveDraft, select, sessionItems, targetButton, zoneItems} from "./shared.js";

export function mountForm(el, ctx, base) {
  const d = ctx.args.draft;
  const sessions = ctx.sessions(), tasks = ctx.tasks();
  let errors = {}, banner = "", saving = false;
  const preview = previewer(base, () => paint());

  const ownerItems = core.ownerOptions(tasks, sessions);
  const zones = zoneItems(d);
  const forkOpts = forkItems(sessions);

  const row = (key, label, control, hint = null) => field(key, label, control, hint, errors[key]);
  const {text, number, area, choose} = controls(paint);

  function whenFields() {
    const w = d.when;
    const out = [row("kind", "When", choose(w, "kind", [["once", "Once"], ["interval", "Every"], ["cron", "On a cron"]]))];
    if (w.kind === "once") {
      out.push(row("at", "At", h("input", {type: "datetime-local", value: w.at ?? "", onchange: (e) => { w.at = e.target.value; paint(); }})));
    } else if (w.kind === "interval") {
      out.push(row("every", "Every", h("span", {class: "sc-inline"}, number(w, "every", {min: 1}), choose(w, "unit", UNITS))));
    } else {
      out.push(row("cron", "Cron", text(w, "cron", {spellcheck: "false"}), "minute hour day month weekday"));
    }
    out.push(row("zone", "Zone", choose(w, "zone", zones)));
    if (w.kind !== "once") {
      out.push(row("ends", "Ends on", h("input", {type: "date", value: w.ends ?? "", onchange: (e) => { w.ends = e.target.value; paint(); }})));
      out.push(row("maxRuns", "Most runs", number(w, "maxRuns", {min: 1, placeholder: "no limit"})));
    }
    preview.refresh(d);
    return h("fieldset", {class: "sc-group"}, h("legend", {text: "When"}), out,
      previewNode(d, preview.value()));
  }

  function actionFields() {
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
      out.push(row("effort", "Effort", text(a, "effort", {placeholder: "agent default", disabled: core.fieldLocked(d, "effort")})));
      out.push(row("mode", "Mode", choose(a, "mode", modeItems(base.model().agentModes, a.agent, a.mode),
        {disabled: core.fieldLocked(d, "mode")})));
      out.push(row("fork", "Start", choose(a, "forkOf", forkOpts, {disabled: core.fieldLocked(d, "fork")})));
      out.push(row("end", "End", choose(a, "end", END), keptWords(d)));
      out.push(row("prompt", "First prompt", area(a, "prompt")));
    } else {
      out.push(row("command", "Command", text(a, "command", {placeholder: "tidy-up --dry-run"})));
      out.push(row("cwd", "Folder", text(a, "cwd", {placeholder: "/path/to/folder"})));
      out.push(envField(a.env, Boolean(d.id), paint));
    }
    return h("fieldset", {class: "sc-group"}, h("legend", {text: "Action"}), out);
  }

  function ownerFields() {
    return h("fieldset", {class: "sc-group"}, h("legend", {text: "Owner and limits"}),
      row("owner", "Owner", select(ownerItems, core.ownerKey(d.owner), (v) => { d.owner = core.ownerFromKey(v); paint(); })),
      row("name", "Name", text(d, "name", {placeholder: "nightly tidy"})),
      row("missed", "Missed slots", choose(d, "missed", MISSED)),
      row("grace", "Grace window (min)", number(d, "grace", {min: 2, max: 120, placeholder: "default"})),
      row("timeout", "Timeout (min)", number(d, "timeout", {min: 1, max: 1440, placeholder: "default"})));
  }

  function submit() {
    errors = {};
    banner = "";
    saveDraft(d, base, ctx, {
      invalid: (problems) => {
        for (const p of problems) errors[p.f] = p.text;
        paint();
      },
      sending: () => { saving = true; },
      refused: (text, f) => {
        saving = false;
        banner = text;
        if (f) errors[f] = text;
        paint();
      },
    });
  }

  function paint() {
    el.replaceChildren(
      h("div", {class: "sc-sheet"},
        h("h3", {text: d.id ? `Edit “${d.name}”` : "New schedule"}),
        banner ? h("div", {class: "sc-banner", role: "alert", text: banner}) : null,
        whenFields(), actionFields(), ownerFields(),
        h("div", {class: "sc-foot"},
          h("button", {class: "act", type: "button", text: "Cancel", onclick: () => ctx.close()}),
          h("button", {class: "act fill", type: "button", disabled: saving, text: d.id ? "Save" : "Add schedule",
            onclick: submit}))));
  }

  paint();
  return {
    update() {},
    escape() {
      return false;
    },
    dispose() {},
  };
}
