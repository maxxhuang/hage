"use strict";
// The page extension host. It imports each loaded page half (an ES module) beside the global
// scripts, gives it one `hage` object, and draws what extensions register at fixed points that
// core calls. A page half reaches the page only through that object. A fault stays inside the
// extension that made it: the host logs it, and draws what it wrapped in place of what failed.

const ExtHost = (() => {
  const Needs = typeof NeedsYou === "undefined" ? require("./needs-you.js") : NeedsYou;
  const Md = typeof Markdown === "undefined" ? require("./markdown.js") : Markdown;
  const Glow = typeof StatusGlow === "undefined" ? require("./status-glow.js") : StatusGlow;
  const Shown = typeof ShownModel === "undefined" ? require("./shown-model.js") : ShownModel;
  const KeepRule = typeof Keep === "undefined" ? require("./keep.js") : Keep;
  const PickRule = typeof SessionPick === "undefined" ? require("./session-pick.js") : SessionPick;
  const API_LEVEL = 145;
  const LINE_LEVEL = 20;
  // Where a panel section goes: after the operations, after the activity row, after the facts.
  const ANCHORS = ["actions", "activity", "end"];
  // Where a task panel section goes: under the task's session count, above Archive and Remove.
  const TASK_ANCHORS = ["sessions"];
  // No crimson: it means "a human is required".
  const TONES = ["quiet", "ok", "caution", "info"];
  // A layer's kinds; `bar` and `float` are not built yet.
  const LAYER_KINDS = ["modal", "popover", "bar", "float"];
  const BUILT_LAYERS = ["modal", "popover"];
  // How a Constellation wire is drawn.
  const LINES = ["solid", "dashed", "dotted"];
  // The session node is a slot of the built-in `session-node`; with it off, the host draws a bare node.
  const SESSION_SLOT = "session-node.node";
  const PAGE_CORE_EVENTS = ["session.forgotten", "session.archived"];
  const CORE_SETTINGS = ["theme", "layout", "textLength", "lineage", "subagentsTree", "subagentNodes",
    "skillsTree", "skillNodes", "terminalView", "historyStyle", "historyCount",
    "assistantActing", "agentAccess", "maxHops"];
  const NOTICE_MS = 8000;
  // A toast's kinds, the most on screen at once, and how long each stays (longer with undo or an error).
  const TOAST_KINDS = ["status", "done", "error"], TOAST_MAX = 3;
  const TOAST_MS = 6000, TOAST_UNDO_MS = 9000;
  // The kinds of Needs you, in the order each layout lists them. Only core makes an ask.
  const NEEDS_KINDS = ["ask", "problem", "notice"];
  const IMPORT_MS = 10000;
  const RECONNECT_MS = 2000;
  const STRIP_BADGES = 17, STRIP_LINE = 13, STRIP_PAD = 4;
  const CORNERS = ["top-left", "top-right", "bottom-left", "bottom-right"];
  // A mark's seat radius, the pitch between seats and the first seat's distance from the corner, before scaling.
  // The seat straddles the border with its lower third inside the card (top corners; mirrored below the bottom
  // border), so it covers none of the card's text. The pill behind an open row reaches MARK_PAD past a seat on
  // every side but the card's: there it stops at the seats' own inner edge.
  const MARK_R = 6.5, MARK_PITCH = 16, MARK_FIRST = 12, MARK_PAD = 3;
  // How far a bottom seat reaches below the face, and a pixel of air: the seat's centre is a third of its radius below the border.
  const SEAT_OUT = MARK_R * 4 / 3 + 1;
  // The seat's label stops at +99: a third digit would not fit the disc.
  const MORE_CAP = 99;

  // Where the marks of one corner sit, from the face box `at` ({l, t, r, b, w}): along the top border for a
  // top corner and the bottom border for a bottom one, inwards from the corner, in the order given. A corner
  // collapsed (`expanded` false) takes half its border at most; when the marks do not fit, the last seat that
  // fits is `more` (the count it stands for) and the marks before it show. Expanded, every mark has a seat,
  // at the same pitch, so a seat shared with the collapsed row keeps its place and size, and the pin seat
  // (`pin`, the seat after the last mark) keeps the row open. The expanded row wraps at the face width into
  // lines of the same pitch, never fewer seats than the collapsed row has, away from the card (up at a top
  // corner, down at a bottom one), so its first line keeps the collapsed seats where they are.
  function cornerLayout({at, sc = 1, corner, marks, expanded = false}) {
    const pitch = MARK_PITCH * sc, first = MARK_FIRST * sc, r = MARK_R * sc;
    const left = corner.endsWith("left"), top = corner.startsWith("top"), cy = top ? at.t - r / 3 : at.b + r / 3;
    const cx = (i) => (left ? at.l + first + i * pitch : at.r - first - i * pitch);
    const fit = Math.max(1, Math.floor((at.w / 2 - r - first) / pitch) + 1);
    const per = Math.max(fit, Math.floor((at.w - 2 * first) / pitch) + 1);
    const spot = (i) => ({cx: cx(i % per), cy: cy + (top ? -1 : 1) * Math.floor(i / per) * pitch});
    const seat = (mark, i) => ({mark, ...spot(i)});
    if (expanded || marks.length <= fit) return {seats: marks.map(seat), more: null, pin: expanded ? spot(marks.length) : null};
    const shown = fit - 1;
    return {seats: marks.slice(0, shown).map(seat), more: {n: marks.length - shown, ...spot(shown)}, pin: null};
  }

  // The backing of a row: from the seats' inner edge (the card's side) outwards, MARK_PAD past the seats
  // sideways and outwards, one step where the last line is shorter. `pts` are its corners, `box` the bounds.
  function cornerShape({layout, corner, sc = 1}) {
    const r = MARK_R * sc, room = (MARK_R + MARK_PAD) * sc, sx = corner.endsWith("left") ? 1 : -1, dir = corner.startsWith("top") ? -1 : 1;
    const items = [...layout.seats, layout.more, layout.pin].filter(Boolean), lines = [];
    for (const p of items) {
      const last = lines.at(-1);
      if (last?.cy === p.cy) last.cx = p.cx; else lines.push({cy: p.cy, cx: p.cx});
    }
    const head = lines[0], tail = lines.at(-1), x0 = items[0].cx - sx * room, end = (l) => l.cx + sx * room;
    const yIn = head.cy - dir * r, yOut = tail.cy + dir * room;
    const pts = end(tail) === end(head)
      ? [{x: x0, y: yIn}, {x: end(head), y: yIn}, {x: end(head), y: yOut}, {x: x0, y: yOut}]
      : [{x: x0, y: yIn}, {x: end(head), y: yIn}, {x: end(head), y: lines.at(-2).cy + dir * MARK_PITCH * sc / 2},
        {x: end(tail), y: lines.at(-2).cy + dir * MARK_PITCH * sc / 2}, {x: end(tail), y: yOut}, {x: x0, y: yOut}];
    const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y), x = Math.min(...xs), y = Math.min(...ys);
    return {pts, box: {x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y}};
  }

  // `pts` as a closed path with each corner rounded to `radius` (less on a short side).
  function roundedPath(pts, radius) {
    const n = pts.length, turn = (a, p, b) => (p.x - a.x) * (b.y - p.y) - (p.y - a.y) * (b.x - p.x);
    const winding = pts.reduce((sum, p, i) => sum + p.x * pts[(i + 1) % n].y - pts[(i + 1) % n].x * p.y, 0);
    return pts.map((p, i) => {
      const a = pts[(i + n - 1) % n], b = pts[(i + 1) % n], la = Math.hypot(a.x - p.x, a.y - p.y), lb = Math.hypot(b.x - p.x, b.y - p.y);
      const d = Math.min(radius, la / 2, lb / 2), to = (q, l) => `${r1(p.x + (q.x - p.x) / l * d)} ${r1(p.y + (q.y - p.y) / l * d)}`;
      return `${i ? "L" : "M"}${to(a, la)}A${r1(d)} ${r1(d)} 0 0 ${turn(a, p, b) * winding > 0 ? 1 : 0} ${to(b, lb)}`;
    }).join("") + "Z";
  }

  const tone = (t) => (TONES.includes(t) ? t : "quiet");
  const message = (e) => (e && e.message) || String(e);
  // A file in the extension's own folder, or null: an icon cannot point elsewhere.
  const ownFile = (ext, file) => (typeof file === "string" && file && !/^[/\\]|:|(^|[/\\])\.\.([/\\]|$)/.test(file)
    ? `/ext/${encodeURIComponent(ext)}/${file}` : null);
  const settingDefault = (d) => (d.kind === "choice" ? d.options[0][0] : d.default);

  // A wire is a soft curve between the edges of two boxes, bent to the left of its direction, so
  // A → B and B → A do not lie on one line. `mark` is an arrowhead at the `to` end.
  const WireShape = {
    of(a, b, sc = 1) {
      const p = edge(a, b), q = edge(b, a), dx = q.x - p.x, dy = q.y - p.y, len = Math.hypot(dx, dy) || 1;
      const bend = Math.min(40 * sc, len * 0.15);
      const c = {x: (p.x + q.x) / 2 + (-dy / len) * bend, y: (p.y + q.y) / 2 + (dx / len) * bend};
      const mid = {x: r1(0.25 * p.x + 0.5 * c.x + 0.25 * q.x), y: r1(0.25 * p.y + 0.5 * c.y + 0.25 * q.y)};
      const tx = q.x - c.x, ty = q.y - c.y, tl = Math.hypot(tx, ty) || 1, ux = tx / tl, uy = ty / tl;
      const L = 7 * sc, W = 3.5 * sc, bx = q.x - ux * L, by = q.y - uy * L;
      return {d: `M${r1(p.x)} ${r1(p.y)} Q${r1(c.x)} ${r1(c.y)} ${r1(q.x)} ${r1(q.y)}`, mid,
        mark: `M${r1(bx - uy * W)} ${r1(by + ux * W)} L${r1(q.x)} ${r1(q.y)} L${r1(bx + uy * W)} ${r1(by - ux * W)}`};
    },
  };
  const r1 = (v) => Math.round(v * 10) / 10;
  // Where the line from a's centre to b's centre leaves a's box.
  function edge(a, b) {
    const dx = b.x - a.x, dy = b.y - a.y;
    const t = Math.min(dx ? a.w / 2 / Math.abs(dx) : Infinity, dy ? a.h / 2 / Math.abs(dy) : Infinity);
    return t >= 1 ? {x: a.x, y: a.y} : {x: a.x + dx * t, y: a.y + dy * t};
  }

  // The longest head of `text`, with "…", whose measured width fits `px`; "" when "…" does not.
  function clip(width, text, px, font) {
    if (width(text, font) <= px) return text;
    if (width("…", font) > px) return "";
    const cs = [...text], head = (n) => cs.slice(0, n).join("") + "…";
    let lo = 0, hi = cs.length - 1;
    while (lo < hi) {
      const n = (lo + hi + 1) >> 1;
      if (width(head(n), font) <= px) lo = n;
      else hi = n - 1;
    }
    return head(lo);
  }

  function create(deps) {
    const text = deps.text && {...deps.text, clip: (t, px, font) => clip(deps.text.width, t, px, font)};
    const tabId = deps.tabId || Math.random().toString(36).slice(2, 12);
    const st = {
      rows: [],            // extensions.list at boot: the page halves of this page load
      rowsNow: [],         // extensions.list after each reload hint: Settings shows these
      listed: false,       // an extensions.list came, so rowsNow is known (it can be empty)
      exts: new Map(),     // id → {row, page: "loaded"|"failed"|null, error, faults}
      reg: emptyReg(),
      slots: new Map(),    // slot id → {owner, public, layers}
      ready: false,
      registering: null,   // {id, bucket} while a register runs
      ui: {badges: [], lines: [], status: []},
      needs: [],           // Needs you: core's notices and the extensions' problems and notices
      mounts: new Map(),   // key → {el, view, ext}
      values: {},          // id → {key: value}: extension settings, from the daemon
      streaming: false,
      uiSeq: 0,
      follows: new Map(),  // id → Set of stop functions: its open `hage.core.follow`s
      modal: null,         // the open modal layer: {def, node, box, view, back, extra, from, geo, spring}
      side: null,          // the side column: {def, node, view}
      popover: null,       // the open popover layer: {def, node, view, extra}
      shownView: null,     // the view core drew last: {ext, key, el, view}
      toasts: [],          // the toasts on screen, oldest first: {el, gone}
      toastStack: null,    // the element on body that holds the toasts
      focus: null,         // {sid, subagent, turn, scroll}: the subagent or turn an `open` went to
      corner: {hovered: null, pinned: null},   // the ids of the overflowing corner the pointer is on and the one pinned open
    };
    let noticeSeq = 0;

    function emptyReg() {
      return {handlers: [], watches: [], slots: [], wraps: [], badges: [], lines: [], columns: [],
        sections: [], panelTabs: [], taskSections: [], taskBadges: [], status: [], views: [], settingsTabs: [], sessionsHandlers: [],
        wires: [], markPoints: [], marks: [], edges: [], corners: [], rows: [], sides: [], shortcuts: [], sessionPickers: []};
    }

    // ---------------------------------------------------------------- faults

    function fault(id, where, err) {
      const e = st.exts.get(id);
      const said = `${where}: ${message(err)}`;
      if (e) {
        e.faults.push(said);
        if (e.faults.length > 20) e.faults.shift();
      }
      deps.warn(`extension ${id}: ${said}`);
    }
    function guard(id, where, fn, fallback = null) {
      try { return fn(); } catch (err) { fault(id, where, err); return fallback; }
    }

    // ---------------------------------------------------------------- core data in the fixed form

    // Level 20 made `name` the session name and moved the derived line to `line`. A page half of
    // an older level sees the form it knows: `name`, `nameFrom` and `nameHint` are the line's.
    const oldForms = new WeakMap(), newForms = new WeakMap();
    const knowsLines = (id) => (st.exts.get(id)?.row.api ?? API_LEVEL) >= LINE_LEVEL;
    function seenBy(id, x) {
      if (Array.isArray(x)) return x.map((y) => seenBy(id, y));
      if (!x || typeof x !== "object") return x;
      const form = newForms.get(x) || x;
      if (knowsLines(id) || !Object.hasOwn(form, "line")) return form;
      let old = oldForms.get(form);
      if (!old) {
        const {name: _, line, lineFrom, lineHint, ...rest} = form;
        old = Object.freeze({...rest, name: line, nameFrom: lineFrom ?? null, nameHint: lineHint ?? null});
        oldForms.set(form, old);
        newForms.set(old, form);
      }
      return old;
    }
    // `session` is a function of an id, or the one session a mount is for.
    function seenCtx(id, c) {
      const fix = (v) => (typeof v === "function" ? (...a) => seenBy(id, v(...a)) : seenBy(id, v));
      return {...c, sessions: fix(c.sessions), session: fix(c.session), shown: fix(c.shown)};
    }

    function ctxFor(id, extra = {}) {
      return seenCtx(id, {
        sessions: () => deps.core.sessions(),
        session: (sid) => coreSession(sid),
        shown: () => deps.core.shown?.() || deps.core.sessions(),
        tasks: () => deps.core.tasks(),
        herdr: () => Boolean(deps.core.herdr?.()),
        settings: (key) => coreSetting(key),
        open: (sid, e, opts) => open(sid, e, opts),
        picked: deps.core.picked?.() ?? null,
        pick: (sid, e) => deps.core.pick?.(sid, e),
        columns: (sid) => (sid === undefined ? ledgerColumns() : ledgerCells(formOf(sid))),
        badges: (sid) => flags(formOf(sid)),
        rows: (sid) => sessionRows(sid),
        agentIcon: (agent) => deps.core.agentIcon(agent),
        agent: (name) => deps.core.agentForm?.(name) ?? null,
        defaultAgent: () => deps.core.defaultAgent?.() ?? null,
        html: deps.html, svg: deps.svg, text,
        markdown: (source, opts = {}) => Md.render(source, {link: opts.link, image: opts.image, h: deps.html}),
        ...extra,
      });
    }
    // `{subagent}` or `{turn}` opens the panel on Activity with that row lit (the focus).
    function open(sid, e, opts) {
      if (!opts?.subagent && !opts?.turn) return deps.core.open(sid, e, opts);
      st.focus = {sid, subagent: opts.subagent ? String(opts.subagent) : null,
        turn: opts.turn ? String(opts.turn) : null, scroll: true};
      return deps.core.open(sid, e, {tab: "activity"});
    }
    // The focus lasts while its session is picked; `reveal(el)` scrolls its row into view one time.
    function focusOf(sid) {
      const f = st.focus;
      if (!f || f.sid !== sid || (deps.core.picked?.() ?? null) !== sid) return null;
      return Object.freeze({subagent: f.subagent, turn: f.turn, reveal: (el) => {
        if (!f.scroll) return;
        f.scroll = false;
        deps.reveal?.(el);
      }});
    }
    function forgetFocus() {
      if (st.focus && (deps.core.picked?.() ?? null) !== st.focus.sid) st.focus = null;
    }
    const formOf = (sid) => coreSession(sid) || {id: sid};
    // A row the board's window left out is read by id (`core.session`, #728); null until it comes in.
    const coreSession = (sid) => (deps.core.session
      ? deps.core.session(sid)
      : deps.core.sessions().find((x) => x.id === sid) || null);

    // What a view gets beside the rest: the window, the view state, and the panel in its rows.
    function viewCtx() {
      const c = deps.core, picked = c.picked?.() ?? null;
      return {
        focus: picked ? focusOf(picked) : null,
        shown: () => c.shown?.() || deps.core.sessions(),
        pulled: (sid) => c.pulled?.(sid) || null,
        halo: (sid) => c.halo?.(sid) || null,
        glow: (sid) => c.glow?.(sid) || null,
        node: (sid, opts) => c.node?.(sid, {under: Boolean(opts?.under), folded: opts?.folded, view: opts?.view ?? null,
          glow: opts?.glow !== false, plain: opts?.plain !== false,
          width: Number.isFinite(opts?.width) && opts.width > 0 ? opts.width : null}) || null,
        children: c.children?.() === "collapsed" ? "collapsed" : "expanded",
        panelHere: (el) => Boolean(c.panelHere?.(el)),
        taskPanelHere: (el, taskId) => Boolean(c.taskPanelHere?.(el, taskId)),
        pickedTask: c.pickedTask?.() ?? null,
        taskOrder: () => c.taskOrder?.() || [],
        setTaskOrder: (keys) => c.setTaskOrder?.(keys),
        hold: (on) => c.hold?.(Boolean(on)),
        editTask: (taskId, e) => c.editTask?.(taskId, e),
        newSession: (taskId, e) => c.newSession?.(taskId || null, e),
        taskBadges: (taskId) => {
          const t = deps.core.tasks().find((x) => x.id === taskId);
          return t ? taskBadges(t) : [];
        },
        redraw: () => deps.redraw(),
        wires: (at, opts) => drawWires(at, opts?.sc ?? 1).g,
      };
    }

    function coreSetting(key) {
      if (!CORE_SETTINGS.includes(key)) {
        throw new Error(`${key} is not a core setting an extension reads; those are ${CORE_SETTINGS.join(", ")}`);
      }
      return deps.core.setting(key);
    }

    function ownSetting(id, key) {
      const row = st.rowsNow.find((r) => r.id === id) || st.exts.get(id)?.row;
      const decl = (row?.settings || []).find((d) => d.key === key);
      if (!decl) throw new Error(`extension ${id} declares no setting ${key}`);
      const v = st.values[id]?.[key];
      return v === undefined || v === null ? settingDefault(decl) : v;
    }

    // ---------------------------------------------------------------- the per-extension object

    function meta(row) {
      return {id: row.id, name: row.name, version: row.version, oldestVersion: row.oldestVersion,
        source: row.source === "built-in" ? "builtin" : "local"};
    }
    function loadedRow(id) {
      const e = st.exts.get(id);
      return e && e.page !== "failed" ? e.row : null;
    }
    const extensionsApi = {
      get: (id, {version} = {}) => {
        const r = loadedRow(id);
        if (!r) return null;
        if (version !== undefined && !(r.oldestVersion <= version && version <= r.version)) return null;
        return meta(r);
      },
      list: () => [...st.exts.values()].filter((e) => e.page !== "failed").map((e) => meta(e.row)),
    };

    function recording(id, what) {
      if (st.registering?.id !== id) throw new Error(`${what}: register only inside register(hage)`);
      return st.registering.bucket;
    }
    function serving() {
      if (!st.ready) throw new Error("register(hage) only records; call the daemon from a handler, a watch or a mount");
    }
    function needed(def, kind, keys) {
      for (const k of keys) if (!(k in (def || {}))) throw new Error(`${kind} needs ${k}`);
    }
    const isPublic = (owner, kind, name) => (st.exts.get(owner)?.row.public?.[kind] || []).includes(name);

    function call(from, owner, method, params) {
      serving();
      if (from !== owner && !isPublic(owner, "methods", method)) {
        return Promise.reject(new Error(`ext.${owner}.${method} is not public`));
      }
      return deps.rpc(`ext.${owner}.${method}`, params || {});
    }
    // `hage.core`: the core methods in the page's list (`PAGE_CORE` in hage web), nothing else.
    function opened(name) {
      if (!(deps.pageCore || []).includes(name)) throw new Error(`${name} is not open to extensions`);
    }
    function coreCall(name, params) {
      serving();
      try { opened(name); } catch (err) { return Promise.reject(err); }
      return deps.core.call(name, params || {});
    }
    function coreFollow(id, name, params, onLine) {
      serving();
      opened(name);
      if (typeof onLine !== "function") throw new Error(`follow ${name}: onLine is not a function`);
      const mine = st.follows.get(id) || new Set();
      st.follows.set(id, mine);
      let stopped = false, end = null;
      const stop = () => {
        if (stopped) return;
        stopped = true;
        mine.delete(stop);
        end?.();
      };
      mine.add(stop);
      end = deps.core.follow(name, params || {}, (line) => {
        if (stopped) return;
        try { onLine(line); } catch (err) { fault(id, `follow ${name}`, err); stop(); }
      });
      if (stopped) end();
      return stop;
    }
    function stopFollows(id) {
      for (const stop of [...(st.follows.get(id) || [])]) stop();
    }

    function on(from, owner, event, fn) {
      const bucket = recording(from, "on");
      // An extension that is not loaded may load later: its events come then.
      if (from !== owner && st.exts.has(owner) && !isPublic(owner, "events", event)) {
        throw new Error(`${owner}.${event} is not public`);
      }
      if (typeof fn !== "function") throw new Error(`on ${event}: fn is not a function`);
      bucket.handlers.push({ext: from, event: `${owner}.${event}`, fn});
    }
    function watch(from, owner, method, params, onChange, {on: events = []} = {}) {
      const bucket = recording(from, "watch");
      if (from !== owner && st.exts.has(owner)) {
        if (!isPublic(owner, "methods", method)) throw new Error(`ext.${owner}.${method} is not public`);
        for (const ev of events) if (!isPublic(owner, "events", ev)) throw new Error(`${owner}.${ev} is not public`);
      }
      bucket.watches.push({ext: from, owner, method, params: params || {}, onChange,
        on: events.map((ev) => `${owner}.${ev}`), seq: 0});
    }

    function slotOf(from, owner, name) {
      const id = `${owner}.${name}`;
      const made = st.reg.slots.concat(st.registering?.bucket.slots || []).find((s) => s.id === id);
      if (!made) throw new Error(`no slot ${id}`);
      if (!made.public && made.ext !== from) throw new Error(`slot ${id} is not public`);
      if (made.ext !== from && !(owner in (st.exts.get(from)?.row.needs || {}))) {
        throw new Error(`a badge, line or wrap on slot ${id} needs ${owner} in "needs"`);
      }
      return id;
    }
    function decorate(from, slot, kind, key, fn, press = null) {
      const bucket = recording(from, kind === "badges" ? "badge" : "line");
      if (typeof fn !== "function") throw new Error(`${kind === "badges" ? "badge" : "line"} ${key}: fn is not a function`);
      if (press !== null && press !== undefined && typeof press !== "function") throw new Error(`badge ${key}: press is not a function`);
      bucket[kind].push({ext: from, slot, key, fn, press: press || null});
    }
    function wrapSlot(from, slot, make) {
      const bucket = recording(from, "wrap");
      if (typeof make !== "function") throw new Error("wrap needs prev => ({measure, draw})");
      bucket.wraps.push({ext: from, slot, make});
    }
    // A mark on another extension's marks point. With the owner not there it does nothing:
    // `wants` is a soft need. The point is checked at the end of boot, in any load order.
    function addMark(from, owner, name, key, fn) {
      const bucket = recording(from, "marks.add");
      const point = `${owner}.${name}`;
      const row = st.exts.get(from)?.row;
      if (from !== owner && !(owner in (row?.needs || {})) && !(row?.wants || []).includes(owner)) {
        throw new Error(`marks ${point}: add needs ${owner} in "needs" or "wants"`);
      }
      if (typeof fn !== "function") throw new Error(`mark ${key}: fn is not a function`);
      const there = st.exts.get(owner);
      if (!there || there.page === "failed" || there.page === null) return;
      bucket.marks.push({ext: from, point, key, fn});
    }
    function composeMarks() {
      st.reg.marks = st.reg.marks.filter((m) => {
        const made = st.reg.markPoints.find((p) => p.id === m.point);
        const why = !made ? "there is no such marks point" : !made.public && made.ext !== m.ext ? "it is not public" : null;
        if (why) fault(m.ext, `marks ${m.point}`, new Error(why));
        return !why;
      });
    }
    // The owner's list: each mark's {ext, key, text, tone, title, press, href}, in load order.
    // Only a web address is an `href`: a mark could name a `javascript:` one.
    function marksOn(point, item, session) {
      const out = [];
      for (const m of st.reg.marks) {
        if (m.point !== point) continue;
        const v = guard(m.ext, `mark ${m.key}`, () => m.fn(seenBy(m.ext, item), seenBy(m.ext, session)));
        if (!v || v.text === undefined || v.text === null) continue;
        const web = typeof v.href === "string" && /^https?:\/\//i.test(v.href);
        if (v.href && !web) fault(m.ext, `mark ${m.key}`, new Error("href is not an http(s) address"));
        out.push({ext: m.ext, key: m.key, text: String(v.text), tone: tone(v.tone), title: v.title || null,
          press: typeof v.press === "function" ? ((el) => guard(m.ext, `mark ${m.key} press`, () => v.press(el))) : null,
          href: web ? v.href : null});
      }
      return out;
    }
    // After a watch of an extension with marks on a point, the point's owner draws them again.
    function marksChanged(ext) {
      const points = new Set(st.reg.marks.filter((m) => m.ext === ext).map((m) => m.point));
      for (const p of st.reg.markPoints) {
        if (!points.has(p.id)) continue;
        for (const fn of p.changed) guard(p.ext, `marks ${p.id} onChange`, fn);
      }
    }

    function slotApi(from, owner, name) {
      return {
        badge: (key, fn) => decorate(from, slotOf(from, owner, name), "badges", key, fn),
        line: (key, fn) => decorate(from, slotOf(from, owner, name), "lines", key, fn),
        wrap: (make) => wrapSlot(from, slotOf(from, owner, name), make),
      };
    }

    function hageFor(row) {
      const id = row.id;
      const list = (kind, what, keys) => (def) => {
        const bucket = recording(id, what);
        needed(def, what, keys);
        bucket[kind].push({...def, ext: id});
      };
      return Object.freeze({
        id, apiLevel: API_LEVEL,
        call: (method, params) => call(id, id, method, params),
        on: (event, fn) => (event === "sessions"
          ? recording(id, "on").sessionsHandlers.push({ext: id, fn}) : on(id, id, event, fn)),
        watch: (method, params, onChange, opts) => watch(id, id, method, params, onChange, opts),
        ext: (other) => Object.freeze({
          call: (method, params) => call(id, other, method, params),
          on: (event, fn) => on(id, other, event, fn),
          watch: (method, params, onChange, opts) => watch(id, other, method, params, onChange, opts),
          slot: (name) => slotApi(id, other, name),
          marks: (name) => Object.freeze({add: (key, fn) => addMark(id, other, name, key, fn)}),
        }),
        extensions: extensionsApi,
        notice: (text, opts = {}) => { serving(); extNotice(id, text, opts); },
        // Level 145: one draw of the page, for what an async read of its own brought.
        redraw: () => { serving(); deps.redraw(); },
        // Level 116; level 117 adds keyOf (keep.js).
        keep: (parent, kids, keyOf) => KeepRule.place(parent, kids, keyOf),
        // Level 108: the motion of a page half's own values, the reduced-motion flag, and a toast.
        motion: Object.freeze({
          spring: (onFrame, opts = {}) => { serving(); return motionSpring(id, onFrame, opts.value ?? 0); },
          reduced: () => guard(id, "motion.reduced", () => Boolean(deps.reduced?.()), false),
        }),
        toast: (def) => { serving(); guard(id, "toast", () => toast(id, def)); },
        slot: (name, drawer, {public: pub = false} = {}) => {
          const bucket = recording(id, "slot");
          needed(drawer, "slot", ["measure", "draw"]);
          const slotId = `${id}.${name}`;
          bucket.slots.push({id: slotId, ext: id, public: Boolean(pub), drawer});
          return Object.freeze({
            measure: (item, ctx) => (serving(), measureSlot(slotId, item, ctx)),
            draw: (item, box, ctx) => (serving(), drawSlot(slotId, item, box, ctx)),
          });
        },
        marks: (name, {public: pub = false} = {}) => {
          const bucket = recording(id, "marks");
          const point = `${id}.${name}`;
          const made = {id: point, ext: id, public: Boolean(pub), changed: []};
          bucket.markPoints.push(made);
          return Object.freeze({marks: (item, session = null) => (serving(), marksOn(point, item, session)),
            onChange: (fn) => {
              if (typeof fn !== "function") throw new Error(`marks ${point}: onChange needs a function`);
              made.changed.push(fn);
            }});
        },
        session: Object.freeze({
          badge: (key, fn, {press} = {}) => decorate(id, SESSION_SLOT, "badges", key, fn, press),
          line: (key, fn) => decorate(id, SESSION_SLOT, "lines", key, fn),
          wrap: (make) => wrapSlot(id, SESSION_SLOT, make),
          edge: (key, def) => addEdge(id, key, def),
          corner: (key, def) => addCorner(id, key, def),
          rows: (key, fn) => addRows(id, key, fn),
        }),
        ledger: Object.freeze({column: list("columns", "ledger.column", ["key", "title", "cell"])}),
        core: Object.freeze({
          call: (name, params) => coreCall(name, params),
          follow: (name, params, onLine) => coreFollow(id, name, params, onLine),
          on: (event, fn) => {
            if (!PAGE_CORE_EVENTS.includes(event)) {
              throw new Error(`core.on ${event}: no such core event; the page hears ${PAGE_CORE_EVENTS.join(", ")}`);
            }
            if (typeof fn !== "function") throw new Error(`core.on ${event}: fn is not a function`);
            recording(id, "on").handlers.push({ext: id, event, fn});
          },
        }),
        panel: Object.freeze({
          section: (def) => {
            const at = def?.at ?? "end";
            if (!ANCHORS.includes(at)) throw new Error(`panel.section ${def?.key}: no anchor ${at}; the anchors are ${ANCHORS.join(", ")}`);
            list("sections", "panel.section", ["key", "title", "mount"])({order: 100, ...def, at});
          },
          tab: (def) => list("panelTabs", "panel.tab", ["key", "title", "mount"])({order: 100, ...def}),
          open: (sid, {tab, turn} = {}) => { serving(); open(sid, null, turn ? {turn} : tab ? {tab} : {}); },
          go: (sid, {tab = null, from = null, focus = true, panel = true} = {}) => {
            serving();
            return Promise.resolve(deps.core.go(sid, {tab, from, focus: focus !== false, panel: panel !== false}));
          },
        }),
        task: Object.freeze({
          section: (def) => {
            const at = def?.at ?? "sessions";
            if (!TASK_ANCHORS.includes(at)) throw new Error(`task.section ${def?.key}: no anchor ${at}; the anchors are ${TASK_ANCHORS.join(", ")}`);
            list("taskSections", "task.section", ["key", "title", "mount"])({order: 100, ...def, at});
          },
          badge: (key, fn, {press} = {}) => {
            const bucket = recording(id, "task.badge");
            if (typeof fn !== "function") throw new Error(`task.badge ${key}: fn is not a function`);
            if (press !== null && press !== undefined && typeof press !== "function") throw new Error(`task.badge ${key}: press is not a function`);
            bucket.taskBadges.push({ext: id, key, fn, press: press || null});
          },
        }),
        constellation: Object.freeze({wires: (key, fn) => {
          const bucket = recording(id, "constellation.wires");
          if (typeof fn !== "function") throw new Error(`constellation.wires ${key}: fn is not a function`);
          bucket.wires.push({ext: id, key, fn});
        }}),
        header: Object.freeze({status: (key, fn) => {
          const bucket = recording(id, "header.status");
          if (typeof fn !== "function") throw new Error(`header.status ${key}: fn is not a function`);
          bucket.status.push({ext: id, key, fn});
        }}),
        // Level 118: the session the person picks, or null. A registered picker draws it; core's list is the fallback.
        pickSession: (opts = {}) => { serving(); return pickSession(id, opts); },
        sessionPicker: (def) => list("sessionPickers", "sessionPicker", ["key", "mount"])(def),
        // Level 96: ⌘K (Ctrl+K off a Mac) anywhere in hage web. The host calls `press` and keeps the key.
        shortcut: (def) => {
          const bucket = recording(id, "shortcut");
          needed(def, "shortcut", ["key", "press"]);
          if (def.key !== "k") throw new Error(`shortcut ${def.key}: only "k" (⌘K) is built`);
          if (typeof def.press !== "function") throw new Error("shortcut: press is not a function");
          bucket.shortcuts.push({ext: id, key: def.key, press: def.press});
        },
        view: (def) => list("views", "view", ["key", "title", "mount"])({order: 100, ...def}),
        layer: (def) => layer(id, def),
        side: (def) => list("sides", "side", ["key", "mount"])(def),
        settings: Object.freeze({
          get: (key) => ownSetting(id, key),
          // Level 143: saves one of its own settings through `settings.set`; the daemon checks the value.
          set: (key, value) => { serving(); ownSetting(id, key); return saveSetting(id, key, value).then(() => ownSetting(id, key)); },
          core: (key) => coreSetting(key),
          tab: list("settingsTabs", "settings.tab", ["key", "title", "mount"]),
        }),
      });
    }

    // ---------------------------------------------------------------- boot: all-or-nothing per half

    async function boot() {
      let listed;
      try {
        listed = await deps.rpc("extensions.list");
      } catch (err) {
        deps.warn(`extensions: none loaded: ${message(err)}`);
        st.ready = true;
        return;
      }
      st.rows = st.rowsNow = listed.extensions || [];
      st.listed = true;
      const loaded = st.rows.filter((r) => r.status === "loaded");
      for (const r of loaded) st.exts.set(r.id, {row: r, page: r.page ? "pending" : null, error: null, faults: []});
      const halves = loaded.filter((r) => r.page);
      for (const r of halves) if (r.page.style) deps.addStyle(`/ext/${encodeURIComponent(r.id)}/${r.page.style}`);
      const ms = deps.importMs ?? IMPORT_MS;
      const imports = new Map(halves.map((r) => {
        let timer;
        const late = new Promise((_, no) => { timer = setTimeout(() => no(new Error(`it did not load in ${ms} ms`)), ms); });
        const module = Promise.resolve().then(() => deps.importModule(`/ext/${encodeURIComponent(r.id)}/${r.page.file}`));
        return [r.id, Promise.race([module, late]).finally(() => clearTimeout(timer))];
      }));
      for (const [, p] of imports) p.catch(() => {});
      for (const r of halves) {
        const e = st.exts.get(r.id);
        const broken = Object.keys(r.needs || {}).find((n) => st.exts.get(n)?.page === "failed");
        if (broken) { failPage(r.id, `needs ${broken}, whose page half failed`); continue; }
        let module;
        try {
          module = await imports.get(r.id);
        } catch (err) {
          failPage(r.id, `import: ${message(err)}`);
          continue;
        }
        const bucket = emptyReg();
        st.registering = {id: r.id, bucket};
        try {
          if (typeof module?.default !== "function") throw new Error(`${r.page.file} has no default register(hage)`);
          const made = module.default(hageFor(r));
          if (made && typeof made.then === "function") throw new Error("register(hage) is sync; it only records");
        } catch (err) {
          failPage(r.id, `register: ${err?.name || "Error"}: ${message(err)}`);
          continue;
        } finally {
          st.registering = null;
        }
        e.page = "loaded";
        for (const k of Object.keys(st.reg)) st.reg[k].push(...bucket[k]);
      }
      composeSlots();
      composeMarks();
      mountSide();
      st.ready = true;
      connect();
      if (st.polledEarly) polled();
    }

    function failPage(id, error) {
      const e = st.exts.get(id);
      e.page = "failed";
      e.error = error;
      deps.warn(`extension ${id}: page half failed: ${error}`);
      notice(`${id}: its page half failed to load`, {tone: "caution", title: error, keep: true});
      deps.rpc("extensions.pageFailed", {id, error}).catch(() => {});
    }

    function status() {
      return [...st.exts.values()].map((e) => ({id: e.row.id, page: e.page, error: e.error, faults: [...e.faults]}));
    }

    // ---------------------------------------------------------------- slots: replace is a wrap

    // The bare node keeps hage web usable with `session-node` off, and stands in when its drawer fails.
    const bareNode = {
      measure: (item, ctx) => ({w: ctx.width || 270 * (ctx.sc || 1), h: 58 * (ctx.sc || 1)}),
      draw: (item, box, ctx) => {
        const s = deps.svg, sc = ctx.sc || 1, base = 58 * sc, r = base * 0.31, a = deps.core.agentIcon(item.agent);
        const ix = box.x + base * 0.5, tx = box.x + base * 0.95, room = box.w - base * 1.2;
        const rect = (cls) => s("rect", {class: cls, x: box.x, y: box.y, width: box.w, height: box.h, rx: 10 * sc});
        const icon = s("image", {class: "agimg", href: a.href, x: ix - r, y: box.cy - r, width: 2 * r, height: 2 * r});
        icon.addEventListener?.("error", () => icon.replaceWith(s("circle", {class: "glyph-bg", cx: ix, cy: box.cy, r, fill: a.color}),
          s("text", {class: "glyph", x: ix, y: box.cy + base * 0.115, "font-size": base * 0.36, "text-anchor": "middle", text: a.glyph})),
        {once: true});
        return s("g", {class: "xbare"}, rect("under"), rect("plate"), s("g", {class: "agicon"}, s("title", {text: item.model?.label || item.agent}), icon),
          s("text", {class: "l1 line-text", x: tx, y: box.cy - 3 * sc, "font-size": 11 * sc, text: deps.text.fit(item.line, room, 11 * sc)}),
          s("text", {class: "l2", x: tx, y: box.cy + 12 * sc, "font-size": 11 * sc, text: deps.text.fit(item.state, room, 11 * sc)}));
      },
    };

    function composeSlots() {
      st.slots.clear();
      st.slots.set(SESSION_SLOT, {owner: null, public: true, layers: [{ext: null, ...bareNode}]});
      for (const m of st.reg.slots) {
        if (m.id === SESSION_SLOT) {
          const slot = st.slots.get(SESSION_SLOT);
          slot.owner = m.ext;
          slot.layers.push({ext: m.ext, ...m.drawer});
        } else {
          st.slots.set(m.id, {owner: m.ext, public: m.public, layers: [{ext: m.ext, ...m.drawer}]});
        }
      }
      for (const w of st.reg.wraps) {
        const slot = st.slots.get(w.slot);
        if (!slot) continue;
        const depth = slot.layers.length, prev = layerApi(w.slot, depth - 1);
        const made = guard(w.ext, `wrap ${w.slot}`, () => w.make(prev));
        if (made && typeof made.measure === "function" && typeof made.draw === "function") {
          slot.layers.push({ext: w.ext, measure: made.measure, draw: made.draw});
        } else if (made) {
          fault(w.ext, `wrap ${w.slot}`, new Error("the wrap returned no {measure, draw}"));
        }
      }
    }

    // A layer's measure and draw, as the wrap above it sees them. A layer that fails gives what it wraps.
    function layerApi(slotId, depth) {
      return Object.freeze({
        measure: (item, ctx) => measureLayer(slotId, depth, item, ctx),
        draw: (item, box, ctx) => drawLayer(slotId, depth, item, box, ctx),
      });
    }
    function measureLayer(slotId, depth, item, ctx) {
      const layer = st.slots.get(slotId).layers[depth];
      if (layer.ext === null) return {...layer.measure(seenBy(null, item), ctx), depth};
      const m = guard(layer.ext, `${slotId} measure`, () => layer.measure(seenBy(layer.ext, item), seenCtx(layer.ext, ctx)));
      if (m && m.w > 0 && m.h > 0) return {...m, depth};
      if (m) fault(layer.ext, `${slotId} measure`, new Error("it returned no {w, h}"));
      return depth > 0 ? measureLayer(slotId, depth - 1, item, ctx) : {w: 0, h: 0, depth};
    }
    function drawLayer(slotId, depth, item, box, ctx) {
      const layer = st.slots.get(slotId).layers[depth];
      const measured = ctx.measured && ctx.measured.depth === depth ? ctx.measured
        : (depth < (ctx.measured?.depth ?? -1) ? measureLayer(slotId, depth, item, ctx) : ctx.measured);
      const c = {...ctx, measured};
      if (layer.ext === null) return layer.draw(seenBy(null, item), box, c);
      const g = guard(layer.ext, `${slotId} draw`, () => layer.draw(seenBy(layer.ext, item), box, seenCtx(layer.ext, c)));
      if (deps.isElement(g)) return g;
      if (g !== null) fault(layer.ext, `${slotId} draw`, new Error("it returned no SVG element"));
      if (depth === 0) return null;
      return drawLayer(slotId, depth - 1, item, box, {...ctx, measured: measureLayer(slotId, depth - 1, item, ctx)});
    }

    // A press reads the session as it is at the press: the node's draw holds the session as it was drawn.
    const liveItem = (slotId, item) => (slotId === SESSION_SLOT && coreSession(item?.id)) || item;

    // Badges and lines on one item of a slot: the page's functions, then the daemon halves'.
    function decorations(slotId, item) {
      const d = {badges: [], lines: []};
      for (const b of st.reg.badges) {
        if (b.slot !== slotId) continue;
        const v = guard(b.ext, `badge ${b.key}`, () => b.fn(seenBy(b.ext, item)));
        if (v && v.text !== undefined && v.text !== null) {
          d.badges.push({ext: b.ext, key: b.key, text: String(v.text), tone: tone(v.tone),
            icon: ownFile(b.ext, v.icon), title: v.title || null,
            press: b.press && ((el) => guard(b.ext, `badge ${b.key} press`, () => b.press(seenBy(b.ext, liveItem(slotId, item)), el)))});
        }
      }
      for (const l of st.reg.lines) {
        if (l.slot !== slotId) continue;
        const v = guard(l.ext, `line ${l.key}`, () => l.fn(seenBy(l.ext, item)));
        if (v !== undefined && v !== null && v !== "") d.lines.push({ext: l.ext, key: l.key, text: String(v)});
      }
      if (slotId === SESSION_SLOT) {
        for (const b of st.ui.badges) {
          if (b.sessionId === item.id) d.badges.push({...b, tone: tone(b.tone), icon: ownFile(b.ext, b.icon)});
        }
        for (const l of st.ui.lines) if (l.sessionId === item.id) d.lines.push(l);
      }
      return d;
    }

    // ---------------------------------------------------------------- the node edge (P5)
    // Marks on the session node's border, outside its drawer, so a wrap cannot lose them. Each
    // edge's measure is the space it takes under the face; the edges stack in registration order.

    function addEdge(id, key, def) {
      const bucket = recording(id, "session.edge");
      if (typeof def?.draw !== "function") throw new Error(`session.edge ${key}: draw is not a function`);
      for (const f of ["press", "card", "measure"]) {
        if (def[f] !== undefined && def[f] !== null && typeof def[f] !== "function") throw new Error(`session.edge ${key}: ${f} is not a function`);
      }
      if (def.side !== undefined && def.side !== "under" && def.side !== "right") throw new Error(`session.edge ${key}: side is not under or right`);
      bucket.edges.push({ext: id, key, draw: def.draw, measure: def.measure || null, press: def.press || null, card: def.card || null,
        side: def.side || "under"});
    }

    function edgeCtx(e, item, sc, more = {}) {
      return ctxFor(e.ext, {sc, focus: focusOf(item.id), part: (el) => { el.classList.add("xpart"); return el; }, ...more});
    }

    function edgeRooms(slotId, item, sc) {
      if (slotId !== SESSION_SLOT) return [];
      return st.reg.edges.map((e) => {
        if (!e.measure || e.side === "right") return 0;
        const v = guard(e.ext, `session.edge ${e.key} measure`, () => e.measure(seenBy(e.ext, item), edgeCtx(e, item, sc)), 0);
        return Number.isFinite(v) && v > 0 ? v : 0;
      });
    }

    // The room right edges take: the widest `w`, and the tallest `h`. A number is a width alone.
    function sideRoom(slotId, item, sc) {
      const out = {w: 0, h: 0};
      if (slotId !== SESSION_SLOT) return out;
      for (const e of st.reg.edges) {
        if (e.side !== "right" || !e.measure) continue;
        const v = guard(e.ext, `session.edge ${e.key} measure`, () => e.measure(seenBy(e.ext, item), edgeCtx(e, item, sc)), 0);
        const w = typeof v === "number" ? v : v?.w, h = typeof v === "number" ? 0 : v?.h;
        if (Number.isFinite(w) && w > 0) out.w = Math.max(out.w, w);
        if (Number.isFinite(h) && h > 0) out.h = Math.max(out.h, h);
      }
      return out;
    }

    const hasClass = (n, c) => Boolean(n?.classList?.contains(c));
    // The edge part under a pointer: core calls `press` in place of a plate drag, and shows `card`
    // in its hover card. null when the target is in no part of an edge.
    function edgePart(target) {
      let part = null;
      for (let n = target; n; n = n.parentNode) {
        if (!part && hasClass(n, "xpart")) part = n;
        if (hasClass(n, "xcorner")) return part ? cornerPart(n, part) : cornerBack(n, target);
        if (hasClass(n, "xedge")) {
          if (!part) return null;
          const {ext, key, sid} = n.dataset, e = st.reg.edges.find((x) => x.ext === ext && x.key === key);
          if (!e) return null;
          const session = () => seenBy(e.ext, formOf(sid)), ctx = () => edgeCtx(e, {id: sid}, 1);
          return Object.freeze({
            press: (ev) => {
              if (!e.press) return false;
              guard(e.ext, `session.edge ${e.key} press`, () => e.press(session(), part, ev, ctx()));
              return true;
            },
            card: () => {
              if (!e.card) return null;
              const v = guard(e.ext, `session.edge ${e.key} card`, () => e.card(session(), part, ctx()));
              const kids = (Array.isArray(v) ? v : [v]).filter((k) => k !== null && k !== undefined && k !== false);
              return kids.length ? kids : null;
            },
          });
        }
      }
      return null;
    }

    // Hover growth: an edge part or a pressable badge grows from its own centre (CSS
    // `transform-box: fill-box`) on a spring. Core calls this on pointerover and pointerout.
    const GROW = 1.15, REDRAW_MS = 400, growth = new WeakMap(), grown = new Map();
    // The same part after a redraw: its edge's session, extension and key, and the part's own data.
    function partKey(el) {
      let edge = el.parentNode;
      while (edge && !hasClass(edge, "xedge") && !hasClass(edge, "xcorner")) edge = edge.parentNode;
      return edge ? JSON.stringify([{...edge.dataset}, {...el.dataset}]) : null;
    }
    // The pointer reached `target`, a place outside the node views: a row opened by a pointer that went
    // elsewhere without a pointerout (it was redrawn under the pointer) closes. No part grows.
    const cornerPointer = (target) => cornerHover(target, true);
    function hover(target, on, related = null) {
      cornerHover(target, on, related);
      let el = null;
      for (let n = target; n && !el; n = n.parentNode) {
        if (hasClass(n, "xpart") || (hasClass(n, "xbadge") && hasClass(n, "xpress"))) el = n;
      }
      if (!el || (!on && related && el.contains?.(related))) return;
      if (!deps.spring || deps.reduced?.()) {
        if (!on && el.style.transform) el.style.transform = "";
        return;
      }
      const key = partKey(el);
      let sp = growth.get(el);
      if (!sp) {
        // A press redraws the node: the new part starts where the old one was, not at 1.
        const kept = key && grown.get(key);
        const start = kept && Date.now() - kept < REDRAW_MS ? GROW : 1;
        sp = deps.spring.make(start, (v) => { el.style.transform = Math.abs(v - 1) < 0.001 ? "" : `scale(${+v.toFixed(4)})`; });
        if (start !== 1) el.style.transform = `scale(${start})`;
        growth.set(el, sp);
      }
      if (key) { if (on) grown.set(key, Date.now()); else grown.delete(key); }
      deps.spring.to(sp, on ? GROW : 1, {damping: 0.7, response: 0.25});
    }

    function drawEdges(g, item, face, rooms, inner, sc, side) {
      const at = {l: face.x, t: face.y, r: face.x + face.w, b: face.y + face.h, w: face.w, rx: inner.rx ?? 10 * sc, sc};
      let top = at.b;
      st.reg.edges.forEach((e, i) => {
        const right = e.side === "right";
        const room = right ? {l: at.r, t: at.t, w: side.w, b: side.b} : {t: top, h: rooms[i] || 0};
        if (!right) top += room.h;
        const el = guard(e.ext, `session.edge ${e.key} draw`, () => e.draw(seenBy(e.ext, item), {...at}, edgeCtx(e, item, sc, {room})));
        if (el === null || el === undefined) return;
        if (!deps.isElement(el)) { fault(e.ext, `session.edge ${e.key} draw`, new Error("it returned no SVG element")); return; }
        g.append(deps.svg("g", {class: `xedge ext-${e.ext}`, dataset: {ext: e.ext, key: e.key, sid: item.id}}, el));
      });
    }

    // ---------------------------------------------------------------- the corner anchor (P10)
    // Marks at the corners of the session node's border. An extension gives them as data and the host
    // places them (`cornerLayout`), so no extension knows another's coordinates.

    function addCorner(id, key, def) {
      const bucket = recording(id, "session.corner");
      if (!CORNERS.includes(def?.corner)) throw new Error(`session.corner ${key}: corner is not one of ${CORNERS.join(", ")}`);
      if (typeof def.order !== "number" || !Number.isFinite(def.order)) throw new Error(`session.corner ${key}: order is not a number`);
      if (typeof def.marks !== "function") throw new Error(`session.corner ${key}: marks is not a function`);
      for (const f of ["press", "card"]) {
        if (def[f] !== undefined && def[f] !== null && typeof def[f] !== "function") throw new Error(`session.corner ${key}: ${f} is not a function`);
      }
      bucket.corners.push({ext: id, key, corner: def.corner, order: def.order, marks: def.marks, press: def.press || null, card: def.card || null});
    }

    // A drawn mark's registration and mark, or the "+N" seat's count, for a pointer to find.
    const cornerParts = new WeakMap();
    const grapheme = (t) => (typeof Intl?.Segmenter === "function" ? [...new Intl.Segmenter().segment(t)][0]?.segment : Array.from(t)[0]) || "";

    // The marks of one corner of a node, lowest `order` first, ties in load order.
    function cornerMarks(item, corner, sc) {
      const out = [];
      st.reg.corners.forEach((c, at) => {
        if (c.corner !== corner) return;
        const list = guard(c.ext, `session.corner ${c.key} marks`, () => c.marks(seenBy(c.ext, item), edgeCtx(c, item, sc)), []);
        if (!Array.isArray(list)) { fault(c.ext, `session.corner ${c.key} marks`, new Error("it returned no list")); return; }
        for (const m of list) {
          const bad = typeof m?.key !== "string" || !m.key ? "a mark has no key"
            : !(typeof m.icon === "function" || (typeof m.icon === "string" && grapheme(m.icon))) ? `mark ${m.key}: icon is not a character or a function`
              : typeof m.title !== "string" ? `mark ${m.key}: title is not a string` : null;
          if (bad) fault(c.ext, `session.corner ${c.key} marks`, new Error(bad));
          else out.push({reg: c, at, order: c.order, mark: Object.freeze({key: m.key, icon: m.icon, title: m.title, signal: m.signal === true})});
        }
      });
      return out.sort((a, b) => a.order - b.order || a.at - b.at);
    }

    function markNode(made, cx, cy, sc) {
      const s = deps.svg, {reg, mark} = made, k = 0.82 * sc;
      let icon;
      if (typeof mark.icon === "function") {
        const drawn = guard(reg.ext, `session.corner ${reg.key} icon ${mark.key}`, () => mark.icon(deps.svg));
        icon = s("g", {class: "xmark-icon", transform: `translate(${cx - 6 * k} ${cy - 6 * k}) scale(${k})`}, drawn);
      } else {
        icon = s("text", {class: "xmark-glyph", x: cx, y: cy, "font-size": 8.2 * sc, "text-anchor": "middle",
          "dominant-baseline": "central", text: grapheme(mark.icon)});
      }
      const g = s("g", {class: `xpart xmark ext-${reg.ext}${mark.signal ? " sig" : ""}`, dataset: {ext: reg.ext, reg: reg.key, mark: mark.key}},
        s("circle", {class: "xmark-seat", cx, cy, r: MARK_R * sc}), icon);
      cornerParts.set(g, {reg, mark});
      return g;
    }

    function moreNode(more, sc) {
      const s = deps.svg, label = `+${Math.min(more.n, MORE_CAP)}`, g = s("g", {class: "xpart xmark xmore", dataset: {more: String(more.n)}},
        s("circle", {class: "xmark-seat", cx: more.cx, cy: more.cy, r: MARK_R * sc}),
        s("text", {class: "xmark-more", x: more.cx, y: more.cy, "font-size": (label.length > 2 ? 6 : 7) * sc, "text-anchor": "middle",
          "dominant-baseline": "central", text: label}));
      cornerParts.set(g, {more: more.n});
      return g;
    }

    // A push pin in the 12-unit box; the seat after the last mark of an open row.
    const PIN_PATH = "M4 1.5h4M5 1.5v3L3.5 7h5L7 4.5v-3M6 7v3.5";
    function pinNode(pin, sc) {
      const s = deps.svg, k = 0.82 * sc;
      const g = s("g", {class: "xpart xpin", dataset: {pin: "1"}},
        s("circle", {class: "xmark-seat", cx: pin.cx, cy: pin.cy, r: MARK_R * sc}),
        s("g", {class: "xmark-icon xpin-glyph", transform: `translate(${pin.cx - 6 * k} ${pin.cy - 6 * k}) scale(${k})`}, s("path", {d: PIN_PATH})));
      cornerParts.set(g, {pin: true});
      return g;
    }

    const cornerId = (sid, corner) => `${sid}|${corner}`;
    const markId = (sid, ext, reg, key) => JSON.stringify([sid, ext, reg, key]);
    // The corners of the last draw, by id: `group` is the corner as drawn in its node, with its collapsed marks
    // `col`. `row` is the whole row while the corner is open, in the layer over the page, with its marks `exp`;
    // `src` is what it was drawn from.
    const corners = new Map();
    const markCorner = new Map();
    // What a node's corner group draws its whole row from.
    const cornerData = new WeakMap();
    const live = (n) => Boolean(n?.isConnected);
    // The element of a mark of the last draw that the pointer can see: in the row that is shown now.
    function cornerMark(sid, reg, key) {
      const mid = markId(sid, reg.ext, reg.key, key), rec = corners.get(markCorner.get(mid));
      if (!rec) return null;
      const whole = rec.exp.get(mid), closed = rec.col.get(mid);
      const el = whole && (!closed || rec.row) ? whole : closed;
      return el && el.isConnected !== false ? el : null;
    }
    const cornerOf = (n) => { while (n && !hasClass(n, "xcorner")) n = n.parentNode; return n || null; };
    const cornerKey = (c) => cornerId(c.dataset.sid, c.dataset.corner);
    // A popover anchored on a mark of this corner holds its row open.
    const layerHeld = (id) => {
      const c = st.popover?.anchor && cornerOf(st.popover.anchor);
      return Boolean(c) && cornerKey(c) === id;
    };
    // Whether a mark is in the row the corner shows now: the whole one while it is open, else the collapsed one.
    // The collapsed row is `display: none` while the corner is open, where an element has no place on the screen.
    function inShownRow(part) {
      const g = cornerOf(part);
      if (!g?.dataset.over) return true;
      const want = hasClass(g, "open") ? "xexp" : "xcol";
      for (let n = part; n && n !== g; n = n.parentNode) if (hasClass(n, want)) return true;
      return false;
    }
    const cornerOpen = (id) => st.corner.pinned === id || st.corner.hovered === id || layerHeld(id);
    // The page's own element for a query, or null: the page keeps the previous node of a session whose
    // node did not change and drops the one just drawn.
    const onPage = (root, sel) => (typeof root?.querySelector === "function" ? root.querySelector(sel) : null);
    const quoted = (v) => JSON.stringify(String(v));
    // After a draw, each recorded corner is one that is on the page: one whose drawing was dropped takes the
    // page's node of the same corner, and one with none is forgotten.
    function adoptPage() {
      for (const [id, rec] of [...corners]) {
        if (live(rec.group)) continue;
        const {sid, corner} = rec.group.dataset;
        const group = onPage(deps.body?.(), `.xcorner[data-sid=${quoted(sid)}][data-corner=${quoted(corner)}]:not(.xover)`);
        if (!group || !cornerData.has(group)) { dropRow(rec); corners.delete(id); continue; }
        if (cornerData.has(rec.group)) cornerData.set(group, cornerData.get(rec.group));
        const col = new Map();
        for (const [mid, old] of rec.col) {
          const {ext, reg, mark} = old.dataset;
          const el = onPage(group, `.xcol .xmark[data-ext=${quoted(ext)}][data-reg=${quoted(reg)}][data-mark=${quoted(mark)}]`);
          if (el) col.set(mid, el);
        }
        Object.assign(rec, {group, col});
      }
    }
    // After a draw: a pin or a hover on a corner that is not on the page, or does not overflow, is let go.
    // Its pointerout would never come. Every open row is then drawn again over its node.
    function settleCorners() {
      adoptPage();
      const {hovered, pinned} = st.corner, over = (id) => Boolean(corners.get(id)?.over);
      if (hovered && !over(hovered)) st.corner.hovered = null;
      if (pinned && !over(pinned)) dropPin();
      for (const id of [...corners.keys()]) showCorner(id, {fresh: true});
    }
    const dropPin = () => { st.corner.pinned = null; };

    // The layer an open row is drawn in: over the page, on body, with no view's clip or paint order around it.
    // The node keeps the collapsed row; the layer's own handlers are core's, as for a node outside the field.
    let rowLayer = null;
    function rowsOn() {
      if (!rowLayer) {
        rowLayer = deps.svg("svg", {class: "xrows", "aria-hidden": "true"});
        deps.body().append(rowLayer);
        deps.wireRows?.(rowLayer);
      }
      return rowLayer;
    }
    function dropRow(rec) {
      if (!rec.row) return;
      rec.row.remove();
      Object.assign(rec, {row: null, src: null, at: null, exp: new Map()});
    }
    // The whole row of a corner, in the coordinates of its node.
    function buildRow(data) {
      const s = deps.svg, {sid, corner, at, sc, marks} = data, exp = new Map();
      const whole = cornerLayout({at, sc, corner, marks, expanded: true});
      const pill = s("path", {class: "xpill", d: roundedPath(cornerShape({layout: whole, corner, sc}).pts, (MARK_R + MARK_PAD) * sc)});
      return {exp, row: s("g", {class: "xcorner xover", dataset: {sid, corner, over: "1"}}, s("g", {class: "xexp"}, pill, ...seatNodes(whole, sid, exp, sc)))};
    }
    // While a corner is open (hovered, pinned or holding a card) its collapsed row is hidden and its whole row is
    // drawn in the layer, where the node is on the screen now. `fresh` draws the row again when the node was
    // drawn again. In place, so a press that unpins redraws nothing ahead of core's handler of the same press.
    function showCorner(id, {fresh = false, also = []} = {}) {
      const rec = corners.get(id), open = Boolean(rec?.over) && cornerOpen(id), pinned = open && st.corner.pinned === id;
      const mark = (n) => { for (const [c, on] of [["open", open], ["pinned", pinned]]) { if (on) n.classList.add(c); else n.classList.remove(c); } };
      for (const g of new Set([rec?.group, ...also])) if (g) mark(g);
      if (!rec) return;
      const node = open && live(rec.group) ? rec.group : null, ctm = node && node.getScreenCTM?.(), data = node && cornerData.get(node);
      if (!ctm || !data) { dropRow(rec); return; }
      if (!rec.row || (fresh && rec.src !== data)) {
        dropRow(rec);
        Object.assign(rec, buildRow(data), {src: data});
      }
      mark(rec.row);
      const layer = rowsOn();
      if (rec.row.parentNode !== layer) layer.append(rec.row);
      const at = `matrix(${[ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f].map((v) => +v.toFixed(4)).join(" ")})`;
      if (rec.at !== at) { rec.at = at; rec.row.setAttribute("transform", at); }
    }
    // After a draw, a scroll or a resize: each open row goes where its node is now.
    function followRows() {
      for (const [id, rec] of corners) if (rec.row || (rec.over && cornerOpen(id))) showCorner(id);
    }

    function seatNodes(layout, sid, into, sc) {
      return [...layout.seats.map((p) => {
        const m = markNode(p.mark, p.cx, p.cy, sc);
        into.set(markId(sid, p.mark.reg.ext, p.mark.reg.key, p.mark.mark.key), m);
        return m;
      }), layout.more && moreNode(layout.more, sc), layout.pin && pinNode(layout.pin, sc)];
    }

    // The node holds each corner's collapsed row (`xcol`), with a hit area under it when the corner overflows. The
    // whole row, drawn in the layer while the corner is open, covers the hit area, so the pointer stays on the
    // corner while the rows swap. A corner that fits has one row and is never open.
    function drawCorners(g, item, face, sc) {
      const s = deps.svg, at = {l: face.x, t: face.y, r: face.x + face.w, b: face.y + face.h, w: face.w}, shown = new Set();
      for (const corner of CORNERS) {
        const marks = cornerMarks(item, corner, sc);
        if (!marks.length) continue;
        const id = cornerId(item.id, corner), col = new Map(), closed = cornerLayout({at, sc, corner, marks, expanded: false}), over = Boolean(closed.more);
        const hit = over && cornerShape({layout: closed, corner, sc}).box;
        const open = over && cornerOpen(id), pinned = over && st.corner.pinned === id;
        const group = s("g", {class: "xcorner" + (open ? " open" : "") + (pinned ? " pinned" : ""),
          dataset: {sid: item.id, corner, ...(over ? {over: "1"} : {})}},
          s("g", {class: "xcol"}, hit && s("rect", {class: "xhit", x: r1(hit.x), y: r1(hit.y), width: r1(hit.w), height: r1(hit.h)}),
            ...seatNodes(closed, item.id, col, sc)));
        const prev = corners.get(id);
        corners.set(id, {group, over, col, row: prev?.row ?? null, src: prev?.src ?? null, exp: prev?.exp ?? new Map()});
        cornerData.set(group, {sid: item.id, corner, at, sc, marks});
        for (const m of marks) markCorner.set(markId(item.id, m.reg.ext, m.reg.key, m.mark.key), id);
        if (over) shown.add(id);
        g.append(group);
      }
      // A hovered or pinned corner that is no longer drawn, or no longer overflows, gets no pointerout, and
      // its pin would keep Esc from the view.
      if (st.corner.hovered?.startsWith(`${item.id}|`) && !shown.has(st.corner.hovered)) st.corner.hovered = null;
      if (st.corner.pinned?.startsWith(`${item.id}|`) && !shown.has(st.corner.pinned)) dropPin();
    }

    const KEEP_OPEN = "The whole row opens when the pointer is on it. Press to keep it open. Esc or a press outside closes it.";
    const KEEP_OPEN_HERE = "Press here to keep the row open. Esc or a press outside closes it.";
    const UNPIN = "Press to let the row close when the pointer leaves. Esc or a press outside also closes it.";

    // The part under a pointer in a corner: a mark (press and card go to its registration) or the "+N" seat.
    function cornerPart(corner, part) {
      const made = cornerParts.get(part), sid = corner.dataset.sid;
      if (!made) return null;
      const pin = pinner(corner), id = cornerKey(corner);
      if (made.pin) {
        return Object.freeze({
          press: () => { if (st.corner.pinned === id) unpinCorner(); else pin(); return true; },
          card: () => (st.corner.pinned === id
            ? [deps.html("b", {text: "Unpin the row"}), deps.html("div", {text: UNPIN})]
            : [deps.html("b", {text: "Keep the row open"}), deps.html("div", {text: KEEP_OPEN_HERE})]),
        });
      }
      if (made.more) {
        return Object.freeze({
          press: pin,
          card: () => [deps.html("b", {text: `+${made.more} more`}), deps.html("div", {text: KEEP_OPEN})],
        });
      }
      const {reg, mark} = made, session = () => seenBy(reg.ext, formOf(sid));
      // Level 143: `ctx.mark(key)` is the element of that mark of this session that the pointer can see on the
      // page, for a layer's anchor: the pressed one while it stays in the row shown, else the page's own.
      const ctx = () => edgeCtx(reg, {id: sid}, 1, {mark: (key) => (key === mark.key && part.isConnected !== false && inShownRow(part) ? part : cornerMark(sid, reg, key))});
      return Object.freeze({
        // A mark with no press action of its own keeps an overflowing row open, as the "+N" seat does.
        press: (ev) => {
          if (!reg.press) return corner.dataset.over ? pin() : false;
          guard(reg.ext, `session.corner ${reg.key} press`, () => reg.press(session(), mark.key, ev, ctx()));
          return true;
        },
        card: () => {
          const v = reg.card ? guard(reg.ext, `session.corner ${reg.key} card`, () => reg.card(session(), mark.key, ctx()))
            : deps.html("div", {text: mark.title});
          const kids = (Array.isArray(v) ? v : [v]).filter((k) => k !== null && k !== undefined && k !== false);
          return kids.length ? kids : null;
        },
      });
    }

    const pinner = (corner) => () => {
      st.corner.pinned = cornerKey(corner);
      showCorner(st.corner.pinned);
      return true;
    };

    // The backing of an overflowing corner's row, which holds no mark: a press on it keeps the row open.
    function cornerBack(corner, target) {
      if (!corner.dataset.over || !(hasClass(target, "xpill") || hasClass(target, "xhit"))) return null;
      // A card, not null: a part with a card keeps the hover preview of the plate from opening over the row.
      return Object.freeze({press: pinner(corner), card: () => [deps.html("b", {text: "Keep the row open"}), deps.html("div", {text: KEEP_OPEN_HERE})]});
    }

    // The pointer on an overflowing corner opens its row over the border and keeps it open until the pointer
    // leaves; off it, the row closes unless it is pinned. A corner that fits never opens.
    function cornerHover(target, on, related) {
      const c = cornerOf(target), id = c?.dataset.over ? cornerKey(c) : null;
      if (on) {
        // A pointerout that never came (the row was redrawn under the pointer) must not hold a row open.
        const stale = st.corner.hovered;
        if (stale && stale !== id) {
          st.corner.hovered = null;
          showCorner(stale);
        }
        if (!id) return;
        st.corner.hovered = id;
        showCorner(id, {also: [c]});
      } else if (id && !(related && sameCorner(related, id))) {
        if (st.corner.hovered === id) st.corner.hovered = null;
        showCorner(id, {also: [c]});
      }
    }
    // The pointer moves between the collapsed row in the node and the whole row over it: one corner.
    const sameCorner = (n, id) => {
      const c = cornerOf(n);
      return Boolean(c) && cornerKey(c) === id;
    };

    function unpinCorner() {
      const id = st.corner.pinned;
      if (!id) return false;
      dropPin();
      showCorner(id);
      return true;
    }

    // measure, then draw. The result says how much the host adds under the drawing (`room`, `strip`).
    function measureSlot(slotId, item, ctx = {}) {
      const slot = st.slots.get(slotId);
      if (!slot) throw new Error(`no slot ${slotId}`);
      // `plain`: only the face, for a view that shows badges, lines and edges in its own way.
      const d = ctx.plain ? {badges: [], lines: []} : decorations(slotId, item), sc = ctx.sc || 1;
      const c = ctxFor(slot.owner, {...ctx, decorations: {badges: d.badges.length, lines: d.lines.length}});
      const m = measureLayer(slotId, slot.layers.length - 1, item, c);
      // What has no anchor goes in the strip, so no badge or line is lost.
      const under = {badges: m.anchors?.badges ? [] : d.badges, lines: m.anchors?.lines ? [] : d.lines};
      const rooms = ctx.plain ? [] : edgeRooms(slotId, item, sc), room = rooms.reduce((a, b) => a + b, 0);
      // A seat of a bottom corner reaches SEAT_OUT below the face, over the strip's first badge or line: the strip starts below it.
      const seated = slotId === SESSION_SLOT && !ctx.plain && CORNERS.slice(2).some((c) => cornerMarks(item, c, sc).length);
      const lead = seated ? Math.max(STRIP_PAD, SEAT_OUT - room / sc) : STRIP_PAD;
      const strip = !(under.badges.length || under.lines.length) ? 0
        : (lead + (under.badges.length ? STRIP_BADGES : 0) + under.lines.length * STRIP_LINE) * sc;
      const side = ctx.plain ? {w: 0, h: 0} : sideRoom(slotId, item, sc), pad = Math.max(0, side.h - (m.h + room + strip));
      return {...m, w: m.w + side.w, h: m.h + room + strip + pad, side: side.w, room: (m.room || 0) + room + strip + pad,
        host: {inner: m, d, under, strip, lead, room, rooms, side: side.w, pad}};
    }

    // `box` is the whole laid box: {x, y, w, h} with the room, then the strip, at its foot.
    function drawSlot(slotId, item, box, ctx = {}) {
      const slot = st.slots.get(slotId);
      const L = ctx.measured?.host ? ctx.measured : measureSlot(slotId, item, ctx);
      const {inner, d, under, strip, lead, room, rooms, side, pad} = L.host, sc = ctx.sc || 1;
      const fh = box.h - room - strip - pad, fw = box.w - side;
      const face = {x: box.x, y: box.y, w: fw, h: fh, cx: box.x + fw / 2, cy: box.y + fh / 2};
      const c = ctxFor(slot.owner, {...ctx, measured: inner, decorations: {badges: d.badges.length, lines: d.lines.length}});
      // From the layer that measured: a layer whose measure failed does not draw either.
      const g = drawLayer(slotId, inner.depth ?? slot.layers.length - 1, item, face, c) || deps.svg("g", {});
      if (inner.anchors?.badges && d.badges.length) {
        g.append(pills(d.badges, face.x + inner.anchors.badges.x, face.y + inner.anchors.badges.y, sc, "right"));
      }
      if (inner.anchors?.lines && d.lines.length) {
        const a = inner.anchors.lines;
        g.append(lineTexts(d.lines, face.x + a.x, face.y + a.y, a.w || face.w, sc));
      }
      if (slotId === SESSION_SLOT && !ctx.plain) {
        drawEdges(g, item, face, rooms, inner, sc, {w: side, b: box.y + box.h});
      }
      if (slotId === SESSION_SLOT && ctx.glow) {
        g.prepend(Glow.bloom(deps.svg, ctx.glow, face, {pad: 5 * sc, blur: 8 * sc, rx: 10 * sc, held: Boolean(ctx.halo)}));
      }
      if (strip) g.append(stripUnder(under, {x: box.x, y: face.y + fh + room, w: fw, h: strip}, sc, lead));
      // After the strip, so the collapsed seats of a bottom corner are not under its badges.
      if (slotId === SESSION_SLOT && !ctx.plain) drawCorners(g, item, face, sc);
      return g;
    }

    // The session node keeps core's interaction contract: the drag group, its key and state class.
    function measureNode(item, ctx) {
      return measureSlot(SESSION_SLOT, item, ctx);
    }
    function drawNode(item, box, ctx) {
      const g = drawSlot(SESSION_SLOT, item, box, ctx);
      if (!g.classList.contains("leafg")) {
        g.classList.add("leafg", "drag", deps.core.nodeClass(item));
        if (ctx.picked) g.classList.add("plate-picked");
        g.dataset.key = item.id;
      }
      return g;
    }

    // ---------------------------------------------------------------- tier 1, drawn in hage's style

    function pills(badges, xEnd, cy, sc, align) {
      const s = deps.svg, g = s("g", {class: "xbadges"});
      const fs = 9.5 * sc, ht = 14 * sc;
      let at = xEnd;
      for (const b of align === "right" ? [...badges].reverse() : badges) {
        const iw = b.icon ? 10 * sc : 0, w = deps.text.width(b.text, `500 ${fs}px`) + 10 * sc + iw;
        const x0 = align === "right" ? at - w : at;
        const pill = s("g", {class: `xbadge tone-${b.tone}` + (b.press ? " xpress" : ""), ...pressAttrs(b, () => pill)},
        s("title", {text: [b.title, `from ${b.ext}`].filter(Boolean).join("\n")}),
        s("rect", {x: x0, y: cy - ht / 2, width: w, height: ht, rx: ht / 2}),
        b.icon ? s("image", {href: b.icon, x: x0 + 4 * sc, y: cy - 4.5 * sc, width: 9 * sc, height: 9 * sc}) : null,
        s("text", {x: x0 + 5 * sc + iw, y: cy + 3.3 * sc, "font-size": fs, text: b.text}));
        g.append(pill);
        at = align === "right" ? x0 - 4 * sc : x0 + w + 4 * sc;
      }
      return g;
    }
    function lineTexts(lines, x, y, w, sc) {
      const s = deps.svg, g = s("g", {class: "xlines"});
      lines.forEach((l, i) => g.append(s("g", {}, s("title", {text: `from ${l.ext}`}),
        s("text", {class: "xline", x, y: y + (9.5 + i * STRIP_LINE) * sc, "font-size": 10 * sc,
          text: deps.text.fit(l.text, w, 10 * sc)}))));
      return g;
    }
    function stripUnder(d, b, sc, lead) {
      const s = deps.svg;
      const g = s("g", {class: "xstrip"},
        s("rect", {class: "xstrip-bg", x: b.x + 6 * sc, y: b.y + sc, width: b.w - 12 * sc, height: b.h - 2 * sc, rx: 6 * sc}));
      let y = b.y + lead * sc;
      if (d.badges.length) {
        g.append(pills(d.badges, b.x + 12 * sc, y + 7 * sc, sc, "left"));
        y += STRIP_BADGES * sc;
      }
      if (d.lines.length) g.append(lineTexts(d.lines, b.x + 14 * sc, y, b.w - 28 * sc, sc));
      return g;
    }

    // A pressable badge is a button: what it sits in (a node, a Ledger row, a panel fact)
    // does not see its press. With `keys` it is also a tab stop that Enter and Space press.
    function pressAttrs(b, el, keys = false) {
      if (!b.press) return {};
      const press = (e) => { e.stopPropagation?.(); b.press(el()); };
      if (!keys) return {role: "button", onclick: press};
      return {role: "button", tabindex: "0", onclick: press, onkeydown: (e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        e.preventDefault?.();
        press(e);
      }};
    }

    // The same badges in the Ledger's state cell, and as one fact in the panel. A kept badge is
    // pressed later, so its press reads the session as it is then.
    function flags(item) {
      return decorations(SESSION_SLOT, item).badges.map((b) => {
        const el = deps.html("span", {
          class: `flag xflag tone-${b.tone}` + (b.press ? " xpress" : ""), title: [b.title, `from ${b.ext}`].filter(Boolean).join("\n"),
          ...pressAttrs(b, () => el, true)},
        b.icon ? deps.html("img", {class: "xicon", src: b.icon, alt: ""}) : null, b.text);
        return el;
      });
    }
    function facts(item) {
      const d = decorations(SESSION_SLOT, item);
      if (!d.badges.length && !d.lines.length) return null;
      return [deps.html("dt", {text: "extensions"}), deps.html("dd", {class: "xfacts"},
        flags(item), d.lines.map((l) => deps.html("div", {class: "xline", title: `from ${l.ext}`, text: l.text})))];
    }

    function headerStatus() {
      const items = [];
      for (const s of st.reg.status) {
        const v = guard(s.ext, `header.status ${s.key}`, () => s.fn());
        if (v && v.text !== undefined && v.text !== null) {
          const item = {ext: s.ext, key: s.key, text: String(v.text), tone: tone(v.tone), icon: ownFile(s.ext, v.icon),
            title: v.title || null};
          // Level 48: with `press` the status is a button.
          if (typeof v.press === "function") item.press = (el) => guard(s.ext, `header.status ${s.key} press`, () => v.press(el));
          items.push(item);
        }
      }
      for (const s of st.ui.status) {
        items.push({...s, tone: tone(s.tone), icon: ownFile(s.ext, s.icon)});
      }
      return items;
    }

    // ---------------------------------------------------------------- notices

    // A problem stays until its owner changes or removes it: it has no timer.
    function notice(text, {tone: t = "info", title = null, keep = false, action = null, actions = null, from = null,
      key = null, kind = "notice", fingerprint = null} = {}) {
      if (key) st.needs = st.needs.filter((n) => n.key !== key);
      const list = actions ?? (action ? [action] : []);
      const n = {id: ++noticeSeq, text, tone: tone(t), title, action: list[0] ?? null, actions: list, from, key, kind,
        fingerprint: fingerprint === null || fingerprint === undefined ? null : String(fingerprint), at: Date.now() / 1000};
      st.needs.push(n);
      if (!keep && kind !== "problem") (deps.later || setTimeout)(() => dismiss(n.id), NOTICE_MS);
      deps.redraw();
      return n;
    }
    // An empty text with a key removes that item: a fixed problem goes away.
    function extNotice(id, text, opts) {
      const kind = opts.kind ?? "notice";
      if (kind === "ask") throw new Error(`notice: ${id} cannot add an ask; only core does`);
      if (kind !== "notice" && kind !== "problem") throw new Error(`notice: no kind ${kind}; the kinds are notice, problem`);
      if (kind === "problem" && !opts.key) throw new Error(`notice: ${id}'s problem needs a key, so a dismissal holds over a reload`);
      const key = opts.key ? `ext:${id}:${opts.key}` : null;
      if ((text === null || text === undefined || text === "") && key) {
        const before = st.needs.length;
        st.needs = st.needs.filter((n) => n.key !== key);
        if (st.needs.length !== before) deps.redraw();
        return;
      }
      // Level 120: `actions` is a list; `action` is the one-button form of older extensions.
      const given = Array.isArray(opts.actions) ? opts.actions : [opts.action];
      const actions = given.filter((a) => a && typeof a.run === "function")
        .map((a) => ({label: String(a.label ?? "Open"), run: () => guard(id, "notice action", () => a.run())}));
      notice(`${id}: ${text}`, {tone: opts.tone, title: opts.title ?? null, keep: Boolean(opts.keep), actions, from: id, key,
        kind, fingerprint: opts.fingerprint ?? null});
    }

    // Needs you: core's asks and problems, then the extensions' problems and notices, in kind
    // order. A problem whose stored fingerprint is its own is hidden until it changes.
    function needs(core, dismissed = {}) {
      const ext = st.needs.map((n) => Needs.need({key: n.key || `notice:${n.id}`, kind: n.kind, subject: n.from ? "extension" : "system",
        text: n.text, since: n.at, action: n.action, actions: n.actions, fingerprint: n.fingerprint, tone: n.tone, title: n.title,
        from: n.from, close: n.kind === "problem" ? null : () => dismiss(n.id)}));
      return needsList([...core, ...ext], dismissed);
    }
    function dismiss(id) {
      const before = st.needs.length;
      st.needs = st.needs.filter((n) => n.id !== id);
      if (st.needs.length !== before) deps.redraw();
    }

    // ---------------------------------------------------------------- lists: columns, sections, views, tabs

    function ledgerColumns() {
      return st.reg.columns.map((c) => ({ext: c.ext, key: c.key, title: String(c.title)}));
    }
    function ledgerCells(item) {
      return st.reg.columns.map((c) => {
        const v = guard(c.ext, `ledger.column ${c.key}`, () => c.cell(seenBy(c.ext, item)));
        return deps.html("td", {class: "xcol", dataset: {ext: c.ext}},
          deps.isElement(v) ? v : v === null || v === undefined || typeof v === "object" ? null : String(v));
      });
    }

    // Rows under a session in a list view (the Ledger). A cell is text, an element, or a list of
    // them; the view places each in its own columns.
    function rowCell(v) {
      if (Array.isArray(v)) return v.map(rowCell).filter((x) => x !== null);
      if (typeof v === "string" || typeof v === "number") return String(v);
      return deps.isElement(v) ? v : null;
    }
    function addRows(id, key, fn) {
      const bucket = recording(id, "session.rows");
      if (typeof fn !== "function") throw new Error(`session.rows ${key}: fn is not a function`);
      bucket.rows.push({ext: id, key, fn});
    }
    function sessionRows(sid) {
      const item = formOf(sid);
      return st.reg.rows.flatMap((r) => {
        const ctx = ctxFor(r.ext, {focus: focusOf(sid), redraw: () => deps.redraw()});
        const got = guard(r.ext, `session.rows ${r.key}`, () => r.fn(seenBy(r.ext, item), ctx), []);
        return (Array.isArray(got) ? got : []).flatMap((row) => {
          if (!row || typeof row !== "object" || row.key === undefined || row.key === null) {
            fault(r.ext, `session.rows ${r.key}`, new Error("a row has no key"));
            return [];
          }
          const press = typeof row.press === "function" ? row.press : null, flags = rowCell(row.flags ?? []);
          return [Object.freeze({ext: r.ext, key: String(row.key), level: Number.isFinite(row.level) ? Math.max(0, row.level) : 0,
            mark: rowCell(row.mark ?? null), kind: rowCell(row.kind ?? null), state: rowCell(row.state ?? null),
            flags: Array.isArray(flags) ? flags : [flags], age: rowCell(row.age ?? null),
            title: rowCell(row.title ?? null), line: rowCell(row.line ?? null), lit: Boolean(row.lit),
            open: typeof row.open === "boolean" ? row.open : null,
            press: press && ((e) => guard(r.ext, `session.rows ${r.key} ${row.key} press`, () => press(e)))})];
        });
      });
    }

    // A mounted element outlives the rebuild that moves it; `update` runs on each draw.
    function mount(kind, def, scope, extra) {
      return mountOf(kind, def, scope, extra).el;
    }
    function mountOf(kind, def, scope, extra) {
      const key = `${kind}:${def.ext}:${def.key}:${scope ?? ""}`;
      let m = st.mounts.get(key);
      const ctx = ctxFor(def.ext, extra);
      if (!m) {
        const el = deps.html("div", {class: `xmount xmount-${kind} ext-${def.ext}`, dataset: {ext: def.ext, key: def.key}});
        const view = guard(def.ext, `${kind} ${def.key} mount`, () => def.mount(el, ctx)) || {};
        m = {el, view, ext: def.ext};
        st.mounts.set(key, m);
      } else if (typeof m.view.update === "function") {
        guard(def.ext, `${kind} ${def.key} update`, () => m.view.update(ctx));
      }
      return m;
    }
    // After a draw: an element no longer in the page is disposed, and the open layer updates.
    function sweep() {
      for (const [key, m] of [...st.mounts]) {
        if (m.el.isConnected) continue;
        st.mounts.delete(key);
        if (typeof m.view.dispose === "function") guard(m.ext, "dispose", () => m.view.dispose());
      }
      forgetFocus();
      settleCorners();
      updateModal();
      updateSide();
      follow();
    }

    const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
    // In the facts list (`activity`) a section is a dt and dd pair; else a section with a heading.
    function panelSections(item, at = "end") {
      const html = deps.html, focus = focusOf(item.id);
      const tab = deps.core.currentPanelTab?.(item.id) || "activity";
      return st.reg.sections.filter((s) => s.at === at)
        .sort((a, b) => a.order - b.order || cmp(a.ext, b.ext) || cmp(a.key, b.key))
        .map((s) => {
          const title = typeof s.title === "function"
            ? guard(s.ext, `panel.section ${s.key} title`, () => s.title(seenBy(s.ext, item), {tab}), "") : s.title;
          const el = mount("section", s, item.id, {session: item, focus, tab});
          const data = {dataset: {ext: s.ext, at, key: s.key, ...(s.toggle && at === "end" ? {toggle: "1"} : {})}};
          return at === "activity"
            ? [html("dt", {class: "xsection-dt", ...data, text: String(title ?? "")}), html("dd", {class: "xsection-dd", ...data}, el)]
            : html("section", {class: "xsection", ...data}, html("h4", {text: String(title ?? "")}), el);
        });
    }

    // The buttons the Conversation tab draws for end sections with `toggle`; `id` is <ext>.<key>.
    function panelToggles(item) {
      return st.reg.sections.filter((s) => s.at === "end" && s.toggle)
        .sort((a, b) => a.order - b.order || cmp(a.ext, b.ext) || cmp(a.key, b.key))
        .map((s) => {
          const n = guard(s.ext, `panel.section ${s.key} toggle.count`, () => s.toggle.count(seenBy(s.ext, item)), 0);
          return {id: `${s.ext}.${s.key}`, label: String(s.toggle.label ?? ""), count: Number.isInteger(n) && n > 0 ? n : 0};
        });
    }

    // The panel tabs shown for a session now, after core's: the owner is still on and `when` says yes.
    const tabKey = (t) => `${t.ext}.${t.key}`;
    const stillOn = (ext) => st.rowsNow.find((r) => r.id === ext)?.status === "loaded";
    function shownPanelTabs(item) {
      return st.reg.panelTabs.filter((t) => stillOn(t.ext)
          && (typeof t.when !== "function" || guard(t.ext, `panel.tab ${t.key} when`, () => Boolean(t.when(seenBy(t.ext, item))), false)))
        .sort((a, b) => a.order - b.order || cmp(a.ext, b.ext) || cmp(a.key, b.key));
    }
    function panelTabHeads(item) {
      return shownPanelTabs(item).map((t) => ({key: tabKey(t), ext: t.ext, title: String((typeof t.title === "function"
        ? guard(t.ext, `panel.tab ${t.key} title`, () => t.title(seenBy(t.ext, item)), t.key) : t.title) ?? "")}));
    }
    // The body of a shown tab, mounted as a section is; null when the tab is not shown.
    function panelTabBody(item, key) {
      const t = shownPanelTabs(item).find((x) => tabKey(x) === key);
      return t ? mount("ptab", t, item.id, {session: item, focus: focusOf(item.id), tab: key}) : null;
    }

    // `task` is the task form; `ctx.sessions()` gives the task's sessions only.
    function taskSections(task, at = "sessions") {
      const html = deps.html;
      const sessions = () => deps.core.sessions().filter((x) => x.taskId === task.id);
      return st.reg.taskSections.filter((s) => s.at === at)
        .sort((a, b) => a.order - b.order || cmp(a.ext, b.ext) || cmp(a.key, b.key))
        .map((s) => {
          const title = typeof s.title === "function"
            ? guard(s.ext, `task.section ${s.key} title`, () => s.title(task), "") : s.title;
          const el = mount("tsection", s, task.id, {task, sessions});
          return html("section", {class: "xsection", dataset: {ext: s.ext, at}}, html("h4", {text: String(title ?? "")}), el);
        });
    }

    // The pills on a task's hub, from its left end at (x, y); null when no extension has one.
    function hubBadges(task, {x, y, sc = 1}) {
      const badges = taskBadges(task);
      return badges.length ? pills(badges, x, y, sc, "left") : null;
    }
    function taskBadges(task) {
      const sessions = () => deps.core.sessions().filter((s) => s.taskId === task.id);
      const badges = [];
      for (const b of st.reg.taskBadges) {
        const v = guard(b.ext, `task.badge ${b.key}`, () => b.fn(task, ctxFor(b.ext, {task, sessions})));
        if (v && v.text !== undefined && v.text !== null) {
          badges.push({ext: b.ext, key: b.key, text: String(v.text), tone: tone(v.tone),
            icon: ownFile(b.ext, v.icon), title: v.title || null, data: v.data ?? null,
            press: b.press && ((el) => {
              const now = deps.core.tasks().find((x) => x.id === task.id);
              return now && guard(b.ext, `task.badge ${b.key} press`, () => b.press(now, el));
            })});
        }
      }
      return badges;
    }

    const viewKey = (v) => `${v.ext}.${v.key}`;
    function views() {
      return [...st.reg.views].sort((a, b) => a.order - b.order || cmp(a.ext, b.ext) || cmp(a.key, b.key))
        .map((v) => [viewKey(v), String(v.title)]);
    }
    // Core draws the shown view by this on each draw; its `escape` gets Escape while no layer is open.
    function view(key) {
      const v = st.reg.views.find((x) => viewKey(x) === key);
      st.shownView = null;
      if (!v) return null;
      const m = mountOf("view", v, null, viewCtx());
      st.shownView = {ext: v.ext, key: v.key, el: m.el, view: m.view};
      return m.el;
    }

    function settingsTabPages() {
      return st.reg.settingsTabs.map((t) => ({key: `exttab:${t.ext}.${t.key}`, name: String(t.title), ext: t.ext,
        draw: () => mount("tab", t, null, {})}));
    }

    // ---------------------------------------------------------------- wires between Constellation nodes

    // The Constellation's wires, which a drag moves; a view's own wires (`ctx.wires`) are not here.
    let drawnWires = [];
    function wires(at, {sc = 1} = {}) {
      const {g, drawn} = drawWires(at, sc);
      drawnWires = drawn;
      return g;
    }

    // `at(id)` is where the Constellation or a view drew a node, `{x, y, w, h}` about its centre, or null.
    function drawWires(at, sc) {
      const g = deps.svg("g", {class: "xwires"}), drawn = [];
      for (const r of st.reg.wires) {
        // An owner switched off draws nothing, though its page half stays until a reload.
        if (!stillOn(r.ext)) continue;
        const got = guard(r.ext, `constellation.wires ${r.key}`, () => r.fn(ctxFor(r.ext)), []);
        for (const w of Array.isArray(got) ? got : []) {
          if (!w || typeof w !== "object" || w.from === w.to) continue;
          // A wire is not moved to an ancestor: with one end not drawn, it is not drawn.
          const a = at(w.from), b = at(w.to);
          if (!a || !b) continue;
          const line = LINES.includes(w.line) ? w.line : "solid";
          const press = typeof w.press === "function" && ((el) => guard(r.ext, `constellation.wires ${r.key} press`,
            () => liveWire(r, w, got)?.(el)));
          const el = deps.svg("g", {class: `xwire tone-${tone(w.tone)} line-${line}` + (press ? " xpress" : ""),
            dataset: {ext: r.ext, key: r.key, from: w.from, to: w.to}, ...pressAttrs({press}, () => el, true)});
          el.append(...wireParts(w, r.ext, a, b, sc));
          g.append(el);
          drawn.push({el, w, ext: r.ext, a, b, sc});
        }
      }
      return {g: drawn.length ? g : null, drawn};
    }

    // A wire's press is the one its extension gives at the press: the wires are got again, and the
    // wire is found by its ends and its place among the wires with the same ends.
    function liveWire(r, w, drawnWires) {
      const same = (x) => x && x.from === w.from && x.to === w.to;
      const nth = drawnWires.filter(same).indexOf(w);
      const now = guard(r.ext, `constellation.wires ${r.key}`, () => r.fn(ctxFor(r.ext)), []);
      return (Array.isArray(now) ? now : []).filter(same)[nth]?.press;
    }

    // While a drag moves nodes, `shift(id)` gives a node's [dx, dy] from where it was drawn, or null.
    function moveWires(shift) {
      for (const d of drawnWires) {
        const by = (box, id) => { const v = shift(id); return v ? {...box, x: box.x + v[0], y: box.y + v[1]} : box; };
        d.el.replaceChildren(...wireParts(d.w, d.ext, by(d.a, d.w.from), by(d.b, d.w.to), d.sc));
      }
    }

    function wireParts(w, ext, a, b, sc) {
      const s = deps.svg, k = WireShape.of(a, b, sc);
      return [s("title", {text: [w.title, `from ${ext}`].filter(Boolean).join("\n")}),
        s("path", {class: "xwire-hit", d: k.d}),
        s("path", {class: "xwire-path", d: k.d}),
        s("path", {class: "xwire-mark", d: k.mark}),
        s("g", {class: "xwire-bead"}, s("circle", {cx: k.mid.x, cy: k.mid.y, r: 7 * sc}),
          Number.isFinite(w.count) ? s("text", {x: k.mid.x, y: k.mid.y + 3.3 * sc, "font-size": 9.5 * sc,
            "text-anchor": "middle", text: String(w.count)}) : null)];
    }

    // ---------------------------------------------------------------- layers: over the page, on body

    function layer(id, def) {
      recording(id, "layer");
      needed(def, "layer", ["key", "kind", "mount"]);
      if (!LAYER_KINDS.includes(def.kind)) throw new Error(`layer ${def.key}: no kind ${def.kind}; the kinds are ${LAYER_KINDS.join(", ")}`);
      if (!BUILT_LAYERS.includes(def.kind)) throw new Error(`layer ${def.key}: kind ${def.kind} is not yet built; only ${BUILT_LAYERS.join(" and ")} are`);
      const mine = {...def, ext: id};
      if (def.kind === "popover") {
        return Object.freeze({
          open: (args, opts) => { serving(); openPopover(mine, args, opts); },
          close: () => { if (st.popover?.def === mine) closePopover(); },
          isOpen: () => st.popover?.def === mine,
        });
      }
      return Object.freeze({
        open: (args, opts) => { serving(); openModal(mine, args, opts); },
        close: () => { if (st.modal?.def === mine) closeModal(); },
        isOpen: () => st.modal?.def === mine,
      });
    }

    // ---------------------------------------------------------------- the side column: right of the page, on body

    // One column at a time, the first in load order. The page leaves `ctx.width(px)` for it.
    function mountSide() {
      const [def, ...others] = st.reg.sides;
      for (const o of others) fault(o.ext, `side ${o.key}`, new Error(`one side column only; ${def.ext} has it`));
      if (!def) return;
      const el = deps.html("div", {class: `xmount xmount-side ext-${def.ext}`, dataset: {ext: def.ext, key: def.key}});
      const node = deps.html("aside", {class: "xside", role: "complementary", dataset: {ext: def.ext, key: def.key}}, el);
      deps.body().append(node);
      const width = (px) => deps.side?.(Math.max(0, Math.round(Number(px) || 0)));
      try {
        st.side = {def, node, view: def.mount(el, sideCtx(def.ext, width)) || {}, width};
      } catch (err) {
        fault(def.ext, `side ${def.key} mount`, err);
        node.remove();
        width(0);
      }
    }

    function updateSide() {
      const m = st.side;
      if (m && typeof m.view.update === "function") {
        guard(m.def.ext, `side ${m.def.key} update`, () => m.view.update(sideCtx(m.def.ext, m.width)));
      }
    }

    // The side column's ctx: `reserved()` is the room core keeps beside it, read live (level 138).
    function sideCtx(id, width) {
      return layerCtx(id, {width, reserved: () => deps.core.sideRoom?.() ?? 0});
    }

    // A layer is over the page, not in one session: its focus is the picked session's.
    function layerCtx(id, extra) {
      const picked = deps.core.picked?.() ?? null;
      return ctxFor(id, {focus: picked ? focusOf(picked) : null, ...extra});
    }

    // One modal at a time: a second open replaces the first, and the focus still goes back to
    // where it was before the first. With `{from}` the panel grows from that element, unless the
    // open replaces a modal or motion is reduced.
    // Level 118: `{stack}` opens over the open modal, which stays mounted and hidden under it; its
    // `onEnd` runs when this one ends, however it ends.
    function openModal(def, args, opts) {
      const from = opts?.from ?? null;
      if (from !== null && typeof from.getBoundingClientRect !== "function") {
        throw new Error(`layer ${def.key}: open needs {from} to be an element of the page`);
      }
      const under = opts?.stack && st.modal ? st.modal : null;
      const animate = from !== null && Boolean(from.isConnected) && !st.modal && Boolean(deps.spring) && !deps.reduced?.();
      let back;
      if (under) back = deps.focused?.() || null;
      else {
        let bottom = st.modal;
        while (bottom?.under) bottom = bottom.under;
        back = bottom ? bottom.back : deps.focused?.() || null;
        while (st.modal) closeModal(false, false);
      }
      const html = deps.html;
      const el = html("div", {class: `xmount xmount-layer ext-${def.ext}`, dataset: {ext: def.ext, key: def.key}});
      const box = html("div", {class: "xlayer-box", role: "dialog", "aria-modal": "true", tabindex: "-1"}, el);
      // A drag that starts in the box and ends on the backdrop (a field that repaints under the
      // pointer) does not close it: the press must start and end on the backdrop.
      let pressedOnBackdrop = false;
      const node = html("div", {class: "xlayer xlayer-modal", dataset: {ext: def.ext, key: def.key},
        onmousedown: (e) => { pressedOnBackdrop = e.target === node; },
        onmouseup: (e) => {
          if (pressedOnBackdrop && e.target === node) closeModal();
          pressedOnBackdrop = false;
        }}, box);
      const extra = {args: args ?? null, close: () => { if (st.modal?.node === node) closeModal(); }};
      let view;
      try {
        view = def.mount(el, layerCtx(def.ext, extra)) || {};
      } catch (err) {
        fault(def.ext, `layer ${def.key} mount`, err);
        return;
      }
      const m = {def, node, box, view, back, extra, from: animate ? from : null, geo: null, spring: null,
        under, onEnd: typeof opts?.onEnd === "function" ? opts.onEnd : null};
      if (under) under.node.style.display = "none";
      st.modal = m;
      deps.body().append(node);
      if (animate) growModal(m);
      (box.querySelector?.("[data-autofocus]") ?? box).focus?.();
      return m;
    }

    // The box goes from `from`'s rectangle to its place, and the scrim fades in, on one spring.
    function growModal(m) {
      m.box.style.transformOrigin = "0 0";
      m.geo = geometry(m.from.getBoundingClientRect(), m.box.getBoundingClientRect());
      m.spring = deps.spring.make(0, (v) => paintModal(m, v));
      deps.spring.set(m.spring, 0);
      deps.spring.to(m.spring, 1, {response: 0.35});
    }
    function geometry(r, b) {
      return {r, b, sx: r.width / (b.width || 1), sy: r.height / (b.height || 1)};
    }
    // `v` is 0 at `from` and 1 in place; past 1 is in place too.
    function paintModal(m, v) {
      const {r, b, sx, sy} = m.geo, p = Math.min(1, Math.max(0, v));
      if (p >= 1) {
        m.box.style.transform = "";
        m.node.style.background = "";
        return;
      }
      const at = (a) => a + (1 - a) * p, f = (x) => +x.toFixed(4);
      m.box.style.transform = `translate(${f((1 - p) * (r.left - b.left))}px, ${f((1 - p) * (r.top - b.top))}px) `
        + `scale(${f(at(sx))}, ${f(at(sy))})`;
      m.node.style.background = `color-mix(in srgb, var(--scrim) ${Math.round(p * 100)}%, transparent)`;
    }

    // With `from` still in the page the panel shrinks back to it, and the modal goes at the end.
    function closeModal(refocus = true, animate = true) {
      const m = st.modal;
      if (!m) return;
      st.modal = m.under ?? null;
      if (m.under) m.under.node.style.display = "";
      if (animate && m.spring && m.from?.isConnected && !deps.reduced?.()) {
        m.node.style.pointerEvents = "none";
        m.geo = {...m.geo, r: m.from.getBoundingClientRect()};
        if (refocus && m.back?.isConnected) m.back.focus?.();
        deps.spring.to(m.spring, 0, {response: 0.35, onRest: () => endModal(m)});
        return;
      }
      if (m.spring) deps.spring.set(m.spring, 0);
      endModal(m);
      if (refocus && m.back?.isConnected) m.back.focus?.();
    }
    function endModal(m) {
      m.node.remove();
      if (typeof m.view.dispose === "function") guard(m.def.ext, `layer ${m.def.key} dispose`, () => m.view.dispose());
      if (m.onEnd) guard(m.def.ext, `layer ${m.def.key} end`, m.onEnd);
    }

    // Level 118: the session a picker gives back, or null when it closes first. The picker is the
    // first sessionPicker registered; core's list draws it when none is.
    function pickSession(id, opts) {
      const picker = st.reg.sessionPickers[0] || {ext: "core", key: "session-list", mount: (el, ctx) => PickRule.mount(el, ctx)};
      return new Promise((resolve) => {
        let settled = false;
        const finish = (session) => { if (!settled) { settled = true; resolve(session); } };
        const args = {title: typeof opts?.title === "string" ? opts.title : null, promptable: PickRule.promptState, done: finish};
        const m = openModal({...picker}, args, {stack: true, onEnd: () => finish(null)});
        if (!m) finish(null);
      });
    }

    // Level 108: a spring a page half drives. Its own calls are guarded; `stop` keeps the value it has.
    function motionSpring(id, onFrame, value) {
      if (typeof onFrame !== "function") throw new Error("motion.spring: onFrame is not a function");
      const sp = deps.spring.make(value, (v) => guard(id, "motion onFrame", () => onFrame(v)));
      return Object.freeze({
        get value() { return sp.value; },
        to: (target, {damping = 1, response = 0.4, velocity, onRest} = {}) => guard(id, "motion to", () => deps.spring.to(sp, target, {
          damping, response, velocity, onRest: typeof onRest === "function" ? () => guard(id, "motion onRest", onRest) : null})),
        set: (v) => guard(id, "motion set", () => deps.spring.set(sp, v)),
        stop: () => guard(id, "motion stop", () => deps.spring.set(sp, sp.value)),
      });
    }

    // Level 108: a toast is not Needs you and is not kept. A new one past the limit removes the oldest.
    function toast(id, {text, kind = "status", undo = null} = {}) {
      const k = TOAST_KINDS.includes(kind) ? kind : "status";
      if (!st.toastStack) {
        st.toastStack = deps.html("div", {class: "xtoasts"});
        deps.body().append(st.toastStack);
      }
      while (st.toasts.length >= TOAST_MAX) st.toasts[0].gone();
      const item = {};
      item.gone = () => {
        st.toasts = st.toasts.filter((t) => t !== item);
        item.el.remove();
      };
      const button = undo ? deps.html("button", {class: "act", type: "button", text: String(undo.label ?? "Undo"),
        onclick: () => { item.gone(); guard(id, "toast undo", () => undo.run()); }}) : null;
      item.el = deps.html("div", {class: `xtoast kind-${k}`, role: k === "error" ? "alert" : "status", dataset: {ext: id, kind: k}},
        deps.html("span", {class: "xtoast-text", text: String(text ?? "")}), button);
      st.toasts.push(item);
      st.toastStack.append(item.el);
      (deps.later || setTimeout)(() => item.gone(), undo || k === "error" ? TOAST_UNDO_MS : TOAST_MS);
    }

    function updateModal() {
      for (const m of [st.modal, st.popover]) {
        if (m && typeof m.view.update === "function") {
          guard(m.def.ext, `layer ${m.def.key} update`, () => m.view.update(layerCtx(m.def.ext, m.extra)));
        }
      }
    }

    // A popover: a box next to its anchor. One at a time, over a modal too. It holds no focus: a
    // press outside it or Esc closes it. With `{anchor}` in the open's second argument (level 25)
    // the anchor is a function: after each draw, scroll and resize the popover goes where the
    // anchor now is, and it closes when there is none. An anchor in `args` (level 16) is placed once.
    function openPopover(def, args, opts) {
      const anchorOf = typeof opts?.anchor === "function" ? opts.anchor : null;
      const anchor = anchorOf ? guard(def.ext, `layer ${def.key} anchor`, anchorOf) : args?.anchor;
      if (anchorOf && !(anchor && anchor.isConnected !== false)) return;
      if (typeof anchor?.getBoundingClientRect !== "function") {
        throw new Error(`popover ${def.key}: open needs {anchor}, an element of the page`);
      }
      if (st.popover?.def === def && sameAnchor(st.popover.anchor, anchor)) return;
      if (st.popover) closePopover();
      const html = deps.html;
      const el = html("div", {class: `xmount xmount-layer ext-${def.ext}`, dataset: {ext: def.ext, key: def.key}});
      const node = html("div", {class: "xlayer xlayer-popover", role: "dialog", dataset: {ext: def.ext, key: def.key}}, el);
      const extra = {args, close: () => { if (st.popover?.node === node) closePopover(); }};
      let view;
      try {
        view = def.mount(el, layerCtx(def.ext, extra)) || {};
      } catch (err) {
        fault(def.ext, `layer ${def.key} mount`, err);
        return;
      }
      st.popover = {def, node, view, extra, anchor, anchorOf};
      const held = cornerOf(anchor);
      if (held?.dataset.over) showCorner(cornerKey(held), {also: [held]});
      deps.body().append(node);
      placeBy(node, anchor.getBoundingClientRect());
      if (deps.spring) {
        const sp = deps.spring.make(0, (v) => {
          node.style.opacity = String(Math.max(0, Math.min(1, v)));
          node.style.transform = v >= 1 ? "" : `scale(${(0.6 + 0.4 * v).toFixed(4)})`;
        });
        st.popover.spring = sp;
        deps.spring.set(sp, 0);
        deps.spring.to(sp, 1, {response: 0.32});
      }
    }

    // After a draw, a scroll or a resize: the followed popover goes to its anchor, or closes.
    function follow() {
      followRows();
      const m = st.popover;
      if (!m?.anchorOf) return;
      const a = guard(m.def.ext, `layer ${m.def.key} anchor`, m.anchorOf);
      if (!a || a.isConnected === false || typeof a.getBoundingClientRect !== "function") { closePopover(); return; }
      m.anchor = a;
      placeBy(m.node, a.getBoundingClientRect());
    }

    // The draw builds an anchor again: one with the same `data-ext`, `data-key` and other
    // `data-*` is the same anchor; one without them is the same only as the same element.
    function sameAnchor(a, b) {
      if (a === b) return true;
      const da = a?.dataset, db = b?.dataset;
      if (!da?.ext || !da?.key || !db) return false;
      const ka = Object.keys(da), kb = Object.keys(db);
      return ka.length === kb.length && ka.every((k) => da[k] === db[k]);
    }

    // Under the anchor, from its left edge; above it, or further left, when the screen ends first.
    // It grows from the anchor's centre.
    function placeBy(node, r) {
      const GAP = 6, EDGE = 8, view = deps.viewport?.() || {w: Infinity, h: Infinity};
      const w = node.offsetWidth || 0, ht = node.offsetHeight || 0;
      let left = r.left, top = r.bottom + GAP;
      if (left + w > view.w - EDGE) left = Math.max(EDGE, view.w - w - EDGE);
      const below = !(top + ht > view.h - EDGE);
      if (!below) top = Math.max(EDGE, r.top - ht - GAP);
      node.style.left = `${left}px`;
      node.style.top = `${top}px`;
      const ox = Math.max(0, Math.min(w || Infinity, r.left + (r.width || 0) / 2 - left));
      node.style.transformOrigin = `${ox}px ${below ? 0 : ht}px`;
    }

    function closePopover() {
      const m = st.popover;
      if (!m) return;
      st.popover = null;
      const held = m.anchor && cornerOf(m.anchor);
      if (held) showCorner(cornerKey(held), {also: [held]});
      if (typeof m.view.dispose === "function") guard(m.def.ext, `layer ${m.def.key} dispose`, () => m.view.dispose());
      if (!m.spring || deps.reduced?.()) { m.node.remove(); return; }
      m.node.style.pointerEvents = "none";
      deps.spring.to(m.spring, 0, {response: 0.26, onRest: () => m.node.remove()});
    }

    // Core calls this for each pointerdown, before its own handlers: a press outside the popover
    // closes it. A press on its anchor leaves it, and the anchor's press then opens nothing new.
    function pressed(e) {
      if (st.corner.pinned) {
        const c = cornerOf(e.target);
        if (!c || cornerKey(c) !== st.corner.pinned) unpinCorner();
      }
      const m = st.popover;
      if (!m || m.node.contains(e.target)) return;
      const anchor = m.anchorOf ? guard(m.def.ext, `layer ${m.def.key} anchor`, m.anchorOf) : m.anchor;
      for (let n = e.target; n; n = n.parentNode) if (sameAnchor(anchor, n)) return;
      closePopover();
      // What drew the anchor may show the list as open.
      deps.redraw();
    }

    // Core calls this for each keydown: a page half's shortcut runs, and the key is kept.
    function shortcutKey(e) {
      const s = st.reg.shortcuts.find((x) => e.key?.toLowerCase() === x.key && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey);
      if (!s) return false;
      e.preventDefault();
      guard(s.ext, "shortcut press", () => s.press());
      return true;
    }

    // Core calls this first for each keydown, before any core handler. Escape goes to the top
    // layer's `escape` (a popover, then a modal), which says whether it cleared something of its
    // own; if not, the layer closes.
    function escape(e) {
      const m = st.popover || st.modal;
      if (e.key !== "Escape") return false;
      if (!m) return escapeCorner(e) || escapeView(e);
      e.stopImmediatePropagation?.();
      e.preventDefault?.();
      const cleared = typeof m.view.escape === "function"
        && guard(m.def.ext, `layer ${m.def.key} escape`, () => m.view.escape(), false);
      if (!cleared) {
        if (m === st.popover) {
          closePopover();
          deps.redraw();
        } else closeModal();
      }
      return true;
    }

    function escapeCorner(e) {
      if (!unpinCorner()) return false;
      e.stopImmediatePropagation?.();
      e.preventDefault?.();
      return true;
    }

    // Level 108: with no layer open, the shown view's `escape` gets the key, if it is still drawn.
    function escapeView(e) {
      const v = st.shownView;
      if (!v?.el.isConnected || typeof v.view.escape !== "function") return false;
      const cleared = guard(v.ext, `view ${v.key} escape`, () => v.view.escape(), false);
      if (!cleared) return false;
      e.stopImmediatePropagation?.();
      e.preventDefault?.();
      return true;
    }

    // ---------------------------------------------------------------- events, watches, the snapshot

    // One call out per watch: events during it ask for one more call after it, not one each.
    // A call per event fills the browser's six connections to hage web, and a Toad open waits.
    async function runWatch(w) {
      if (w.busy) { w.again = true; return; }
      w.busy = true;
      try {
        do {
          w.again = false;
          await fetchWatch(w);
        } while (w.again);
      } finally {
        w.busy = false;
      }
    }

    async function fetchWatch(w) {
      if (!st.exts.has(w.owner)) return;
      const seq = ++w.seq;
      let got;
      try {
        got = await deps.rpc(`ext.${w.owner}.${w.method}`, w.params);
      } catch (err) {
        if (seq === w.seq) fault(w.ext, `watch ${w.owner}.${w.method}`, err);
        return;
      }
      if (seq !== w.seq) return;
      guard(w.ext, `watch ${w.owner}.${w.method}`, () => w.onChange(got));
      marksChanged(w.ext);
      deps.redraw();
    }

    async function refreshUi() {
      const seq = ++st.uiSeq;
      let got;
      try {
        got = await deps.rpc("extensions.ui");
      } catch (err) {
        deps.warn(`extensions.ui: ${message(err)}`);
        return;
      }
      if (seq !== st.uiSeq) return;
      st.ui = got;
      deps.redraw();
    }

    async function refreshRows() {
      try {
        st.rowsNow = (await deps.rpc("extensions.list")).extensions || [];
        st.listed = true;
      } catch { /* the poll reports a dead daemon */ }
      deps.redraw();
    }

    // Each connection starts with `extensions.ready`: every snapshot is fetched again then.
    async function dispatch(ev) {
      const name = ev.event;
      if (name === "extensions.ready") {
        deps.streamReady?.();
        refreshUi();
        st.reg.watches.forEach(runWatch);
        return;
      }
      if (name === "extensions.ui") return refreshUi();
      if (name === "sessions.changed") return deps.sessionsChanged?.(ev.data || {});
      if (name === "extensions.notice") {
        const d = ev.data || {};
        notice(`${d.ext}: ${d.text}`, {tone: d.tone, from: d.ext});
        return;
      }
      if (name === "extensions.changed") {
        const d = ev.data || {};
        if (d.pageChanged && d.startedBy === tabId) return deps.reload();
        // A page half that changed or went off keeps no stream and no layer open.
        if (d.pageChanged) {
          for (const id of st.follows.keys()) stopFollows(id);
          closePopover();
          while (st.modal) closeModal();
        }
        if (d.pageChanged) {
          notice("Extensions changed", {tone: "info", keep: true, key: "extensions.changed",
            title: "A page half changed: reload this page to use the new code.",
            action: {label: "Reload", run: () => deps.reload()}});
        }
        deps.changed?.();
        return refreshRows();
      }
      for (const hd of st.reg.handlers) {
        if (hd.event === name) guard(hd.ext, `on ${name}`, () => hd.fn(ev.data));
      }
      const due = st.reg.watches.filter((w) => w.on.includes(name));
      due.forEach(runWatch);
      if (st.reg.handlers.some((hd) => hd.event === name)) deps.redraw();
    }

    async function connect() {
      if (st.streaming) return;
      st.streaming = true;
      for (;;) {
        let gone = false;
        try {
          await deps.stream((ev) => {
            if (ev.error === "daemon-unreachable") { gone = true; return; }
            if (ev.event) dispatch(ev);
          });
        } catch (err) {
          deps.warn(`extension events: ${message(err)}`);
        }
        // The daemon never restarts by itself: the stream waits for a good poll (`polled`).
        if (gone) break;
        await new Promise((r) => (deps.later || setTimeout)(r, RECONNECT_MS));
      }
      st.streaming = false;
    }

    // After each poll: `hage.on("sessions", fn)` sees the new forms. The page's first poll can end
    // before boot, and a windowed board's next one is 10 minutes later, so boot gives that one again.
    function polled() {
      if (!st.ready) { st.polledEarly = true; return; }
      if (!st.streaming) connect();
      if (!st.reg.sessionsHandlers.length) return;
      const forms = deps.core.sessions();
      for (const hd of st.reg.sessionsHandlers) guard(hd.ext, "on sessions", () => hd.fn(seenBy(hd.ext, forms)));
    }

    // ---------------------------------------------------------------- Settings: the Extensions tab, and per extension

    function settingsValues(values) {
      st.values = values || {};
    }

    async function setOn(id, on) {
      const result = await deps.rpc("extensions.setOn", {id, on, startedBy: tabId});
      await refreshRows();
      return result;
    }

    async function saveSetting(id, key, value) {
      const got = await deps.rpc("settings.set", {extensions: {[id]: {[key]: value}}});
      st.values = got.extensions || st.values;
      deps.redraw();
    }

    // One tab for each loaded extension that declares settings; core draws its rows. An adapter
    // extension's tab is its agent's: `agentRows(agents)` gives core's row keys for them, at its top.
    // A `hidden` setting (its data is not built yet) keeps its value and default, but gets no row.
    function settingTabs(agentRows = () => []) {
      return st.rowsNow.filter((r) => r.status === "loaded")
        .map((r) => ({id: `ext:${r.id}`, name: r.name, says: r.description, agentRows: agentRows(r.agents || []),
          rows: (r.settings || []).filter((d) => !d.hidden).map((d) => ({ext: r.id, decl: d, value: ownSetting(r.id, d.key)}))}))
        .filter((t) => t.rows.length || t.agentRows.length);
    }

    // The agents whose Settings tab is their adapter extension's.
    const agentsWithTabs = () => st.rowsNow.filter((r) => r.status === "loaded").flatMap((r) => r.agents || []);

    return {
      deps, tabId, boot, status, notices: () => [...st.needs], dismiss, notice, needs,
      measureNode, drawNode, measureSlot, drawSlot, flags, facts, headerStatus, agentsWithTabs,
      panelSections, panelToggles, panelTabHeads, panelTabBody, taskSections, hubBadges, wires, moveWires, views, view, settingsTabPages, sweep, polled,
      rows: () => st.rowsNow, loadedIds: () => (st.listed ? st.rowsNow.filter((r) => r.status === "loaded").map((r) => r.id) : null),
      settingsValues, setOn, saveSetting, settingTabs, setting: ownSetting,
      dispatch, connect, escape, shortcut: shortcutKey, pressed, focus: focusOf, edgePart, hover, cornerPointer, follow,
    };
  }

  function needsList(items, dismissed = {}) {
    const shown = items.filter((i) => NEEDS_KINDS.includes(i.kind))
      .map((i) => (i.kind === "ask" ? {...i, dismissible: false} : i))
      .filter((i) => !((i.kind === "problem" || i.kind === "notice") && i.dismissible && Object.hasOwn(dismissed, i.key)
        && dismissed[i.key] === (i.fingerprint ?? "")));
    return NEEDS_KINDS.flatMap((k) => Needs.ofKind(shown, k));
  }

  // Fixed session facts, including the level-56 retained metadata and missing references.
  // `terminal` keeps only the pane and the reopen command: a tty or dialog is core's own line.
  // Level 81: `looseEnd`, the kind of the Assistant's open loose end (the row's `ext.assistant`).
  // Level 83: `looseEnds`, each kind of its open loose ends and Results to review, by tier.
  // Level 91: `startedBy` {extension, label}, the label of the extension that created it.
  function sessionFacts(x) {
    const t = x.terminal, r = t?.resume;
    return {name: x.name || null, drives: Boolean(x.drives), archived: Boolean(x.archived),
      terminal: t ? Object.freeze({pane: t.pane || null, resume: r ? Object.freeze({command: r.command,
        warning: r.warning || null, live: Boolean(r.live)}) : null}) : null,
      description: x.description || null, taskAssignedBy: x.taskAssignedBy || null,
      retained: x.retained ? Object.freeze({...x.retained}) : null,
      missingParent: x.missingParent ? Object.freeze({...x.missingParent}) : null,
      missingTask: x.missingTask ? Object.freeze({...x.missingTask}) : null,
      resumable: Boolean(x.resumable), notResumableReason: x.notResumableReason || null,
      keptOut: !x.taskId && x.taskAssignedBy === "human", standingGrant: Boolean(x.standingGrant),
      subagents: Object.freeze((x.subagents || []).map(subagentFacts)),
      skills: Object.freeze((x.skills || []).map(skillFacts)), turnStartedAt: x.turnStartedAt || null,
      branch: x.branch || null, youWroteAt: x.youWroteAt || null,
      startedBy: x.startedBy ? Object.freeze({extension: x.startedBy.extension, label: x.startedBy.label}) : null,
      looseEnd: x.ext?.assistant?.looseEnd || null, looseEnds: Object.freeze([...(x.ext?.assistant?.looseEnds || [])])};
  }
  // Level 75: the shown model (#579), and `label` for the agent icon's tooltip. Level 79: `name`,
  // the name the agent's catalog gives the shown model, else null (#615).
  function modelFacts(x, label, name = null) {
    const m = Shown.of(x);
    return Object.freeze({model: m.model, effort: m.effort, mark: m.mark, target: Object.freeze({...m.target}), label, name});
  }
  const skillFacts = (u) => Object.freeze({name: u.name || u.short || null, short: u.short || u.name || null, origin: u.origin || "model",
    at: u.at ?? null, turn: u.turn ?? null, subagentId: u.subagentId || null, subagentLabel: u.subagentLabel || null});
  const subagentFacts = (s) => Object.freeze({id: s.id, type: s.type || null, description: s.description || null,
    state: s.state || null, background: Boolean(s.background), parentId: s.parentId || null, lastStep: s.lastStep || null,
    startedAt: s.startedAt || null, endedAt: s.endedAt || null, lastAt: s.lastAt || null});

  // NDJSON lines from a reply until it ends.
  async function lines(reply, onLine) {
    const reader = reply.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const {value, done} = await reader.read();
      if (done) return;
      buf += dec.decode(value, {stream: true});
      let at;
      while ((at = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, at);
        buf = buf.slice(at + 1);
        if (line.trim()) onLine(JSON.parse(line));
      }
    }
  }

  // `session.journal`: each line goes to onLine, the last `{end}` or `{error}` too. No reconnect.
  // `get(url, signal)` is the page's fetch with its token.
  function followJournal(get, params, onLine) {
    const ctl = new AbortController();
    const q = new URLSearchParams();
    if (params.since) q.set("since", String(params.since));
    if (params.lastTurn) q.set("lastTurn", "1");
    (async () => {
      try {
        const reply = await get(`/api/sessions/${encodeURIComponent(params.sessionId || "")}/journal?${q}`, ctl.signal);
        if (!reply.ok || !reply.body) { onLine({error: "http", message: `HTTP ${reply.status}`}); return; }
        let last = null;
        await lines(reply, (line) => { last = line; onLine(line); });
        // A bridge that stops closes the stream with no last line: say so, so the caller can follow again.
        if (!last?.end && !last?.error) onLine({error: "bridge-gone", message: "the stream ended"});
      } catch (error) {
        if (error.name !== "AbortError") onLine({error: "bridge-gone", message: "the stream broke"});
      }
    })();
    return () => ctl.abort();
  }

  return {create, sessionFacts, modelFacts, lines, followJournal, needsList, cornerLayout, cornerShape, CORNERS, NEEDS_KINDS, API_LEVEL, ANCHORS, TASK_ANCHORS, TONES, LAYER_KINDS, SESSION_SLOT, CORE_SETTINGS, PAGE_CORE_EVENTS};
})();


