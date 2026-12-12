// Activity history in the picked session's panel: one entry per turn, from `session.activity`,
// each opening the records it was inferred from through `session.range`. Its own row after the
// activity row; the History button opens it. Settings → Activity history chooses the style.
import {view, records, whole, readEnded} from "./view.js";

const INFERRED = "≈ ";
const INFERRED_NOTE = "inferred by a model from the conversation — it reports what was said, it does not check the work";
const STYLES = {list: "A", rail: "B", pairs: "C"};
// Text still to come is read again soon; a settled history only now and then.
const SOON = 5000, LATER = 30000, READING = 2000;

const opened = new Set();      // sessionIds whose history is showing
const focused = new Map();     // sessionId → the turn of the last focus that opened its history
const limits = new Map();      // sessionId → how many entries to ask for
const got = new Map();         // sessionId → {reply, limit, at, loading, error}
const reads = new Map();       // sessionId → {asking, busy, error} of its Whole-session read
const states = new Map();      // sessionId → its state at the last poll
let evidence = null;           // {sid, key, reply, all, loading, error} of the open entry
let countSeen = null;          // the History entries setting the limits were set under

const errorText = (err) => err.message || String(err);

function unsettled(reply) {
  return reply.entries.some((e) => {
    const t = e.kind === "group" ? e.latest : e;
    return t.open || (reply.inferring && !t.journal && (!e.request || !e.line));
  });
}

