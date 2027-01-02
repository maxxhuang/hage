// The artifacts page half: it reads the core artifact store only, never the finder.
import {MB, bytes, paneBody, viewable} from "./viewer.js";

// The `artifacts.changed` hint reads again at once; these slow polls only cover a lost hint.
const BADGE_MS = 30000;
const PANEL_MS = 30000;
const STALL_MS = 3000;
// A look-back that sends no `messages.lookedBack` for this long is given up.
const LOOK_MS = 120000;
const DONE_MS = 8000;
const TOAST_MS = 8000;
// How long the bar's rise plays; past it, a redraw that puts the bar back plays nothing.
const RISE_MS = 400;
// Rows of one kind collapse into a group row from this many.
const BUNCH_MIN = 3;
// The viewer pane's width in the Split layout: where it starts, and the browser key that keeps it.
const PANE_W = 560;
const PANE_KEY = "hage.artifacts.paneWidth";

const counts = new Map();  // sessionId → {kept, found, label}: the label is the store's, for a forgotten session's task
const panel = new Map();   // sessionId → {reply, error, at, alive}: the panel's last read
const panels = new Set();  // the mounted panel sections: {session(), read(), draw()}
const views = new Set();   // the mounted views: {load(), draw()}
const taskLines = new Set(); // the mounted task sections: {draw()}
const looking = new Map(); // sessionId → {name, waiting: Set | null, arrived: Map, timer}
const looked = new Map();  // sessionId → {text, tone, timer}: what the last look-back did
let badgeAt = 0, badgeLoading = false, badgeAgain = false, badgeTimer = null;

// A timer that does not hold a test run open (a browser timer has no `unref`).
function later(fn, ms) {
  const t = setTimeout(fn, ms);
  t?.unref?.();
  return t;
}

function span(seconds) {
  const s = Math.max(0, seconds);
  for (const [unit, size] of [["d", 86400], ["h", 3600], ["m", 60]]) {
    if (s >= size) return `${Math.round(s / size)} ${unit}`;
  }
  return `${Math.round(s)} s`;
}
const ago = (at) => (at ? `${span(Date.now() / 1000 - at)} ago` : "");
const message = (err) => err?.message || String(err);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
// Every count is kept / new; "" when both are 0.
const tally = ({kept = 0, found = 0} = {}) => (kept || found ? `${kept} kept / ${found} new` : "");
const tallied = (arts) => ({kept: arts.filter((a) => a.status === "kept").length,
  found: arts.filter((a) => a.status === "found").length});

// A live session goes by the page's own name for it; the store's label names only a forgotten one.
function who(sid, reply, ctx) {
  const live = ctx.session(sid), label = reply.sessions?.[sid] || {};
  if (live) return live.line || sid;
  const name = label.name || (label.cwd ? label.cwd.split("/").pop() : "") || sid.slice(0, 8);
  return label.forgottenAt ? `${name} · forgotten` : name;
}

function skipped(gap) {
  const from = gap.turnFrom ?? gap.turnTo, to = gap.turnTo ?? gap.turnFrom;
  if (from === null || from === undefined) return "a batch";
  return from === to ? `the turn at ${from}` : `the turns at ${from}–${to}`;
}

function bySession(artifacts) {
  const out = new Map();
  for (const a of artifacts) {
    if (!out.has(a.sessionId)) out.set(a.sessionId, []);
    out.get(a.sessionId).push(a);
  }
  return out;
}

// The browser can leave the clipboard promise pending forever when it wants a gesture.
async function copy(text) {
  const stalled = new Promise((_, no) => setTimeout(() => no(new Error("stalled")), STALL_MS));
  try {
    await Promise.race([navigator.clipboard.writeText(text), stalled]);
  } catch {
    throw new Error("the browser did not copy it");
  }
}

// Only a web address is a link: a transcript could name a `javascript:` one.
const WEB = /^https?:\/\//i;

const trimmed = (p) => p.replace(/(.)\/+$/, "$1");
const baseName = (p) => trimmed(p).split("/").pop() || p;
function folder(p) {
  const at = trimmed(p).lastIndexOf("/");
  return at > 0 ? p.slice(0, at) : "/";
}
// A file goes by its name, its folder after it; its title (a Markdown heading) is in the hint.
const named = (a) => (a.kind === "file" ? baseName(a.value) : a.title || a.value);

// A press on the text copies the path or URL; the Open button opens it.
function pressable(hage, h, a) {
  const text = named(a);
  const titled = a.kind === "file" && a.title ? `${a.title}\n` : "";
  if (a.kind === "inline") return h("span", {class: "art-value", title: a.value, text});
  return h("button", {class: "art-value", type: "button", title: `${titled}copy ${a.value}`, text,
    onclick: () => copy(a.value).then(() => hage.notice(`${a.kind === "file" ? "the path" : "it"} is on the clipboard`),
      (err) => hage.notice(`${message(err)}: ${a.value}`, {tone: "caution"}))});
}

// The daemon's OS names the file manager: Show in Finder, Show in Explorer, Show in folder.
// Asked at the first draw: register only records.
let revealLabel = "Show in folder", revealAsked = null;
function askReveal(hage, redraw) {
  revealAsked ??= hage.call("opener").then((said) => {
    if (said?.reveal && said.reveal !== revealLabel) {
      revealLabel = said.reveal;
      redraw();
    }
  }, () => {});
}

// Open, and for a file Show in folder. The daemon half takes the path from the store by id.
function openButtons(hage, h, a) {
  if (a.kind !== "file" && !(a.kind === "url" && WEB.test(a.value))) return [];
  const run = (params) => hage.call("open", params)
    .then((said) => { if (said?.refused) hage.notice(`not opened: ${said.refused}`, {tone: "caution"}); },
      (err) => hage.notice(`not opened: ${message(err)}`, {tone: "caution"}));
  const b = (text, title, params) => h("button", {class: "act art-act art-open", type: "button", text,
    title: a.gone ? "file is gone" : title, disabled: Boolean(a.gone),
    onclick: (e) => { e?.stopPropagation?.(); return run(params); }});
  if (a.kind === "url") return [b("Open", `open ${a.value}`, {id: a.id})];
  return [b("Open", `open ${a.value}`, {id: a.id}),
    b(revealLabel, `show ${a.value} in its folder`, {id: a.id, reveal: true})];
}
const dirOf = (h, a) => (a.kind === "file" ? h("span", {class: "art-dir", title: a.value, text: folder(a.value)}) : null);

const goneMark = (h) => h("span", {class: "art-gone-mark", title: "this file is not there now", text: "gone"});