// ---------------------------------------------------------------- the host of this page
// Loaded after the global scripts; fleet.js calls these at fixed points, and boots it before
// its first render.

// The fixed session form: one frozen copy per poll. A field added later raises the API level.
// `name` is the session name (level 20), else null. `line` is the derived display line;
// `lineFrom`: description, subject, title or null (`line` is then the folder); `saidFrom`: ask,
// activity, quote or null. Subject and activity are a model's lines. Card G's slots (level 60):
// `now` {text, from: activity | quote} and `needs` {kind: ask, text} (the open ask), or null. Level 61: `branch` (the git branch the transcript
// records) and `youWroteAt` (when the human last started a turn), each else null. Its title
// (level 62): `ask` {text, from: sessionAsk | request | youWrote}, or null; only `youWrote` is
// not a model's.
// Its + chips (level 64, from session-node's daemon half): `pr` {number, state, draft, ci,
// url} and `files` {count, last}, or null.
// Level 65: `next` {text, from: offer | result | turnEnd | plan | done}, Next by rules, and `trail` {steps:
// [{text, at}], open}, the end lines (a model's) of the last finished turns; each else null.
// Level 66: `waitsOnYou` (GLOSSARY "Waits on you", `NeedsYou.waitsOnYou`), `turnRuns` (a turn
// runs, `NeedsYou.turnRuns`) and `plan` {done, total, current, stale}, else null. The view
// `ctx.node(id, {view})` names the view that draws it.
// Level 67: `waitsOnYou` is an open ask only (the crimson card); `needsYou` {kind: ask | decision |
// approval | error | interrupted | action, tier} (GLOSSARY "Needs you lane", `NeedsYou.laneNeed`),
// else null; `next.from` may be a red loose end's kind; `ctx.node(id, {glow: false})` draws no glow.
// Level 78: `jobs`, the background-jobs row field `running` {count, newest, jobs}, else null.
// The node's job rail and Job glow, and the Assistant's Running tier, read it. `realTurn`: a turn
// runs that hage sees (a session it drives), never a guess from the writes; it hides a Job glow.
// Level 79: `model.name`, the name the agent's catalog gives the shown model, else null (#615).
// Level 87: `archived`, whether the session is archived (a session in the Closed window).
let extFormsFor = null, extFormsCut = null, extFormsCats = null;
let extFormById = new Map();
function extSessionForm(x) {
  const p = nodeProse(x), st = stateOf(x);
  // Card G's Full ≈ text takes the line uncut by Text length and wraps it itself.
  const line = fullText() ? proseText(p.line) : p.lineText;
  return Object.freeze({id: x.sessionId, agent: x.agent, line: line || shortCwd(x.cwd), said: p.saidText || "",
    lineFrom: x.description ? "description" : p.line.inf ? "subject" : p.line.text ? "title" : null,
    saidFrom: !p.said.text ? null : p.said.inf ? "activity" : openAsk(x) ? "ask" : "quote", saidCut: p.quoteCut,
    lineHint: hint(p.line, proseOf(x).title || proseOf(x).firstMessage) || null, saidHint: hint(p.said, proseOf(x).quote) || null,
    state: st.text, mark: st.mark, silent: silent(x), attention: waiting(x) ? "you" : x.attention === "unseen-result" ? "unseen" : null, liveness: x.liveness,
    lastActivityAt: x.lastActivityAt || null, createdAt: x.createdAt || null, taskId: x.taskId || null,
    parentId: x.parentId || null, start: parentOf(x) ? startOf(x) : null, cwd: x.cwd || null,
    waitsOnYou: waiting(x), needsYou: laneNeed(x), turnRuns: NeedsYou.turnRuns(x), plan: cardPlan(x), now: cardNow(x), needs: cardNeeds(x), next: cardNext(x), trail: cardTrail(x), ask: cardAsk(x), ...cardPlus(x),
    jobs: StatusGlow.jobsOf(x), realTurn: StatusGlow.realTurn(x),
    model: ExtHost.modelFacts(x, modelLabel(x), modelName(x)), ...ExtHost.sessionFacts(x)});
}
function extSessions() {
  if (!fleet) return [];
  // Text length and Full ≈ text cut `line`, `said` and `now`, and a catalog names `model`: none waits for the next poll.
  // The minute is in the key: `silent` comes from the clock, not from a read (#733).
  const cut = `${settings.textLength}|${fullText()}|${Math.floor(now() / 60)}`;
  if (extFormsFor !== fleet.list || extFormsCut !== cut || extFormsCats !== Catalogs.version()) {
    extFormsFor = fleet.list;
    extFormsCut = cut;
    extFormsCats = Catalogs.version();
    extFormById = new Map(fleet.list.sessions.map((x) => [x.sessionId, extSessionForm(x)]));
  }
  return [...extFormById.values()];
}
const extForm = (x) => (extSessions(), extFormById.get(x.sessionId) || extSessionForm(x));
const extTaskForm = (t) => Object.freeze({id: t.taskId, name: t.name, description: t.description || null,
  archived: Boolean(t.archived), colour: TaskLines.colour(t.taskId)});
