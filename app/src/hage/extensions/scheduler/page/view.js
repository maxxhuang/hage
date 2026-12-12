// The Schedules view: its header (the switch, the caps, the filters, the look) and the look's body.
// A look is a module with `mount(body, ctx, base) → {update(ctx), escape?(), dispose?()}`.

import {h} from "./dom.js";
import * as agenda from "./agenda.js";
import * as cards from "./cards.js";
import * as table from "./table.js";

const LOOK_MODULES = {table, agenda, cards};

function chip(label, on, press) {
  return h("button", {
    class: `sc-chip${on ? " on" : ""}`, type: "button", "aria-pressed": on ? "true" : "false",
    onclick: press, text: label,
  });
}

function segmented(base, redraw) {
  const buttons = base.LOOKS.map(([key, label]) => h("button", {
    type: "button", dataset: {look: key}, text: label,
    onclick: () => { base.setLook(key); redraw(); },
  }));
  const group = h("div", {class: "ctl sc-ctl"}, h("div", {class: "grp", role: "group", "aria-label": "Look"}, buttons));
  return {el: group, sync: () => buttons.forEach((b) => {
    b.classList.toggle("on", b.dataset.look === base.look());
  })};
}

export function mount(el, ctx, base) {
  const body = h("div", {class: "sc-body"});
  const banner = h("div", {class: "sc-banner", role: "status", hidden: true});
  const counts = h("span", {class: "sc-caps"});
  const onOff = h("button", {class: "act sc-switch", type: "button", role: "switch"});
  const doneChip = h("button", {class: "sc-chip", type: "button", "aria-pressed": "false"});
  const stateChipOf = new Map(base.AGENT_STATES.map(([key, label]) => [key, chip(label, false, () => {
    const on = base.filter.agentStates.includes(key);
    base.filter.agentStates = on ? base.filter.agentStates.filter((k) => k !== key) : [...base.filter.agentStates, key];
    ctx.redraw();
  })]));
  const stateChips = h("span", {class: "sc-chips", role: "group", "aria-label": "Agent schedules"}, [...stateChipOf.values()]);
  const seg = segmented(base, () => ctx.redraw());
  const head = h("header", {class: "sc-head"},
    h("div", {class: "sc-title"},
      h("h2", {text: "Schedules"}),
      h("label", {class: "sc-switchline"}, onOff, h("span", {class: "sc-switchtext", text: "Schedules on"}),
        h("span", {class: "sc-note", text: "hage schedules only"}))),
    h("div", {class: "sc-bar"}, counts, doneChip, stateChips, seg.el));
  el.replaceChildren(head, banner, body);

  let current = null, lookName = null, painted = null;

  function sync(c) {
    const m = base.model();
    onOff.textContent = m.switch ? "On" : "Off";
    onOff.setAttribute("aria-checked", m.switch ? "true" : "false");
    onOff.dataset.on = m.switch ? "1" : "0";
    onOff.onclick = () => base.verb(m.switch ? "off" : "on", {}, {
      text: m.switch ? "Schedules are off. No schedule fires." : "Schedules are on.",
      undo: () => base.verb(m.switch ? "on" : "off", {}).then(() => base.refresh(c.redraw, {force: true})),
    }).then(() => base.refresh(c.redraw, {force: true}), () => {});
    counts.textContent = `Runs ${m.caps.runs.running} of ${m.caps.runs.max} · Schedule sessions ${m.caps.spawned.live} of ${m.caps.spawned.max}`;
    banner.hidden = m.keptUp.ok;
    banner.textContent = m.keptUp.ok ? "" : `Schedules fire only while hage runs: ${m.keptUp.text}`;
    doneChip.textContent = "Done";
    doneChip.setAttribute("aria-pressed", base.filter.done ? "true" : "false");
    doneChip.classList.toggle("on", base.filter.done);
    doneChip.onclick = () => { base.filter.done = !base.filter.done; c.redraw(); };
    for (const [key, el] of stateChipOf) {
      const on = base.filter.agentStates.includes(key);
      el.classList.toggle("on", on);
      el.setAttribute("aria-pressed", on ? "true" : "false");
    }
    seg.sync();
  }

  return {
    update(c) {
      base.refresh(c.redraw);
      const key = base.paintKey(c.sessions().map((s) => [s.id, s.name || s.line || null]), c.tasks().map((t) => [t.id, t.name]));
      if (key === painted) return;
      painted = key;
      sync(c);
      const name = base.look();
      if (lookName !== name) {
        current?.dispose?.();
        body.replaceChildren();
        current = LOOK_MODULES[name].mount(body, c, base);
        lookName = name;
      }
      current?.update?.(c);
    },
    escape() {
      return Boolean(current?.escape?.());
    },
    dispose() {
      current?.dispose?.();
    },
  };
}