// Another extension's mark: a link for an `href` (the host keeps only http(s)), a button for a `press`, else text.
function markChip(h, m) {
  const attrs = {class: `art-mark tone-${m.tone}`, dataset: {ext: m.ext, key: m.key}, text: m.text,
    title: [m.title, `from ${m.ext}`].filter(Boolean).join("\n")};
  if (m.href) return h("a", {...attrs, href: m.href, target: "_blank", rel: "noopener"});
  if (!m.press) return h("span", attrs);
  const chip = h("button", {...attrs, class: `act art-act ${attrs.class}`, type: "button",
    onclick: (e) => { e?.stopPropagation?.(); m.press(chip); }});
  return chip;
}

// The view's table columns; with no header picked, rows keep the store's order.
const COLUMNS = [
  ["name", "Name", (a) => named(a).toLowerCase()],
  ["kind", "Kind", (a) => a.kind],
  ["mediaType", "Media type", (a) => a.mediaType || ""],
  ["lastAt", "Last seen", (a) => a.lastAt || 0],
  ["count", "Count", (a) => a.count || 0],
  ["status", "Status", (a) => a.status],
];
const STATUS = {found: "new", kept: "kept", dismissed: "dismissed", hidden: "hidden"};
// What a filter asks for when the hidden rows are listed too; "all" has them already.
const WITH_HIDDEN = {shown: ["kept", "found", "hidden"], kept: ["kept", "hidden"], found: ["found", "hidden"]};

function sorted(arts, sort) {
  const col = COLUMNS.find(([key]) => key === sort.key);
  if (!col) return arts;
  const value = col[2];
  return [...arts].sort((x, y) => {
    const a = value(x), b = value(y);
    return (a < b ? -1 : a > b ? 1 : 0) * sort.dir;
  });
}

const GITHUB = /^https?:\/\/(?:www\.)?github\.com\/([^/]+\/[^/]+)\/(issues|pull)\/\d+/i;

// [key, label] of the kind a row shares with others: a repo's issues or pulls, a host, a folder.
function kindOf(a) {
  if (a.kind === "url" && WEB.test(a.value)) {
    const gh = GITHUB.exec(a.value);
    if (gh) return [`gh ${gh[1]} ${gh[2]}`, `${gh[1]} ${gh[2] === "pull" ? "pulls" : "issues"}`];
    try {
      const host = new URL(a.value).host;
      return [`host ${host}`, host];
    } catch {
      return null;
    }
  }
  return a.kind === "file" ? [`dir ${folder(a.value)}`, folder(a.value)] : null;
}

// One session's sorted rows as items: a row, or a group of rows of one kind at its first row's place.
function itemsOf(sid, arts) {
  const kinds = new Map();
  for (const a of arts) {
    const k = kindOf(a);
    if (!k) continue;
    if (!kinds.has(k[0])) kinds.set(k[0], {label: k[1], arts: []});
    kinds.get(k[0]).arts.push(a);
  }
  const out = [], placed = new Set();
  for (const a of arts) {
    const k = kindOf(a), bunch = k && kinds.get(k[0]);
    if (!bunch || bunch.arts.length < BUNCH_MIN) {
      out.push({key: `r:${a.id}`, a, ids: [a.id]});
    } else if (!placed.has(k[0])) {
      placed.add(k[0]);
      out.push({key: `g:${sid} ${k[0]}`, label: bunch.label, arts: bunch.arts, ids: bunch.arts.map((x) => x.id)});
    }
  }
  return out;
}