let extRedraw = 0;
const extRow = (id) => fleet?.list.sessions.find((x) => x.sessionId === id);

// On the page socket when it is ready (#839). An HTTP stream gives way to the socket once that is
// ready, so it does not hold one of the browser's connections for the life of the tab.
async function extFollow(onEvent) {
  if (pageSocket?.isReady()) return pageSocket.followEvents(onEvent);
  const ctl = pageSocket && new AbortController();
  const off = pageSocket?.whenReady(() => ctl.abort());
  try {
    const reply = await fetch("/api/events", {headers: {"X-Hage-Token": TOKEN}, signal: ctl?.signal});
    if (!reply.ok || !reply.body) throw new Error(`HTTP ${reply.status}`);
    return await ExtHost.lines(reply, onEvent);
  } catch (error) {
    if (!ctl?.signal.aborted) throw error;
  } finally {
    off?.();
  }
  return pageSocket.isReady() ? pageSocket.followEvents(onEvent) : undefined;
}

// The `hage.core` names that are hage web routes, not daemon methods.
const EXT_ROUTES = {"terminal.focus": "/api/focus", "terminal.open": "/api/open", "terminal.watch": "/api/watch"};
const extCoreCall = (name, params) => (EXT_ROUTES[name] ? post(EXT_ROUTES[name], params) : rpc(name, params));

