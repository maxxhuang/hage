// The schedules page half (#717): the Schedules view, its forms and confirmation, the session tab
// and the clock mark on a session a schedule started. Only the `hage` object is used here.

import * as form from "./page/form/index.js";
import * as mark from "./page/mark.js";
import * as problems from "./page/problems.js";
import * as tab from "./page/tab.js";
import {create} from "./page/base.js";
import {mount as mountView} from "./page/view.js";

export default function register(hage) {
  const base = create(hage);
  const formLayer = hage.layer({key: "form", kind: "modal", mount: (el, ctx) => form.mountForm(el, ctx, base)});
  const confirmLayer = hage.layer({key: "confirm", kind: "modal",
    mount: (el, ctx) => form.mountConfirm(el, ctx, base)});
  const pickLayer = hage.layer({key: "pick", kind: "popover", mount: (el, ctx) => form.mountPick(el, ctx)});
  base.openForm = (args, from = null) => formLayer.open({look: base.look(), ...args}, {from});
  base.openConfirm = (args, from = null) => confirmLayer.open(args, {from});
  base.openPick = (args, anchor) => pickLayer.open(args, {anchor: () => (anchor.isConnected ? anchor : null)});
  const needs = problems.create(hage, {
    open: (id) => base.refresh(null, {force: true}).then(() => {
      const s = base.byId(id);
      if (s) base.openForm({draft: form.draftOf(s)});
    }),
    pause: (id) => base.verb("pause", {schedule: id, reason: "paused by the human"}, {
      text: "Paused.", undo: () => base.verb("resume", {schedule: id}, {text: "Resumed."}),
    }).catch(() => {}),
    restart: (id) => base.verb("new-kept", {schedule: id}, {text: "The next run starts a new kept session."})
      .catch(() => {}),
  });
  hage.watch("overview", {}, (o) => needs.sync(o), {on: ["changed"]});
  hage.view({key: "schedules", title: "Schedules", order: 20, mount: (el, ctx) => mountView(el, ctx, base)});
  hage.panel.tab({
    key: "schedules",
    title: (session) => tab.title(session, base),
    order: 60,
    mount: (el, ctx) => tab.mount(el, ctx, base),
  });
  hage.session.edge("clock", {measure: () => 0, draw: (session, at, ctx) => mark.draw(session, at, ctx)});
}
