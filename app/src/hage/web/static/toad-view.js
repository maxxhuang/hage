"use strict";
// In the Toad page, before textual-serve's script: holds typed text until hage's Toad patch says
// Toad takes input, then puts it in the prompt unsent. conversation.js reads `hageView`.

const ToadView = (() => {
  // hage's Toad patch speaks through textual-serve's open_url: `#hage:ready`, `#hage:failed?reason=…`
  // (a fragment, so a page without this script stays where it is).
  function signal(data) {
    if (typeof data !== "string" || !data.startsWith('["open_url"')) return null;
    let url;
    try {
      url = JSON.parse(data)[1]?.url;
    } catch {
      return null;
    }
    if (url === "#hage:ready") return {ready: true};
    if (typeof url === "string" && url.startsWith("#hage:failed")) {
      return {failed: new URLSearchParams(url.split("?")[1] || "").get("reason") || "Toad's agent failed"};
    }
    return null;
  }

  const chars = (s) => [...s];

  // A keydown while input is held. In a text field the typed text comes as an input event;
  // `inField` says so. Enter alone does nothing: a held draft is never sent.
  function keyed(draft, e, inField) {
    if (e.isComposing) return draft;
    if (e.key === "Backspace" && !e.ctrlKey && !e.altKey && !e.metaKey) return chars(draft).slice(0, -1).join("");
    const newLine = (e.key === "Enter" && e.shiftKey) || (e.ctrlKey && !e.altKey && !e.metaKey && e.key.toLowerCase() === "j");
    if (newLine) return `${draft}\n`;
    if (inField || e.ctrlKey || e.altKey || e.metaKey || chars(e.key).length !== 1) return draft;
    return draft + e.key;
  }

  const inserted = (draft, e) => (e.inputType === "insertText" && e.data ? draft + e.data : draft);

  // The held text as the keys that type it: Toad in textual-serve takes no bracketed paste. A
  // line break goes as Ctrl+J, a new line in Toad's prompt, never as Enter; a tab would move the
  // focus, so it goes as spaces.
  const asKeys = (text) => text.replace(/\r\n?/g, "\n").replace(/\t/g, "    ");

  // The open trace (#742): a traced frame's URL names its open, and its socket carries it to
  // hage web, which hands it to the Toad app of that socket.
  const openOf = (search) => {
    const id = new URLSearchParams(search || "").get("hageOpen");
    return id && /^[0-9a-f]{12}$/.test(id) ? id : null;
  };
  const traceUrl = (url, openId) => (openId ? `${url}${url.includes("?") ? "&" : "?"}hageOpen=${openId}` : url);

  return {signal, keyed, inserted, asKeys, openOf, traceUrl};
})();

if (typeof module !== "undefined") module.exports = ToadView;