const histClock = (t) => new Date(t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
const histMonthDay = (t) => { const d = new Date(t * 1000); return `${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")}`; };
const histDay = (t) => new Date(t * 1000).toLocaleDateString([], {month: "short", day: "numeric"});
const textOf = (said) => (said.pending ? said.text : INFERRED + said.text);
const turnKey = (sid, e) => `${sid}:${e.turn.startOffset}`;

export default function register(hage) {
  const turnMarks = hage.marks("turn", {public: true});
  const count = () => hage.settings.core("historyCount") || 3;
  const style = () => STYLES[hage.settings.core("historyStyle")] || "A";

  function read(sid, redraw) {
    const mine = got.get(sid);
    const limit = limits.get(sid) || count();
    const wait = mine?.reply?.wholeSession?.read?.running ? READING
      : mine?.error || (mine?.reply && unsettled(mine.reply)) ? SOON : LATER;
    const stale = !(mine?.reply || mine?.error) || mine.limit !== limit || Date.now() - mine.at > wait;
    if (!stale || mine?.loading) return;
    got.set(sid, {...mine, loading: true});
    hage.core.call("session.activity", {sessionId: sid, limit})
      .then((reply) => {
        if (readEnded(mine?.reply?.wholeSession?.read, reply.wholeSession?.read)) {
          limits.set(sid, reply.entries.length + reply.olderUnread);
        }
        got.set(sid, {reply, limit, at: Date.now()});
      })
      .catch((err) => got.set(sid, {...got.get(sid), loading: false, at: Date.now(), limit, error: errorText(err)}))
      .finally(redraw);
  }

  function wholeCall(sid, method, redraw) {
    const w = reads.get(sid) || {};
    reads.set(sid, {...w, busy: true, error: null});
    redraw();
    hage.core.call(method, {sessionId: sid})
      .then((answer) => {
        const reply = got.get(sid)?.reply;
        if (reply) reply.wholeSession = {...reply.wholeSession, read: answer.read};
        reads.set(sid, {});
      })
      .catch((err) => reads.set(sid, {...w, busy: false, error: errorText(err)}))
      .finally(redraw);
  }

  function wholeControl(h, sid, reply, redraw) {
    const w = reads.get(sid) || {};
    const v = whole(reply, {asking: w.asking});
    const error = w.error ? h("span", {class: "hist-start", text: `could not: ${w.error}`}) : null;
    if (!v) return error;
    const ask = () => { reads.set(sid, {asking: true}); redraw(); };
    const cancel = () => { reads.delete(sid); redraw(); };
    const kids = {
      offer: [h("button", {class: "act", text: v.label, title: "infer the text of every older entry, after an estimate",
        onclick: ask})],
      asking: [h("span", {class: "hist-est", text: `Read whole session: ${v.label}`}),
        h("button", {class: "act fill", text: "Read", disabled: w.busy || null,
          onclick: () => wholeCall(sid, "session.activity.read", redraw)}),
        h("button", {class: "act", text: "Cancel", onclick: cancel})],
      reading: [h("span", {class: "hist-busy", text: v.label}),
        h("button", {class: "act stop", text: "Stop", disabled: w.busy || null,
          onclick: () => wholeCall(sid, "session.activity.stop", redraw)})],
      stopping: [h("span", {class: "hist-busy", text: v.label})],
    }[v.state];
    return [...kids, error];
  }

  function openEvidence(sid, e, redraw) {
    if (evidence?.sid === sid && evidence.key === e.key) { evidence = null; redraw(); return; }
    const ev = {sid, key: e.key, loading: true, all: false};
    evidence = ev;
    redraw();
    hage.core.call("session.range", {sessionId: sid, start: e.range.start, end: e.range.end})
      .then((reply) => Object.assign(ev, {reply, loading: false}))
      .catch((err) => Object.assign(ev, {loading: false, error: errorText(err)}))
      .finally(redraw);
  }

  function evidenceBlock(h, sid, e, redraw) {
    const ev = evidence;
    if (ev?.sid !== sid || ev.key !== e.key) return null;
    if (ev.loading) return h("div", {class: "hist-ev"}, h("div", {class: "hist-busy", text: "reading the records…"}));
    if (ev.error) return h("div", {class: "hist-ev"}, h("div", {class: "hist-evh", text: `could not read the records: ${ev.error}`}));
    const r = records(ev.reply, {all: ev.all});
    return h("div", {class: "hist-ev"},
      h("div", {class: "hist-evh", text: r.head}),
      r.lines.map((l) => h("div", {class: "hist-rec"}, h("span", {class: "who", text: l.who}), h("span", {class: "said", text: l.text}))),
      r.hidden ? h("button", {class: "act hist-all", text: `show all ${r.lines.length + r.hidden}`,
        onclick: () => { ev.all = true; redraw(); }}) : null);
  }

  // Outside the entry's button: a chip with a press is a button of its own.
  function marksRow(h, e, session) {
    const marks = turnMarks.marks(e.turn, session);
    if (!marks.length) return null;
    return h("div", {class: "hist-marks"}, marks.map((m) => {
      if (m.href) {
        return h("a", {class: `hist-mark tone-${m.tone}`, dataset: {ext: m.ext, key: m.key, turn: String(e.turn.startOffset)}, href: m.href,
          target: "_blank", rel: "noopener", title: [m.title, `from ${m.ext}`].filter(Boolean).join("\n"), text: m.text});
      }
      const press = m.press && ((ev) => { ev?.stopPropagation?.(); m.press(chip); });
      const chip = h("span", {class: `hist-mark tone-${m.tone}${press ? " xpress" : ""}`,
        dataset: {ext: m.ext, key: m.key, turn: String(e.turn.startOffset)},
        title: [m.title, `from ${m.ext}`].filter(Boolean).join("\n"), text: m.text,
        ...(press ? {role: "button", tabindex: "0", onclick: press,
          onkeydown: (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault?.(); press(ev); } }} : {})});
      return chip;
    }));
  }

  function entryItem(h, session, e, last, redraw, focus) {
    const sid = session.id;
    const evOpen = evidence?.sid === sid && evidence.key === e.key;
    const lit = focus?.turn === turnKey(sid, e);
    const time = h("span", {class: "hist-t", title: new Date(e.at * 1000).toLocaleString()},
      h("span", {class: "d", text: histMonthDay(e.at)}), h("span", {text: histClock(e.at)}));
    const req = h("span", {class: `hist-req${e.request.pending ? " pending" : ""}`, text: textOf(e.request),
      title: e.request.pending ? null : INFERRED_NOTE});
    const line = h("span", {class: `hist-line${e.line.pending ? " pending" : ""}`, text: textOf(e.line),
      title: e.line.pending ? null : INFERRED_NOTE});
    const meta = h("span", {class: `hist-ph${e.open ? " open" : ""}`,
      text: [e.open ? "turn in progress — the request and the current Activity" : e.state, e.note,
        e.error ? `the turn failed: ${e.error}` : null].filter(Boolean).join(" · ")});
    const cls = `hist-e${last ? " last" : ""}${e.open ? " open" : ""}${evOpen ? " ev" : ""}${lit ? " focus" : ""}`;
    const body = style() === "C"
      ? [h("div", {class: "hist-ask"}, time, req), h("div", {class: "hist-ans"}, line), meta]
      : [time, h("div", {class: "hist-txt"}, req, line, meta)];
    const item = h("li", {class: cls},
      h("button", {class: "hist-hit", "aria-expanded": String(evOpen),
        title: "show the records this entry was inferred from", onclick: () => openEvidence(sid, e, redraw)}, body),
      marksRow(h, e, session),
      evidenceBlock(h, sid, e, redraw));
    if (lit) focus.reveal(item);
    return item;
  }

  // A turn focus may name an entry older than the ones read: each step reads `count` more.
  function reachTurn(sid, turn) {
    const mine = got.get(sid);
    if (!mine?.reply || mine.loading) return;
    if (view(mine.reply).entries.some((e) => turnKey(sid, e) === turn) || !mine.reply.olderUnread) return;
    limits.set(sid, mine.reply.entries.length + count());
  }

  function historyBlock(h, session, redraw, focus) {
    const sid = session.id;
    if (focus?.turn) reachTurn(sid, focus.turn);
    read(sid, redraw);
    const mine = got.get(sid);
    const wrap = (...kids) => h("div", {class: `hist hist-${style()}`}, ...kids);
    if (mine?.error && !mine.reply) return wrap(h("div", {class: "hist-start", text: `could not read the history: ${mine.error}`}));
    if (!mine?.reply) return wrap(h("div", {class: "hist-busy", text: "reading the turns…"}));
    const activity = session.saidFrom === "activity" ? session.said.replace(/^≈ /, "") : null;
    const v = view(mine.reply, {step: count(), activity});
    if (!v.entries.length) return wrap(h("div", {class: "hist-start", text: "no turns in this session's transcript"}));
    const top = v.older
      ? h("div", {class: "hist-more"}, mine.loading && mine.limit !== limits.get(sid)
        ? h("span", {class: "hist-busy", text: `reading ${v.older.next} older…`})
        : h("button", {class: "act", text: v.older.label, onclick: () => {
          limits.set(sid, v.entries.length + v.older.next); redraw();
        }}), wholeControl(h, sid, mine.reply, redraw))
      : h("div", {class: "hist-more hist-start", text: `start of the session · ${histDay(v.start)}`});
    const total = v.entries.length + (v.older?.unread || 0);
    return wrap(top,
      h("ol", {class: "hist-list"}, v.entries.map((e, i) => entryItem(h, session, e, i === v.entries.length - 1, redraw, focus))),
      h("div", {class: "hist-foot", text: `${v.entries.length} of ${total} entries · oldest first · `
        + "≈ inferred by a model; click an entry for its records"}));
  }

  function body(h, session, redraw, focus) {
    if (countSeen !== count()) { limits.clear(); countSeen = count(); }
    if (focus?.turn && focused.get(session.id) !== focus.turn) {
      focused.set(session.id, focus.turn);
      opened.add(session.id);
    }
    const on = opened.has(session.id);
    const toggle = h("button", {class: `act hist-hb${on ? " on" : ""}`, "aria-expanded": String(on),
      text: on ? "Hide history" : "History",
      onclick: () => { on ? opened.delete(session.id) : opened.add(session.id); redraw(); }});
    return [h("div", {class: "hist-row"}, toggle), on ? historyBlock(h, session, redraw, focus) : null];
  }

  // A turn that ended changes the session's state: its entries are read again at once.
  hage.on("sessions", (forms) => {
    for (const f of forms) {
      if (states.has(f.id) && states.get(f.id) !== f.state) {
        const mine = got.get(f.id);
        if (mine) mine.at = 0;
      }
      states.set(f.id, f.state);
    }
  });

  hage.panel.section({key: "list", at: "activity", title: "history",
    mount: (el, ctx) => {
      let now = ctx;
      const draw = () => el.replaceChildren(...body(now.html, now.session, draw, now.focus).filter(Boolean));
      draw();
      return {update: (c) => { now = c; draw(); }};
    }});
}
