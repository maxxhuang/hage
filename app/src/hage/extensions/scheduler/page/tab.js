// The session panel's Schedules tab: the hage schedules this session owns or targets, and its
// agent schedules. Its title counts the rows; the view's Done filter applies here too.

import {h} from "./dom.js";
import {agentState, label} from "./detail.js";
import * as form from "./form/index.js";
import {resumeLineOf, rowsOf, sectionsOf, summaryOf, titleOf} from "./tab-rows.js";
import {clock, rel} from "./time.js";

export function title(session, base) {
  return titleOf(rowsOf(session.id, base.model()));
}

export function mount(el, ctx, base) {
  let sid = ctx.session.id;

  function hageRow({s, role}, model) {
    const next = s.next == null ? "—" : `${clock(s.next * 1000, s.when.zone)} · ${rel(s.next * 1000, model.now * 1000)}`;
    return h("li", {class: "sc-tab-row"},
      h("span", {class: "sc-name", text: s.name}),
      h("span", {class: "sc-note", text: [role, s.actionWords].filter(Boolean).join(" · ")}),
      h("span", {class: `flag sc-st st-${s.state === "active" ? "ok" : s.state === "paused" ? "caution" : "faint"}`, text: s.state}),
      h("span", {class: "sc-num", text: next}),
      h("span", {class: "sc-tab-acts"},
        s.state === "active" ? h("button", {class: "act", type: "button", text: "Pause",
          onclick: () => base.verb("pause", {schedule: s.id, reason: "paused by the human"}, {text: "Paused."}).catch(() => {})}) : null,
        s.state === "paused" ? h("button", {class: "act", type: "button", text: "Resume",
          onclick: () => base.verb("resume", {schedule: s.id}, {text: "Resumed."}).catch(() => {})}) : null,
        h("button", {class: "act", type: "button", text: "Edit",
          onclick: (e) => base.openForm({draft: form.draftOf(s)}, e.currentTarget)}),
        h("button", {class: "act stop", type: "button", text: "Delete",
          onclick: (e) => base.openConfirm({schedule: s}, e.currentTarget)})));
  }

  function agentRow(a) {
    return h("li", {class: "sc-tab-row sc-agent"},
      h("span", {class: "sc-name", text: label(a)}),
      h("span", {class: "sc-note", text: `${a.source} · agent`}),
      h("span", {class: `flag sc-st st-${agentState(a).tone}`, text: agentState(a).text}),
      h("span", {class: "sc-tab-acts"},
        h("button", {class: "act", type: "button", text: "Open turn",
          onclick: () => base.openSession(sid, "conversation")})));
  }

  function paint() {
    const model = base.model();
    const rows = rowsOf(sid, model, {done: base.filter.tabDone});
    const items = [
      ...rows.hage.map((r) => ({next: r.s.next, zone: r.s.when.zone, owner: r.s.owner, node: hageRow(r, model)})),
      ...rows.agents.map((a) => ({next: a.nextFireAt, zone: model.zone, owner: null, node: agentRow(a)})),
    ].sort((a, b) => (a.next ?? Infinity) - (b.next ?? Infinity));
    const sections = sectionsOf(base.look(), items, model.now);
    const done = base.filter.tabDone;
    const doneChip = h("button", {class: `sc-chip${done ? " on" : ""}`, type: "button", "aria-pressed": done ? "true" : "false",
      text: "Done", onclick: () => { base.filter.tabDone = !base.filter.tabDone; paint(); }});
    const note = model.loaded ? "No schedule owns or targets this session." : "Reading schedules…";
    el.replaceChildren(
      h("div", {class: "sc-tab"},
        h("div", {class: "sc-tab-head"},
          h("span", {class: "sc-note", text: model.loaded ? summaryOf(rows) : ""}),
          doneChip,
          h("button", {class: "act fill", type: "button", text: "New schedule",
            onclick: (e) => base.openForm({draft: form.newDraft(sid)}, e.currentTarget)})),
        model.error ? h("p", {class: "sc-note", text: `Could not read schedules: ${model.error}`}) : null,
        items.length
          ? sections.map((sec) => h("section", {class: "sc-tab-sec"},
            sec.label ? h("h4", {text: sec.label}) : null,
            h("ul", {class: "sc-tab-list"}, sec.items.map((i) => i.node))))
          : model.error ? null : h("p", {class: "sc-note", text: note}),
        resumeLineOf(rows.agents) ? h("p", {class: "sc-note sc-resume", text: resumeLineOf(rows.agents)}) : null));
  }

  let painted = base.paintKey(sid);
  paint();
  return {
    update(c) {
      sid = c.session.id;
      base.refresh(c.redraw);
      const key = base.paintKey(sid);
      if (key === painted) return;
      painted = key;
      paint();
    },
    dispose() {},
  };
}
