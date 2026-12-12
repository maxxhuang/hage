// The human's view of agent messages (#352, #353).

const TAB = "agent-messages.messages";
const HOUR = 3600;
// A message's line on a wire: the most urgent state on the pair names the wire.
const URGENT = ["failed", "held", "delivered"];
const LOOK = {failed: ["caution", "dotted"], held: ["info", "dashed"], delivered: ["quiet", "solid"]};
// Transcript and daemon clocks differ by this much.
const SENT_SLACK = 2;
// The card's text size in px, kept in the browser.
const SIZE_KEY = "hage.agent-messages.cardSize";
const SIZES = {min: 11, max: 18, base: 13};

let all = [];
let refused = [];
let refusing = [];
let names = new Map();
// Goes up at each new list, so the strip reads the newest turn again.
let listed = 0;

const notDelivered = (m) => m.delivery === "held" || m.delivery === "failed";
const deliverable = (m) => notDelivered(m) && m.reply !== "withdrawn";
const pendingTo = (sid) => all.filter((m) => m.to === sid && deliverable(m));
const rank = (m) => (URGENT.includes(m.delivery) ? URGENT.indexOf(m.delivery) : URGENT.length);
const newestFirst = (a, b) => b.seq - a.seq;

function nameOf(id) {
  if (id === "assistant") return "the Assistant";
  if (names.has(id)) return names.get(id);
  // Before the first poll's `sessions`, no session is known yet.
  return names.size ? `forgotten ${id}` : id;
}

function senderName(sender) {
  if (sender.kind === "assistant") return "the Assistant";
  if (sender.kind === "trigger") return `trigger ${sender.name || sender.id}`;
  return nameOf(sender.id);
}

const firstLine = (body) => {
  const first = body.trim().split("\n")[0] || "";
  return first.length > 80 ? `${first.slice(0, 79)}…` : first;
};

function storedSize() {
  try {
    const n = Number(localStorage.getItem(SIZE_KEY));
    return n >= SIZES.min && n <= SIZES.max ? n : SIZES.base;
  } catch { return SIZES.base; }
}

const stateText = (m) => m.delivery + (m.why ? ` · ${m.why}` : "") + (m.woke ? " · woke it" : "");

function deliverLabel(m) {
  if (!deliverable(m) || m.to === "assistant" || m.noChannel) return null;
  return m.delivery === "failed" ? "Try again" : "Deliver now";
}

// The pairs of the Constellation: held, failed and open messages stay, the others an hour.
export function pairs(messages, now) {
  const by = new Map();
  for (const m of messages) {
    if (m.sender.kind !== "session" || m.to === "assistant") continue;
    const last = Math.max(m.sentAt || 0, m.deliveredAt || 0);
    if (!notDelivered(m) && m.reply !== "open" && now - last > HOUR) continue;
    const key = `${m.sender.id}\n${m.to}`;
    if (!by.has(key)) by.set(key, {from: m.sender.id, to: m.to, messages: []});
    by.get(key).messages.push(m);
  }
  return [...by.values()].map((p) => {
    const worst = URGENT.find((k) => p.messages.some((m) => m.delivery === k)) || "delivered";
    const counts = URGENT.map((k) => [k, p.messages.filter((m) => m.delivery === k).length]).filter(([, n]) => n);
    return {...p, worst, counts};
  });
}

// The messages whose delivery started a turn (`session.activity`'s entry), by the turn's key.
export function startedBy(messages, item, sid) {
  if (item.source !== "extension" || item.ext !== "agent-messages" || !item.requestId) return [];
  return messages.filter((m) => m.to === sid && m.startedTurn === item.requestId).sort((a, b) => a.seq - b.seq);
}

// What the session sent, and was refused, in a turn, by the key of the turn at the send.
export function sentIn(messages, refusals, item, sid) {
  const keyed = (x) => x.turn?.source === "extension" || x.turn?.source === "session";
  let inTurn;
  if (item.requestId) {
    inTurn = (x) => x.turn?.requestId === item.requestId;
  } else if (item.startedAt != null) {
    // No origin row (a turn the human or the agent started): only the time is there.
    const near = (t) => t >= item.startedAt - SENT_SLACK && (item.endedAt == null || t <= item.endedAt + SENT_SLACK);
    inTurn = (x) => !keyed(x) && near(x.sentAt ?? x.at);
  } else {
    return {messages: [], refused: []};
  }
  return {
    messages: messages.filter((m) => m.sender.id === sid && inTurn(m)).sort((a, b) => a.seq - b.seq),
    refused: refusals.filter((r) => r.sender.id === sid && inTurn(r)).sort((a, b) => a.seq - b.seq),
  };
}