const extCoreFollow = (name, params, onLine) => (pageSocket?.isReady() ? pageSocket.follow(params, onLine)
  : ExtHost.followJournal((url, signal) => fetch(url, {headers: {"X-Hage-Token": TOKEN}, signal}), params, onLine));

const Ext = typeof document === "undefined" ? null : ExtHost.create({
  rpc: (method, params) => rpc(method, params),
  pageCore: (document.documentElement.dataset.pageCore || "").split(" ").filter(Boolean),
  importModule: (url) => import(url),
  addStyle: (url) => document.head.append(h("link", {rel: "stylesheet", href: url})),
  stream: extFollow,
  sessionsChanged: (d) => onSessionsChanged(d),
  streamReady: () => onStreamReady(),
  // One render per frame, however many events, replies and notices came.
  redraw: () => { extRedraw ||= requestAnimationFrame(() => { extRedraw = 0; render(); }); },
  reload: () => location.reload(),
  // What core offers can follow an extension (Seed follows `handoff`).
  changed: () => refreshAgents().then(() => render()),
  warn: (text) => console.warn(text),
  core: {
    call: extCoreCall,
    follow: extCoreFollow,
    picked: () => ui.picked,
    pick: (id, e) => pick(id, e),
    shown: () => (ui.shown || []).map(extForm),
    session: (sid) => sessionForm(sid),
    pulled: (id) => (ui.pulled.has(id) && extRow(id) ? pulledWhy(extRow(id)) : null),
    halo: (id) => haloStyle(id),
    glow: (id) => glowOf(extRow(id)),
    panelHere: (el) => panelHere(el),
    taskPanelHere: (el, taskId) => taskPanelHere(el, taskId),
    pickedTask: () => (taskView && !TaskPanel.isNew(taskView) ? taskView.taskId : null),
    taskOrder: () => [...ui.taskOrder],
    setTaskOrder: (keys) => keepTaskOrder(keys),
    hold: (on) => holdDraw(on),
    editTask: (taskId, e) => openTask(taskId, e),
    newSession: (taskId, e) => openSpawn({kind: "task", taskId: taskId || ""}, e),
    currentPanelTab: (sid) => currentPanelTab(sid),
    sessions: extSessions,
    herdr: () => Boolean(fleet?.list.herdr),
    tasks: () => (fleet?.list.tasks || []).map(extTaskForm),
    // History entries is the daemon's setting, not the bridge's.
    setting: (key) => (key === "historyCount" ? ui.history?.count ?? 3
      : key === "assistantActing" ? ui.assistantActing === true
      : key === "maxHops" ? ui.maxHops ?? 10
      : key === "agentAccess" ? ui.agentAccess ?? null : settings[key] ?? null),
    open: (id, e, opts) => openPanel(id, e, opts?.tab),
    go: (id, opts) => goTo(id, opts),
    nodeClass: (item) => ({sig: "plate-sig", obs: "plate-obs"}[stateOf(extRow(item.id)).mark] || "plate-unk"),
    agentIcon: (agent) => agentLook(agent),
    agentForm: (agent) => agentForm(agent),
    defaultAgent: () => ui.agents?.defaultAgent ?? null,
    node: (id, opts) => viewNode(id, opts),
    children: () => kidsSetting(),
    sideRoom: () => sideRoom(),
  },
  html: h, svg: s,
  side: (px) => setSide(px),
  spring: Spring,
  reduced: () => Spring.reduced.matches,
  // The row of the subagent an `open` went to scrolls into view, after the panel is drawn.
  reveal: (el) => requestAnimationFrame(() => el.scrollIntoView({block: "center", behavior: Spring.reduced.matches ? "auto" : "smooth"})),
  body: () => document.body,
  wireRows: (svg) => wireNodeParts(svg),
  viewport: () => ({w: innerWidth, h: innerHeight}),
  focused: () => document.activeElement,
  isElement: (v) => v instanceof Element,
  text: {
    width: (text, font) => textWidth(text, `${font} ${SANS}`),
    fit: (text, px, fontPx, em = 0.5) => fit(text, px, fontPx, em),
    wrap: (text, px, font) => wrapLines(text, px, `${font} ${SANS}`),
  },
});

