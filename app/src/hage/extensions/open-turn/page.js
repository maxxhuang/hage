// The open turn ("now") in the picked session's panel, live from the session journal. Only a
// session hage drives is followed. The cursor is kept per session in this module, so a panel
// opened again goes on from it; a page reload starts again at the latest turn.
import {empty, fold, view} from "./turn.js";

const RETRY_MS = 2000;

const streams = new Map();   // sessionId → {state, stop, error, retryAt, draw}

function ago(ts) {
  const secs = Math.max(0, Date.now() / 1000 - ts);
  if (secs < 90) return "just now";
  const mins = secs / 60, hours = mins / 60, days = hours / 24;
  if (mins < 60) return `${Math.round(mins)}m ago`;
  if (hours < 48) return `${Math.round(hours)}h ago`;
  return `${Math.round(days)}d ago`;
}

function stopStream(st) {
  st.stop?.();
  st.stop = null;
}

export default function register(hage) {
  // `follow` does not reconnect: after an end or an error a draw 2 s later follows again.
  function follow(sid) {
    const st = streams.get(sid) || {state: empty(), stop: null, error: null, retryAt: 0, draw: null};
    streams.set(sid, st);
    if (st.stop || Date.now() < st.retryAt) return st;
    const params = st.state.seq ? {sessionId: sid, since: st.state.seq} : {sessionId: sid, lastTurn: true};
    const ended = () => { stopStream(st); st.retryAt = Date.now() + RETRY_MS; };
    st.stop = hage.core.follow("session.journal", params, (m) => {
      if (m.error) {
        st.error = m.error === "bridge-gone" ? "the live stream broke; it reconnects" : m.message;
        ended();
        st.draw?.();
        return;
      }
      // An error is always the last line of its follow, so any other line is from a new one.
      const before = {state: st.state, error: st.error};
      st.error = null;
      if (m.end) ended();
      else st.state = fold(st.state, m);
      if (st.state !== before.state || before.error) st.draw?.();
    });
    return st;
  }

  function body(h, session) {
    const st = streams.get(session.id);
    const v = session.drives && st && view(st.state);
    if (!v) return [];
    const item = (l) => {
      const failed = l.who === "tool" && l.status === "failed";
      const text = l.who === "ask" ? (l.open ? `${l.text} — waits for you, above` : `${l.text} — answered`) : l.text;
      return h("li", {class: `live-l live-${l.who}${failed ? " failed" : ""}${l.who === "ask" && l.open ? " open" : ""}`},
        h("span", {class: "who", text: l.who}),
        h("span", {class: "said", title: l.text, text: failed ? `${text} — failed` : text}));
    };
    const from = v.from === "agent" ? session.agent || "the agent" : v.from || "?";
    return [
      h("div", {class: "live-h", text: [`turn · from ${from}`, v.at ? ago(v.at) : null,
        v.hidden ? `${v.hidden} earlier lines in the Conversation` : null].filter(Boolean).join(" · ")}),
      h("ol", {class: "live-list"}, v.lines.map(item)),
      st.error ? h("div", {class: "live-err", text: st.error}) : null,
    ].filter(Boolean);
  }

  // Before `history` (100) at the same anchor: activity, now, history, subagents.
  hage.panel.section({key: "now", at: "activity", order: 50, title: "now",
    mount: (el, ctx) => {
      const sid = ctx.session.id;
      let now = ctx;
      const draw = () => el.replaceChildren(...body(now.html, now.session));
      const show = (c) => {
        now = c;
        if (c.session.drives) follow(sid).draw = draw;
        else if (streams.has(sid)) stopStream(streams.get(sid));
        draw();
      };
      show(ctx);
      return {update: show, dispose: () => {
        const st = streams.get(sid);
        if (!st) return;
        stopStream(st);
        st.draw = null;
      }};
    }});
}
