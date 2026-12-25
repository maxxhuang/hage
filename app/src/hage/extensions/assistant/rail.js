// The Rail: the queue in a column at the right edge of hage web.
// Rows by tier; an item opens in its row; the chat at the bottom. The column resizes from its
// left edge, collapses to a 52 px strip (`\`), and keeps its width in the browser's storage.
//
// Rows are keyed: a row is built again only when what it shows changed, so a click that spans a
// redraw still lands, and a box keeps its caret.
//
// `parts` adds to it: `actions` (buttons under an item, in order: each
// `{key, draw(item, api) → element | null}`), `header` (elements in the header, each
// `(api) → element`), and `folds` (sections under the queue, each `(api) → element | null`).

import {
  WIDTH, KIND_NAMES, kindCount, tiers, iconKind, isUnseen, whatOf, stripGroups, clampWidth, dragged, age, rowSig, runningRows, jobRows, notQueued, jobWhat, jobTitle, ran, fullSessionTitle,
} from "./rail-model.js";
import {icons} from "./icons.js";
import {cardParts, chatWho, escapeBlurs} from "./card.js";

const STORE_W = "assistant.railWidth";
const STORE_SHUT = "assistant.railCollapsed";
const STORE_CHAT = "assistant.chatOpen";

export function mountRail(el, ctx, hage, store, parts) {
  const h = ctx.html;
  const s = ctx.svg;
  const {icon, defs} = icons(s);
  const mark = (kind, size = 18, title = null) => h("span", {class: "ai-mark", "aria-hidden": title ? null : "true"}, icon(kind, size, title));
  const reduced = () => Boolean(globalMatch("(prefers-reduced-motion: reduce)"));
  const viewport = () => el.ownerDocument?.defaultView?.innerWidth || 1440;
  const reserved = () => ctx.reserved();
  // The width the person asked for; the open width is that, kept inside the window and the room.
  let asked = Number(read(STORE_W)) || WIDTH.default;
  let give = ctx.width;
  let room = reserved();

  const ui = {
    open: null,
    drafts: store.drafts || new Map(),
    shut: read(STORE_SHUT) === "1",
    chatOpen: read(STORE_CHAT) === "1",
    width: WIDTH.default,
    shown: 0,
    known: null,
    pulse: 0,
    drawn: -1,
    sending: false,
    // Job rows come from the session forms, not the store: a change of them draws again.
    jobs: [],
    jobsSig: "[]",
  };
  const rows = new Map();
  // Running rows: id -> {el, at}, the run time that the tick writes again each second.
  const ranEls = new Map();
  // The tick runs only while a Running row shows, so a Rail with none holds no timer.
  let tick = null;
  function ticking() {
    if (ranEls.size && tick === null) {
      tick = setInterval(() => {
        const now = Date.now() / 1000;
        for (const r of ranEls.values()) r.el.textContent = ran(r.at, now);
      }, 1000);
    } else if (!ranEls.size && tick !== null) {
      clearInterval(tick);
      tick = null;
    }
  }

  const queueEl = h("div", {class: "ai-queue"});
  const chatLog = h("div", {class: "ai-chatlog", role: "log", "aria-live": "polite"});
  const countEl = h("span", {class: "ai-count"});
  const headParts = h("span", {class: "ai-headparts"});
  const headerEl = h("header", {class: "ai-head"}, mark("assistant", 22), h("h2", {text: "Assistant"}), countEl, headParts);
  const chatIn = h("input", {class: "ai-chatin", placeholder: "Ask the Assistant: what waits? why?",
    "aria-label": "a message to the Assistant", onkeydown: escapeBlurs});
  const chatForm = h("form", {class: "ai-chatform", onsubmit: (e) => { e.preventDefault(); sendChat(); }},
    chatIn, h("button", {class: "act", type: "submit", text: "Ask"}));
  const chatHead = h("button", {class: "ai-chathead", type: "button", "aria-expanded": String(ui.chatOpen),
    onclick: () => setChatOpen(!ui.chatOpen)}, h("span", {class: "ai-chatchev", "aria-hidden": "true"}), "Chat");
  const chatEl = h("div", {class: ui.chatOpen ? "ai-chat open" : "ai-chat"}, chatHead, h("div", {class: "ai-chatbody"}, chatLog, chatForm));
  const inner = h("div", {class: "ai-in"}, headerEl, queueEl, chatEl);
  const stripEl = h("div", {class: "ai-strip"});
  const toggle = h("button", {class: "ai-toggle", type: "button", onclick: () => setShut(!ui.shut)},
    s("svg", {viewBox: "0 0 20 20", width: 18, height: 18, "aria-hidden": "true"},
      s("rect", {x: 2.5, y: 3.5, width: 15, height: 13, rx: 3, fill: "none", stroke: "currentColor", "stroke-width": 1.5}),
      s("path", {d: "M12.5 3.8v12.4", stroke: "currentColor", "stroke-width": 1.5}),
      s("path", {class: "ai-chev", d: "M6.2 8l2 2-2 2", fill: "none", stroke: "currentColor", "stroke-width": 1.5,
        "stroke-linecap": "round", "stroke-linejoin": "round"})));
  const grip = h("div", {class: "ai-grip", role: "separator", tabindex: "0", "aria-orientation": "vertical",
    "aria-label": "resize the Assistant column", "aria-valuemin": String(WIDTH.strip),
    title: "drag to resize; drag past the edge to hide · double-click: default width · ← → with the keyboard"}, h("i", {}));
  const root = h("div", {class: "ai-rail"}, defs(), grip, toggle, inner, stripEl);
  el.append(root);

  const sp = {x: 0, v: 0, run: 0};
  function show(px) {
    ui.shown = px;
    root.style.setProperty("--ai-full", `${ui.width}px`);
    give(Math.round(px));
  }
  // One critically damped spring (response 0.38 s) from the width on screen, so a toggle in
  // mid-flight turns back without a jump.
  function animate(target) {
    const run = ++sp.run;
    if (reduced() || !globalFrame) { show(target); return; }
    sp.x = ui.shown;
    sp.v = 0;
    const w = (2 * Math.PI) / 0.38;
    let last = 0;
    const frame = (t) => {
      if (run !== sp.run) return;
      const dt = last ? Math.min(0.05, (t - last) / 1000) : 0;
      last = t;
      for (let k = 0, n = Math.max(1, Math.ceil(dt * 480)); k < n; k++) {
        sp.v += (-w * w * (sp.x - target) - 2 * w * sp.v) * (dt / n);
        sp.x += sp.v * (dt / n);
      }
      if (Math.abs(sp.x - target) < 0.5 && Math.abs(sp.v) < 4) { show(target); return; }
      show(sp.x);
      globalFrame(frame);
    };
    globalFrame(frame);
  }
  function setShut(shut, then = null) {
    ui.shut = shut;
    write(STORE_SHUT, shut ? "1" : "0");
    root.classList.toggle("shut", shut);
    toggle.title = shut ? "Show the Assistant (\\)" : "Hide the Assistant (\\)";
    toggle.setAttribute("aria-label", shut ? "show the Assistant" : "hide the Assistant");
    toggle.setAttribute("aria-expanded", String(!shut));
    grip.setAttribute("aria-valuenow", String(shut ? WIDTH.strip : ui.width));
    drawStrip();
    animate(shut ? WIDTH.strip : ui.width);
    if (then) then();
  }
  function fit() {
    ui.width = clampWidth(asked, viewport(), reserved());
    grip.setAttribute("aria-valuenow", String(ui.shut ? WIDTH.strip : ui.width));
    grip.setAttribute("aria-valuemax", String(clampWidth(Infinity, viewport(), reserved())));
    if (!ui.shut) { sp.run++; show(ui.width); }
  }
  // A release, a key or a double-click asks for a width; the window and the room only change what shows.
  function ask(w) {
    asked = clampWidth(w, viewport(), reserved());
    write(STORE_W, String(asked));
    fit();
  }

  let grab = null;
  grip.addEventListener("pointerdown", (e) => {
    try { grip.setPointerCapture(e.pointerId); } catch { /* a pointer the browser no longer tracks */ }
    sp.run++;
    grab = {dx: viewport() - ui.shown - e.clientX, from: ui.shown, raw: ui.shown, moved: false, shut: ui.shut, startW: ui.width};
    grip.classList.add("drag");
  });
  grip.addEventListener("pointermove", (e) => {
    if (!grab) return;
    const raw = viewport() - e.clientX - grab.dx;
    grab.raw = raw;
    if (!grab.moved) {
      if (Math.abs(raw - grab.from) < 6) return;
      grab.moved = true;
      if (ui.shut) { ui.shut = false; root.classList.remove("shut"); drawStrip(); }
    }
    const d = dragged(raw, viewport(), reserved());
    if (raw >= WIDTH.min) ui.width = d.shown;
    show(d.shown);
  });
  const drop = () => {
    if (!grab) return;
    const {raw, moved, shut, startW} = grab;
    grab = null;
    grip.classList.remove("drag");
    if (!moved) return;
    if (dragged(raw, viewport(), reserved()).collapse || (shut && raw < WIDTH.strip + 60)) {
      ui.width = startW;
      setShut(true);
      return;
    }
    ask(Math.max(raw, WIDTH.min));
    ui.shut = false;
    write(STORE_SHUT, "0");
    animate(ui.width);
  };
  grip.addEventListener("pointerup", drop);
  grip.addEventListener("pointercancel", drop);
  grip.addEventListener("dblclick", () => { ask(WIDTH.default); if (ui.shut) setShut(false); });
  grip.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    if (ui.shut) { if (e.key === "ArrowLeft" || e.key === "Home") setShut(false); return; }
    if (e.key === "End" || (e.key === "ArrowRight" && ui.width <= WIDTH.min)) { setShut(true); return; }
    ask(ui.width + {ArrowLeft: WIDTH.step, ArrowRight: -WIDTH.step, Home: Infinity}[e.key]);
  });

  const onKey = (e) => {
    if (e.key !== "\\" || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target?.closest?.("input, textarea, select, [contenteditable]")) return;
    e.preventDefault();
    setShut(!ui.shut);
  };
  const onResize = () => fit();
  // A card's loose-end kind tag (`data-assistant-open`: its session id) opens that session's top
  // loose end here, in place of picking the card.
  const onTag = (e) => {
    const sid = e.target?.closest?.("[data-assistant-open]")?.dataset.assistantOpen;
    const item = sid && store.items.find((i) => i.sessionId === sid && i.kind !== "ask" && i.kind !== "result");
    if (!item) return;
    e.stopPropagation();
    e.preventDefault();
    openKind({items: [item]});
  };
  el.ownerDocument?.addEventListener?.("click", onTag, true);
  el.ownerDocument?.addEventListener?.("keydown", onKey);
  el.ownerDocument?.defaultView?.addEventListener?.("resize", onResize);

  const api = {
    hage, ctx, html: h, icon, mark,
    draft: (item) => (ui.drafts.has(item.id) ? ui.drafts.get(item.id) : item.draft || ""),
    setDraft: (item, text) => ui.drafts.set(item.id, text),
    go: (item, from) => hage.panel.go(item.sessionId, {tab: "conversation", from}),
    dismiss: (item) => hage.call("dismiss", {id: item.id}).then(() => ui.drafts.delete(item.id))
      .catch((err) => hage.notice(`not dismissed: ${err.message || err}`)),
    redraw: () => draw(true),
  };
  const {body} = cardParts({html: h, icon, api, actions: parts.actions, guard});

  const titleOf = (sid) => fullSessionTitle(ctx.session(sid), sid);

  const agentIcon = (agent) => {
    const a = ctx.agentIcon(agent);
    const img = h("img", {class: "ai-agent", src: a.href, alt: agent, title: agent});
    img.addEventListener?.("error", () => img.replaceWith(h("span", {class: "ai-agent glyph-disc", style: `background:${a.color}`,
      text: a.glyph})), {once: true});
    return img;
  };

  function runningRow(item) {
    const open = ui.open === item.id;
    const when = h("span", {class: "ai-age ai-ran", title: "how long the turn has run", text: ran(item.at, Date.now() / 1000)});
    ranEls.set(item.id, {el: when, at: item.at});
    const li = h("li", {class: ["ai-row", "k-running", open ? "open" : ""].filter(Boolean).join(" "), dataset: {id: item.id}});
    li.append(h("button", {class: "ai-rowh", type: "button", "aria-expanded": String(open), onclick: () => openRow(item, !open)},
      mark("running", 18),
      h("span", {class: "ai-who", text: titleOf(item.sessionId)}),
      h("span", {class: "ai-what", text: "a turn runs"}),
      when,
      agentIcon(item.agent)));
    if (open) {
      const go = parts.actions.find((a) => a.key === "open");
      li.append(h("div", {class: "ai-body"},
        h("div", {class: "ai-note", text: "A turn runs. The row leaves when the turn ends; what the turn leaves for you then comes in its tier."}),
        h("div", {class: "ai-acts"}, go ? guard(() => go.draw(item, api)) : null)));
    }
    return li;
  }

  function jobRow(item) {
    const open = ui.open === item.id;
    const when = h("span", {class: "ai-age ai-ran", title: "how long the job has run", text: item.at === null ? "" : ran(item.at, Date.now() / 1000)});
    if (item.at !== null) ranEls.set(item.id, {el: when, at: item.at});
    const li = h("li", {class: ["ai-row", "k-job", open ? "open" : ""].filter(Boolean).join(" "), dataset: {id: item.id}});
    li.append(h("button", {class: "ai-rowh", type: "button", "aria-expanded": String(open), title: jobTitle(item),
      onclick: () => openRow(item, !open)},
      mark("job", 18),
      h("span", {class: "ai-who", text: titleOf(item.sessionId)}),
      h("span", {class: "ai-what", text: jobWhat(item)}),
      when,
      agentIcon(item.agent)));
    if (open) {
      const go = parts.actions.find((a) => a.key === "open");
      li.append(h("div", {class: "ai-body"},
        h("div", {class: "ai-note", text: "A background job runs while the turn is idle. The row leaves when the job ends; the session's panel lists its jobs."}),
        h("div", {class: "ai-acts"}, go ? guard(() => go.draw(item, api)) : null)));
    }
    return li;
  }

  function row(item) {
    if (item.kind === "running") return runningRow(item);
    if (item.kind === "job") return jobRow(item);
    const open = ui.open === item.id, seen = !isUnseen(item) && item.kind !== "ask";
    const li = h("li", {class: ["ai-row", `k-${item.kind}`, seen ? "seen" : "", open ? "open" : "", item.kind === "ask" ? "is-ask" : ""]
      .filter(Boolean).join(" "), dataset: {id: item.id}});
    li.append(h("button", {class: "ai-rowh", type: "button", "aria-expanded": String(open), onclick: () => openRow(item, !open)},
      mark(iconKind(item), 18),
      h("span", {class: "ai-who", text: titleOf(item.sessionId)}),
      h("span", {class: "ai-what", text: whatOf(item)}),
      h("span", {class: "ai-age", text: age(item.at, Date.now() / 1000)}),
      item.kind === "ask" ? null : seen ? h("span", {class: "ai-seen", text: "seen"}) : h("span", {class: "ai-unseen", title: "not seen yet"})));
    if (open) li.append(body(item));
    return li;
  }

  // Expanding an item brings its session's node to the centre of the view (#628), so the view
  // follows the queue as you read down it; Open session is the heavier act that opens the panel.
  function openRow(item, open) {
    ui.open = open ? item.id : null;
    if (open && item.kind !== "ask" && !notQueued(item) && isUnseen(item)) {
      hage.call("seen", {id: item.id}).catch(() => {});
    }
    if (open) hage.panel.go(item.sessionId, {panel: false}).catch(() => {});
    draw(true);
  }

  // Keyed: a row is built again only when its signature changed; the list is put in place
  // only when its order changed.
  function placeRows(list, items) {
    const want = items.map((item) => {
      const sig = rowSig(item, ui.open === item.id) + titleOf(item.sessionId);
      const had = rows.get(item.id);
      if (had && had.sig === sig) return had.li;
      const li = row(item);
      if (had) had.li.replaceWith?.(li);
      rows.set(item.id, {sig, li});
      return li;
    });
    const now = [...(list.children || list.kids || [])];
    if (now.length !== want.length || now.some((n, k) => n !== want[k])) list.replaceChildren(...want);
  }

  const tierLists = new Map();
  function drawQueue() {
    const items = store.items;
    const all = [...items, ...runningRows(store.running || []), ...ui.jobs];
    const ids = new Set(all.map((i) => i.id));
    for (const id of [...rows.keys()]) if (!ids.has(id)) rows.delete(id);
    for (const id of [...ranEls.keys()]) if (!ids.has(id)) ranEls.delete(id);
    if (ui.open && !ids.has(ui.open)) ui.open = null;
    const unseen = items.filter((i) => i.kind !== "ask" && isUnseen(i)).length;
    countEl.textContent = items.length ? `${items.length} in the queue · ${unseen} unseen` : "nothing waits";
    const sections = tiers(all).map((t) => {
      let sec = tierLists.get(t.tier);
      if (!sec) {
        const n = h("b", {});
        const ul = h("ul", {});
        sec = {n, ul, el: h("section", {class: `ai-tier k-${t.kind}`}, h("h3", {}, t.title, n), ul)};
        tierLists.set(t.tier, sec);
      }
      sec.n.textContent = String(t.items.length);
      placeRows(sec.ul, t.items);
      return sec.el;
    });
    ticking();
    const folds = parts.folds.map((f) => guard(() => f(api))).filter(Boolean);
    const want = [...(items.length ? [] : [emptyNote()]), ...sections, ...folds];
    const now = [...(queueEl.children || queueEl.kids || [])];
    if (now.length !== want.length || now.some((n, k) => n !== want[k])) queueEl.replaceChildren(...want);
  }
  let empty = null;
  const emptyNote = () => (empty ||= h("div", {class: "ai-empty"}, mark("assistant", 28),
    h("p", {text: "Nothing waits on you."}),
    h("p", {class: "ai-note", text: "Asks, and what a turn leaves for you, show here as they come."})));

  function drawStrip() {
    if (!ui.shut) { stripEl.replaceChildren(); return; }
    const items = store.items;
    const unseen = items.filter((i) => i.kind !== "ask" && isUnseen(i)).length;
    const pulsing = Date.now() - ui.pulse < 1400;
    stripEl.replaceChildren(
      h("button", {class: "ai-strip-ai", type: "button", title: "Show the Assistant (\\)", "aria-label": "show the Assistant",
        onclick: () => setShut(false)}, mark("assistant", 28)),
      h("div", {class: `ai-strip-n${pulsing ? " pulse" : ""}`, title: `${items.length} in the queue · ${unseen} unseen`,
        text: String(items.length)}),
      h("div", {class: "ai-strip-kinds"}, stripGroups(items).slice(0, 7).map((g) => h("button", {
        class: `ai-strip-k k-${g.kind}${g.unseen || g.kind === "ask" ? "" : " seen"}`, type: "button",
        title: `${kindCount(g.items.length, g.kind)}${g.unseen ? ` · ${g.unseen} unseen` : ""}: open`,
        onclick: () => openKind(g)},
      mark(g.icon, 28), h("b", {class: "ai-strip-c", text: String(g.items.length)}),
      g.unseen ? h("i", {class: "ai-strip-dot"}) : null))));
  }

  function openKind(g) {
    const item = g.items.find(isUnseen) || g.items[0];
    setShut(false, () => {
      openRow(item, true);
      globalFrame?.(() => rows.get(item.id)?.li.scrollIntoView?.({block: "center", behavior: reduced() ? "auto" : "smooth"}));
    });
  }

  function setChatOpen(open) {
    ui.chatOpen = open;
    write(STORE_CHAT, open ? "1" : "0");
    chatEl.classList.toggle("open", open);
    chatHead.setAttribute("aria-expanded", String(open));
    if (open) {
      chatLog.scrollTop = chatLog.scrollHeight;
      chatIn.focus?.();
    }
  }

  function drawChat() {
    const lines = store.lines;
    const waiting = lines.length && lines.at(-1).from === "you";
    chatLog.replaceChildren(...lines.slice(-30).map((m) => h("div", {class: `ai-msg am-${m.from}`},
      m.from === "assistant" ? mark("assistant", 15) : null, chatWho(h, m), h("span", {text: m.text}))));
    if (waiting) chatLog.append(h("div", {class: "ai-msg am-wait", text: "the Assistant reads…"}));
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function sendChat() {
    const text = chatIn.value.trim();
    if (!text || ui.sending) return;
    ui.sending = true;
    hage.call("chat", {text}).then(() => { chatIn.value = ""; })
      .catch((err) => hage.notice(`not sent to the Assistant: ${err.message || err}`))
      .finally(() => { ui.sending = false; });
  }

  function draw(force = false) {
    const jobs = jobRows(ctx.sessions() || []);
    const jobsSig = JSON.stringify(jobs);
    if (jobsSig !== ui.jobsSig) {
      ui.jobs = jobs;
      ui.jobsSig = jobsSig;
      force = true;
    }
    if (!force && ui.drawn === store.version) return;
    const fresh = ui.known && store.items.some((i) => !ui.known.has(i.id));
    ui.known = new Set(store.items.map((i) => i.id));
    if (fresh && ui.shut) ui.pulse = Date.now();
    if (ui.drawn !== store.version || force) {
      drawQueue();
      drawChat();
      drawStrip();
    }
    ui.drawn = store.version;
  }

  function drawHeader() {
    headParts.replaceChildren(...parts.header.map((p) => guard(() => p(api))).filter(Boolean));
  }

  function guard(fn) {
    try { return fn(); } catch (err) { console.warn("assistant rail:", err); return null; }
  }

  root.classList.toggle("shut", ui.shut);
  fit();
  drawHeader();
  setShut(ui.shut);
  draw(true);
  return {
    // The host runs this after each draw: a layout switch changes the room, and the rail takes it at once.
    update: (c) => {
      give = c.width || give;
      if (reserved() !== room) { room = reserved(); fit(); }
      draw();
    },
    dispose: () => {
      if (tick !== null) clearInterval(tick);
      el.ownerDocument?.removeEventListener?.("keydown", onKey);
      el.ownerDocument?.removeEventListener?.("click", onTag, true);
      el.ownerDocument?.defaultView?.removeEventListener?.("resize", onResize);
    },
  };
}

const globalFrame = typeof requestAnimationFrame === "function" ? requestAnimationFrame : null;
function globalMatch(q) {
  return typeof matchMedia === "function" && matchMedia(q).matches;
}
function read(key) {
  try { return typeof localStorage === "undefined" ? null : localStorage.getItem(key); } catch { return null; }
}
function write(key, value) {
  try { if (typeof localStorage !== "undefined") localStorage.setItem(key, value); } catch { /* storage off */ }
}