// The header: status from extensions. Their notices and problems are in Needs you.
function extHeader() {
  const status = Ext.headerStatus();
  if (!status.length) return null;
  return keptBox("xhead", "div", {class: "xhead"},
    status.map((st) => h(st.press ? "button" : "span", {class: `xstatus tone-${st.tone}${st.press ? " xpress" : ""}`,
      type: st.press ? "button" : null,
      onclick: st.press ? (e) => {
        e.stopPropagation();
        Ext.headerStatus().find((x) => x.ext === st.ext && x.key === st.key)?.press?.(e.currentTarget);
      } : null,
      title: [st.title, `from ${st.ext}`].filter(Boolean).join("\n")},
    st.icon ? h("img", {class: "xicon", src: st.icon, alt: ""}) : null, st.text)));
}

// Settings → Extensions: the rows of `hage extensions`, with the on/off switch.
const EXT_SOURCE = (r) => (r.source === "local" && r.shadows ? "local, shadows built-in" : r.source);
function extensionsRow() {
  const rows = Ext.rows();
  if (!rows.length) {
    return h("div", {class: "set"}, h("span", {class: "name", text: "None"}), h("span"),
      h("span", {class: "says", text: "No hage extension is found. A local one goes in $HAGE_HOME/extensions/<id>/."}));
  }
  const faults = new Map(Ext.status().map((e) => [e.id, e]));
  return rows.map((r) => {
    const page = faults.get(r.id), on = r.status !== "off";
    const why = [r.reason,
      r.pageFailure ? `page half failed in the browser: ${r.pageFailure.error}` : null,
      page?.page === "failed" ? `page half failed in this page: ${page.error}` : null,
      page?.faults.length ? `${page.faults.length} page fault${page.faults.length === 1 ? "" : "s"}; last: ${page.faults.at(-1)}` : null,
      r.handlerFailures ? `${r.handlerFailures.failures + r.handlerFailures.timeouts} handler failures since the last load; last: ${r.handlerFailures.last}` : null,
    ].filter(Boolean);
    return h("div", {class: "set xext"},
      h("span", {class: "name"}, h("span", {text: r.name || r.id}), h("span", {class: "mono xid", text: ` ${r.id}`})),
      r.status === "shadowed" ? h("span", {class: "xstate", text: "shadowed"}) : h("span", {class: "grp"},
        [[true, "On"], [false, "Off"]].map(([v, label]) => h("button", {
          class: on === v ? "on" : null, text: label, "aria-pressed": String(on === v),
          title: v ? "load it again" : `switch it off: ${r.description || r.id} goes away, with what needs it`,
          onclick: () => extSwitch(r, v)}))),
      h("span", {class: "says"},
        h("span", {class: `xstate st-${r.status}`, text: r.status}),
        r.restartNeeded ? h("span", {class: "xstate st-restart", text: " · restart needed",
          title: "It registers a coding agent: the daemon takes the change at its next start."}) : null,
        ` · ${r.version ? `v${r.version} · ` : ""}${EXT_SOURCE(r)}${r.halves?.length ? ` · ${r.halves.join(" + ")}` : ""}`,
        r.description ? ` · ${r.description}` : "",
        why.map((w) => h("div", {class: "xwhy", text: w}))));
  });
}

