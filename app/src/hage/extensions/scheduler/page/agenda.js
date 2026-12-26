// The Agenda look: fire times grouped as Now, Next hour, Today, Tomorrow and Later. A row opens
// its inspector under the list (the popover of the prototype, drawn in place for now).

import {h} from "./dom.js";
import {readErrorNotes} from "./base.js";
import * as detail from "./detail.js";
import * as form from "./form/index.js";
import * as core from "./form/core.js";
import {runStrip} from "./strip.js";
import {clock, day, rel} from "./time.js";

const GROUPS = ["Now", "Next hour", "Today", "Tomorrow", "Later"];

// `now` and `at` are epoch seconds; `zone` is the schedule's, for the calendar day.
export function bucketOf(at, now, zone) {
  const dt = at - now;
  if (dt < 60) return "Now";
  if (dt < 3600) return "Next hour";
  const today = day(now * 1000, zone), when = day(at * 1000, zone);
  if (when === today) return "Today";
  if (day((now + 86400) * 1000, zone) === when) return "Tomorrow";
  return "Later";
}

export function groupsOf(items, now, zoneOf) {
  const out = new Map(GROUPS.map((g) => [g, []]));
  for (const item of items) {
    if (item.next == null) continue;
    out.get(bucketOf(item.next, now, zoneOf(item))).push(item);
  }
  return out;
}

export function mount(body, ctx, base) {
  let picked = null, insp = null;
  const list = h("div", {class: "sc-agenda"});
  const insRoot = h("div", {class: "sc-insp-slot"});
  body.append(h("div", {class: "sc-table-bar"},
    h("button", {class: "act fill", type: "button", text: "New schedule",
      onclick: (e) => base.openForm({draft: form.newDraft()}, e.currentTarget)})), list, insRoot);

  function closeInsp() {
    if (!insp) return false;
    insp.dispose();
    insp = null;
    picked = null;
    insRoot.replaceChildren();
    return true;
  }

  function open(item, model) {
    if (insp) insp.dispose();
    picked = item.key;
    insp = detail.mount(base, item.x, model, ctx.agentIcon, () => closeInsp(),
      () => core.namesOf(ctx.tasks(), ctx.sessions()));
    insRoot.replaceChildren(insp.el);
    insp.update(item.x, model, ctx.agentIcon);
  }

  function paint(model) {
    const items = [
      ...model.shownSchedules.map((s) => ({kind: "hage", key: s.id, x: s, next: s.next, zone: s.when.zone})),
      ...model.shownAgents.map((a) => ({kind: "agent", key: a.key, x: a, next: a.nextFireAt, zone: model.zone})),
    ];
    const groups = groupsOf(items, model.now, (it) => it.zone);
    const sections = GROUPS.filter((g) => groups.get(g).length).map((g) => h("section", {class: "sc-ag-group"},
      h("h4", {text: g}),
      groups.get(g).map((it) => h("button", {class: `sc-ag-item${it.key === picked ? " on" : ""}`, type: "button",
        onclick: () => { open(it, model); paint(model); }},
        h("span", {class: "sc-ag-when", text: `${clock(it.next * 1000, it.zone)} · ${rel(it.next * 1000, model.now * 1000)}`}),
        h("span", {class: "sc-ag-name", text: it.kind === "hage" ? it.x.name : it.x.prompt || it.x.command || it.x.name || it.x.sessionName || it.key}),
        h("span", {class: "sc-note", text: it.kind === "hage" ? it.x.actionWords : `${it.x.agent} · agent`}),
        it.kind === "hage" ? runStrip(it.x.recentRuns) : null))));
    const empty = sections.length || model.error ? [] : [h("p", {class: "sc-note", text: model.loaded ? "Nothing is scheduled." : "Reading schedules…"})];
    list.replaceChildren(...readErrorNotes(model), ...sections, ...empty);
    if (picked && insp) {
      const item = items.find((it) => it.key === picked);
      if (item) insp.update(item.x, model, ctx.agentIcon);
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
      return closeInsp();
    },
    dispose() {
      if (insp) insp.dispose();
    },
  };
}
