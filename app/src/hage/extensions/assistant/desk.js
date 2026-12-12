// The Desk: the queue as a full-page conversation, one card at a time.
// "Assistant · N" in the header opens it. The Assistant speaks first; each card comes into the
// conversation with the session's context. Keys: j/k next/back, e press the card's Send, d
// dismiss, o open the session, Esc back to the fleet. After Open session a pill (and `b`) opens
// the Desk again at the same tab and card.
//
// `tabs` are drawn beside the queue: each `{key, title(store) → text,
// draw(api) → element, keys?: {j, k, e, d, o}}`.

import {isUnseen, rowSig, sessionTitle} from "./rail-model.js";
import {opening, cardLine, step, nextAt} from "./desk-model.js";
import {icons} from "./icons.js";
import {cardParts, chatWho, escapeBlurs} from "./card.js";

const isTyping = (t) => Boolean(t?.closest?.("input, textarea, select, [contenteditable]"));
const FADE_MS = 180;

export function registerDesk(hage, store, parts, tabs) {
  const D = {tab: "queue", id: null, log: [], since: null, back: null, view: null, doc: null, pill: null};
  const items = () => store.items;
  const current = () => items().find((i) => i.id === D.id) || null;

  const layer = hage.layer({key: "desk", kind: "modal", mount: (el, ctx) => {
    D.doc ||= listen(el.ownerDocument);
    D.view = mountDesk(el, ctx);
    return D.view;
  }});

  hage.header.status("desk", () => ({
    text: `Assistant · ${items().length}`,
    title: "the Desk: the queue one item at a time (b after Open session)",
    press: () => open(),
  }));

  const say = (text, kind = "assistant") => D.log.push({from: "assistant", text, kind, at: Date.now() / 1000});

  function show(item, lead) {
    D.id = item.id;
    say(cardLine(item, lead, titleOf), item.kind);
    D.log.push({card: item.id, at: Date.now() / 1000});
    if (item.kind !== "ask" && isUnseen(item)) hage.call("seen", {id: item.id}).catch(() => {});
  }

  let titleOf = (sid) => sid.slice(2, 10);

  function open() {
    dropPill();
    D.back = null;
    layer.open();
  }

  // A banner's click: the Desk at its item, where a pending act has its Stop.
  function openAt(id) {
    const item = items().find((i) => i.id === id);
    D.tab = "queue";
    if (item && D.id !== id) {
      if (!D.log.length) { D.since = Date.now() / 1000 - 1; say(opening(items())); }
      show(item, "From the banner: ");
    }
    open();
  }

  function move(d) {
    const tab = tabs.find((t) => t.key === D.tab);
    if (tab) { tab.keys?.[d > 0 ? "j" : "k"]?.(); return; }
    const id = step(items(), D.id, d);
    if (!id || id === D.id) return;
    show(items().find((i) => i.id === id), d > 0 ? "Next: " : "Back: ");
    D.view?.draw();
  }

  // After the shown item left (dismissed, sent, superseded): the one now at its place.
  function leave(what) {
    const at = Math.max(0, items().findIndex((i) => i.id === D.id));
    const rest = items().filter((i) => i.id !== D.id);
    const id = nextAt(rest, at);
    if (!id) { D.id = null; say(`${what}. Nothing else waits.`); return; }
    show(rest.find((i) => i.id === id), `${what}. ${rest.length} left. Next: `);
  }

  function close(then = null) {
    const node = D.view?.root;
    const fade = node && typeof requestAnimationFrame === "function"
      && !(typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches);
    if (!fade) { layer.close(); then?.(); return; }
    node.classList.add("out");
    setTimeout(() => { layer.close(); then?.(); }, FADE_MS);
  }

  function goTo(item, from) {
    D.back = {tab: D.tab, id: D.id};
    hage.panel.go(item.sessionId, {tab: "conversation", from, focus: false}).catch(() => {});
    close(() => putPill());
  }

  function back() {
    const b = D.back;
    if (!b) return;
    D.tab = b.tab;
    if (b.tab === "queue" && b.id && !items().some((i) => i.id === b.id) && items()[0]) {
      show(items()[0], "Back. That one left the queue. Next: ");
    }
    open();
  }

  function putPill() {
    if (!D.doc?.body || !D.back) return;
    dropPill();
    const h = D.html;
    const n = D.back.tab === "queue" ? `${items().length} left` : "";
    D.pill = h("button", {class: "ai-backpill ext-assistant", type: "button", title: "open the Desk again where you left it (b)",
      onclick: () => back()}, h("span", {class: "ai-backarrow", text: "←"}), D.mark("assistant", 20),
    h("span", {text: "Back to the Assistant"}), n ? h("b", {class: "ai-backn", text: n}) : null);
    D.doc.body.append(D.pill);
  }
  function dropPill() {
    D.pill?.remove?.();
    D.pill = null;
  }

  function listen(doc) {
    doc?.addEventListener?.("keydown", (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e.target)) return;
      if (!layer.isOpen()) {
        if (e.key === "b" && D.back) { e.preventDefault(); back(); }
        return;
      }
      const fn = D.view?.keys[e.key];
      if (!fn) return;
      e.preventDefault();
      e.stopPropagation?.();
      fn();
    });
    return doc || {};
  }

  return {openAt};


  function mountDesk(el, ctx) {
    const h = ctx.html;
    const {icon, defs} = icons(ctx.svg);
    D.html = h;
    titleOf = (sid) => sessionTitle(ctx.session(sid), sid);
    let liveEl = null, liveSig = null, drawn = null;
    const api = {
      hage, ctx, html: h, icon,
      draft: (item) => (store.drafts.has(item.id) ? store.drafts.get(item.id) : item.draft || ""),
      setDraft: (item, text) => store.drafts.set(item.id, text),
      go: (item) => goTo(item, liveEl),
      dismiss: (item) => hage.call("dismiss", {id: item.id}).then(() => {
        store.drafts.delete(item.id);
        if (D.id === item.id) { leave("Dismissed"); draw(); }
      }).catch((err) => hage.notice(`not dismissed: ${err.message || err}`)),
      redraw: () => draw(true),
    };
    const guard = (fn) => { try { return fn(); } catch (err) { console.warn("assistant desk:", err); return null; } };
    const {mark, body} = cardParts({html: h, icon, api, actions: parts.actions, guard});
    D.mark = mark;
    api.mark = mark;
    if (!D.log.length) {
      D.since = Date.now() / 1000 - 1;
      say(opening(items()));
      if (items()[0]) show(items()[0], "First: ");
    }

    const atEl = h("span", {class: "ai-at"});
    const tabsEl = h("div", {class: "ai-tabs", role: "tablist"});
    const headParts = h("span", {class: "ai-headparts"}, parts.header.map((p) => guard(() => p(api))).filter(Boolean));
    const stream = h("div", {class: "ai-stream", role: "log", "aria-live": "polite"});
    const chatIn = h("input", {class: "ai-chatin", placeholder: "Ask the Assistant, or press j / k / e / d / o",
      "aria-label": "a message to the Assistant", onkeydown: escapeBlurs});
    let sending = false;
    const chatForm = h("form", {class: "ai-chatform", onsubmit: (e) => {
      e.preventDefault();
      const text = chatIn.value.trim();
      if (!text || sending) return;
      sending = true;
      hage.call("chat", {text, sessionId: current()?.sessionId ?? null}).then(() => { chatIn.value = ""; })
        .catch((err) => hage.notice(`not sent to the Assistant: ${err.message || err}`))
        .finally(() => { sending = false; });
    }}, chatIn, h("button", {class: "act", type: "submit", text: "Ask"}));
    const tabBody = h("div", {class: "ai-tabbody"});
    const root = h("div", {class: "ai-desk"}, defs(),
      h("header", {class: "ai-deskh"}, mark("assistant", 26), h("h2", {text: "Assistant"}), tabsEl, atEl, headParts,
        h("button", {class: "act plain", type: "button", text: "Back to the fleet  Esc", onclick: () => close()})),
      tabBody,
      h("div", {class: "ai-keys", text: "j next · k back · e send the reply · d dismiss · o open the session · Esc back to the fleet"}));
    el.append(root);

    function context(item) {
      const f = ctx.session(item.sessionId);
      const task = f?.taskId ? ctx.tasks().find((t) => t.id === f.taskId) : null;
      const when = item.kind === "ask" ? "asked" : "turn ended";
      const rows = f ? [
        ["task", task?.name || "unassigned"],
        ["cwd", f.cwd || ""],
        ["state", f.state || ""],
        ["said", f.said || ""],
      ].filter(([, v]) => v) : [];
      return [
        h("div", {class: "ai-cardh"}, h("h3", {text: titleOf(item.sessionId)}),
          h("span", {class: "ai-note mono", text: f.name ? `${f.name} · ${item.sessionId.slice(2, 10)}` : item.sessionId.slice(2, 10)}),
          h("span", {class: "ai-note", text: `${when} ${ago(item.at)}`})),
        rows.length ? h("dl", {class: "ai-ctx"}, rows.map(([k, v]) => [h("dt", {text: k}), h("dd", {text: v})])) : null,
      ];
    }

    function liveCard(item) {
      const sig = rowSig(item, true) + titleOf(item.sessionId);
      if (liveEl && liveSig === sig && liveEl.dataset.id === item.id) return liveEl;
      liveSig = sig;
      liveEl = h("div", {class: `ai-card live k-${item.kind}`, dataset: {id: item.id}}, context(item), body(item));
      return liveEl;
    }

    function streamKids() {
      const it = current();
      const lastCard = D.log.map((m) => m.card).lastIndexOf(D.id);
      const lines = store.lines.filter((l) => (l.at ?? Infinity) >= D.since).map((l) => ({...l, chat: true}));
      const all = [...D.log.map((m, k) => ({...m, k})), ...lines].sort((a, b) => a.at - b.at || (a.k ?? 1e9) - (b.k ?? 1e9));
      const kids = all.map((m) => {
        if (m.card) {
          if (m.k === lastCard && it) return liveCard(it);
          return h("div", {class: "ai-card small done"}, h("span", {class: "ai-note", text: "passed "}), h("b", {text: titleOfCard(m.card)}));
        }
        return h("div", {class: `ai-msg am-${m.from}`}, m.from === "assistant" ? mark(m.kind || "assistant", 18) : null,
          m.chat ? chatWho(h, m) : null, h("span", {text: m.text}));
      });
      if (lines.length && lines.at(-1).from === "you") kids.push(h("div", {class: "ai-msg am-wait", text: "the Assistant reads…"}));
      return kids;
    }
    const cardNames = new Map();
    const titleOfCard = (id) => {
      const i = items().find((x) => x.id === id);
      if (i) cardNames.set(id, titleOf(i.sessionId));
      return cardNames.get(id) || "an item that left";
    };

    function draw(force = false) {
      if (D.tab === "queue" && D.id && !current()) leave("It left the queue");
      const q = items();
      const k = q.findIndex((i) => i.id === D.id);
      const sig = JSON.stringify([D.tab, D.id, D.log.length, store.version, tabs.length]);
      if (!force && sig === drawn) return;
      drawn = sig;
      tabsEl.replaceChildren(
        tabButton("queue", `Queue · ${q.length}`),
        ...tabs.map((t) => tabButton(t.key, guard(() => t.title(store)) || t.key)));
      const tab = tabs.find((t) => t.key === D.tab);
      atEl.textContent = !tab && k >= 0 ? `${k + 1} of ${q.length}` : "";
      if (tab) {
        tabBody.replaceChildren(guard(() => tab.draw(api)) || h("div", {}));
        return;
      }
      stream.replaceChildren(...streamKids());
      stream.scrollTop = stream.scrollHeight;
      if (tabBody.children?.[0] !== stream) tabBody.replaceChildren(stream, chatForm);
    }

    function tabButton(key, text) {
      return h("button", {class: `act${D.tab === key ? " on" : ""}`, type: "button", role: "tab", "aria-selected": String(D.tab === key),
        text, onclick: () => { D.tab = key; draw(true); }});
    }

    // The card's own button for an action, as the Rail's row draws it.
    const pressAct = (act) => {
      const btn = liveEl && find(liveEl, (n) => n.dataset?.act === act);
      if (!btn) return false;
      if (typeof btn.click === "function") btn.click();
      else btn.attrs?.onclick?.({currentTarget: btn, preventDefault() {}});
      return true;
    };
    const keyFor = (k, fallback) => () => {
      const tab = tabs.find((t) => t.key === D.tab);
      if (tab) { tab.keys?.[k]?.(); return; }
      fallback();
    };
    const keys = {
      j: () => move(1),
      k: () => move(-1),
      e: keyFor("e", () => {
        const it = current();
        if (it && it.kind !== "ask" && !pressAct("send")) hage.notice("no Send for this session: copy the reply, or open the session");
      }),
      d: keyFor("d", () => { const it = current(); if (it && it.kind !== "ask") api.dismiss(it); }),
      o: keyFor("o", () => { const it = current(); if (it) api.go(it); }),
    };

    draw(true);
    return {
      root, keys, draw,
      update: () => draw(),
      escape: () => {
        const t = D.doc?.activeElement;
        if (isTyping(t)) t.blur?.();
        else close();
        return true;
      },
    };
  }
}

function find(node, pred) {
  if (!node || typeof node !== "object") return null;
  if (pred(node)) return node;
  for (const k of node.children || node.kids || []) {
    const got = find(k, pred);
    if (got) return got;
  }
  return null;
}

function ago(at) {
  const s = Math.max(0, Date.now() / 1000 - at);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
