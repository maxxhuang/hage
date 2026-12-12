// The Assistant in hage web: the Rail (a column at the right edge with the queue and the chat)
// and the Desk (the queue as a full page). Opening a session's view sees its loose ends and reads
// its result to review; that section draws nothing. Settings has a Promotion rules tab and an Acting rules tab.
//
// `RAIL` is what the Rail draws beyond the queue: buttons under an item (`actions`), parts of the
// header (`header`) and sections under the queue (`folds`).

import {actingTab, makeRuleLayer} from "./acting-rules.js";
import {actingParts} from "./acts.js";
import {promotionTab} from "./promotion.js";
import {mountRail} from "./rail.js";
import {registerDesk} from "./desk.js";
import {sendActions} from "./send.js";
import {sentParts} from "./sent.js";

// Session id -> the attention last told, so one open sends one call.
const told = new Map();
// The "Make a rule from this reply" modal, made at register.
let makeRule = null;

const send = sendActions((api, text) => copy(api, text));

export const RAIL = {
  actions: [
    {key: "acting", draw: (item, api) => acting?.action.draw(item, api) ?? null},
    {key: "open", draw: (item, api) => api.html("button", {class: "act", type: "button", text: "Open session",
      title: "bring its node to the centre of the field and open its Conversation",
      onclick: (e) => api.go(item, e.currentTarget.closest("li"))})},
    send.send,
    send.focus,
    {key: "copy", draw: (item, api) => (item.kind === "ask" ? null : api.html("button", {class: "act plain", type: "button",
      text: "Copy reply", title: "copy the reply in the box",
      onclick: () => copy(api, api.draft(item))}))},
    {key: "dismiss", draw: (item, api) => (item.kind === "ask" ? null : api.html("button", {class: "act plain", type: "button",
      text: "Dismiss", title: "it leaves the queue; the session is not told",
      onclick: () => api.dismiss(item)}))},
    {key: "make-rule", draw: (item, api) => (item.sent && item.kind !== "ask" ? api.html("button", {class: "act plain", type: "button",
      text: "Make a rule from this reply", title: "an acting rule with these words, for later turns like this one",
      onclick: () => makeRule && makeRule.open({item})}) : null)},
    send.note,
  ],
  header: [(api) => acting?.header(api) ?? null],
  folds: [(api) => acting?.railFold(api) ?? null, (api) => sent?.railFold(api) ?? null],
};

// Tabs of the Desk beside its queue (`registerDesk` in desk.js says their shape).
export const DESK = {tabs: [
  {key: "done", title: (store) => acting?.tab.title(store) ?? "Done as you", draw: (api) => acting?.tab.draw(api) ?? null},
  {key: "sent", title: (store) => sent?.tab.title(store) ?? "Sent by you", draw: (api) => sent?.tab.draw(api) ?? null},
]};

// Made at register (they need the page's `hage`).
let acting = null;
let sent = null;

function copy(api, text) {
  if (!text.trim()) { api.hage.notice("nothing to copy: the reply box is empty"); return; }
  const clip = typeof navigator === "undefined" ? null : navigator.clipboard;
  if (!clip) { api.hage.notice("this browser gives no clipboard here"); return; }
  clip.writeText(text).then(() => api.hage.notice("reply copied"), (err) => api.hage.notice(`not copied: ${err.message || err}`));
}

export default function register(hage) {
  const store = {items: [], running: [], lines: [], acts: [], actsVersion: 0, sent: [], sentVersion: 0, actingOn: null, version: 0,
    drafts: new Map()};
  acting = actingParts(hage, store);
  sent = sentParts(store, () => makeRule);
  const desk = registerDesk(hage, store, RAIL, DESK.tabs);
  let linked = typeof location === "undefined" ? null : new URLSearchParams(location.search).get("assistant");
  hage.watch("queue", {}, (r) => {
    store.items = r.items || [];
    store.version++;
    acting.readSwitch();
    if (linked !== null) { const id = linked; linked = null; desk.openAt(id); }
  }, {on: ["changed"]});
  hage.watch("running", {}, (r) => { store.running = r.items || []; store.version++; }, {on: ["running"]});
  hage.watch("acts", {}, (r) => { store.acts = r.acts || []; store.actsVersion++; store.version++; }, {on: ["changed", "done"]});
  hage.watch("sentReplies", {}, (r) => { store.sent = r.items || []; store.sentVersion++; store.version++; }, {on: ["changed"]});
  hage.watch("chatLog", {}, (r) => { store.lines = r.lines || []; store.version++; }, {on: ["chat"]});
  hage.side({key: "rail", mount: (el, ctx) => mountRail(el, ctx, hage, store, RAIL)});

  // A result to review leaves when its session is opened, also after the Rail saw it.
  const toRead = (sid) => store.items.some((i) => i.sessionId === sid && i.kind === "result");
  const look = (session) => {
    if (session.attention !== "unseen" && !toRead(session.id)) {
      told.delete(session.id);
      return;
    }
    if (told.has(session.id)) return;
    told.set(session.id, true);
    hage.call("seen", {sessionId: session.id}).catch(() => told.delete(session.id));
  };
  hage.panel.section({key: "seen", title: "", at: "end", mount: (el, ctx) => {
    look(ctx.session);
    return {update: (c) => look(c.session)};
  }});
  hage.settings.tab(promotionTab(hage));
  hage.settings.tab(actingTab(hage, (html) => { acting.readSwitch(); return acting.header({html}); }));
  makeRule = makeRuleLayer(hage);
}
