// An item's body, as the Rail's open row and the Desk's card both draw it: the kind chips, the
// marked quote, the provenance, the reply box and the buttons of `actions`. Each drawn button
// carries its action's key in `data-act`, so the Desk's keys can press it.

import {KIND_NAMES, chipGroups, quoteParts, provenance} from "./rail-model.js";

// The name of a Task's Assistant session on its chat line; none for the global one.
export const chatWho = (h, m) => (m.name && m.scope !== "-" ? h("b", {class: "ai-who", text: `${m.name} `}) : null);

export function cardParts({html: h, icon, api, actions, guard}) {
  const mark = (kind, size = 18) => h("span", {class: "ai-mark", "aria-hidden": "true"}, icon(kind, size));

  // A chip counts its kind's parts; a hover lights their words in the quote, a press scrolls to the first.
  function chip({kind, mark: markKind, n}, marks) {
    const mine = marks.filter((m) => m.kind === markKind).map((m) => m.el);
    const light = (on) => mine.forEach((m) => m.classList.toggle("lit", on));
    return h("button", {class: `ai-chip k-${kind}`, type: "button", title: mine.length ? "show in the last words" : null,
      onmouseenter: () => light(true), onmouseleave: () => light(false), onfocus: () => light(true), onblur: () => light(false),
      onclick: () => mine[0]?.scrollIntoView?.({block: "nearest", behavior: "smooth"})},
    icon(kind, 15), ` ${KIND_NAMES[kind] || kind}`, n > 1 ? h("span", {class: "ai-n", text: ` ×${n}`}) : null);
  }

  // `marks` gets each marked part's element. With more than one part, each mark is numbered.
  function quote(item, marks = []) {
    const q = quoteParts(item.tail, item.items, {interrupted: item.kind === "interrupted"});
    if (!q.parts.length) return null;
    const numbered = item.items.length > 1;
    return h("blockquote", {class: "ai-quote", title: "the last words of the turn, as the agent wrote them"},
      q.clipped ? h("span", {class: "ai-ell", text: "… "}) : null,
      q.parts.map((p) => {
        if (!p.kind) return p.text;
        const el = h("mark", {class: `k-${p.kind}`, text: p.text});
        marks.push({kind: p.kind, el});
        if (numbered) el.dataset.n = String(marks.length);
        return el;
      }),
      q.cut ? h("span", {class: "ai-cut", text: " ⟂ cut here"}) : null);
  }

  function askQuote(item) {
    const call = item.ask?.toolCall || {};
    const words = call.rawInput?.command || call.title || call.name;
    return words ? h("blockquote", {class: "ai-quote k-ask"}, h("mark", {class: "k-ask", text: words})) : null;
  }

  function prov(item) {
    const p = provenance(item);
    return h("div", {class: "ai-prov"},
      item.kind === "ask" ? p.found : [h("span", {class: "ai-inf", text: "inferred"}), p.found.slice("inferred".length)],
      p.rule ? h("div", {class: "ai-rule"}, mark("promoted", 14), " offer → approval by the promotion rule ", h("q", {text: p.rule})) : null,
      p.late ? h("div", {class: "ai-rule", text: "found late: the turn ended while hage was down"}) : null);
  }

  function replyBox(item) {
    if (item.kind === "ask") {
      return h("div", {class: "ai-note", text: "Answer it in the session's panel. An ask cannot be dismissed: it leaves when it ends."});
    }
    const box = h("textarea", {class: "ai-draft", rows: 3, placeholder: "write a reply to the session…",
      "aria-label": "reply to the session",
      oninput: (e) => api.setDraft(item, e.target.value), onkeydown: escapeBlurs});
    box.value = api.draft(item);
    return h("div", {class: "ai-reply"},
      h("label", {class: "ai-label", text: item.draft ? "prepared reply · edit it" : "no prepared reply · write one"}), box);
  }

  function button(a, item) {
    const el = guard(() => a.draw(item, api));
    if (el?.dataset) el.dataset.act = a.key;
    return el;
  }

  function body(item) {
    const marks = [];
    const words = item.kind === "ask" ? askQuote(item) : quote(item, marks);
    return h("div", {class: "ai-body"},
      h("div", {class: "ai-chips"}, chipGroups(item).map((g) => chip(g, marks)),
        item.items.length > 1 ? h("span", {class: "ai-note", text: `${item.items.length} items in one turn · ranked as its most blocking`}) : null),
      words,
      prov(item),
      replyBox(item),
      h("div", {class: "ai-acts"}, actions.map((a) => button(a, item))));
  }

  return {mark, body};
}

// A box takes its own Esc: it lets go of the caret, and core's Esc (which closes the panel) waits.
export function escapeBlurs(e) {
  if (e.key !== "Escape") return;
  e.stopPropagation();
  e.target.blur?.();
}