async function extSwitch(r, on) {
  if ((r.status !== "off") === on) return;
  try {
    const result = await Ext.setOn(r.id, on);
    const also = (result.skipped || []).filter((x) => x.id !== r.id).map((x) => `${x.id} (${x.reason})`);
    Ext.notice(`${r.id} is ${on ? "on" : "off"}` + (also.length ? `; not loaded: ${also.join(", ")}` : ""),
      {tone: also.length ? "caution" : "ok"});
  } catch (error) {
    Ext.notice(`${r.id} not switched: ${error.message}`, {tone: "caution"});
  }
}

// A row core draws from an extension's declaration: choice, number, switch or text.
function extSettingRow(tab, r) {
  const {decl, value, ext} = r;
  const save = (v) => Ext.saveSetting(ext, decl.key, v).catch((error) => Ext.notice(`${decl.label} not saved: ${error.message}`, {tone: "caution"}));
  const id = `set-ext-${ext}-${decl.key}`;
  if (decl.kind === "text") {
    return h("div", {class: "set"},
      h("label", {class: "name", for: id, text: decl.label}),
      h("span", {class: "grp"}, h("input", {id, class: "txt", type: "text", spellcheck: "false", value,
        placeholder: decl.placeholder ? `empty = ${decl.placeholder}` : null,
        onchange: (e) => save(e.target.value.trim())})),
      h("span", {class: "says", text: decl.says}));
  }
  if (decl.kind === "number") {
    return h("div", {class: "set"},
      h("label", {class: "name", for: id, text: decl.label}),
      h("span", {class: "grp"}, h("input", {id, class: "num", type: "number", min: decl.min, max: decl.max, step: decl.step, value: String(value),
        onchange: (e) => save(Number(e.target.value))})),
      h("span", {class: "says", text: decl.unit ? `${decl.says} (${decl.unit}, ${decl.min} to ${decl.max}${decl.step ? `, in steps of ${decl.step}` : ""})` : decl.says}));
  }
  const options = decl.kind === "switch" ? [[true, "On", decl.says], [false, "Off", decl.says]] : decl.options;
  const chosen = options.find(([o]) => o === value);
  return h("div", {class: "set"},
    h("span", {class: "name", text: decl.label}),
    h("span", {class: "grp"}, options.map(([o, name, says]) => h("button", {
      class: o === value ? "on" : null, text: name, title: says, "aria-pressed": String(o === value), onclick: () => save(o)}))),
    h("span", {class: "says", text: decl.kind === "switch" ? decl.says : chosen ? chosen[2] : decl.says}));
}