// The messages that woke the session, while its newest turn is the one their delivery started.
export function wokenBy(messages, newest, sid) {
  return newest?.kind === "turn" ? startedBy(messages, newest, sid).filter((m) => m.woke) : [];
}

// Each message after the one it answers, when that is in the list; a reply is indented.
function threaded(list) {
  const ids = new Set(list.map((m) => m.id));
  const kids = new Map();
  for (const m of list) {
    if (m.inReplyTo && ids.has(m.inReplyTo)) kids.set(m.inReplyTo, [...(kids.get(m.inReplyTo) || []), m]);
  }
  const out = [];
  const walk = (m) => { out.push(m); for (const k of (kids.get(m.id) || []).sort((a, b) => a.seq - b.seq)) walk(k); };
  for (const m of list) if (!(m.inReplyTo && ids.has(m.inReplyTo))) walk(m);
  return out;
}

export default function register(hage) {
  hage.on("sessions", (forms) => { names = new Map(forms.map((s) => [s.id, s.name || s.line || s.id])); });
  hage.watch("list", {}, (got) => {
    all = got.messages || [];
    refused = got.refused || [];
    refusing = got.refusing || [];
    listed++;
  }, {on: ["changed", "refusing", "refused"]});

  function act(method, id, button) {
    button.disabled = true;
    hage.call(method, {id})
      .then((said) => hage.notice(said.text))
      .catch((err) => {
        button.disabled = false;
        hage.notice(`${id}: ${err.message || err}`, {tone: "caution"});
      });
  }

  function setAccept(sessionId, box) {
    box.disabled = true;
    hage.call("accept", {sessionId, accept: !box.checked})
      .then((said) => hage.notice(said.text))
      .catch((err) => hage.notice(`${err.message || err}`, {tone: "caution"}))
      .finally(() => { box.disabled = false; });
  }

  function refuseSwitch(h, sid) {
    return h("label", {class: "am-switch",
      title: "on: a send to this session is refused with the reason, its held messages wait, and it gets no standing text"},
    h("input", {class: "am-refuse", type: "checkbox", checked: refusing.includes(sid),
      onchange: (e) => setAccept(sid, e.currentTarget)}),
    " Do not accept agent messages");
  }

  // One message, as a row: who, the id, the states, the actions, then the text.
  // `fold`: the whole text, cut to 4 lines until `fold.open` has the id; More and Less toggle it.
  function messageItem(h, m, {sid = null, whole = false, indent = false, fold = null} = {}) {
    const incoming = sid !== null && m.to === sid;
    const who = sid === null ? `${senderName(m.sender)} → ${nameOf(m.to)}`
      : incoming ? `from ${senderName(m.sender)}` : `to ${nameOf(m.to)}`;
    const deliver = deliverLabel(m);
    return h("li", {class: `am-l ${incoming ? "am-in" : "am-out"}${indent ? " am-indent" : ""}`},
      h("div", {class: "am-top"},
        h("span", {class: "am-dir", text: who}),
        h("span", {class: "am-id mono", text: m.id}),
        h("span", {class: "am-state", text: stateText(m)}),
        m.reply ? h("span", {class: "am-reply", text: `reply ${m.reply}`}) : null,
        m.inReplyTo ? h("span", {class: "am-answers", text: `answers ${m.inReplyTo}`}) : null,
        deliver ? h("button", {class: "am-deliver", type: "button", text: deliver,
          title: "deliver its held messages now: resume the session if it exited; a live one gets them only when it is idle and its editor is empty",
          onclick: (e) => act("deliver", m.id, e.currentTarget)}) : null,
        notDelivered(m) ? h("button", {class: "am-discard", type: "button", text: "Discard",
          title: "never deliver it; a reply it wants is withdrawn",
          onclick: (e) => act("discard", m.id, e.currentTarget)}) : null),
      fold ? foldedBody(h, m, fold) : h("div", {class: `am-body${whole ? " am-whole" : ""}`, title: whole ? null : m.body,
        text: whole ? m.body : firstLine(m.body)}));
  }

  function foldedBody(h, m, fold) {
    const open = fold.open.has(m.id);
    const toggle = h("button", {class: "am-more", type: "button", text: open ? "Less" : "More", hidden: !open,
      onclick: () => { if (open) fold.open.delete(m.id); else fold.open.add(m.id); fold.redraw(); }});
    const body = h("div", {class: `am-body am-text${open ? "" : " am-fold"}`, text: m.body});
    if (!open) fold.measure.push([body, toggle]);
    return [body, toggle];
  }

  function refusedItem(h, r, {sid = null} = {}) {
    const to = r.verb === "reply" ? `reply to ${r.address}` : `to ${r.address}`;
    return h("li", {class: "am-l am-out am-refused"},
      h("div", {class: "am-top"},
        h("span", {class: "am-dir", text: sid === null ? `${senderName(r.sender)} ${to}` : to}),
        h("span", {class: "am-state", text: `refused: ${r.why}`})));
  }

  // The card a wire or a turn mark opens. `pick()` is read at each draw, so states stay fresh.
  // The card is the one scroller of the popover; its corner resizes it.
  let size = storedSize();
  const card = hage.layer({key: "card", kind: "popover", mount: (el, ctx) => {
    let now = ctx;
    const opened = new Set();
    // One box for the card's life: a draw replaces what is in it, so its scroll and its size stay.
    const box = ctx.html("div", {class: "am-card"});
    el.replaceChildren(box);
    const draw = () => {
      const h = now.html;
      const got = now.args.pick();
      const n = got.messages.length + (got.refused || []).length;
      const fold = {open: opened, measure: [], redraw: draw};
      const resize = (by) => {
        size = Math.min(SIZES.max, Math.max(SIZES.min, size + by));
        try { localStorage.setItem(SIZE_KEY, String(size)); } catch { /* no browser storage: this page load only */ }
        draw();
      };
      box.style.setProperty("--am-size", `${size}px`);
      box.replaceChildren(
        h("div", {class: "am-cardh"},
          h("span", {class: "am-cardt", text: `${now.args.title} · ${n === 1 ? "1 message" : `${n} messages`}`}),
          h("button", {class: "am-size", type: "button", text: "A−", title: "smaller text", disabled: size <= SIZES.min,
            onclick: () => resize(-1)}),
          h("button", {class: "am-size", type: "button", text: "A+", title: "larger text", disabled: size >= SIZES.max,
            onclick: () => resize(1)})),
        h("ol", {class: "am-list"},
          got.messages.map((m) => messageItem(h, m, {fold})),
          (got.refused || []).map((r) => refusedItem(h, r))));
      // More shows only where the text is longer than its 4 lines; that needs the laid-out page.
      setTimeout(() => {
        for (const [body, toggle] of fold.measure) toggle.hidden = !(body.scrollHeight > body.clientHeight + 1);
      }, 0);
    };
    draw();
    return {update: (c) => { now = c; draw(); }};
  }});

  // -- the switch, at the actions anchor ---------------------------------------------------
  hage.panel.section({key: "refuse", at: "actions", order: 150, title: "",
    mount: (el, ctx) => {
      const draw = (c) => el.replaceChildren(refuseSwitch(c.html, c.session.id));
      draw(ctx);
      return {update: draw};
    }});

  // -- not delivered yet, in the Activity tab ----------------------------------------------
  hage.panel.section({key: "list", at: "activity", order: 110, title: "agent messages",
    mount: (el, ctx) => {
      const draw = (c) => {
        const sid = c.session.id;
        const mine = all.filter((m) => notDelivered(m) &&(m.to === sid || m.sender.id === sid));
        const list = [...mine.filter((m) => m.to === sid), ...mine.filter((m) => m.to !== sid)];
        el.replaceChildren(...(list.length
          ? [c.html("ol", {class: "am-list"}, list.map((m) => messageItem(c.html, m, {sid})))] : []));
      };
      draw(ctx);
      return {update: draw};
    }});

  // -- the ✉n mark on the node -------------------------------------------------------------
  hage.session.badge("pending", (item) => {
    const due = pendingTo(item.id);
    if (!due.length) return null;
    const held = due.filter((m) => m.delivery === "held").length;
    const failed = due.length - held;
    return {text: `✉${due.length}`, tone: failed ? "caution" : "info",
      title: `${held} held, ${failed} failed: agent messages not delivered yet`};
  }, {press: (item) => hage.panel.open(item.id, {tab: TAB})});

  // -- the strip over the Conversation -----------------------------------------------------
  // The newest turn of each session, read again when the session or the list changes.
  const newest = new Map();
  function newestTurn(session, redraw) {
    const sid = session.id, key = `${session.lastActivityAt}|${listed}`;
    const got = newest.get(sid);
    if (got?.key !== key) {
      newest.set(sid, {key, entry: got?.entry ?? null});
      hage.core.call("session.activity", {sessionId: sid, limit: 1})
        .then((reply) => { if (newest.get(sid)?.key === key) newest.set(sid, {key, entry: reply.entries.at(-1) ?? null}); })
        .catch(() => {})
        .finally(redraw);
    }
    return newest.get(sid).entry;
  }

  hage.panel.section({key: "woken", at: "end", order: 10, title: "",
    mount: (el, ctx) => {
      let now = ctx;
      const draw = () => {
        const sid = now.session.id;
        const woke = now.tab === "conversation" ? wokenBy(all, newestTurn(now.session, draw), sid) : [];
        el.replaceChildren(...(woke.length ? [now.html("div", {class: "am-strip",
          text: `↻ woken by an agent message from ${[...new Set(woke.map((m) => senderName(m.sender)))].join(", ")}`
            + ` · ${woke.map((m) => m.id).join(", ")}`})] : []));
      };
      draw();
      return {update: (c) => { now = c; draw(); }};
    }});

  // -- the Messages tab --------------------------------------------------------------------
  hage.panel.tab({key: "messages", order: 100,
    title: (session) => {
      const n = pendingTo(session.id).length;
      return n ? `Messages ${n}` : "Messages";
    },
    when: () => hage.settings.get("messagesTab"),
    mount: (el, ctx) => {
      const draw = (c) => {
        const h = c.html, sid = c.session.id;
        const ins = all.filter((m) => m.to === sid);
        const outs = all.filter((m) => m.sender.id === sid);
        const mineRefused = refused.filter((r) => r.sender.id === sid);
        const inOrder = threaded([...ins.filter(deliverable).sort(newestFirst), ...ins.filter((m) => !deliverable(m)).sort(newestFirst)]);
        const outOrder = [...threaded([...outs].sort(newestFirst)).map((m) => ({m})), ...mineRefused.map((r) => ({r}))]
          .sort((a, b) => (b.m || b.r).seq - (a.m || a.r).seq);
        const none = () => h("p", {class: "am-none", text: "None."});
        el.replaceChildren(
          refuseSwitch(h, sid),
          h("div", {class: "am-group"},
            h("div", {class: "am-h", text: `To this session · ${ins.length}`}),
            ins.length ? h("ol", {class: "am-list"}, inOrder.map((m) => messageItem(h, m, {sid, whole: true,
              indent: Boolean(m.inReplyTo)}))) : none()),
          h("div", {class: "am-group"},
            h("div", {class: "am-h", text: `From this session · ${outs.length + mineRefused.length}`}),
            outOrder.length ? h("ol", {class: "am-list"}, outOrder.map((x) => (x.r ? refusedItem(h, x.r, {sid})
              : messageItem(h, x.m, {sid, whole: true, indent: Boolean(x.m.inReplyTo)})))) : none()));
      };
      draw(ctx);
      return {update: draw};
    }});

  // -- the wires on the Constellation ------------------------------------------------------
  hage.constellation.wires("pairs", (ctx) => {
    if (!hage.settings.get("wires")) return [];
    return pairs(all, Date.now() / 1000).map((p) => {
      const [tone, line] = LOOK[p.worst];
      const title = `${nameOf(p.from)} → ${nameOf(p.to)}`;
      return {from: p.from, to: p.to, tone, line, count: p.messages.length,
        title: `${title} · ${p.counts.map(([k, n]) => `${n} ${k}`).join(", ") || "agent messages"}`,
        press: (el) => card.open({anchor: el, title, pick: () => ({
          messages: all.filter((m) => m.sender.id === p.from && m.to === p.to).sort((a, b) => rank(a) - rank(b) || newestFirst(a, b)),
        })})};
    });
  });

  // -- the marks on Activity turns (history.turn) ------------------------------------------
  const turns = hage.ext("history").marks("turn");
  turns.add("got", (item, session) => {
    const batch = startedBy(all, item, session.id);
    if (!batch.length) return null;
    const from = [...new Set(batch.map((m) => senderName(m.sender)))].join(", ");
    const open = batch.some((m) => m.reply === "open");
    const ids = batch.map((m) => m.id);
    return {
      text: (batch.some((m) => m.woke) ? `↻ woken by an agent message from ${from}` : `✉ agent message from ${from}`)
        + (batch.length > 1 ? ` (${batch.length})` : "") + (open ? " · reply open" : ""),
      tone: "info",
      title: batch.map((m) => `${m.id}: ${firstLine(m.body)}`).join("\n"),
      press: (el) => card.open({anchor: el, title: `started this turn: ${from}`,
        pick: () => ({messages: ids.map((id) => all.find((m) => m.id === id)).filter(Boolean)})}),
    };
  });
  turns.add("sent", (item, session) => {
    const sid = session.id;
    const got = sentIn(all, refused, item, sid);
    const n = got.messages.length + got.refused.length;
    if (!n) return null;
    const parts = [...got.messages.map((m) => `→ ${nameOf(m.to)} ${m.delivery}`),
      ...got.refused.map((r) => `→ ${r.address} refused`)];
    const tone = got.refused.length || got.messages.some((m) => m.delivery === "failed") ? "caution"
      : got.messages.some((m) => m.delivery === "held") ? "info" : "quiet";
    return {text: `sent ${n}: ${parts.join(", ")}`, tone,
      title: "agent messages this turn sent",
      press: (el) => card.open({anchor: el, title: "sent this turn", pick: () => sentIn(all, refused, item, sid)})};
  });
}
