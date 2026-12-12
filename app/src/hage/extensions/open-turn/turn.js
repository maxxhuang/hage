// The open turn as the session panel shows it, folded from the session journal.
// No DOM here: tests run it under node.

const KEEP = 400;   // characters of one line kept, its end
const LAST = 12;

export const empty = () => ({seq: 0, turn: null});
const tail = (text) => (text.length > KEEP ? "…" + text.slice(-KEEP) : text);
const flat = (text) => String(text || "").replace(/\s+/g, " ");

function grow(turn, u) {
  const lines = turn.lines.slice();
  const last = lines[lines.length - 1];
  switch (u.sessionUpdate) {
    case "agent_message_chunk": {
      const text = u.content?.text || "";
      if (last?.who === "agent") lines[lines.length - 1] = {...last, text: tail(last.text + text)};
      else lines.push({who: "agent", text: tail(text)});
      break;
    }
    case "user_message_chunk":
      lines.push({who: "you", text: tail(u.content?.text || "")});
      break;
    case "tool_call":
      lines.push({who: "tool", text: flat(u.title) || u.kind || "a tool", id: u.toolCallId, status: u.status});
      break;
    case "tool_call_update": {
      const i = lines.findIndex((l) => l.who === "tool" && l.id === u.toolCallId);
      if (i < 0) return turn;
      lines[i] = {...lines[i], ...(u.title ? {text: flat(u.title)} : {}), ...(u.status ? {status: u.status} : {})};
      break;
    }
    case "permission_requested":
      lines.push({who: "ask", text: flat(u.toolCall?.title) || "a tool", askId: u.askId, open: true});
      break;
    case "permission_resolved": {
      const i = lines.findIndex((l) => l.who === "ask" && l.askId === u.askId);
      if (i < 0) return turn;
      lines[i] = {...lines[i], open: false};
      break;
    }
    default: return turn;
  }
  return {...turn, lines};
}

// Entries with no seq are transcript replay; the cursor skips what it has seen.
export function fold(state, entry) {
  if (!Number.isInteger(entry?.seq) || entry.seq <= state.seq) return state;
  const u = entry.update || {};
  const next = {...state, seq: entry.seq};
  if (u.sessionUpdate === "turn_started") {
    const who = u.from === "agent" || u.from === "scheduled" ? "note" : "you";
    const handoff = typeof u.handoffLine === "string" && u.handoffLine ? [{who: "note", text: tail(u.handoffLine)}] : [];
    const lines = [...handoff, ...(u.prompt ? [{who, text: tail(u.prompt)}] : [])];
    return {...next, turn: {requestId: u.requestId, from: u.from, at: entry.at, lines}};
  }
  if (u.sessionUpdate === "turn_ended") return {...next, turn: null};
  return next.turn ? {...next, turn: grow(next.turn, u)} : next;
}

export function view(state, {last = LAST} = {}) {
  if (!state.turn) return null;
  const lines = state.turn.lines;
  return {from: state.turn.from, at: state.turn.at, lines: lines.slice(-last),
    hidden: Math.max(0, lines.length - last)};
}
