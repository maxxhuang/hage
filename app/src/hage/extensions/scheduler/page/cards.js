// The Cards look: one card per schedule, grouped by owner. A card opens its inspector in place.

import {h} from "./dom.js";
import {readErrorNotes} from "./base.js";
import * as detail from "./detail.js";
import * as form from "./form/index.js";
import * as core from "./form/core.js";
import {runStrip} from "./strip.js";
import {clock, day, rel} from "./time.js";

export function ownerGroup(owner, tasks = {}, sessions = {}) {
  if (!owner || owner.kind === "global") return {key: "global", label: "Global"};
  if (owner.kind === "task") return {key: `task:${owner.id}`, label: `Task ${tasks[owner.id] || owner.id}`};
  return {key: `session:${owner.id}`, label: `Session ${sessions[owner.id] || owner.id}`, hint: owner.id};
}

export function groupCards(schedules, tasks = {}, sessions = {}) {
  const groups = new Map();
  for (const s of schedules) {
    const g = ownerGroup(s.owner, tasks, sessions);
    if (!groups.has(g.key)) groups.set(g.key, {label: g.label, hint: g.hint, items: []});
    groups.get(g.key).items.push(s);
  }
  return [...groups.values()];
}

const nameMap = (list, name) => Object.fromEntries(list.map((x) => [x.id, name(x)]));

export function mount(body, ctx, base) {
  let open = null, insp = null;
  const grid = h("div", {class: "sc-cards"});
  body.append(h("div", {class: "sc-table-bar"},
    h("button", {class: "act fill", type: "button", text: "New schedule",
      onclick: (e) => base.openForm({draft: form.newDraft()}, e.currentTarget)})), grid);

  function close() {
    if (!insp) return false;
    insp.dispose();
    insp = null;
    open = null;
    paint(base.model());
    return true;
  }

  function paint(model) {
    const groups = groupCards(model.shownSchedules, nameMap(ctx.tasks(), (t) => t.name),
      nameMap(ctx.sessions(), core.sessionLabel));
    grid.replaceChildren(...readErrorNotes(model), ...(groups.length ? groups : [{label: "", items: []}]).map((g) => h("section", {class: "sc-card-group"},
      g.label ? h("h4", {text: g.label, title: g.hint}) : null,
      g.items.map((s) => {
        const at = s.next == null ? "—" : `${clock(s.next * 1000, s.when.zone)} · ${rel(s.next * 1000, model.now * 1000)}`;
        const card = h("button", {class: `sc-card${open === s.id ? " on" : ""}`, type: "button",
          onclick: () => {
            if (open === s.id) { close(); return; }
            if (insp) insp.dispose();
            open = s.id;
            insp = detail.mount(base, s, model, ctx.agentIcon, () => close(),
              () => core.namesOf(ctx.tasks(), ctx.sessions()));
            paint(model);
          }},
          h("span", {class: "sc-name", text: s.name}),
          h("span", {class: "sc-note", text: s.whenWords}),
          h("span", {class: "sc-num", text: at}),
          h("span", {class: `flag sc-st st-${s.state === "active" ? "ok" : s.state === "paused" ? "caution" : "faint"}`, text: s.state}),
          runStrip(s.recentRuns));
        return open === s.id && insp ? h("div", {class: "sc-card-open"}, card, insp.el) : card;
      }))));
    if (insp && open) {
      const s = model.shownSchedules.find((x) => x.id === open);
      if (s) insp.update(s, model, ctx.agentIcon);
    }
  }

  paint(base.model());
  return {
    update(c) {
      ctx = c;
      base.refresh(c.redraw);
      paint(base.model());
    },
    escape() {
      return close();
    },
    dispose() {
      if (insp) insp.dispose();
    },
  };
}