export default function register(hage) {
  // The next poll of a quiet Constellation can be 10 minutes away, so a read that failed or came too soon gets its own timer.
  function countIn(ms) {
    clearTimeout(badgeTimer);
    badgeTimer = later(() => countAll(true), ms);
  }

  function countAll(now = false) {
    if (badgeLoading) {
      badgeAgain = badgeAgain || now;
      return;
    }
    const wait = badgeAt + BADGE_MS - Date.now();
    if (!now && wait > 0) {
      countIn(wait);
      return;
    }
    clearTimeout(badgeTimer);
    badgeLoading = true;
    hage.core.call("artifacts.list", {status: ["found", "kept"], forgotten: true})
      .then((reply) => {
        counts.clear();
        for (const a of reply.artifacts || []) {
          if (!counts.has(a.sessionId)) counts.set(a.sessionId, {kept: 0, found: 0, label: reply.sessions?.[a.sessionId] || {}});
          counts.get(a.sessionId)[a.status]++;
        }
        for (const t of taskLines) t.draw();
        hage.redraw();
      })
      .catch(() => countIn(BADGE_MS))
      .finally(() => {
        badgeAt = Date.now();
        badgeLoading = false;
        if (badgeAgain) {
          badgeAgain = false;
          countAll(true);
        }
      });
  }

  const drawAll = (sid) => {
    for (const p of panels) if (p.session().id === sid) p.draw();
    for (const v of views) v.draw();
  };

  // Other extensions mark a row: chips in its actions cell (`item`), and rows of their own under it (`itemRows`).
  const itemMarks = hage.marks("item", {public: true});
  const rowMarks = hage.marks("itemRows", {public: true});
  const drawMarks = () => {
    for (const p of panels) p.draw();
    for (const v of views) v.draw();
  };
  itemMarks.onChange(drawMarks);
  const reveal = () => askReveal(hage, drawMarks);
  rowMarks.onChange(drawMarks);

  hage.on("sessions", () => countAll());
  // Core sends the hint `artifacts.changed`; a page's own `on` is under its id, `artifacts`.
  hage.on("changed", (data) => {
    countAll(true);
    for (const p of panels) if (!data?.sessionId || p.session().id === data.sessionId) p.read();
    for (const v of views) v.load();
  });

  // Look-back answers at once and runs in the background; core sends `messages.lookedBack`
  // when each extractor is done, with how many new artifacts it found.
  function lookBack(sid, name) {
    if (looking.has(sid)) return Promise.resolve();
    const run = {name, waiting: null, arrived: new Map()};
    run.timer = later(() => done(sid, {text: "Look back: no answer in 2 minutes", tone: "caution"}), LOOK_MS);
    looking.set(sid, run);
    clearTimeout(looked.get(sid)?.timer);
    looked.delete(sid);
    drawAll(sid);
    return hage.core.call("messages.lookBack", {sessionId: sid}).then((reply) => {
      if (looking.get(sid) !== run) return;
      run.waiting = new Set(reply?.extractors || []);
      settle(sid);
    }, (err) => {
      if (looking.get(sid) !== run) return;
      clearTimeout(run.timer);
      looking.delete(sid);
      hage.notice(`look back ${name}: ${message(err)}`, {tone: "caution"});
      drawAll(sid);
    });
  }
  function settle(sid) {
    const run = looking.get(sid);
    if (!run?.waiting || [...run.waiting].some((x) => !run.arrived.has(x))) return;
    let n = 0;
    for (const x of run.waiting) n += run.arrived.get(x);
    done(sid, {text: n ? `Look back done: ${n} new` : "Look back done: nothing new", tone: "info"});
  }
  function done(sid, said) {
    const run = looking.get(sid);
    if (!run) return;
    clearTimeout(run.timer);
    looking.delete(sid);
    hage.notice(`${run.name}: ${said.text.replace(/^L/, "l")}`, {tone: said.tone});
    looked.set(sid, {...said, at: Date.now(), timer: later(() => { looked.delete(sid); drawAll(sid); }, DONE_MS)});
    later(() => drawAll(sid), RISE_MS);
    drawAll(sid);
  }
  hage.ext("messages").on("lookedBack", (data) => {
    const run = looking.get(data?.sessionId);
    if (!run) return;
    run.arrived.set(data.extractor, (run.arrived.get(data.extractor) || 0) + (data.new || 0));
    settle(data.sessionId);
  });

  const lookBackButton = (h, sid, name) => {
    const busy = looking.has(sid);
    return h("button", {class: "act art-act art-look" + (busy ? " art-busy" : ""), type: "button", disabled: busy,
      "aria-busy": busy ? "true" : null,
      title: busy ? "reading this session's messages again" : "read this session's messages again from its start",
      onclick: () => lookBack(sid, name)},
    busy ? h("span", {class: "art-spin", "aria-hidden": "true"}) : null, busy ? "Looking back…" : "Look back");
  };
  const lookedLine = (h, sid) => {
    const said = looked.get(sid);
    const fading = Date.now() - said?.at < RISE_MS;
    return said ? h("div", {class: `art-looked art-looked-${said.tone}` + (fading ? " art-fade" : ""), role: "status", text: said.text}) : null;
  };

  // The artifacts window: the view's table for one session (`sessionId`) or one task (`task`), over the page.
  const artWindow = hage.layer({key: "window", kind: "modal", mount: (el, ctx) => {
    const h = ctx.html, {sessionId: sid, task, status} = ctx.args;
    const name = sid ? ctx.session(sid)?.line || sid : `task ${ctx.tasks().find((t) => t.id === task)?.name || task}`;
    const body = h("div", {class: "art-window-body"});
    el.append(h("div", {class: "art-window"},
      h("div", {class: "art-window-head"},
        h("h2", {class: "art-window-title", text: `Artifacts · ${name}`}),
        h("button", {class: "act plain art-act", type: "button", text: "Close", title: "close the window (Esc)", onclick: () => ctx.close()})),
      body));
    return filtered(body, ctx, {...(sid ? {sessionId: sid} : {task}), status, view: ctx.args.view ?? null});
  }});
  const openWindow = (sid, status = "shown", view = null) => artWindow.open({sessionId: sid, status, view});

  hage.session.badge("found", (form) => {
    const c = counts.get(form.id);
    return tally(c) ? {text: `${c.kept}/${c.found}`, tone: c.found ? "info" : "quiet",
      title: `${tally(c)} artifacts (new: not kept or dismissed yet). Press to open them`} : null;
  }, {press: (form) => openWindow(form.id, "kept")});

  // A task's count: its sessions, and its forgotten sessions that still have kept artifacts.
  const taskCount = (ctx) => {
    const own = new Set(ctx.sessions().map((s) => s.id)), sum = {kept: 0, found: 0};
    for (const [sid, c] of counts) {
      if (!own.has(sid) && !(c.label.forgottenAt && c.label.taskId === ctx.task.id)) continue;
      sum.kept += c.kept;
      sum.found += c.found;
    }
    return sum;
  };
  hage.task.badge("found", (task, ctx) => {
    const c = taskCount(ctx);
    return tally(c) ? {text: `${c.kept}/${c.found}`, tone: c.found ? "info" : "quiet", data: {kept: c.kept, new: c.found},
      title: `${tally(c)} artifacts in this task (new: not kept or dismissed yet). Press to open them`} : null;
  }, {press: (task) => artWindow.open({task: task.id, status: "kept"})});
  hage.task.section({key: "list", title: "artifacts", mount: (el, first) => {
    let ctx = first;
    const h = ctx.html;
    const draw = () => {
      const said = tally(taskCount(ctx));
      el.replaceChildren(...(said ? [h("div", {class: "art-task-line"}, h("span", {text: `${said} · `}),
        h("button", {class: "act plain art-act art-task-open", type: "button", text: "Open",
          title: "open the artifacts of this task's sessions in a window",
          onclick: () => artWindow.open({task: ctx.task.id, status: "shown"})}))] : []));
    };
    const mounted = {draw};
    taskLines.add(mounted);
    countAll();
    draw();
    return {update: (c) => { ctx = c; draw(); }, dispose: () => taskLines.delete(mounted)};
  }});

  // The viewer pane beside the table (the window and the view; the panel has View).
  // `listed()`: the rows of the latest read; `draw()` draws the table and the pane.
  function viewerPane(h, listSide, {markdown, listed, draw, act, focusList}) {
    let inView = null, viewRead = null, readSeq = 0, paneKey = "";
    const paneEl = h("div", {class: "art-pane", role: "region", "aria-label": "viewer"});
    const limits = () => ({text: hage.settings.get("textLimit") * MB, file: hage.settings.get("fileLimit") * MB});
    const show = (a) => {
      inView = a;
      const mine = ++readSeq;
      if (a.kind !== "file") {
        viewRead = {seq: mine, at: Date.now()};
        return draw();
      }
      viewRead = {seq: mine, loading: true};
      draw();
      return hage.core.call("artifacts.file", {id: a.id, read: limits().text})
        .then((info) => ({info}), (err) => ({error: message(err)}))
        .then((r) => {
          if (mine !== readSeq) return;
          viewRead = {seq: mine, at: Date.now(), ...r};
          draw();
        });
    };
    const close = () => {
      inView = null;
      viewRead = null;
      readSeq++;
      draw();
      focusList();
    };
    let paneW = PANE_W;
    try { paneW = Number(localStorage.getItem(PANE_KEY)) || PANE_W; } catch { /* no browser storage */ }
    const handle = h("div", {class: "art-handle", title: "drag to set the viewer's width", "aria-hidden": "true",
      onpointerdown: (e) => {
        const doc = e.target.ownerDocument, box = split.getBoundingClientRect();
        const moveTo = (ev) => {
          paneW = Math.round(Math.max(280, Math.min(box.width - 390, box.right - ev.clientX)));
          split.style.setProperty("--art-pane-w", `${paneW}px`);
        };
        const stop = () => {
          doc.removeEventListener("pointermove", moveTo);
          doc.removeEventListener("pointerup", stop);
          try { localStorage.setItem(PANE_KEY, String(paneW)); } catch { /* no browser storage */ }
        };
        doc.addEventListener("pointermove", moveTo);
        doc.addEventListener("pointerup", stop);
        e.preventDefault();
      }});
    const split = h("div", {class: "art-split"}, listSide, handle, paneEl);
    split.style.setProperty("--art-pane-w", `${paneW}px`);
    const paneHead = (a) => {
      const b = (text, title, run, more = "") => h("button", {class: `act art-act ${more}`, type: "button", title, text, onclick: run});
      const info = viewRead?.info, file = a.kind === "file";
      const meta = file ? [info?.size !== null && info?.size !== undefined ? bytes(info.size) : "", info?.mediaType || info?.viewer || "",
        viewRead?.at ? `read ${new Date(viewRead.at).toLocaleTimeString()}` : ""].filter(Boolean).join(" · ") : a.kind;
      return h("div", {class: "art-pane-head"},
        h("div", {class: "art-pane-main"},
          h("div", {class: "art-pane-title"},
            h("span", {class: "art-pane-name", title: a.value, text: named(a)}),
            h("span", {class: `art-pane-status art-pane-${a.status}`, text: STATUS[a.status] || a.status})),
          file ? h("button", {class: "art-pane-path", type: "button", title: `copy ${a.value}`, text: `\u200e${trimmed(folder(a.value))}/\u200e`,
            onclick: () => copy(a.value).then(() => hage.notice("the path is on the clipboard"),
              (err) => hage.notice(`${message(err)}: ${a.value}`, {tone: "caution"}))}) : null,
          h("div", {class: "art-pane-meta", text: meta})),
        h("div", {class: "art-pane-acts"},
          file ? openButtons(hage, h, a) : null,
          file ? b("Reload", "read the file again", () => show(a)) : null,
          a.status !== "kept" ? b("Keep", "keep it (K)", () => act("artifacts.status", {id: a.id, status: "kept"})) : null,
          a.status !== "dismissed" ? b("Dismiss", "dismiss it (D)", () => act("artifacts.status", {id: a.id, status: "dismissed"})) : null,
          b("×", "close the viewer (Esc)", close, "plain art-pane-x")));
    };
    const drawPane = () => {
      const layout = hage.settings.get("layout") === "reader" ? "reader" : "split";
      // The row in view as the latest read gives it; a row the filter no longer shows stays in view.
      if (inView) inView = listed().find((a) => a.id === inView.id) || inView;
      split.classList.toggle("art-layout-split", layout === "split");
      split.classList.toggle("art-layout-reader", layout === "reader");
      split.classList.toggle("art-viewing", Boolean(inView));
      const key = inView ? JSON.stringify([inView.id, inView.status, viewRead?.seq, Boolean(viewRead?.loading)]) : "";
      if (key === paneKey) return;
      paneKey = key;
      if (!inView) return paneEl.replaceChildren();
      paneEl.replaceChildren(paneHead(inView),
        h("div", {class: "art-pane-body"}, paneBody(h, markdown(), inView, viewRead, limits(), () => openButtons(hage, h, inView)[0], show)));
    };
    return {el: split, show, close, draw: drawPane, inView: () => inView};
  }

  // The table of the view and of the panel: `f` is the filter, `own` the panel's session (null in the view).
  // While `review()` is true, the table shows only the found rows, to be kept or dismissed.
  function table(first, f, own, {drawn = () => {}, read = () => {}, review = () => false, startView = null} = {}) {
    let ctx = first, reply = null, error = null;
    const h = ctx.html;

    // The page moves this element into a new tree at each redraw, which scrolls the frame to
    // the top: the last place the user scrolled to is put back after each `update`.
    let scrollAt = 0, restoring = false;
    const keepPlace = () => { if (list.scrollTop !== scrollAt) list.scrollTop = scrollAt; };
    const restorePlace = () => {
      restoring = true;
      const put = () => { restoring = false; keepPlace(); };
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(put);
      else setTimeout(put, 0);
    };
    const list = h("div", {class: "art-list", tabindex: "0", "aria-label": "artifacts",
      onscroll: () => { if (!restoring) scrollAt = list.scrollTop; },
      onkeydown: (e) => keyed(e)});
    // Outside the frame, so that it floats at the bottom of the window when the frame is taller.
    const barSlot = h("div", {class: "art-bar-slot"});

    // A press views a row in the pane; it does not select it.
    const listSide = h("div", {class: "art-list-side"}, list, barSlot);
    const pane = viewerPane(h, listSide, {markdown: () => ctx.markdown, listed: () => reply?.artifacts || [],
      draw: () => draw(), act: (method, p) => act(method, p), focusList: () => list.focus?.()});
    const show = pane.show;
    let wantView = startView;
    let showHidden = false;  // the rows hidden by earlier marks, listed on request
    const params = () => {
      const p = {};
      if (f.task) p.task = f.task;
      if (f.sessionId) p.sessionId = f.sessionId;
      if (f.kind) p.kind = f.kind;
      if (f.mediaType) p.mediaType = f.mediaType;
      if (f.text) p.text = f.text;
      if (f.status !== "shown") p.status = f.status;
      if (showHidden && WITH_HIDDEN[f.status]) p.status = WITH_HIDDEN[f.status];
      if (f.forgotten) p.forgotten = true;
      return p;
    };
    // A change of status changes the badge: it counts again at the next poll.
    const act = (method, p) => hage.core.call(method, p)
      .catch((err) => hage.notice(`${method}: ${message(err)}`, {tone: "caution"}))
      .then(() => { badgeAt = 0; return load(); });

    // -- the selection: by id, so it outlives a draw and a load
    const selected = new Set();
    const open = new Set();  // the keys of the groups shown open
    let order = [];          // the items in the order shown, for a range and the arrow keys
    let anchor = null, focusKey = null, confirming = false, toast = null, barAt = 0;
    const rows = () => (reply?.artifacts || []).filter((a) => (review() ? a.status === "found"
      : a.status !== "hidden" || showHidden || f.status === "all"));
    const hiddenCount = () => (review() || f.status === "all" ? 0 : reply?.hidden || 0);
    const shownIds = () => rows().map((a) => a.id);
    const toggle = (ids) => {
      const all = ids.every((id) => selected.has(id));
      for (const id of ids) all ? selected.delete(id) : selected.add(id);
    };
    const choose = (ids) => { selected.clear(); ids.forEach((id) => selected.add(id)); };
    const range = (from, to) => {
      const i = order.findIndex((x) => x.key === from), j = order.findIndex((x) => x.key === to);
      if (i < 0 || j < 0) return false;
      choose(order.slice(Math.min(i, j), Math.max(i, j) + 1).flatMap((x) => x.ids));
      return true;
    };
    const pressed = (item, e) => {
      if (e?.target?.closest?.("button, a, input")) return;
      confirming = false;
      if (!own && viewable(item.a) && !e?.shiftKey && !e?.metaKey && !e?.ctrlKey) {
        focusKey = anchor = item.key;
        return show(item.a);
      }
      if (!(e?.shiftKey && anchor && range(anchor, item.key))) {
        if (e?.metaKey || e?.ctrlKey) toggle(item.ids);
        else choose(item.ids);
        anchor = item.key;
      }
      focusKey = item.key;
      draw();
    };
    const check = (ids, label) => {
      const n = ids.filter((id) => selected.has(id)).length;
      const box = h("input", {type: "checkbox", class: "art-check", checked: n > 0 && n === ids.length,
        "aria-label": label, title: label,
        onclick: (e) => { e.stopPropagation(); confirming = false; toggle(ids); draw(); }});
      box.indeterminate = n > 0 && n < ids.length;
      return box;
    };
    const flip = (key) => { open.has(key) ? open.delete(key) : open.add(key); draw(); };

    // -- acts on many rows; Keep and Dismiss can be undone
    const say = (text, undo) => {
      clearTimeout(toast?.timer);
      toast = {text, undo, timer: later(() => { toast = null; draw(); }, TOAST_MS)};
    };
    const setStatuses = async (changes) => {
      for (const [ids, status] of changes) {
        if (ids.length) await hage.core.call("artifacts.status", {ids, status});
      }
    };
    const change = async (changes, text) => {
      const was = new Map((reply?.artifacts || []).map((a) => [a.id, a.status]));
      const before = new Map();
      for (const [ids] of changes) for (const id of ids) if (was.has(id)) before.set(id, was.get(id));
      try {
        await setStatuses(changes);
        say(text, () => undo(before));
      } catch (err) {
        hage.notice(`artifacts.status: ${message(err)}`, {tone: "caution"});
      }
      badgeAt = 0;
      return load();
    };
    const undo = async (before) => {
      clearTimeout(toast?.timer);
      toast = null;
      const by = new Map();
      for (const [id, status] of before) by.set(status, [...(by.get(status) || []), id]);
      try {
        await setStatuses([...by].map(([status, ids]) => [ids, status]));
      } catch (err) {
        hage.notice(`undo: ${message(err)}`, {tone: "caution"});
      }
      badgeAt = 0;
      return load();
    };
    const targets = () => {
      if (selected.size) return [...selected];
      return order.find((x) => x.key === focusKey)?.ids || [];
    };
    const keep = (ids = targets()) => ids.length && change([[ids, "kept"]], `Kept ${ids.length}`);
    const dismiss = (ids = targets()) => ids.length && change([[ids, "dismissed"]], `Dismissed ${ids.length}`);
    const theRest = () => rows().filter((a) => a.status === "found" && !selected.has(a.id)).map((a) => a.id);
    const keepDismissRest = () => {
      const kept = [...selected], rest = theRest();
      return change([[kept, "kept"], [rest, "dismissed"]], `Kept ${kept.length}, dismissed ${rest.length}`);
    };
    const remove = async (ids) => {
      confirming = false;
      try {
        const done = await hage.core.call("artifacts.delete", {ids});
        say(`Deleted ${done?.deleted ?? ids.length}`, null);
      } catch (err) {
        hage.notice(`artifacts.delete: ${message(err)}`, {tone: "caution"});
      }
      badgeAt = 0;
      return load();
    };
    const askDelete = () => { if (targets().length) { confirming = true; draw(); } };
    const invert = () => {
      const all = shownIds();
      const next = all.filter((id) => !selected.has(id));
      choose(next);
      draw();
    };
    const clear = () => { selected.clear(); confirming = false; draw(); };
    // Esc: the Delete confirm first, then the viewer pane, then the selection. False when there was nothing to clear.
    const unwind = () => {
      if (confirming) { confirming = false; draw(); return true; }
      if (pane.inView()) { pane.close(); return true; }
      if (selected.size) { clear(); return true; }
      return false;
    };

    // -- Describe N: the built-in `artifact-notes` writes one sentence with the model; a row's Describe is its mark
    let notesOff = null;
    const notes = () => Boolean(hage.extensions.get("artifact-notes"));
    const describeTitle = () => (notesOff ? `cannot run: ${notesOff}`
      : "write one sentence about it with the model; again if it has one");
    const describe = async (ids) => {
      try {
        const said = await hage.ext("artifact-notes").call("describe", {ids});
        notesOff = said?.off || null;
        if (notesOff) hage.notice(`Describe cannot run: ${notesOff}`, {tone: "caution"});
        else say(`Describing ${plural(said?.queued ?? ids.length, "artifact")}…`, null);
      } catch (err) {
        hage.notice(`describe: ${message(err)}`, {tone: "caution"});
      }
      draw();
    };

    // The selection's actions, in the table header and in the bar under the table.
    const actions = () => {
      const n = selected.size;
      const b = (text, title, run, more = "") => h("button", {class: `act art-act ${more}`, type: "button", title, text, onclick: run});
      if (confirming) {
        const ids = targets();
        return [h("span", {class: "art-bar-text", text: `Delete ${plural(ids.length, "artifact")}? This cannot be undone.`}),
          b("Delete", "remove them from the store", () => remove(ids), "stop"),
          b("Cancel", "keep them", () => { confirming = false; draw(); }, "plain")];
      }
      if (!n) return null;
      const rest = theRest().length;
      return [
        h("span", {class: "art-bar-text", text: `${n} selected`}),
        b(`Keep ${n}`, "keep them: they outlive a forget of their session (K)", () => keep([...selected])),
        b(`Dismiss ${n}`, "hide them (D)", () => dismiss([...selected])),
        b(`Delete ${n}`, "remove them from the store (Delete)", askDelete),
        notes() ? b(`Describe ${n}`, describeTitle(), () => describe([...selected])) : null,
        rest ? b("Keep selected, dismiss the rest", `keep these; dismiss the other ${plural(rest, "new artifact")} shown`, keepDismissRest) : null,
        b("Invert selection", "select the rows shown that are not selected", invert, "plain"),
        b("Clear", "select nothing (Esc)", clear, "plain")];
    };
    const bar = () => {
      const acts = actions();
      if (!acts && !toast) {
        barAt = 0;
        return null;
      }
      // The page puts this element back into the page at each redraw, which would play the rise again.
      if (!barAt) barAt = Date.now();
      const rising = Date.now() - barAt < RISE_MS;
      if (rising) later(draw, RISE_MS);
      const b = (text, title, run) => h("button", {class: "act art-act", type: "button", title, text, onclick: run});
      return h("div", {class: "art-bar" + (rising ? " art-rise" : ""), role: "toolbar",
        "aria-label": confirming ? "delete artifacts" : "selected artifacts"},
      acts,
      toast ? h("span", {class: "art-toast", role: "status"}, h("span", {text: toast.text}),
        toast.undo ? b("Undo", "put the statuses back", toast.undo) : null) : null);
    };

    // -- the keys, while the focus is in the table
    const move = (step, extend) => {
      if (!order.length) return;
      const at = order.findIndex((x) => x.key === focusKey);
      const next = order[Math.max(0, Math.min(order.length - 1, at < 0 ? 0 : at + step))];
      focusKey = next.key;
      if (extend) {
        anchor = anchor || next.key;
        range(anchor, next.key);
      }
      // While the pane is open it follows the arrows at once.
      const inView = pane.inView();
      if (inView && viewable(next.a) && next.a.id !== inView.id) show(next.a);
      draw();
      list.querySelector?.(".art-focus")?.scrollIntoView?.({block: "nearest"});
    };
    function keyed(e) {
      const t = e.target;
      if (t !== list && t?.matches?.("input:not([type=checkbox]), select, textarea")) return;
      const own = t !== list && t?.matches?.("button, a, input");
      const mod = e.metaKey || e.ctrlKey, k = e.key;
      const focused = order.find((x) => x.key === focusKey);
      let did = true;
      if (mod && k.toLowerCase() === "a") { choose(shownIds()); draw(); }
      else if (mod || e.altKey) did = false;
      else if (k === "ArrowDown") move(1, e.shiftKey);
      else if (k === "ArrowUp") move(-1, e.shiftKey);
      else if ((k === "ArrowRight" || k === "ArrowLeft") && focused && !focused.a) {
        if (open.has(focused.key) !== (k === "ArrowRight")) flip(focused.key);
      } else if (k === " " && !own && focused) { toggle(focused.ids); anchor = focused.key; draw(); }
      // In the pane, K and D act on the row in view, not on the selection.
      else if (k === "k" || k === "K") keep(pane.inView() ? [pane.inView().id] : targets());
      else if (k === "d" || k === "D") dismiss(pane.inView() ? [pane.inView().id] : targets());
      else if (k === "Delete" || k === "Backspace") askDelete();
      else if (k === "Enter" && confirming && !own) remove(targets());
      else if (k === "Enter" && !own && !confirming && viewable(focused?.a)) show(focused.a);
      else if (k === "Escape") unwind();
      else did = false;
      if (did) e.preventDefault?.();
    }

    const taskColour = (sid) => {
      const taskId = ctx.session(sid)?.taskId || reply.sessions?.[sid]?.taskId;
      const colour = taskId && ctx.tasks().find((t) => t.id === taskId)?.colour;
      return colour ? `--art-task:${colour}` : null;
    };
    const head = (sid, arts) => {
      const label = reply.sessions?.[sid] || {};
      return h("div", {class: "art-head"},
        h("span", {class: "art-who", style: taskColour(sid), text: who(sid, reply, ctx)}),
        arts.some((a) => a.status === "found") ? h("button", {class: "act art-act", type: "button", text: "Keep all",
          title: "keep all new artifacts of this session", onclick: () => act("artifacts.status", {sessionId: sid, status: "kept"})}) : null,
        label.forgottenAt ? h("button", {class: "act art-act", type: "button", text: "Delete all",
          title: "remove all artifacts of this forgotten session", onclick: () => act("artifacts.delete", {sessionId: sid})}) : null,
        lookBackButton(h, sid, who(sid, reply, ctx)));
    };
    const gaps = (sid) => {
      const mine = (reply.gaps || []).filter((g) => g.sessionId === sid);
      if (!mine.length) return null;
      return h("div", {class: "art-gap"},
        h("span", {class: "art-gap-text", text: mine.map((g) => `${g.extractor} skipped ${skipped(g)}: ${g.error || "failed"}`).join("; ")}));
    };
    const sort = {key: null, dir: 1};
    const sortBy = (key) => {
      sort.dir = sort.key === key ? -sort.dir : 1;
      sort.key = key;
      draw();
    };
    // With rows selected, the sticky header row holds their actions in place of the column names.
    const thead = () => {
      const all = shownIds(), acts = actions();
      const box = h("th", {class: "art-h-check", scope: "col"}, all.length ? check(all, "select all rows shown") : null);
      if (acts) {
        return h("thead", {}, h("tr", {class: "art-h-acting"}, box,
          h("th", {class: "art-h-bar", colspan: String(COLUMNS.length + 1)},
            h("div", {class: "art-head-bar", role: "toolbar", "aria-label": "selected artifacts"}, acts))));
      }
      return h("thead", {}, h("tr", {}, box,
        ...COLUMNS.map(([key, text]) => h("th", {class: `art-h-${key}`, scope: "col",
          "aria-sort": sort.key === key ? (sort.dir > 0 ? "ascending" : "descending") : null},
          h("button", {class: "art-sort", type: "button", title: `sort by ${text.toLowerCase()}`, text, onclick: () => sortBy(key)}))),
        h("th", {class: "art-h-acts", scope: "col"})));
    };

    const td = (c, ...kids) => h("td", {class: c}, ...kids);
    const gridRow = (item, inner) => {
      const a = item.a, picked = selected.has(a.id);
      const b = (text, title, run) => h("button", {class: "act art-act", type: "button", title, text, onclick: run});
      return h("tr", {class: `art-row art-${a.status}` + (a.gone ? " art-gone" : "") + (picked ? " art-picked" : "")
        + (inner ? " art-inner" : "") + (focusKey === item.key ? " art-focus" : ""),
      dataset: {id: String(a.id)}, "aria-selected": picked ? "true" : "false", onclick: (e) => pressed(item, e)},
      td("art-c-check", check(item.ids, `select ${named(a)}`)),
      td("art-c-name", h("span", {class: "art-cell"}, pressable(hage, h, a), dirOf(h, a), a.gone ? goneMark(h) : null),
        a.description ? h("div", {class: "art-desc", title: a.description, text: a.description}) : null,
        a.context ? h("div", {class: "art-context", title: a.context, text: a.context}) : null,
        a.status === "hidden" && a.how ? h("div", {class: "art-why", title: a.how, text: a.how}) : null),
      td("art-c-kind", a.kind),
      td("art-c-media mono", a.mediaType || ""),
      td("art-c-when", ago(a.lastAt)),
      td("art-c-count", String(a.count ?? 1)),
      td("art-c-status", a.status === "found" ? h("span", {class: "art-new", text: STATUS.found}) : STATUS[a.status] || a.status),
      td("art-c-acts", h("span", {class: "art-acts"},
        openButtons(hage, h, a),
        a.status !== "kept" ? b("Keep", "keep it: it outlives a forget of its session",
          () => act("artifacts.status", {id: a.id, status: "kept"})) : null,
        a.status !== "dismissed" ? b("Dismiss", "hide it",
          () => act("artifacts.status", {id: a.id, status: "dismissed"})) : null,
        b("Delete", "remove it from the store", () => act("artifacts.delete", {id: a.id})),
        own && a.kind === "file" ? b("View", "open the window with this file in its viewer",
          () => openWindow(own, reviewed ? "found" : "shown", a.id)) : null,
        itemMarks.marks(a, ctx.session(a.sessionId)).map((m) => markChip(h, m)))));
    };
    // One row per extension under the item, with its `itemRows` marks in order.
    const subRows = (a) => {
      const byExt = new Map();
      for (const m of rowMarks.marks(a, ctx.session(a.sessionId))) {
        if (!byExt.has(m.ext)) byExt.set(m.ext, []);
        byExt.get(m.ext).push(m);
      }
      return [...byExt].map(([ext, marks]) => h("tr", {class: "art-sub", dataset: {id: String(a.id), ext}},
        td("art-c-check"),
        h("td", {colspan: String(COLUMNS.length + 1)}, h("span", {class: "art-sub-marks"}, marks.map((m) => markChip(h, m))))));
    };
    const bunchRow = (item, isOpen) => {
      const arts = item.arts, n = item.ids.filter((id) => selected.has(id)).length;
      const fresh = arts.filter((a) => a.status === "found").length;
      return h("tr", {class: "art-bunch" + (n === item.ids.length ? " art-picked" : "") + (focusKey === item.key ? " art-focus" : ""),
        dataset: {bunch: item.key}, "aria-expanded": String(isOpen), "aria-selected": n === item.ids.length ? "true" : "false",
        onclick: (e) => pressed(item, e), ondblclick: () => flip(item.key)},
      td("art-c-check", check(item.ids, `select the ${arts.length} rows of ${item.label}`)),
      td("art-c-name", h("span", {class: "art-cell"},
        h("button", {class: "art-disclose", type: "button", "aria-expanded": String(isOpen),
          "aria-label": `${isOpen ? "close" : "open"} ${item.label}`, title: isOpen ? "close the group" : "open the group",
          onclick: (e) => { e.stopPropagation(); flip(item.key); }}),
        h("span", {class: "art-bunch-label", title: item.label, text: item.label}),
        h("span", {class: "art-bunch-n", text: `×${arts.length}`}))),
      td("art-c-kind", arts[0].kind),
      td("art-c-media mono", ""),
      td("art-c-when", ago(Math.max(...arts.map((a) => a.lastAt || 0)))),
      td("art-c-count", String(arts.reduce((sum, a) => sum + (a.count ?? 1), 0))),
      td("art-c-status", fresh ? h("span", {class: "art-new", text: `${fresh} new`}) : ""),
      td("art-c-acts"));
    };

    // The panel has no session header row: Look back, the gaps and what a look-back did go under the table.
    // Artifacts… opens the window on the section's own status: new while it reviews, else kept + new.
    const openButton = () => h("button", {class: "act art-act art-window-open", type: "button", text: "Artifacts…",
      title: "open this session's artifacts in a window", onclick: () => openWindow(own, reviewed ? "found" : "shown")});
    const panelFoot = () => (reviewed ? [h("div", {class: "art-panel-acts"}, openButton())] : [
      reply ? gaps(own) : null,
      h("div", {class: "art-panel-acts"}, lookBackButton(h, own, ctx.session(own)?.line || own), openButton()),
      lookedLine(h, own)]);

    const hiddenLine = () => {
      const n = hiddenCount();
      if (!n) return null;
      return h("div", {class: "art-hid"},
        h("span", {class: "art-hid-text", text: `${n} hidden by earlier marks or Jev`}),
        h("button", {class: "act plain art-act art-hid-show", type: "button", "aria-expanded": String(showHidden),
          title: showHidden ? "hide them again" : "list them: Keep puts one back among the files offered",
          text: showHidden ? "Hide" : "Show",
          onclick: () => {
            showHidden = !showHidden;
            load();
          }}));
    };
    let reviewed = false;
    const draw = () => {
      if (review() !== reviewed) {
        reviewed = review();
        selected.clear();
        confirming = false;
      }
      drawn();
      reveal();
      if (!own) pane.draw();
      const hadFocus = Boolean(list.ownerDocument && list.contains?.(list.ownerDocument.activeElement));
      barSlot.replaceChildren(...[error || !reply ? null : bar(), ...(own ? panelFoot() : [])].filter(Boolean));
      if (error) {
        list.replaceChildren(h("div", {class: "art-err", text: `not read: ${error}`}));
        return keepPlace();
      }
      if (!reply) return list.replaceChildren();
      const groups = [...bySession(rows())];
      const add = (sid) => { if (!groups.some(([s]) => s === sid)) groups.push([sid, []]); };
      const rowFilter = f.kind || f.mediaType || f.text;
      if (!own) {
        for (const g of reply.gaps || []) add(g.sessionId);
        if (f.sessionId) add(f.sessionId);
        if (!rowFilter && !f.sessionId) {
          for (const s of ctx.sessions()) if (!f.task || s.taskId === f.task) add(s.id);
        }
      }
      const none = own ? "no artifacts found yet"
        : rowFilter || ctx.sessions().length ? "No artifacts match these filters."
          : "Artifacts are found from when the finder is switched on. Use Look back for earlier messages.";
      order = [];
      const body = groups.map(([sid, arts]) => {
        const trs = [];
        for (const item of itemsOf(sid, sorted(arts, sort))) {
          order.push(item);
          if (item.a) {
            trs.push(gridRow(item), ...subRows(item.a));
            continue;
          }
          const isOpen = open.has(item.key);
          trs.push(bunchRow(item, isOpen));
          if (!isOpen) continue;
          for (const a of item.arts) {
            const inner = {key: `r:${a.id}`, a, ids: [a.id]};
            order.push(inner);
            trs.push(gridRow(inner, true), ...subRows(a));
          }
        }
        return h("tbody", {class: "art-session", dataset: {session: sid}},
          own ? null : h("tr", {class: "art-group"},
            td("art-c-check", arts.length ? check(arts.map((a) => a.id), `select the artifacts of ${who(sid, reply, ctx)}`) : null),
            h("td", {colspan: String(COLUMNS.length + 1)}, head(sid, arts), gaps(sid), lookedLine(h, sid))),
          ...trs);
      });
      const line = hiddenLine();
      list.replaceChildren(...(line ? [line] : []), groups.length ? h("table", {class: "art-grid"}, thead(), ...body)
        : reviewed ? "" : h("div", {class: "art-none", text: none}));
      if (hadFocus) list.focus?.({preventScroll: true});
      keepPlace();
    };
    let seq = 0;
    function load() {
      const mine = ++seq;
      if (notes()) {
        hage.ext("artifact-notes").call("status")
          .then((st) => { if ((st?.off || null) !== notesOff) { notesOff = st?.off || null; draw(); } }, () => {});
      }
      return hage.core.call("artifacts.list", params())
        .then((r) => {
          if (mine !== seq) return;
          reply = r;
          error = null;
          const ids = new Set(shownIds());
          for (const id of [...selected]) if (!ids.has(id)) selected.delete(id);
          const wanted = wantView !== null && rows().find((a) => a.id === wantView);
          wantView = null;
          if (wanted) {
            focusKey = `r:${wanted.id}`;
            show(wanted);
          }
        })
        .catch((err) => { if (mine === seq) error = message(err); })
        .finally(() => {
          if (mine === seq) read({reply, error});
          draw();
        });
    }
    // Nothing to review: no found row, and no Undo or delete confirm still open.
    const quiet = () => review() && !error && !rows().length && !toast?.undo && !confirming;
    return {nodes: own ? [list, barSlot] : [pane.el], load, draw, quiet, escape: unwind, update: (c) => { ctx = c; restorePlace(); }};
  }

  // The panel's ctx names the picked session `session`; the table looks sessions up by id.
  const lookup = (c) => ({...c, session: (sid) => c.sessions().find((x) => x.id === sid) || null});

  // The picked session's artifacts, read at each hint, and also every PANEL_MS while the session is alive.
  // On the Conversation tab the section is there to review new artifacts: only the found ones,
  // and an empty element, which core does not show, when there are none.
  hage.panel.section({key: "list", at: "end",
    toggle: {label: "artifacts", count: (session) => (panel.get(session.id)?.reply?.artifacts || []).filter((a) => a.status === "found").length},
    title: (session, {tab} = {}) => {
      const arts = panel.get(session.id)?.reply?.artifacts || [];
      if (tab === "conversation") return `new artifacts (${arts.filter((a) => a.status === "found").length})`;
      const said = tally(tallied(arts));
      return said ? `artifacts (${said})` : "artifacts";
    },
    mount: (el, ctx) => {
      const sid = ctx.session.id;
      let now = ctx, hidden = null;
      const sync = () => {
        const quiet = t.quiet();
        if (quiet === hidden) return;
        hidden = quiet;
        if (quiet) el.replaceChildren();
        else el.append(...t.nodes);
      };
      const t = table(lookup(ctx), {sessionId: sid, status: "shown"}, sid, {
        review: () => now.tab === "conversation",
        drawn: () => sync(),
        read: ({reply, error}) => panel.set(sid, {reply, error, at: Date.now(), alive: now.session.liveness === "alive"})});
      sync();
      const show = (c) => {
        const was = now.tab;
        now = c;
        t.update(lookup(c));
        if (c.tab !== was) t.draw();
        const mine = panel.get(sid), alive = c.session.liveness === "alive";
        if (mine && (mine.alive !== alive || (alive && Date.now() - mine.at >= PANEL_MS))) {
          panel.set(sid, {...mine, at: Date.now(), alive});
          t.load();
        }
      };
      const mounted = {session: () => now.session, draw: t.draw, read: t.load};
      panels.add(mounted);
      t.load();
      return {update: show, dispose: () => panels.delete(mounted)};
    }});

  hage.view({key: "list", title: "Artifacts", mount: (el, ctx) => filtered(el, ctx)});

  // The filters and the table: of all sessions (the view), of one session or of one task (the window).
  // A task window has no task picker, its session picker has only the task's sessions, and it
  // shows forgotten sessions by default.
  function filtered(el, first, scope = {}) {
    let ctx = first;
    const h = ctx.html, only = scope.sessionId || null, inTask = scope.task || null;
    const f = {task: inTask || "", sessionId: only || "", kind: "", mediaType: "", text: "",
      status: scope.status || "shown", forgotten: Boolean(inTask)};
    const set = (key) => (e) => { f[key] = key === "forgotten" ? Boolean(e.target.checked) : e.target.value; t.load(); };
    const options = (pairs, now) => pairs.map(([value, text]) => h("option", {value, text, selected: value === now}));
    const taskPick = h("select", {class: "art-f-task", title: "task", onchange: set("task")});
    const sessionPick = h("select", {class: "art-f-session", title: "session", onchange: set("sessionId")});
    let reply = null;
    // A task window's picker keeps the sessions its replies named, also after one is picked.
    const seen = new Set();
    // Built again only when the choices change: a draw must not close an open picker.
    let picked = "";
    const picks = () => {
      if (only) return;
      const tasks = [["", "all tasks"], ...ctx.tasks().map((t) => [t.id, t.name])];
      const mine = inTask ? ctx.sessions().filter((s) => s.taskId === inTask) : ctx.sessions();
      for (const sid of Object.keys(reply?.sessions || {})) seen.add(sid);
      const ids = new Set([...mine.map((s) => s.id), ...(inTask ? seen : Object.keys(reply?.sessions || {}))]);
      const sessions = [["", "all sessions"],
        ...[...ids].map((sid) => [sid, reply ? who(sid, reply, ctx) : ctx.session(sid)?.line || sid])];
      const key = JSON.stringify([tasks, sessions, f.task, f.sessionId]);
      if (key === picked) return;
      picked = key;
      taskPick.replaceChildren(...options(tasks, f.task));
      sessionPick.replaceChildren(...options(sessions, f.sessionId));
    };
    const t = table(first, f, null, {drawn: picks, read: (r) => { reply = r.reply; }, startView: scope.view ?? null});
    el.append(h("div", {class: "art-filters"},
      only ? null : inTask ? sessionPick : [taskPick, sessionPick],
      h("select", {class: "art-f-kind", title: "kind", onchange: set("kind")},
        options([["", "all kinds"], ["file", "files"], ["url", "URLs"], ["inline", "inline"]], f.kind)),
      h("input", {class: "art-f-media", type: "search", placeholder: "media type", onchange: set("mediaType")}),
      h("input", {class: "art-f-text", type: "search", placeholder: "text", onchange: set("text")}),
      h("select", {class: "art-f-status", title: "status", onchange: set("status")},
        options([["found", "new"], ["kept", "kept"], ["shown", "kept + new"], ["all", "all, dismissed and hidden too"]], f.status)),
      only ? null : h("label", {class: "art-f-forgotten-l"},
        h("input", {class: "art-f-forgotten", type: "checkbox", checked: f.forgotten, onchange: set("forgotten")}), " from forgotten sessions")),
    ...t.nodes);
    const mounted = {load: t.load, draw: t.draw};
    views.add(mounted);
    t.load();
    return {update: (c) => { ctx = c; picks(); t.update(c); }, dispose: () => views.delete(mounted), escape: t.escape};
  }
}
