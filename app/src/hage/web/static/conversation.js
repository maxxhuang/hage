"use strict";
// The Conversation tab of the session panel: Toad, served by hage web (`/api/conversation`), in
// an iframe. Loaded after drive.js.
//
// The panel is rebuilt on every poll, and a moved or re-added iframe reloads: Toad would start
// again. So the frame lives in its own node under <body>, laid over a slot in the panel.

const ConversationModel = (() => {
  const Md = typeof Markdown === "undefined" ? require("./markdown.js") : Markdown;
  // What the tab shows for a session row, its frame ({url} | {starting} | {error}), its drive
  // mode (DriveModel.mode) and a refused resume.
  const WHY = {
    terminal: "It runs in a terminal now.",
    stopping: "It is stopping.",
    unready: "It has nothing to resume yet.",
    cannot: "hage cannot drive this agent.",
  };

  // A resume lists the session as driven before its agent is ready; the row turns alive
  // only then, and only then can a view attach.
  const ready = (x) => Boolean(x.drives && x.liveness === "alive");

  function says(x, frame, mode, refused = null) {
    if (!x.drives) {
      if (mode === "resuming") return {text: "Resuming…", busy: true};
      if (mode === "exited") {
        return {resume: true, text: refused ? `Resume refused: ${refused}`
          : "hage does not drive this session now. Resume it to see the conversation:"
            + " a new process continues it, and no prompt is sent."};
      }
      const why = mode === "unready" && x.notResumableReason ? `It ${x.notResumableReason}.` : WHY[mode] || "";
      const text = `hage does not drive this session now, so there is no conversation to show. ${why}`.trim();
      return mode === "terminal" ? {text, handOver: true} : {text};
    }
    if (!ready(x)) return {text: "Resuming…", busy: true};
    if (!frame || frame.starting) return {text: "Starting Toad…", busy: true};
    if (frame.error) return {text: `Toad did not start: ${frame.error}`, retry: true};
    return null;
  }

  const LIMITS = {w: [400, 4000], h: [200, 4000]};
  const clamp = (v, [lo, hi], room) => Math.round(Math.max(lo, Math.min(hi, room, v)));

  // A drag of (dx, dy) on an edge or a corner ("n", "se", …); `room` is what the window can
  // show. x and y move the panel, so that a west or north edge follows the pointer.
  function resized(from, dx, dy, edge, room) {
    const sideways = edge.includes("e") || edge.includes("w");
    from = {w: sideways ? clamp(from.w, LIMITS.w, room.w) : from.w, h: clamp(from.h, LIMITS.h, room.h)};
    const w = sideways ? clamp(edge.includes("e") ? from.w + dx : from.w - dx, LIMITS.w, room.w) : from.w;
    const h = clamp(edge.includes("s") ? from.h + dy : edge.includes("n") ? from.h - dy : from.h, LIMITS.h, room.h);
    return {w, h, x: edge.includes("w") ? from.w - w : 0, y: edge.includes("n") ? from.h - h : 0};
  }

  // xterm.js sends the same CR for Enter and Shift+Enter, so Toad cannot tell them apart.
  const newLineKey = (e) => e.key === "Enter" && e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey && !e.isComposing;

  // Plain Esc stays Toad's: it closes Toad's menus, and twice it cancels the turn. Auto avoids
  // what the OS takes first: Windows opens the Start menu on Ctrl+Esc.
  function closeModifier(setting, platform) {
    if (setting !== "auto") return setting === "off" ? null : setting;
    return /mac|win/i.test(platform || "") ? "shift" : "ctrl";
  }

  function closeKey(e, modifier) {
    if (e.key !== "Escape" || !modifier) return false;
    const held = {shift: e.shiftKey, ctrl: e.ctrlKey, alt: e.altKey};
    return held[modifier] && !e.metaKey && Object.entries(held).every(([k, v]) => k === modifier || !v);
  }

  const frameUrl = (url, fontSize, openId = null) =>
    `${url}?fontsize=${encodeURIComponent(fontSize)}${openId ? `&hageOpen=${openId}` : ""}`;

  // Why an open found no kept view (the open trace, #742). `prior`: the frame it replaces;
  // `gone`: why this tab last ended a view of the session; `navigation`: how the page loaded.
  // hage web tells a new tab with a kept view from one without, and an end from its own restart.
  function coldReason(prior, gone, fullHistory, navigation) {
    if (prior) {
      if (!prior.error && prior.phase !== "failed" && Boolean(prior.fullHistory) !== Boolean(fullHistory)) return "full-history";
      return "failed";
    }
    if (gone) return gone;
    return navigation === "reload" ? "reload" : "new-tab";
  }

  // `kept`: the JSON this browser saved after a drag, if any.
  function size(kept, setting) {
    const fallback = {w: +setting.convWidth, h: +setting.convHeight};
    try {
      const k = JSON.parse(kept);
      return Number.isFinite(k?.w) && Number.isFinite(k?.h) ? {w: k.w, h: k.h} : fallback;
    } catch {
      return fallback;
    }
  }

  // The key of a view, from its address: /conversation/<key>/ (#743).
  const viewKey = (url) => url?.match(/^\/conversation\/([^/]+)\//)?.[1] ?? null;

  // What this browser tab tells the bridge: the views it has a Toad for, the one on show, and its
  // Toad screen (`size`, in cells, for a refill). The bridge counts the views of every tab and ends
  // the hidden ones past its limits.
  const report = (tab, frames, shown, size = null) => ({tab, shown,
    views: frames.filter((f) => f.host && f.view).map((f) => ({sid: f.sid, view: f.view})),
    ...(size ? {size} : {})});

  // A Toad screen in cells: the panel's size in px over xterm.js's cell, in the bridge's bounds.
  const screen = (px, cell) => ({width: Math.min(400, Math.max(20, Math.floor(px.w / cell.w))),
    height: Math.min(200, Math.max(5, Math.floor(px.h / cell.h)))});

  // The frames the bridge ended, by view (its reply to a report). The one on show is never dropped.
  const dropped = (evict, frames, shown) => (evict || []).flatMap(({view, reason}) => {
    const f = frames.find((x) => x.view === view);
    return f && f.sid !== shown ? [[f.sid, reason]] : [];
  });

  // Only when a conversation comes into view: a poll's redraw must not take the keyboard from
  // hage's own prompt box or a Settings field.
  // `keep`: the session a `panel.go` with `focus: false` opened; the keyboard stays on the page.
  const takesFocus = (wasShown, shown, keep = null) => Boolean(shown && shown !== wasShown && shown !== keep);

  // Where the frame goes over its slot. `rect` is the slot as seen; w and h, its size before the
  // panel's spring scales it. Toad lays its whole screen out again at each new size, so the
  // frame keeps one size and scales with the panel.
  function hostBox(rect, w, h, opacity) {
    const k = w > 0 && Math.abs(rect.width - w) >= 0.5 ? rect.width / w : 1;
    return {left: `${rect.left}px`, top: `${rect.top}px`, width: `${w}px`, height: `${h}px`,
      transform: k === 1 ? "" : `scale(${k})`, opacity: opacity === "1" ? "" : opacity};
  }

  function history(frame) {
    if (!frame?.url) return null;
    return frame.fullHistory
      ? {label: "From latest compaction", fullHistory: false,
        title: "start Toad again with the history from the latest compaction: faster"}
      : {label: "Full history", fullHistory: true,
        title: "start Toad again with the whole history, not only from the latest compaction: slower for a long session"};
  }

  // The extension sections keep the mounts panelBody made; drawing them again would mount each twice.
  // Sections at `actions` act on the session beside its facts, so they stay on the Activity tab.
  // A section with `toggle` stays hidden (not removed: core would drop its mount) until its id is in `opened`.
  // An open one stays open at count 0, so an Undo it still offers stays in view.
  function head(status, asks, body, opened = new Set()) {
    const own = [...body.children].filter((n) => n.classList.contains("xsection") && n.dataset.at !== "actions");
    for (const n of own) if (n.dataset.toggle) n.hidden = !opened.has(`${n.dataset.ext}.${n.dataset.key}`);
    return [status, asks, ...own];
  }

  // The status row buttons of the toggled sections; a closed one at count 0 stays, disabled.
  const toggles = (list, opened) => list.map((t) => {
    const open = opened.has(t.id);
    return {id: t.id, text: `${open ? "Hide" : "Show"} ${t.label}`, count: t.count, disabled: !open && t.count === 0};
  });

  // `put`: the tab the panel was put on; `extTabs`: the keys of the extension tabs shown now.
  const tabToShow = (put, extTabs) => (put === "conversation" || extTabs.includes(put) ? put : "activity");

  // `shown`: the tab of the open panel when another session is picked (null when it is closed);
  // `put`: the tab put on the picked session, if any.
  const tabForNext = (shown, put) => put ?? (shown === "conversation" ? "conversation" : undefined);

  // textual-serve marks its page `-closed` when the socket ends. A view that ends this soon after its
  // page loaded failed at start, and starting it again by itself would loop.
  const FAILED_WITHIN_MS = 10e3;
  const afterEnd = (loadedAt, now) => now - loadedAt < FAILED_WITHIN_MS
    ? {error: "Toad ended right after it started; see toad/serve.log in hage's home"} : null;

  // A Toad view (#560): loading (with recent text, recentView), ready, parked, failed or
  // disposed. Ready: socket open, prompt ready, replay handed to the live follow.
  function viewState(frame, shown) {
    if (!frame || frame.phase === "disposed") return "disposed";
    if (frame.error || frame.phase === "failed") return "failed";
    if (frame.host && frame.sid !== shown) return "parked";
    return frame.phase === "ready" ? "ready" : "loading";
  }

  // The frame's phase after toad-view.js's page phase. A closed socket is startAgainWhenEnded's.
  const advance = (phase, page) => (phase === "loading" && (page === "ready" || page === "failed") ? page : phase);

  // The session in view and its generation: each change is a new selection, so work started
  // for an earlier one (a reply, a preview read) can tell it is late.
  const select = (selection, sid) => (selection.sid === sid ? selection : {sid, gen: selection.gen + 1});
  const current = (selection, token) => Boolean(token && token.sid === selection.sid && token.gen === selection.gen);

  const held = (draft) => {
    const n = [...(draft || "")].length;
    return n ? ` ${n} character${n === 1 ? "" : "s"} held, not sent.` : "";
  };

  const loads = (frame) => viewState(frame, frame?.sid) === "loading";

  // The status of a view whose iframe is there, or whose recent text shows. The recent text
  // looks like Toad, so what the slot would say (`said`) and the recent note are said here.
  function loading(frame, recent = null, said = null) {
    const state = frame?.url ? viewState(frame, frame.sid) : null;
    if (state === "failed") return {text: `Toad is not ready: ${frame.reason}.${held(frame.draft)}`, retry: true};
    const waits = state === "loading" ? `Loading Toad; typed text waits for it.${held(frame.draft)}` : said?.text;
    const text = [waits, recent?.note].filter(Boolean).join(" ");
    return text ? {text, busy: true} : null;
  }

  // Recent text while a view loads (#562): read once for each new frame (`preview.frame`).
  const wantsRecent = (frame, preview) => loads(frame) && preview?.frame !== frame;

  // The read toward GET /api/sessions/{id}/recent: {frame, sid, token, phase: reading | shown |
  // none | failed, recent?, message?}. Drawn only for the selection it was read for.
  function recentView(preview, frame, selection) {
    if (!preview || preview.sid !== frame?.sid || !current(selection, preview.token) || !loads(frame)) return null;
    if (preview.phase === "failed") return {note: `Recent text could not be read: ${preview.message}. Toad still starts.`, prompt: null, text: null};
    if (preview.phase === "none") return {note: "This session has no assistant text on record yet.", prompt: null, text: null};
    if (preview.phase !== "shown") return null;
    const {text, cut, prompt, working, fences} = preview.recent;
    const note = ["Recent text, read only: the last assistant text on record, not the whole conversation.",
      cut ? "The earlier part of this reply is not shown." : "",
      working ? "The agent was still working: this text can be partial." : ""].filter(Boolean).join(" ");
    return {note, prompt: prompt || null, text, fences: fences || []};
  }

  // The reply as Toad's Markdown draws it, built with `h` from markdown.js's parse: only the tags
  // below, and no attribute from the reply, so its HTML shows as text and no link opens. A
  // paragraph's lines join; conversation.css lays the blocks out on Toad's grid. `fences`: the
  // token classes hage read for each fence (GET /api/sessions/{id}/recent).
  const TOAD_TAGS = new Set(["h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "li", "blockquote",
    "pre", "code", "strong", "em", "del", "br", "hr", "table", "thead", "tbody", "tr", "th", "td"]);
  function toadMarkdown(text, h, fences = []) {
    const cells = new WeakMap();
    const width = (kids) => kids.reduce((n, k) => n + (typeof k === "string" ? [...k].length : cells.get(k) ?? 0), 0);
    let code = "";
    const element = (tag, props, content) => {
      if (tag === "a") return h("span", {class: "toad-link"}, content);
      if (!TOAD_TAGS.has(tag)) return content;
      if (tag === "li") return h("li", {}, h("div", {}, content));
      if (tag === "ol") {
        const first = Number.parseInt(props?.start ?? "1", 10) || 1, last = first + content.length - 1;
        return h("ol", {style: `counter-reset:toad-item ${first - 1};--mark:${String(last).length + 3}`}, content);
      }
      if (tag === "h1") return h("h1", {style: `--cells:${width(content)}`}, content);
      // markdown.js builds a fence's `code` just before its `pre`. Toad drops a fence's trailing blanks.
      if (tag === "code") code = content.join("");
      if (tag === "pre") {
        const body = code.trimEnd();
        return h("pre", {}, h("code", {}, tokens(body, fences?.find((f) => f?.code === body)?.spans, h)));
      }
      return h(tag, {}, content);
    };
    const build = (tag, props, ...kids) => {
      const flat = kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
      const content = tag === "code" ? flat : flat.map((k) => (typeof k === "string" ? k.replace(/\n/g, " ") : k));
      const made = element(tag, props, content);
      if (made && typeof made === "object" && !Array.isArray(made)) cells.set(made, width(content));
      return made;
    };
    return Md.render(text, {h: build});
  }

  // A fence's text in spans of the Toad theme's token colours. A span is [start, end, class,
  // styles], in code points; spans that do not fit the text leave it plain.
  function tokens(code, spans, h) {
    if (!Array.isArray(spans)) return [code];
    const chars = [...code], out = [];
    let at = 0;
    for (const span of spans) {
      const [start, end, cls, styles] = Array.isArray(span) ? span : [];
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < at || end <= start || end > chars.length
        || !/^[a-z0-9]+$/.test(cls) || !/^[biu]*$/.test(styles)) return [code];
      if (start > at) out.push(chars.slice(at, start).join(""));
      const style = `color:var(--toad-tok-${cls});background:var(--toad-tok-${cls}-bg,none)`;
      out.push(h("span", styles ? {class: [...styles].map((s) => `tok-${s}`).join(" "), style} : {style}, chars.slice(start, end).join("")));
      at = end;
    }
    if (at < chars.length) out.push(chars.slice(at).join(""));
    return out;
  }

  // xterm.js's cell in Toad's page: the advance and the ascent plus descent of its font, snapped
  // to device pixels as its renderer does. CSS px.
  const cell = (advance, height, dpr) => ({w: Math.floor(advance * dpr) / dpr, h: Math.ceil(height * dpr) / dpr});

  // The Toad theme's colours from GET /api/sessions/{id}/recent: key k is --toad-k.
  const toadVars = (colours) => Object.entries(colours || {})
    .filter(([k, v]) => /^[a-z0-9-]+$/.test(k) && /^#[0-9a-f]{6}$/i.test(v))
    .map(([k, v]) => [`--toad-${k}`, v]);

  // The frame stays under the recent text until Toad takes input.
  const covered = (frame) => Boolean(frame?.url && loads(frame));

  return {says, ready, resized, toadMarkdown, cell, toadVars, report, screen, dropped, viewKey, viewState, advance, select, current, loading, wantsRecent, recentView, covered, size, frameUrl, coldReason, newLineKey, closeModifier, closeKey, takesFocus, hostBox, history, head, toggles, tabToShow, tabForNext, afterEnd};
})();

if (typeof module !== "undefined") module.exports = ConversationModel;

if (typeof document !== "undefined") {
  const CONV = {
    tabs: new Map(),    // sessionId -> the tab its panel was put on: "conversation" or an extension tab
    frames: new Map(),  // sessionId -> {sid, url?, view?, starting?, error?, host?, phase, reason?, draft?}
    drafts: new Map(),  // sessionId -> text typed while no view of it took input; given to its next view
    selection: {sid: null, gen: 0}, // the conversation in view and its generation (ConversationModel.select)
    preview: null, // the recent-text read of the loading view in view (ConversationModel.recentView)
    refused: null, // {sid, message}: the last resume this tab asked for and the daemon refused
    size: null,    // {w, h} in px: this browser's drag, else the Settings default
    pin: null,     // {sid, left, top}: where a west or north drag left an anchored panel
    shown: null,   // sessionId whose conversation is in view now
    opened: new Map(), // sessionId -> Set of "<ext>.<key>": the toggled sections the person opened; a reload closes all
    full: new Set(),   // sessionIds whose last view had Full history: a view started again keeps it
    tab: Math.random().toString(36).slice(2), // this browser tab, in its reports to the bridge
    gone: new Map(),   // sessionId -> why this tab last ended its view (the open trace)
    boot: null,        // the hage web run this tab's last traced open came from
    picked: null,      // {sid, at, awaitingList}: the last pick and its open trace click (#742)
    listed: null,      // when the last list came (the open trace's fleet mark)
    reported: "",      // the last report, so that an unchanged one waits for the interval
  };

  // A view whose Toad never says it takes input (a patch that no longer fits Toad, a stuck
  // replay) fails here, so the person gets Try again; its held draft stays.
  const READY_WAIT_MS = 90e3;

  // A new view replays the whole conversation; a kept one comes back at once. The bridge keeps the
  // views of every tab, counts them and says which hidden ones end (#563, #743).
  const REPORT_MS = 5e3;

  const currentSize = () => CONV.size || ConversationModel.size(saved.get("convSize", null), settings);

  function applySize() {
    const {w, h} = currentSize();
    document.documentElement.style.setProperty("--conv-w", `${w}px`);
    document.documentElement.style.setProperty("--conv-h", `${h}px`);
  }

  // Docked, the panel's free edge is its left one; in a view's row (the Ledger) the view sets the width;
  // the sheet's drag is its height.
  const EDGES = {n: "ns", s: "ns", e: "ew", w: "ew", ne: "nesw", sw: "nesw", nw: "nwse", se: "nwse"};
  const edgesOf = (panel) => panel.classList.contains("ctx-inline") ? ["s"]
    : {docked: ["w"], sheet: ["e", "w"]}[panelPlace()] || Object.keys(EDGES);

  function grips(panel) {
    if (panel.querySelector(":scope > .conv-grip")) return;
    for (const edge of edgesOf(panel)) {
      panel.append(h("div", {class: `conv-grip conv-grip-${edge}`, dataset: {edge}, "aria-hidden": "true",
        style: `cursor:${EDGES[edge]}-resize`,
        title: "drag to resize the session panel", onpointerdown: (e) => drag(e, edge)}));
    }
  }

  function drag(e, edge) {
    if (e.button) return;
    e.preventDefault();
    e.stopPropagation();
    const grip = e.currentTarget, from = currentSize(), [x0, y0] = [e.clientX, e.clientY];
    // Floating, the panel's own spot moves. Anchored, the anchoring would move it again to keep
    // it in the window, so a west or north drag pins it. Docked, its west edge moves by itself.
    // The sheet stays centred, so its width changes by twice the drag to keep the edge under the pointer.
    const place = panelPlace(), floating = place === "floating", grow = place === "sheet" ? 2 : 1;
    const pos = floating ? {...ui.ctxPos} : null;
    const panel = grip.parentElement;
    const was = CONV.pin?.sid === ui.picked ? CONV.pin : null;
    const base = was || {left: panel.offsetLeft, top: panel.offsetTop};
    // Without capture the drag still works while the pointer stays on the grip.
    try { grip.setPointerCapture(e.pointerId); } catch { /* a pointer the browser no longer tracks */ }
    ui.dragging = true;   // a poll's redraw would drop the grip mid-drag
    // The frame would take the pointer from the page as soon as the drag crosses it.
    document.body.classList.add("conv-resizing");
    const move = (m) => {
      const r = ConversationModel.resized(from, (m.clientX - x0) * grow, m.clientY - y0, edge,
        Layouts.convDragMax(settings.layout, {w: innerWidth, h: innerHeight}, document.querySelector("#root > .side")?.offsetWidth || 0, sideW));
      CONV.size = {w: r.w, h: r.h};
      if (floating) ui.ctxPos = {x: pos.x + r.x, y: pos.y + r.y};
      else if (place === "anchored" && !panel.classList.contains("ctx-inline") && (was || r.x || r.y)) {
        CONV.pin = {sid: ui.picked, left: base.left + r.x, top: base.top + r.y};
      }
      applySize();
      placeCtx();
    };
    const up = () => {
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", up);
      grip.removeEventListener("pointercancel", up);
      grip.removeEventListener("lostpointercapture", up);
      document.body.classList.remove("conv-resizing");
      saved.set("convSize", JSON.stringify(currentSize()));
      ui.dragging = false;
      if (ui.renderWaiting) render();
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up);
    grip.addEventListener("pointercancel", up);
    grip.addEventListener("lostpointercapture", up);
  }

  // A new default in Settings replaces this browser's drag.
  const chooseSettingWithoutConversation = chooseSetting;
  chooseSetting = async function (key, value) {
    if (key === "convWidth" || key === "convHeight") {
      CONV.size = null;
      saved.set("convSize", "");
    }
    await chooseSettingWithoutConversation(key, value);
    // textual-serve reads the font size when the page loads: the view is taken back at the new size.
    if (key !== "convFontSize" || settings.convFontSize !== value) return;
    for (const f of CONV.frames.values()) {
      if (!f.host) continue;
      keepDraft(f);
      f.host.querySelector("iframe").src = ConversationModel.frameUrl(f.url, value);
    }
  };

  const extTabs = (x) => (x ? Ext.panelTabHeads(extForm(x)) : []);
  // An extension tab whose owner went off, or whose `when` says no, gives Activity, and is forgotten.
  currentPanelTab = (sid) => {
    if (ui.picked !== sid || !CONV.tabs.has(sid)) return "activity";
    const tab = ConversationModel.tabToShow(CONV.tabs.get(sid), extTabs(rowOf(sid)).map((t) => t.key));
    if (tab === "activity") CONV.tabs.delete(sid);
    return tab;
  };
  const convOn = (x) => Boolean(x && currentPanelTab(x.sessionId) === "conversation");
  // A hover preview would swap the panel, and entering it would pick the hovered session.
  holdsPanel = () => Boolean(ui.picked && currentPanelTab(ui.picked) !== "activity");

  // An explicit Activity is kept until the panel shows it, so a pick that follows does not
  // carry Conversation over it.
  showTab = (sid, tab) => CONV.tabs.set(sid, tab || "activity");

  const pickWithoutConversation = pick;
  pick = function (id, e) {
    CONV.picked = {sid: id, at: traceNow(), awaitingList: !fleet};
    const from = ui.picked;
    if (id && from && id !== from && !taskView) {
      const next = ConversationModel.tabForNext(currentPanelTab(from), CONV.tabs.get(id));
      if (next) CONV.tabs.set(id, next);
    }
    pickWithoutConversation(id, e);
    openPicked(false);
  };

  function choose(x, tab) {
    showTab(x.sessionId, tab);
    render();
  }

  // The open trace (#742): wall-clock seconds. performance.now stops while the Mac sleeps (#796).
  const traceNow = () => Date.now() / 1e3;
  const navigation = () => performance.getEntriesByType?.("navigation")?.[0]?.type || "navigate";
  const traceMark = (frame, name, at = traceNow()) => {
    if (frame?.marks && !(name in frame.marks)) frame.marks[name] = at;
  };

  // Once for each traced open: its marks, this page's and its Toad page's, go to hage web. A view that
  // takes input after its wait failed sends one ready record after the failed one (#1186).
  function sendTrace(frame, outcome) {
    const t = frame?.trace;
    if (!t || (t.sent && !(t.sent === "failed" && outcome === "ready"))) return;
    t.sent = outcome;
    clearTimeout(t.timer);
    const inPage = frame.host?.querySelector("iframe")?.contentWindow?.hageView?.trace?.marks || {};
    const marks = {...inPage, ...frame.marks};
    post("/api/conversation/trace", {openId: t.openId, reason: t.reason, outcome, boot: t.boot, marks}).catch(() => {});
  }

  async function start(x, fullHistory = CONV.full.has(x.sessionId)) {
    const sid = x.sessionId;
    const reason = ConversationModel.coldReason(CONV.frames.get(sid), CONV.gone.get(sid), fullHistory, navigation());
    const awaited = CONV.picked?.sid === sid && CONV.picked.awaitingList;
    if (awaited) CONV.picked.awaitingList = false;
    const clicked = awaited || (CONV.picked?.sid === sid && traceNow() - CONV.picked.at < 2) ? CONV.picked.at : traceNow();
    // The view this frame had: the bridge hands it back even if its socket has not closed yet (#743).
    const replaces = CONV.frames.get(sid)?.view ?? null;
    drop(sid);
    CONV.gone.delete(sid);
    if (fullHistory) CONV.full.add(x.sessionId);
    else CONV.full.delete(x.sessionId);
    const frame = {sid: x.sessionId, starting: true, fullHistory, phase: "loading",
      marks: {click: clicked, ...(awaited && CONV.listed && {fleet: CONV.listed}), post: traceNow()}};
    CONV.frames.set(x.sessionId, frame);
    try {
      const reply = await post("/api/conversation", {sessionId: x.sessionId, fullHistory, replaces});
      if (CONV.frames.get(x.sessionId) !== frame) return;
      Object.assign(frame, {starting: false, url: reply.url, view: ConversationModel.viewKey(reply.url),
        fullHistory: Boolean(reply.fullHistory)});
      if (reply.trace) {
        traceMark(frame, "replied");
        frame.trace = {openId: reply.trace.openId, boot: CONV.boot, reason: reply.refilled ? "refilled" : reason};
        CONV.boot = reply.trace.boot;
      } else {
        delete frame.marks;
      }
    } catch (error) {
      if (CONV.frames.get(x.sessionId) !== frame) return;
      Object.assign(frame, {starting: false, error: error.message});
    }
    render();
  }

  // Removing the iframe closes its socket: the view parks in hage web, and its Toad runs on until
  // hage web ends it.
  // Text a view still held goes back to the session's draft, for its next view.
  function keepDraft(frame) {
    const left = frame?.host?.querySelector("iframe")?.contentWindow?.hageView?.take();
    if (left) CONV.drafts.set(frame.sid, left + (CONV.drafts.get(frame.sid) || ""));
  }

  // A session hage no longer drives: its view ends, so no Toad keeps it.
  function endView(sid) {
    const view = CONV.frames.get(sid)?.view;
    drop(sid);
    if (view) post("/api/conversation/end", {view}).catch(() => {});
  }

  function drop(sid, why = null) {
    const frame = CONV.frames.get(sid);
    sendTrace(frame, frame?.phase === "ready" ? "ready" : "dropped");
    if (frame && why) CONV.gone.set(sid, why);
    keepDraft(frame);
    frame?.host?.remove();
    if (frame) frame.phase = "disposed";
    CONV.frames.delete(sid);
  }

  // Every few seconds, and at once when this tab's views change. A tab with no view reports once,
  // so the bridge forgets its old ones.
  async function reportViews(force = false) {
    const shownView = CONV.frames.get(CONV.shown)?.view ?? null;
    const body = ConversationModel.report(CONV.tab, [...CONV.frames.values()], shownView, toadScreen());
    const said = JSON.stringify([body.shown, body.views.map((v) => v.view)]);
    if (!force && said === CONV.reported) return;
    if (!body.views.length && CONV.reported === JSON.stringify([null, []])) return;
    CONV.reported = said;
    // Only for a report that goes: a taken sample is gone from its view.
    for (const v of body.views) {
      const frame = CONV.frames.get(v.sid);
      const latency = frame?.trace && frame.host?.querySelector("iframe")?.contentWindow?.hageView?.takeLatency?.();
      if (latency?.length) v.latencyMs = latency;
    }
    let reply;
    try {
      reply = await post("/api/conversation/views", body);
    } catch {
      return;  // an older hage web, or none: count and age still apply
    }
    const gone = ConversationModel.dropped(reply.evict, [...CONV.frames.values()], CONV.shown);
    for (const [sid, why] of gone) drop(sid, why);
    if (gone.length) render();
  }
  setInterval(() => reportViews(true), REPORT_MS);

  // A page that goes away says so and names its view on show: the bridge keeps that view as the
  // most recently used, ends nothing, and the reloaded page takes it back (keepalive: the request
  // leaves with the page).
  addEventListener("pagehide", () => {
    const shownView = CONV.frames.get(CONV.shown)?.view ?? null;
    const body = ConversationModel.report(CONV.tab, [...CONV.frames.values()], shownView);
    fetch("/api/conversation/views", {method: "POST", keepalive: true,
      headers: {"Content-Type": "application/json", "X-Hage-Token": TOKEN},
      body: JSON.stringify({...body, leaving: true})}).catch(() => {});
  });

  // toad-view.js in the Toad page holds typed text until Toad takes input, and says when.
  function watchView(frame, iframe) {
    const view = iframe.contentWindow?.hageView;
    if (!view) {
      frame.phase = "ready";
      return;
    }
    view.seed(CONV.drafts.get(frame.sid) || "");
    CONV.drafts.delete(frame.sid);
    const changed = () => {
      if (CONV.frames.get(frame.sid) !== frame) return;
      const phase = ConversationModel.advance(frame.phase, view.phase), moved = phase !== frame.phase;
      Object.assign(frame, {phase, draft: view.draft}, moved ? {reason: view.reason} : {});
      if (frame.trace && view.trace?.marks.firstKey) sendTrace(frame, "ready");
      if (!moved) return showState(frame);
      if (frame.trace && phase === "failed") sendTrace(frame, "failed");
      // Without a key soon, the record goes without its first keystroke.
      if (frame.trace && phase === "ready") frame.trace.timer = setTimeout(() => sendTrace(frame, "ready"), 10e3);
      if (phase === "ready" && frame.wantsFocus && CONV.shown === frame.sid) focusToad(frame);
      render();
    };
    view.on(changed);
    changed();
  }

  // A held draft changes with each key: only the status line is drawn again.
  function showState(frame) {
    const node = [...document.querySelectorAll(".conv-state")].find((n) => n.dataset.sid === frame.sid);
    const said = ConversationModel.loading(frame, recentOf(frame.sid));
    if (node && said) Object.assign(node, {textContent: said.text, title: said.text});
  }

  function failUnlessReady(frame) {
    setTimeout(() => {
      if (CONV.frames.get(frame.sid) !== frame || ConversationModel.viewState(frame, frame.sid) !== "loading") return;
      Object.assign(frame, {phase: ConversationModel.advance(frame.phase, "failed"), reason: `it did not take input within ${READY_WAIT_MS / 1e3} s`});
      sendTrace(frame, "failed");
      render();
    }, READY_WAIT_MS);
  }

  // Toad starts at the same time; a late or failed read never holds it up.
  function readRecent(frame) {
    CONV.preview?.abort.abort();
    const abort = new AbortController();
    const preview = CONV.preview = {frame, sid: frame.sid, token: CONV.selection, phase: "reading", abort};
    const settle = (said) => {
      if (CONV.preview !== preview || !ConversationModel.current(CONV.selection, preview.token)) return;
      if (said.phase === "shown") traceMark(frame, "recentShown");
      Object.assign(preview, said);
      render();
    };
    fetch(`/api/sessions/${encodeURIComponent(frame.sid)}/recent`, {headers: {"X-Hage-Token": TOKEN}, signal: abort.signal})
      .then(async (reply) => {
        const body = await reply.json().catch(() => ({}));
        if (!reply.ok) throw new Error(body.message || `HTTP ${reply.status}`);
        for (const [name, value] of ConversationModel.toadVars(body.result?.toad)) document.documentElement.style.setProperty(name, value);
        const recent = body.result?.recent;
        return recent && {...recent, fences: body.result.fences};
      })
      .then((recent) => settle(recent ? {phase: "shown", recent} : {phase: "none"}),
        (error) => { if (error.name !== "AbortError") settle({phase: "failed", message: error.message}); });
  }

  const recentOf = (sid) => ConversationModel.recentView(CONV.preview, CONV.frames.get(sid), CONV.selection);

  // Its note is in the status line; the slot shows what Toad will show, as Toad lays it out.
  function recentBlock(x, view) {
    return h("div", {class: "conv-recent", dataset: {sid: x.sessionId}},
      view.prompt ? h("p", {class: "conv-recent-prompt", text: view.prompt}) : null,
      view.text ? h("div", {class: "conv-recent-text"}, ConversationModel.toadMarkdown(view.text, h, view.fences)) : null);
  }

  // Toad's face: textual-serve's Roboto Mono (Apache 2.0), which hage serves itself, so the
  // recent text has it before any Toad serves. Its cell is measured again once it loads.
  let toadFace = null;
  function addToadFont() {
    if (toadFace) return;
    const face = toadFace = new FontFace("Roboto Mono", 'url("/static/fonts/RobotoMono-VariableFont_wght.ttf")');
    document.fonts.add(face);
    face.load().then(() => { toadCellKey = ""; applyToadCell(); }, () => { document.fonts.delete(face); toadFace = null; });
  }

  const toadMeasure = document.createElement("canvas").getContext("2d");
  let toadCellKey = "";
  let toadCell = null;

  // The Toad screen this tab would draw: a refill starts the views at it (#744). Only a cell a
  // shown view measured, so the report never loads the font.
  function toadScreen() {
    return toadCell ? ConversationModel.screen(currentSize(), toadCell) : null;
  }

  // The recent text takes Toad's font size and its xterm.js cell, so its lines and wraps fall
  // where Toad's do.
  function applyToadCell() {
    addToadFont();
    const root = document.documentElement, size = settings.convFontSize;
    const font = `${size}px ${getComputedStyle(root).getPropertyValue("--toad-font")}`;
    const key = `${font}|${devicePixelRatio}`;
    if (key === toadCellKey) return;
    toadCellKey = key;
    toadMeasure.font = font;
    const m = toadMeasure.measureText("W"), c = ConversationModel.cell(m.width, m.fontBoundingBoxAscent + m.fontBoundingBoxDescent, devicePixelRatio);
    toadCell = c;
    root.style.setProperty("--toad-font-size", `${size}px`);
    root.style.setProperty("--toad-cell-w", `${c.w}px`);
    root.style.setProperty("--toad-cell-h", `${c.h}px`);
    root.style.setProperty("--toad-tracking", `${c.w - m.width}px`);
  }

  function tabs(x) {
    const on = currentPanelTab(x.sessionId);
    const tab = (id, label, title) => h("button", {role: "tab", class: on === id ? "on" : null, text: label, title,
      "aria-selected": String(on === id), onclick: (e) => { e.stopPropagation(); choose(x, id); }});
    return h("div", {class: "ctabs", role: "tablist", "aria-label": "session views"},
      tab("activity", "Activity", "what hage reads about this session"),
      tab("conversation", "Conversation", "the whole conversation in Toad: hage stays its one writer"),
      extTabs(x).map((t) => tab(t.key, t.title, `from the extension ${t.ext}`)));
  }

  // The tab resumes only on this click: a view never resumes a session by itself (#179).
  async function resume(x) {
    CONV.refused = null;
    DRIVE.pending.set(x.sessionId, "resuming");
    try {
      await driveCall(x, "session.resume", {});
    } catch (error) {
      CONV.refused = {sid: x.sessionId, message: error.message};
    }
    render();
  }

  // Toad binds a new line to Ctrl+J as well as Shift+Enter. The frame is served by hage web, so
  // it is same-origin and its keys can be handled here. xterm.js reads keyCode, which a made
  // KeyboardEvent does not carry; if a later xterm.js reads it otherwise, Shift+Enter sends again.
  function newLineOnShiftEnter(iframe) {
    const doc = iframe.contentDocument, win = iframe.contentWindow;
    if (!doc || !win) return;
    doc.addEventListener("keydown", (e) => {
      if (!ConversationModel.newLineKey(e)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      const ctrlJ = new win.KeyboardEvent("keydown", {key: "j", code: "KeyJ", ctrlKey: true, bubbles: true, cancelable: true});
      for (const name of ["keyCode", "which"]) Object.defineProperty(ctrlJ, name, {get: () => 74});
      e.target.dispatchEvent(ctrlJ);
    }, true);
  }

  // Keys in the frame never reach the page's Esc handler.
  function closeOnEscapeKey(iframe) {
    iframe.contentDocument?.addEventListener("keydown", (e) => {
      const platform = navigator.userAgentData?.platform || navigator.platform;
      if (!ConversationModel.closeKey(e, ConversationModel.closeModifier(settings.toadCloseKey, platform))) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      iframe.blur();
      unpick();
    }, true);
  }

  // After a sleep the socket is gone and the server stops 30 s later; the frame on show is never
  // evicted, so it would stay blank. A new frame starts a new Toad, or reaches the one that still serves.
  // A frame that loads again after its server stopped (a reload, a restored tab) gets hage web's
  // ended page, which no socket closes.
  function startAgainWhenEnded(frame, iframe) {
    const body = iframe.contentDocument?.body;
    if (!body) return;
    if (body.dataset.view === "ended") return void startAgain(frame, frame.hostedAt);
    const loadedAt = Date.now();
    new iframe.contentWindow.MutationObserver((_, observer) => {
      if (!body.classList.contains("-closed")) return;
      observer.disconnect();
      if (iframe.contentDocument?.body === body) startAgain(frame, loadedAt);
    }).observe(body, {attributes: true, attributeFilter: ["class"]});
  }

  function startAgain(frame, since) {
    if (CONV.frames.get(frame.sid) !== frame) return;
    drop(frame.sid, "ended");
    const failed = ConversationModel.afterEnd(since, Date.now());
    if (failed) CONV.frames.set(frame.sid, {sid: frame.sid, fullHistory: frame.fullHistory, ...failed});
    render();
  }

  // xterm.js takes keys in a hidden textarea; it exists once textual-serve's page has run, so a
  // Toad still loading gets the focus at its frame's load event.
  function focusToad(frame) {
    const input = frame.host?.querySelector("iframe")?.contentDocument?.querySelector(".xterm-helper-textarea");
    if (!input) return;
    frame.wantsFocus = false;
    input.focus({preventScroll: true});
  }

  function slot(x) {
    const refused = CONV.refused?.sid === x.sessionId ? CONV.refused.message : null;
    const frame = CONV.frames.get(x.sessionId) || null;
    const said = ConversationModel.says(x, frame, driveMode(x), refused);
    const recent = recentOf(x.sessionId);
    if (recent) return h("div", {class: "conv-slot conv-recenting" + (said ? " conv-said" : "")}, recentBlock(x, recent));
    return h("div", {class: "conv-slot" + (said ? " conv-said" : ""), role: said ? "status" : null},
      said ? [
        h("span", {class: said.busy ? "conv-busy" : null, text: said.text}),
        said.retry ? h("button", {class: "act", text: "Try again", onclick: (e) => { e.stopPropagation(); retryNow(x); }}) : null,
        said.resume ? h("button", {class: "act fill", text: "Resume",
          title: "start a new process that continues this conversation; hage drives it from then on",
          onclick: (e) => { e.stopPropagation(); resume(rowNow(x)); }}) : null,
        said.resume && typeof openLivePick === "function" && !liveReadOnly(rowNow(x))
          ? h("button", {class: "act", dataset: {livepick: "1"}, text: "Model & effort",
              title: "choose the model and effort to use when this session resumes",
              onclick: (e) => { e.stopPropagation(); openLivePick(rowNow(x), e); }})
          : null,
        said.handOver ? handOver(x, true) : null,
      ] : null);
  }

  // Header, asks and extension sections stay outside the frame: hage's, not Toad's.
  const panelBodyWithoutConversation = panelBody;
  panelBody = function (x, inline) {
    const [bar, body] = panelBodyWithoutConversation(x, inline);
    if (ui.picked !== x.sessionId) return [bar, body];
    bar.prepend(tabs(x));
    if (!convOn(x)) return [bar, body];
    const other = ConversationModel.history(CONV.frames.get(x.sessionId));
    const status = body.querySelector(".ch");
    const frame = CONV.frames.get(x.sessionId), recent = recentOf(x.sessionId);
    const state = ConversationModel.loading(frame, recent, recent && ConversationModel.says(x, frame, driveMode(x)));
    if (state) {
      status.append(h("span", {class: "conv-state" + (state.busy ? " conv-busy" : ""), role: "status",
        dataset: {sid: x.sessionId}, text: state.text, title: state.text}));
      if (state.retry) status.append(h("button", {class: "act", text: "Try again",
        onclick: (e) => { e.stopPropagation(); retryNow(x); }}));
    }
    if (other) status.append(h("button", {class: "act conv-history", text: other.label, title: other.title,
      onclick: (e) => { e.stopPropagation(); historyNow(x); }}));
    const sid = x.sessionId, opened = CONV.opened.get(sid) || new Set();
    const toggles = ConversationModel.toggles(Ext.panelToggles(extForm(x)), opened);
    for (const t of toggles) status.append(h("button", {class: "act conv-toggle", disabled: t.disabled, onclick: (e) => {
      e.stopPropagation();
      const now = new Set(CONV.opened.get(sid) || []);
      if (!now.delete(t.id)) now.add(t.id);
      CONV.opened.set(sid, now);
      render();
    }}, t.text, h("span", {class: "conv-count" + (t.count ? "" : " zero"), text: String(t.count)})));
    return [bar, h("div", {class: "cbody conv-head"}, ConversationModel.head(status, askBlocks(x), body, opened)), slot(x)];
  };

  // A kept button reads the frame and the history when it is pressed.
  const retryNow = (x) => start(rowNow(x), CONV.frames.get(x.sessionId)?.fullHistory);
  const historyNow = (x) => start(rowNow(x), ConversationModel.history(CONV.frames.get(x.sessionId))?.fullHistory);

  // The picked session's panel takes its dragged size. drawCtx resets the panel's classes, so this
  // runs before the panel is placed: a floating spot is kept in the window by the panel's height.
  function sizePanel(x) {
    const panel = document.querySelector("#root .ctx-inline") || document.getElementById("ctx");
    const wide = Boolean(x && !panel.hidden && panel.dataset.key === x.sessionId);
    const conversation = wide && convOn(x);
    if (wide) {
      applySize();
      grips(panel);
      if (conversation) applyToadCell();
    } else {
      panel.querySelectorAll(":scope > .conv-grip").forEach((g) => g.remove());
    }
    panel.classList.toggle("panel-wide", wide);
    panel.classList.toggle("conv-wide", conversation);
    document.body.classList.toggle("conv-open", wide && panelPlace() === "docked");
    return {panel, conversation};
  }

  function placeFrame(sized) {
    if (ui.keepFocusOn !== ui.picked) ui.keepFocusOn = null;
    const x = ui.picked && rowOf(ui.picked);
    for (const sid of [...CONV.frames.keys()]) if (!rowOf(sid)?.drives) endView(sid);
    if (CONV.pin && CONV.pin.sid !== ui.picked) CONV.pin = null;
    if (x && convOn(x) && ConversationModel.ready(x) && !CONV.frames.has(x.sessionId)) start(x);
    const {panel, conversation} = sized || sizePanel(x);
    const hole = conversation && panel.querySelector(".conv-slot:not(.conv-said)");
    const shown = hole ? x.sessionId : null;
    const wasShown = CONV.shown;
    CONV.shown = shown;
    CONV.selection = ConversationModel.select(CONV.selection, conversation ? x.sessionId : null);
    if (CONV.preview && !ConversationModel.current(CONV.selection, CONV.preview.token)) {
      CONV.preview.abort.abort();
      CONV.preview = null;
    }
    const inView = conversation && CONV.frames.get(x.sessionId);
    if (ConversationModel.wantsRecent(inView, CONV.preview)) readRecent(inView);
    // Parked, not hidden: at size 0 Toad would lay the whole conversation out again on return.
    for (const f of CONV.frames.values()) if (f.sid !== shown) f.host?.classList.add("conv-parked");
    const frame = shown && CONV.frames.get(shown);
    if (!frame?.url) return void reportViews();
    if (!frame.host) {
      const iframe = h("iframe", {src: ConversationModel.frameUrl(frame.url, settings.convFontSize, frame.trace?.openId),
        title: "Conversation in Toad"});
      traceMark(frame, "iframe");
      iframe.addEventListener("load", () => {
        traceMark(frame, "iframeLoad");
        watchView(frame, iframe);
        newLineOnShiftEnter(iframe);
        closeOnEscapeKey(iframe);
        startAgainWhenEnded(frame, iframe);
        if (frame.wantsFocus) focusToad(frame);
      });
      frame.host = h("div", {class: "conv-host", dataset: {sid: frame.sid}}, iframe);
      frame.hostedAt = Date.now();
      document.body.append(frame.host);
      failUnlessReady(frame);
    }
    frame.host.classList.remove("conv-parked");
    frame.host.classList.toggle("conv-covered", ConversationModel.covered(frame));
    if (ConversationModel.takesFocus(wasShown, shown, ui.keepFocusOn)) {
      frame.wantsFocus = true;
      focusToad(frame);
    }
    if (shown && ui.keepFocusOn === shown) ui.keepFocusOn = null;
    Object.assign(frame.host.style, ConversationModel.hostBox(hole.getBoundingClientRect(),
      hole.offsetWidth, hole.offsetHeight, getComputedStyle(panel).opacity));
    reportViews();
  }

  function placePinned() {
    const el = document.getElementById("ctx");
    const p = CONV.pin;
    const on = Boolean(p && p.sid === ui.picked && panelPlace() === "anchored"
      && el.classList.contains("panel-wide") && !el.hidden && !narrow());
    // The pointer at the node would no longer meet it.
    el.classList.toggle("conv-nudged", on);
    if (!on) return;
    el.style.left = `${clamp(p.left, 8, Math.max(8, pageRight() - el.offsetWidth - 8))}px`;
    el.style.top = `${clamp(p.top, 8, Math.max(8, innerHeight - el.offsetHeight - 8))}px`;
  }

  // Size first: the placement reads the new size.
  const placeCtxWithoutConversation = placeCtx;
  placeCtx = function () {
    const sized = sizePanel(ui.picked && rowOf(ui.picked));
    placeCtxWithoutConversation();
    placePinned();
    placeFrame(sized);
  };
  const drawCtxWithoutConversation = drawCtx;
  drawCtx = function (byId) {
    drawCtxWithoutConversation(byId);
    placeFrame();
  };
  // Runs on each list and each pick, before the page draws: a pick made while the page boots does not
  // wait for the first render (#799). The fleet mark is the list that made the picked row known.
  openPicked = function (listed) {
    if (listed) CONV.listed = traceNow();
    const x = ui.picked && rowOf(ui.picked);
    if (x && convOn(x) && ConversationModel.ready(x) && !CONV.frames.has(x.sessionId)) start(x);
  };
}
