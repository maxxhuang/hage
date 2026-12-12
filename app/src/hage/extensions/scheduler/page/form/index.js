// The schedule form, by look: the Table's sheet, the Agenda's sentence and the Cards' stepper. The
// shared core and the daemon's save are in core.js and shared.js. The Delete confirmation is here.

import {h} from "../dom.js";
import * as agenda from "./agenda.js";
import * as cards from "./cards.js";
import * as sheet from "./sheet.js";

export * from "./core.js";
export {mountPick} from "./agenda.js";

const FORMS = {table: sheet.mountForm, agenda: agenda.mountForm, cards: cards.mountForm};

export function mountForm(el, ctx, base) {
  return (FORMS[ctx.args.look] || sheet.mountForm)(el, ctx, base);
}

export function mountConfirm(el, ctx, base) {
  const s = ctx.args.schedule;
  let note = "";
  const paint = () => el.replaceChildren(h("div", {class: "sc-sheet sc-confirm"},
    h("h3", {text: `Delete “${s.name}”?`}),
    h("p", {class: "sc-note", text: "Its runs are deleted. A run in progress is cancelled first; its session and turn stay."}),
    note ? h("div", {class: "sc-banner", role: "alert", text: note}) : null,
    h("div", {class: "sc-foot"},
      h("button", {class: "act", type: "button", text: "Cancel", onclick: () => ctx.close()}),
      h("button", {class: "act stop", type: "button", text: "Delete", onclick: () => {
        base.verb("delete", {schedule: s.id}, {text: (out) => out.text}).then(() => ctx.close(), (e) => {
          note = e.message || String(e);
          paint();
        });
      }}))));
  paint();
  return {update() {}, dispose() {}};
}