// What Settings adds for extensions: the Extensions tab, one tab per extension that declares
// settings or registers an agent, and each settings tab an extension mounts. [groups, row key → draw].
// `core` holds core's rows: an agent's asks and deadline go at the top of its extension's tab.

function extSettings(core = new Map()) {
  const groups = [{id: "extensions", name: "Extensions", says: "hage extensions: what loaded, and the switch for each. A switch reloads every extension; one that registers a coding agent changes at the next daemon start.",
    rows: [{key: "ext:list", label: null}]}];
  const draw = new Map([["ext:list", () => extensionsRow()]]);
  const agentRows = (agents) => agents.flatMap((a) => [`asks:${a}`, `deadline:${a}`]).filter((key) => core.has(key));
  for (const tab of Ext.settingTabs(agentRows)) {
    groups.push({id: tab.id, name: tab.name, says: tab.says, rows: [
      ...tab.agentRows.map((key) => ({key, label: key.startsWith("asks:") ? "Tools" : "Deadline"})),
      ...tab.rows.map((r) => ({key: `ext:${r.ext}:${r.decl.key}`, label: null}))]});
    for (const r of tab.rows) draw.set(`ext:${r.ext}:${r.decl.key}`, () => extSettingRow(tab, r));
  }
  for (const tab of Ext.settingsTabPages()) {
    groups.push({id: tab.key, name: tab.name, says: `From the extension ${tab.ext}.`, rows: [{key: tab.key, label: null}]});
    draw.set(tab.key, () => h("div", {class: "xtab"}, tab.draw()));
  }
  return [groups, draw];
}

if (typeof module !== "undefined") module.exports = ExtHost;
