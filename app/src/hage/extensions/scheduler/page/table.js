// The Table look (the default): every schedule and agent schedule in one table, sorted by next
// fire, and an inspector on the right for the row picked.

import {h} from "./dom.js";
import {readErrorNotes} from "./base.js";
import * as detail from "./detail.js";
import * as form from "./form/index.js";
import * as core from "./form/core.js";
import {clock, day, rel, clip} from "./time.js";

const STATE_TONE = {active: "ok", paused: "caution", done: "faint"};
export const COLUMNS = ["Name", "Source", "When", "Next fire", "Last run", "Owner", "Action", "State"];

function rowsOf(model) {
  const hage = model.shownSchedules.map((s) => ({kind: "hage", key: s.id, x: s, next: s.next}));
  const agents = model.shownAgents.map((a) => ({kind: "agent", key: a.key, x: a, next: a.nextFireAt}));
  return [...hage, ...agents].sort((a, b) => (a.next ?? Infinity) - (b.next ?? Infinity));
}

function nextText(item, model) {
  if (item.next == null) return "—";
  const at = item.next * 1000, zone = item.kind === "hage" ? item.x.when.zone : model.zone;
  return `${day(at, zone)} ${clock(at, zone)} · ${rel(at, model.now * 1000)}`;
}

function lastText(s) {
  const r = s.lastRun;
  if (!r) return "never";
  return `${r.state} · ${rel(r.startedAt ? r.startedAt * 1000 : Date.now(), Date.now())}`;
}

export function mount(body, ctx, base) {
  let picked = null, insp = null;
  const notes = h("div");
  const wrap = h("div", {class: "sc-table-wrap"}, notes);
  const insRoot = h("div", {class: "sc-insp-slot"});
  const newBtn = h("button", {class: "act fill", type: "button", text: "New schedule",
    onclick: (e) => base.openForm({draft: form.newDraft()}, e.currentTarget)});
  body.append(h("div", {class: "sc-table-bar"}, newBtn), h("div", {class: "sc-table-split"}, wrap, insRoot));

  function closeInsp() {
    if (insp) insp.dispose();
    insp = null;
    picked = null;
    insRoot.replaceChildren();
    paintRows(base.model());
    return true;
  }

  function openInsp(item, model) {
    if (insp) insp.dispose();
    picked = item.key;
    insp = detail.mount(base, item.x, model, ctx.agentIcon, () => closeInsp(),
      () => core.namesOf(ctx.tasks(), ctx.sessions()));
    insRoot.replaceChildren(insp.el);
    insp.update(item.x, model, ctx.agentIcon);
  }

  // A row's handler reads the schedule at the click: a row kept from an earlier paint holds no stale copy.
  function pickKey(key) {
    const model = base.model();
    const item = rowsOf(model).find((r) => r.key === key);
    if (!item) return;
    openInsp(item, model);
    paintRows(model);
  }

  function paintRows(model) {
    notes.replaceChildren(...readErrorNotes(model));
    const names = core.namesOf(ctx.tasks(), ctx.sessions());
    const rows = rowsOf(model);
    if (!rows.length) {
      const empty = model.error ? [] : [h("p", {class: "sc-note", text: model.loaded ? "No schedule yet. Make one with New schedule." : "Reading schedules…"})];
      wrap.replaceChildren(notes, ...empty);
      return;
    }
    const head = h("thead", {}, h("tr", {},
      COLUMNS.map((t) => h("th", {scope: "col", text: t}))));
    const tr = rows.map((item) => {
      const sel = item.key === picked;
      if (item.kind === "hage") {
        const s = item.x;
        return h("tr", {class: `sc-row${sel ? " on" : ""}`, tabindex: "0", dataset: {key: s.id},
          onclick: () => pickKey(item.key),
          onkeydown: (e) => { if (e.key === "Enter") e.currentTarget.click(); }},
          h("td", {class: "sc-name", text: clip(s.name, 40)}),
          h("td", {}, detail.sourceMark(s, ctx.agentIcon)),
          h("td", {text: s.whenWords}),
          h("td", {class: "sc-num", text: nextText(item, model)}),
          h("td", {text: lastText(s)}),
          h("td", {text: core.ownerWords(s.owner, names), title: s.owner?.kind === "session" ? s.owner.id : null}),
          h("td", {text: s.actionWords}),
          h("td", {}, h("span", {class: `flag sc-st st-${STATE_TONE[s.state] || "faint"}`, text: s.state})));
      }
      const a = item.x;
      return h("tr", {class: `sc-row sc-agent${sel ? " on" : ""}`, tabindex: "0", dataset: {key: a.key},
        onclick: () => pickKey(item.key),
        onkeydown: (e) => { if (e.key === "Enter") e.currentTarget.click(); }},
        h("td", {class: "sc-name", text: clip(detail.label(a), 40)}),
        h("td", {}, detail.sourceMark(a, ctx.agentIcon)),
        h("td", {text: detail.agentTrigger(a, model.zone) || (a.recurring ? "recurring" : "once")}),
        h("td", {class: "sc-num", text: nextText(item, model)}),
        h("td", {text: "—"}),
        h("td", {text: a.sessionName}),
        h("td", {text: "agent"}),
        h("td", {}, h("span", {class: `flag sc-st st-${detail.agentState(a).tone}`, text: detail.agentState(a).text})));
    });
    const body = wrap.querySelector(":scope > table > tbody");
    if (!body) {
      wrap.replaceChildren(notes, h("table", {class: "sc-table"}, head, h("tbody", {}, tr)));
      return;
    }
    base.hage.keep(body, tr, (n) => n.dataset?.key);
  }

  function sync(model) {
    paintRows(model);
    if (picked) {
      const item = rowsOf(model).find((r) => r.key === picked);
      if (!item) closeInsp();
      else if (insp) insp.update(item.x, model, ctx.agentIcon);
    }
  }

  sync(base.model());
  return {
    update(c) {
      ctx = c;
      base.refresh(c.redraw);
      sync(base.model());
    },
    escape() {
      return insp ? closeInsp() : false;
    },
    dispose() {
      if (insp) insp.dispose();
    },
  };
}
