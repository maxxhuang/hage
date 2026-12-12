// Send a prepared reply: the button by session state, and what came of
// the last send (`item.sent` or `item.refused`, written by the daemon).

const NOTES = {
  busy: "the session is in a turn: send it when the turn ends, or copy it",
  typing: "you are typing in the pane: hage does not write over your draft",
  "no-channel": "hage has no way to send into this session: copy it and paste it in the pane",
  "no-answer": "the agent did not answer in time; it may have sent it: look at the session first",
  ask: "the session waits on an ask: answer it first",
  queued: "the session has a queued prompt: send it when that one runs",
  "not-driven": "hage could not resume the session: another process may run it",
};

// The Send button for a session form, or null: a live session in no known terminal has only Copy.
export function route(session) {
  if (!session) return null;
  if (session.drives) return {label: "Send", title: "send it as your prompt, as if typed in its Conversation"};
  if (session.liveness !== "alive") {
    return {label: "Resume and send", title: "resume the session in hage, then send it as your prompt"};
  }
  if (!session.terminal?.pane) return null;
  return {label: "Send", title: "send it through the agent's own channel, as your prompt"};
}

// What the item says about its last send, or null.
export function sendNote(item) {
  if (item.sent && !(item.refused && item.refused.at > item.sent.at)) {
    return item.sent.how === "queued" ? "queued in the agent: it runs when the turn ends" : "sent: it leaves when the turn starts";
  }
  if (!item.refused) return null;
  const r = item.refused;
  return `not sent: ${NOTES[r.why] || r.reason || r.why}`;
}

// The Rail's Send action, Copy and focus after a refusal in a known pane, and the note.
export function sendActions(copy) {
  return {
    send: {key: "send", draw: (item, api) => {
      if (item.kind === "ask") return null;
      const r = route(api.ctx.session(item.sessionId));
      if (!r) return null;
      return api.html("button", {class: "act", type: "button", text: r.label, title: r.title,
        onclick: (e) => {
          const text = api.draft(item).trim();
          if (!text) { api.hage.notice("nothing to send: the reply box is empty"); return; }
          const b = e.currentTarget;
          b.textContent = "Sending…";
          b.disabled = true;
          api.hage.call("send", {id: item.id, text}).catch((err) => {
            b.textContent = r.label;
            b.disabled = false;
            api.hage.notice(`not sent: ${err.message || err}`);
          });
        }});
    }},
    focus: {key: "focus", draw: (item, api) => {
      const pane = api.ctx.session(item.sessionId)?.terminal?.pane;
      if (!pane || !sendNote(item)?.startsWith("not sent")) return null;
      return api.html("button", {class: "act plain", type: "button", text: "Copy and focus",
        title: "copy the reply, and bring its pane forward: you paste it",
        onclick: () => {
          copy(api, api.draft(item));
          api.hage.core.call("terminal.focus", {sessionId: item.sessionId})
            .catch((err) => api.hage.notice(`not focused: ${err.message || err}`));
        }});
    }},
    note: {key: "sendnote", draw: (item, api) => {
      const note = item.kind === "ask" ? null : sendNote(item);
      return note ? api.html("div", {class: "ai-sendnote", role: "status", text: note}) : null;
    }},
  };
}
