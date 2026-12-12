// Activity history as the panel shows it, from a `session.activity` or `session.range` reply.
// No DOM here: tests run it under node.

// "inferred" alone would read like the ≈ mark of an inferred text.
const endWords = (reason) => (reason === "inferred" ? "end inferred" : reason);
const SOURCE = {skill: "skill", scheduled: "scheduled", unknown: "may not be from a human"};
const noteOf = (t) => (t.source === "extension" ? `from ${t.sender || t.ext}`
  : t.source === "session" ? `from ${t.senderLabel || t.sender}` : SOURCE[t.source] || null);

// What a mark on `history.turn` gets: the turn the entry shows.
const markItem = (t) => Object.freeze({startOffset: t.startOffset, endOffset: t.endOffset, startedAt: t.startedAt,
  endedAt: t.endedAt, open: t.open, source: t.source, ext: t.ext || null, sender: t.sender || null, hop: t.hop || 0});

// A group shows its latest turn: that is the one whose text was inferred. An open turn's
// line is the session's Activity.
function entry(e, pending, activity) {
  const t = e.kind === "group" ? e.latest : e;
  const said = (text) => (text ? {text, inferred: true} : {text: pending, inferred: false, pending: true});
  return {
    key: e.startOffset, at: e.kind === "group" ? e.from : t.startedAt,
    open: t.open, state: t.open ? "in progress" : endWords(t.endReason), error: t.error || null,
    note: e.kind === "group" ? `×${e.count} scheduled, same prompt` : noteOf(t),
    request: said(e.request), line: said(t.open ? activity : e.line),
    range: {start: t.startOffset, end: t.endOffset},
    turn: markItem(t),
  };
}

// Newest first in the daemon, so older pages come back by asking for more entries.
function view(reply, {step = 3, activity = null} = {}) {
  const pending = reply.inferring ? "not inferred yet" : "the model is off";
  const entries = reply.entries.map((e) => entry(e, pending, activity));
  const unread = reply.olderUnread;
  const next = Math.min(unread, step);
  return {
    entries,
    older: unread ? {unread, next, label: `Show ${next} older`} : null,
    start: unread || !entries.length ? null : entries[0].at,
  };
}

// The same words as `hage activity --all`.
function estimateText(est) {
  const money = est.costUsd == null ? "cost unknown"
    : `${est.costUsd >= 0.01 ? `≈ $${est.costUsd.toFixed(2)}` : "< $0.01"} API-equivalent`;
  const s = est.seconds;
  const took = s < 60 ? `≈ ${s} s` : s < 3600 ? `≈ ${Math.round(s / 60)} min`
    : `≈ ${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  return `≈ ${est.calls} call${est.calls === 1 ? "" : "s"}, ${money}, ${took}`
    + (est.rough ? " (rough)" : "");
}

// The Whole-session read is the daemon's, so every client shows the same progress; only
// the estimate open for consent is this client's own.
function whole(reply, {asking = false} = {}) {
  const w = reply.wholeSession;
  const read = w?.read;
  if (read?.running) {
    return read.stopped
      ? {state: "stopping", label: `Stopping: ${read.done} of ${read.total} read; the calls running finish`}
      : {state: "reading", label: `Reading ${read.done} of ${read.total}…`};
  }
  if (!w || !reply.olderUnread || !w.estimate.calls) return null;
  return asking ? {state: "asking", label: estimateText(w.estimate)}
    : {state: "offer", label: "Read whole session"};
}

const readEnded = (was, now) => Boolean(was?.running && now && !now.running && !now.stopped);

const FIRST_LINES = 40;
const flat = (t) => String(t || "").replace(/\s+/g, " ").trim();
const words = (u) => flat(u.content?.text);

function recordLine(u) {
  switch (u.sessionUpdate) {
    case "user_message_chunk": {
      const who = !u.provenance || u.provenance === "human" ? "you"
        : `you · ${u.provenance === "steering" ? "steered" : u.provenance}`;
      return words(u) && {who, text: words(u)};
    }
    case "agent_message_chunk": return words(u) && {who: "agent", text: words(u)};
    case "tool_call": return {who: "tool", text: flat(u.title) || u.kind || "a tool"};
    case "turn_end": return {who: "end", text: endWords(u.reason)};
    default: return null;
  }
}

function records(reply, {all = false} = {}) {
  const lines = reply.updates.map(recordLine).filter(Boolean);
  const shown = all ? lines : lines.slice(0, FIRST_LINES);
  return {
    head: `${reply.updates.length} records · bytes ${reply.start}–${reply.end}`
      + (reply.truncated ? " · only the first 1 MB is read" : ""),
    lines: shown, hidden: lines.length - shown.length,
  };
}

export {view, records, whole, estimateText, readEnded};
