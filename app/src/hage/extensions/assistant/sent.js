// "Sent by you": the replies you sent from the queue, also after their item left, as a Rail fold
// and a Desk tab. Each one offers "Make a rule from this reply".

import {sessionTitle} from "./rail-model.js";

export const sentTitle = (items) => `Sent by you · ${(items || []).length}`;

export function sentParts(store, makeRule) {
  function card(item, api) {
    const h = api.html;
    const f = api.ctx.session(item.sessionId);
    const name = sessionTitle(f, item.sessionId);
    const quote = (item.items || []).map((p) => p.quote).filter(Boolean).join(" ");
    return h("div", {class: "ai-did", dataset: {id: item.id}},
      h("div", {class: "ai-didh"}, api.mark(item.kind, 16), h("b", {text: name}),
        h("span", {class: "ai-note", text: new Date(item.sent.at * 1000).toLocaleTimeString()})),
      quote ? h("blockquote", {class: "ai-quote", text: quote}) : null,
      h("div", {class: "ai-didsent"}, h("span", {class: "ai-note", text: "you sent: "}), h("b", {text: item.sent.text})),
      h("div", {class: "ai-acts"},
        h("button", {class: "act plain", type: "button", text: "Make a rule from this reply",
          title: "an acting rule with these words, for later turns like this one",
          onclick: () => makeRule()?.open({item})})));
  }

  const list = (api) => (store.sent.length ? store.sent.map((i) => card(i, api))
    : [api.html("p", {class: "ai-note", text: "No reply sent from the queue yet."})]);

  let fold = null, foldAt = -1;
  const railFold = (api) => {
    if (!store.sent.length) return null;
    if (fold && foldAt === store.sentVersion) return fold;
    foldAt = store.sentVersion;
    fold = api.html("details", {class: "ai-fold ai-sent", open: fold?.open || null},
      api.html("summary", {}, ` ${sentTitle(store.sent)}`), ...list(api));
    return fold;
  };

  const tab = {key: "sent", title: (s) => sentTitle(s.sent),
    draw: (api) => api.html("div", {class: "ai-donelist"}, ...list(api))};

  return {railFold, tab};
}