if (typeof window !== "undefined" && typeof module === "undefined") {
  const Native = window.WebSocket;
  // phase: connecting → loading (socket open) → ready | failed; closed when the socket ends.
  const view = {phase: "connecting", draft: "", reason: null, socket: null, listeners: []};
  // With the open trace on: this page's marks in wall-clock seconds (#796), and ms from a key to the
  // next screen bytes.
  const openId = ToadView.openOf(window.location.search);
  const trace = {marks: {}, latency: [], keyAt: null};
  const mono = () => (performance.timeOrigin + performance.now()) / 1e3;
  const wall = () => Date.now() / 1e3;
  const mark = (name) => { if (openId && !(name in trace.marks)) trace.marks[name] = wall(); };
  const tell = () => { for (const f of view.listeners) f(view); };
  const set = (phase, reason = null) => {
    if (view.phase === phase) return;
    Object.assign(view, {phase, reason});
    tell();
  };
  const put = (text) => view.socket.send(JSON.stringify(["stdin", ToadView.asKeys(text)]));

  window.WebSocket = function (url, protocols) {
    url = ToadView.traceUrl(String(url), openId);
    const socket = protocols === undefined ? new Native(url) : new Native(url, protocols);
    view.socket = socket;
    const send = socket.send.bind(socket);
    // textual-serve sends the size again when the socket opens; the last focus or blur is sent
    // here. Keys are held below.
    let focus = null;
    socket.send = (data) => {
      if (socket.readyState === Native.OPEN) send(data);
      else if (data === '["focus"]' || data === '["blur"]') focus = data;
    };
    socket.addEventListener("open", () => {
      mark("socketOpen");
      if (focus) send(focus);
      set("loading");
    });
    // Added before textual-serve's own listener, so it can keep the signal from it.
    socket.addEventListener("message", (e) => {
      const said = ToadView.signal(e.data);
      if (!said) {
        if (!openId) return;
        mark("firstData");
        if (trace.keyAt !== null && trace.latency.length < 200) trace.latency.push(Math.round((mono() - trace.keyAt) * 1e4) / 10);
        trace.keyAt = null;
        return;
      }
      e.stopImmediatePropagation();
      if (said.failed) return set("failed", said.failed);
      mark("ready");
      const text = view.draft;
      view.draft = "";
      if (text) put(text);
      set("ready");
    });
    socket.addEventListener("close", () => set("closed"));
    return socket;
  };
  Object.assign(window.WebSocket, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3, prototype: Native.prototype});

  const held = () => view.phase !== "ready";
  const inField = (t) => Boolean(t && (t.isContentEditable || /^(TEXTAREA|INPUT)$/.test(t.tagName)));
  const edit = (next) => {
    if (next === view.draft) return;
    view.draft = next;
    tell();
  };
  // Capture on the window runs before xterm.js's own listeners on its textarea.
  window.addEventListener("keydown", (e) => {
    if (openId && !held()) {
      const first = !("firstKey" in trace.marks);
      mark("firstKey");
      if (trace.keyAt === null) trace.keyAt = mono();
      if (first) tell();
    }
    if (!held()) return;
    e.stopImmediatePropagation();
    // The browser's own paste and copy still run, and so does a character key in a text field:
    // each comes back as its own paste or input event.
    const clipboard = (e.metaKey || e.ctrlKey) && ["v", "c"].includes(e.key.toLowerCase());
    const typing = inField(e.target) && !e.ctrlKey && !e.metaKey && !e.altKey && [...e.key].length === 1;
    if (!clipboard && !typing) e.preventDefault();
    edit(ToadView.keyed(view.draft, e, inField(e.target)));
  }, true);
  window.addEventListener("beforeinput", (e) => {
    if (!held()) return;
    e.stopImmediatePropagation();
    e.preventDefault();
    edit(ToadView.inserted(view.draft, e));
  }, true);
  window.addEventListener("paste", (e) => {
    if (!held()) return;
    e.stopImmediatePropagation();
    e.preventDefault();
    edit(view.draft + (e.clipboardData?.getData("text/plain") || ""));
  }, true);
  for (const type of ["keypress", "keyup", "input", "compositionstart", "compositionupdate", "compositionend"]) {
    window.addEventListener(type, (e) => { if (held()) e.stopImmediatePropagation(); }, true);
  }

  window.hageView = {
    get phase() { return view.phase; },
    get draft() { return view.draft; },
    get reason() { return view.reason; },
    on(f) { view.listeners.push(f); },
    // A draft kept from an earlier view of the session: held, or put in the prompt when ready.
    seed(text) {
      if (!text) return;
      if (view.phase === "ready") put(text);
      else edit(text + view.draft);
    },
    take() {
      const text = view.draft;
      view.draft = "";
      return text;
    },
    // The open trace: null when this view is not traced.
    get trace() { return openId ? {openId, marks: {...trace.marks}} : null; },
    takeLatency() {
      const got = trace.latency;
      trace.latency = [];
      return got;
    },
  };
}
