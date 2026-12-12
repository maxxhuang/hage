// The Palette, the sheets over it, and the session panel's actions, drawn from the controller.

import {ACTION_LABEL, ACTION_TIP, LINE_STEP, PLACES, PLACE_LABEL, actionsFor, ago, badgesOf, cardOf, diskLine, effortChoices, factRows,
  filterChips, filtersPlacement, folder, hitKey, sinceDays, taskList, indexingLine, kindTabs, labelRows, marks, meaningLine, modelChoices, pickable, pickerView,
  fileName, matchTag, pagerOf, parse, resumeLead, runs, sectionRows, sections, SORTS, tick, titleOf} from "./rows.js";

const FILTER_SINCE = [[null, "Any"], ["today", "Today"], ["7d", "7 d"], ["30d", "30 d"], ["90d", "90 d"]];
const PLACE_WORD = {live: "live", exited: "exited", archived: "archived", forgotten: "forgotten", disk: "on disk"};
const SIZE_KEY = "hage.search.palette";
const FOLD_KEY = "hage.search.filtersFolded";
const PRESETS = new Set(FILTER_SINCE.map(([k]) => k));
// A Task filter field shows when there are more tasks than this.
const TASK_FILTER_FROM = 8;
const TASK_LIMIT = 5;
const FROM = {description: "your Description", subject: "the ≈ Subject", agentTitle: "the agent's title",
  firstMessage: "the first message", folder: "the folder"};
const KIND_ICON = {tasks: "▦", artifacts: "¶"};

// The page form of the session a hit belongs to, when the session is in the fleet.
const formOf = (ctx, hit) => (hit?.sessionId && ctx.session?.(hit.sessionId)) || null;

function signature(c, ctx) {
  const f = formOf(ctx, c.selected());
  const form = f && [f.line, f.lineFrom, f.ask, f.now, f.state, f.model, f.branch, f.name, f.lastActivityAt];
  return JSON.stringify([c.st.text, c.st.field, c.st.result, c.st.running, c.st.shown, elapsed(c), c.st.sel, c.st.said, [...c.st.busy], c.st.context,
    c.st.disk, c.st.picker, c.st.resume, c.undoText(), c.st.open, c.st.sort, c.st.paging, c.st.filtersOpen, c.filtersLayout(), c.chipsSide(), folded(), form,
    c.st.pick && [c.st.pick.title, c.st.pick.showAll, c.hiddenCount()]]);
}

// A running search's time, in tenths of a second, so the count redraws as it moves.
function elapsed(c) {
  return c.st.running ? Math.floor((Date.now() - c.st.startedAt) / 100) : null;
}

function seconds(ms) {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function folded() {
  try { return localStorage.getItem(FOLD_KEY) === "1"; } catch { return false; }
}

// A picker session's state, as its badge says it.
function stateWord(s) {
  if (s.state === "held") return `in hage · ${PLACE_WORD[s.place] ?? s.place}`;
  return {indexed: "indexed", reading: "reading"}[s.state] ?? "not indexed";
}

export function mountPalette(c, el, ctx) {
  const h = ctx.html;
  let drawn = null;
  // The context lines already drawn for the picked hit: a line that is not in it is new, and grows in.
  let seen = {key: null, ids: new Set()};
  let shown = null;
  const taskUi = {open: false, filter: ""};
  c.ui.close = () => ctx.close();
  c.openPalette(ctx.picked, ctx.args?.done ? {...ctx.args, form: (sid) => ctx.session(sid)} : null);

  const q = h("input", {class: "pal-q", type: "search", placeholder: "Search sessions, tasks, messages and artifacts",
    "aria-label": "Search", dataset: {autofocus: ""}, value: c.st.field, autocomplete: "off", spellcheck: "false",
    oninput: (e) => c.setField(e.target.value),
    onkeydown: (e) => onKey(e)});
  const chips = h("span", {class: "pal-toks"});
  const warn = h("div", {class: "pal-warn"});
  const pickHead = h("div", {class: "pal-pickhead", role: "group"});
  const bar = h("div", {class: "pal-bar"});
  const inline = h("div", {class: "pal-inline-row"});
  const glass = h("span", {class: "pal-glass", "aria-hidden": "true"}), esc = h("kbd", {class: "pal-esc", text: "esc"});
  const state = h("span", {class: "pal-run", role: "status"});
  const track = h("div", {class: "pal-track", "aria-hidden": "true"});
  let ticking = null;
  const field = h("div", {class: "pal-field"});
  const list = h("div", {class: "pal-list", role: "listbox", "aria-label": "Hits"});
  const scroll = h("div", {class: "pal-insp-scroll"});
  const acts = h("div", {class: "pal-acts"});
  const foot = h("div", {class: "pal-foot"});
  const pop = h("div", {class: "pal-pop-layer"});
  const sheet = h("div", {class: "pal-sheet-layer", hidden: true});
  const box = h("div", {class: "pal-box"},
    h("div", {class: "pal-top"}, pickHead, field, warn, inline, bar, track),
    h("div", {class: "pal-body"}, list, h("div", {class: "pal-insp"}, scroll, acts)), foot, pop, sheet, grip());
  el.append(h("div", {class: "pal"}, box));
  restoreSize(box);

  function onKey(e) {
    const hit = c.selected();
    if ((e.metaKey || e.ctrlKey) && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      if (hit?.kind === "messages" || hit?.kind === "artifacts") {
        e.preventDefault();
        c.more(e.key === "ArrowUp" ? "above" : "below");
      }
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      c.move(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      if (c.dirty()) { c.submit(); return; }
      if (c.st.running) return;
      const id = c.primary(hit);
      if (id) c.act(id, hit);
    } else if (e.key === "Backspace" && !q.value && filterChips(c.st.parsed.filters).length) {
      const last = filterChips(c.st.parsed.filters).at(-1);
      c.toggleToken(last.name, last.value);
    }
  }

  // The corner drag keeps the pointer on the grip (pointer capture), so the page's own listeners stay out of it.
  function grip() {
    let start = null;
    const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
    const g = h("div", {class: "pal-grip", title: "Drag to resize",
      onpointerdown: (e) => {
        e.preventDefault();
        start = {x: e.clientX, y: e.clientY, w: box.offsetWidth, hgt: box.offsetHeight};
        g.setPointerCapture(e.pointerId);
      },
      onpointermove: (e) => {
        if (!start) return;
        box.style.width = `${clamp(start.w + e.clientX - start.x, 640, 1600)}px`;
        box.style.height = `${clamp(start.hgt + e.clientY - start.y, 420, 1200)}px`;
      },
      onpointerup: () => {
        if (start) localStorage.setItem(SIZE_KEY, JSON.stringify({w: box.offsetWidth, h: box.offsetHeight}));
        start = null;
      }});
    return g;
  }

  function restoreSize(node) {
    let saved = null;
    try {
      saved = JSON.parse(localStorage.getItem(SIZE_KEY) || "null");
    } catch {
      saved = null;
    }
    if (saved) Object.assign(node.style, {width: `${saved.w}px`, height: `${saved.h}px`});
  }

  const query = () => parse(c.st.shown ?? c.st.text).query;
  const marked = (text) => marks(text, query()).map((r) => (r.mark ? h("mark", {text: r.text}) : r.text));
  const spanned = (text, spans) => runs(text, spans).map((r) => (r.mark ? h("mark", {text: r.text}) : r.text));
  const place = (p) => h("span", {class: `pal-place ${p}`, text: PLACE_LABEL[p] || p});

  function icon(agent, cls) {
    const a = ctx.agentIcon?.(agent);
    if (!a?.href) return h("span", {class: `${cls} pal-glyph`, style: a?.color ? `background:${a.color}` : null, text: a?.glyph || "●"});
    const img = h("img", {class: cls, src: a.href, alt: agent, title: agent});
    img.addEventListener?.("error", () => img.replaceWith(h("span", {class: `${cls} pal-glyph`, style: `background:${a.color}`,
      text: a.glyph})), {once: true});
    return img;
  }

  // ------------------------------------------------------------ the field and the bar

  function topOf() {
    const f = c.st.parsed.filters;
    chips.replaceChildren(...filterChips(f).map((t) => h("span", {class: "pal-tok"}, t.label,
      h("button", {type: "button", "aria-label": `remove ${t.label}`, title: "remove this filter", text: "✕",
        onclick: () => c.toggleToken(t.name, t.value)}))));
    const bad = c.st.parsed.invalid;
    warn.replaceChildren(...(bad.length ? [`not a filter: ${bad.join(", ")}`] : []));
    warn.hidden = !bad.length;
    const n = filterChips(f).length;
    const at = filtersPlacement(c.filtersLayout());
    const kinds = c.st.pick ? null : h("div", {class: "pal-seg", role: "tablist", "aria-label": "Kinds"}, kindTabs(c.st.result, f.kind).map((t) => h("button", {
      class: t.on ? "on" : null, type: "button", role: "tab", "aria-selected": String(t.on), onclick: () => c.setKind(t.kind)},
    t.kind === "all" ? null : h("span", {class: `pal-kd k-${t.kind}`}), t.label, h("span", {class: "n", text: String(t.count)}))));
    const button = at.button && h("button", {class: `act plain pal-fbtn${n || c.st.filtersOpen ? " on" : ""}`, type: "button",
      "aria-expanded": String(c.st.filtersOpen), "aria-haspopup": "dialog", onclick: () => c.toggleFilters()},
    "Filters", n ? h("span", {class: "pal-cnt", text: String(n)}) : null, " ▾");
    const sort = c.st.pick ? null : h("div", {class: "pal-sort"}, h("span", {class: "pal-sort-l", text: "Sort"}),
      h("div", {class: "pal-seg", role: "radiogroup", "aria-label": "Sort"}, SORTS.map(([key, label, tip]) => h("button", {
        class: c.st.sort === key ? "on" : null, type: "button", role: "radio", "aria-checked": String(c.st.sort === key), title: tip,
        onclick: () => c.setSort(key)}, label))));
    const spacer = h("span", {class: "pal-spacer"});
    bar.replaceChildren(...(at.button === "left" ? [button, kinds, spacer, sort] : [kinds, spacer, button, sort]).filter(Boolean));
    const shut = at.fold && folded();
    const fold = at.fold ? h("button", {class: "pal-fold", type: "button", "aria-expanded": String(!shut),
      title: shut ? "show the filters" : "fold the filters to one line", text: shut ? "▸" : "▾",
      onclick: () => { try { localStorage.setItem(FOLD_KEY, shut ? "0" : "1"); } catch { /* private mode */ } paint(true); }}) : null;
    const line = h("div", {class: "pal-folded"}, h("span", {class: "pal-gl", text: "Filters"}),
      h("span", {class: "s", text: filterChips(f).map((t) => t.label).join(" · ") || "none"}), h("span", {class: "pal-spacer"}),
      h("button", {class: "act plain", type: "button", disabled: !n || null, text: "Reset", onclick: () => reset()}));
    inline.replaceChildren(...(at.inline ? [fold, shut ? line : filtersBody("pal-inline", "group")] : []));
    inline.classList[at.fold ? "add" : "remove"]("fold");
    inline.hidden = !at.inline;
    pickHead.hidden = !c.st.pick;
    const hiddenN = c.hiddenCount();
    pickHead.replaceChildren(...(c.st.pick ? [h("span", {class: "pal-pick-title", text: c.st.pick.title || "Pick a session"}),
      h("span", {class: "pal-spacer"}),
      ...(hiddenN || c.st.pick.showAll ? [h("button", {class: `act plain pal-pickall${c.st.pick.showAll ? " on" : ""}`, type: "button",
        "aria-pressed": String(c.st.pick.showAll), onclick: () => c.togglePickAll(),
        text: c.st.pick.showAll ? "Show only what can take a prompt" : `Show all (${hiddenN})`})] : [])] : []));
    box.classList[c.st.pick ? "add" : "remove"]("pal-picking");
    q.placeholder = c.st.pick ? "Find a session to pick" : "Search sessions, tasks, messages and artifacts";
    const right = c.chipsSide() === "right";
    if (field.kids?.[1] !== (right ? q : chips) && field.firstElementChild?.nextElementSibling !== (right ? q : chips)) {
      field.replaceChildren(glass, ...(right ? [q, chips] : [chips, q]), state, esc);
    }
    runOf();
  }

  // Enter's state by the field: Search ↵ for new words, the time of a running search, else the last answer.
  function runOf() {
    const run = c.st.running;
    glass.classList[run ? "add" : "remove"]("spin");
    track.classList[run ? "add" : "remove"]("on");
    list.classList[run && c.st.result ? "add" : "remove"]("dim");
    const hits = c.st.result ? sections(c.st.result).reduce((n, s) => n + s.count, 0) : 0;
    const asked = query().trim();
    state.replaceChildren(...(run ? [`Searching… ${seconds(Date.now() - c.st.startedAt)}`]
      : c.dirty() ? [h("button", {class: "act fill pal-go", type: "button", text: "Search ↵", onclick: () => { c.submit(); q.focus(); }})]
        : c.st.result && c.st.took !== null ? [`${hits} ${hits === 1 ? "hit" : "hits"}${asked ? ` for "${asked}"` : ""} · ${seconds(c.st.took)}`] : []));
    if (run && !ticking) {
      ticking = setInterval(() => paint(), 100);
      ticking.unref?.();
    }
    if (!run && ticking) { clearInterval(ticking); ticking = null; }
  }

  function filtersPop() {
    const band = filtersPlacement(c.filtersLayout()).pop === "band";
    return filtersBody(`pal-pop${band ? " band" : ""}`, "dialog");
  }

  // The State, Last activity, Task and Scope groups: in the popover, the band or the inline row.
  function filtersBody(cls, role) {
    const f = c.st.parsed.filters;
    const counts = c.stateCounts();
    const on = (p) => (f.state || []).includes(p);
    const tasks = (ctx.tasks?.() || []).filter((t) => !t.archived);
    const listed = taskList(tasks, f.task || [], {...taskUi, limit: TASK_LIMIT});
    const n = filterChips(f).length;
    return h("div", {class: cls, role, "aria-label": "Filters"},
      h("div", {class: "pal-g state"}, h("div", {class: "pal-gl"}, "State", f.state?.length ? null : h("span", {class: "s", text: "none ticked: all of them"})),
        PLACES.map((p) => h("button", {class: `pal-opt${on(p) ? " on" : ""}`, type: "button", role: "checkbox", "aria-checked": String(on(p)),
          onclick: () => c.toggleToken("state", p)}, h("span", {class: "pal-cb", "aria-hidden": "true", text: on(p) ? "✓" : ""}), place(p),
        counts ? h("span", {class: "n", text: String(counts[p])}) : null))),
      h("div", {class: "pal-g since"}, h("div", {class: "pal-gl", text: "Last activity"}),
        h("div", {class: "pal-seg wide", role: "radiogroup", "aria-label": "Last activity"}, FILTER_SINCE.map(([k, label]) => h("button", {
          class: (f.since ?? null) === k ? "on" : null, type: "button", role: "radio", "aria-checked": String((f.since ?? null) === k),
          onclick: () => c.setFilters({...f, since: k})}, label))),
        h("label", {class: `pal-days${f.since && !PRESETS.has(f.since) ? " on" : ""}`}, "or the last",
          h("input", {type: "number", min: "1", max: "3650", step: "1", inputmode: "numeric", placeholder: "N", "aria-label": "days",
            value: f.since && !PRESETS.has(f.since) ? String(sinceDays(f.since)) : "",
            onchange: (e) => days(e.target.value), onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); days(e.target.value); } }}), "days")),
      h("div", {class: "pal-g task"}, h("div", {class: "pal-gl"}, "Task", f.task?.length ? null : h("span", {class: "s", text: "none ticked: any task"})),
        tasks.length > TASK_FILTER_FROM ? h("input", {class: "pal-tfilter", type: "search", placeholder: "Filter tasks", value: taskUi.filter,
          "aria-label": "Filter tasks", oninput: (e) => { taskUi.filter = e.target.value; paint(true); }}) : null,
        h("div", {class: `pal-tasks${taskUi.open ? " all" : ""}`}, tasks.length ? listed.shown.map((t) => {
          const ticked = (f.task || []).includes(t.name);
          return h("button", {class: `pal-opt${ticked ? " on" : ""}`, type: "button", role: "checkbox", "aria-checked": String(ticked),
            onclick: () => c.toggleToken("task", t.name)}, h("span", {class: "pal-cb", "aria-hidden": "true", text: ticked ? "✓" : ""}),
          h("span", {class: "pal-tname", text: t.name}));
        }) : h("span", {class: "pal-note", text: "No task yet."})),
        listed.more || (taskUi.open && !taskUi.filter && tasks.length > TASK_LIMIT)
          ? h("button", {class: "pal-more", type: "button", onclick: () => { taskUi.open = !taskUi.open; paint(true); },
            text: taskUi.open ? "Show fewer" : `Show all ${tasks.length}`}) : null),
      h("div", {class: "pal-g scope"}, h("div", {class: "pal-gl", text: "Scope"}),
        h("button", {class: `pal-opt${f.scope === "session" ? " on" : ""}`, type: "button", role: "switch", disabled: !c.st.scope || null,
          "aria-checked": String(f.scope === "session"), title: c.st.scope ? "search this session only" : "open the Palette from a session to limit it",
          onclick: () => c.toggleToken("scope", "session")}, h("span", {text: "Only this session"}), h("span", {class: "pal-spacer"}),
        h("span", {class: "pal-sw", "aria-hidden": "true"}))),
      h("div", {class: "pal-pf"}, h("span", {}, "Or type ", h("code", {text: "state:archived since:7d task:hage in:session"})),
        h("span", {class: "pal-spacer"}),
        h("button", {class: "act plain", type: "button", disabled: !n || null, text: "Reset",
          onclick: () => reset()})));
  }

  function days(value) {
    const n = Math.floor(Number(value));
    if (n >= 1) c.setFilters({...c.st.parsed.filters, since: `${n}d`});
  }

  function reset() {
    c.setFilters({...c.st.parsed.filters, state: null, since: null, task: null, scope: "all"});
  }

  // ------------------------------------------------------------ the hit list

  function titleText(hit) {
    if (hit.kind === "tasks") return {text: hit.title || "(no title)", inf: false};
    if (hit.kind === "artifacts") return {text: fileName(hit) || "(no title)", inf: false};
    const t = titleOf({title: hit.title, titleFrom: hit.titleFrom}, formOf(ctx, hit));
    return {text: t.inf ? `≈ ${t.text}` : t.text || "(no title)", inf: t.inf};
  }

  function hitEl(hit) {
    const key = hitKey(hit);
    const t = titleText(hit);
    const lead = KIND_ICON[hit.kind] ? h("span", {class: "pal-ic file", "aria-hidden": "true", text: KIND_ICON[hit.kind]})
      : icon(hit.agent ?? formOf(ctx, hit)?.agent, "pal-ic");
    const sessions = hit.sessionCount ?? 0;
    const meta = hit.kind === "tasks" ? [`${sessions} ${sessions === 1 ? "session" : "sessions"}`, ago(hit.lastActivityAt)]
      : hit.kind === "artifacts" ? [hit.status, hit.missing ? "file gone" : null, ago(hit.lastActivityAt)]
        : [hit.kind === "messages" ? (hit.role === "user" ? "You said" : "Agent said") : null, folder(hit.cwd), ago(hit.lastActivityAt)];
    const found = c.pickOf(hit);
    const tag = matchTag(hit);
    const badges = [...badgesOf(hit, {indexed: c.st.indexed}).map((text) => h("span", {class: "pal-badge", text})),
      found && h("span", {class: `pal-badge pal-pick state-${found.state.state}`,
        text: found.state.can ? found.state.label : `${found.state.label}: ${found.state.reason}`})];
    return h("div", {class: `pal-hit${c.st.sel === key ? " sel" : ""}`, role: "option", tabindex: "-1",
      "aria-selected": String(c.st.sel === key), dataset: {key}, onpointerdown: () => { if (c.st.sel !== key) c.select(key); },
      onclick: () => { if (c.st.pick) c.act(c.primary(hit), hit); },
      ondblclick: () => { const id = c.primary(hit); if (id) c.act(id, hit); }},
      lead,
      h("div", {class: "pal-t"}, h("b", {class: t.inf ? "inf" : null}, ...marked(t.text))),
      hit.snippet ? h("div", {class: "pal-snip"}, ...spanned(hit.snippet, hit.highlights)) : null,
      h("div", {class: "pal-m"}, hit.kind === "tasks" ? null : place(hit.place), h("span", {text: meta.filter(Boolean).join(" · ")}), ...badges,
        tag ? h("span", {class: `pal-mt ${hit.level}`, text: tag}) : null));
  }

  // The pager under a kind: ‹ 1 2 3 … n › and the range of the page.
  function pagerEl(s) {
    const pager = pagerOf(s);
    if (!pager) return null;
    const busy = c.st.paging === s.kind;
    const go = (page, text, off) => h("button", {class: `pal-pg${page === pager.page ? " on" : ""}`, type: "button", text,
      disabled: off || page === pager.page || Boolean(c.st.paging), "aria-current": page === pager.page && text === String(page) ? "page" : null,
      onclick: () => c.loadPage(s.kind, page)});
    return h("div", {class: "pal-pager", role: "navigation", "aria-label": `${s.title} pages`},
      go(pager.page - 1, "‹", pager.page <= 1),
      ...pager.numbers.map((n) => (n === null ? h("span", {class: "gap", text: "…"}) : go(n, String(n), false))),
      go(pager.page + 1, "›", pager.page >= pager.pages),
      h("span", {class: "of", text: busy ? "Loading…" : pager.range}));
  }

  function listOf() {
    const r = c.st.result;
    const out = [];
    if (c.st.error) out.push(h("div", {class: "pal-note pal-bad", text: `Search failed: ${c.st.error}`}));
    if (!r) return [...out, ...Array.from({length: 6}, () => h("div", {class: "pal-skel", "aria-hidden": "true"}))];
    const total = sections(r).reduce((n, s) => n + s.count, 0);
    if (!total) {
      const idle = !(c.st.shown ?? c.st.text).trim();
      out.push(h("div", {class: "pal-empty", text: idle
        ? "Nothing closed yet. Search finds live, archived and forgotten sessions, and sessions on disk."
        : "No match. Try fewer words."}));
      return out;
    }
    if (c.st.pick) {
      const shown = c.hits();
      const hidden = c.hiddenCount();
      if (!shown.length) out.push(h("div", {class: "pal-empty", text: hidden && !c.st.pick.showAll
        ? `${hidden} ${hidden === 1 ? "session matches" : "sessions match"}, but cannot take a prompt. Show all to see ${hidden === 1 ? "it" : "them"}.`
        : "No session that can take a prompt matches."}));
      return [...out, ...shown.map(hitEl)];
    }
    for (const s of sections(r)) {
      if (!s.count) continue;
      out.push(h("div", {class: `pal-sec k-${s.kind}`}, h("span", {class: "pal-pill"}, s.title, h("span", {class: "n", text: String(s.count)}))),
        ...sectionRows(s).map((row) => (row.sep ? h("div", {class: "pal-subsep", text: `${row.sep} · ${row.n}`}) : hitEl(row))),
        pagerEl(s));
    }
    return out;
  }

  // ------------------------------------------------------------ the inspector

  function nodeCard(card) {
    const t = card.title;
    return h("div", {class: `pal-node${card.saved ? " saved" : ""}`},
      h("div", {class: "pal-ag"}, icon(card.agent, "pal-agi")),
      h("div", {class: "pal-node-main"},
        h("div", {class: `pal-ttl${t.inf ? " inf" : ""}`}, t.inf ? h("span", {class: "pal-tag sub", text: "Sub"}) : null,
          ...marked(t.inf ? `≈ ${t.text}` : t.text)),
        card.ask ? h("div", {class: "pal-ttl2"}, h("span", {class: "pal-tag user", text: "User"}), ...marked(card.ask)) : null,
        card.now ? h("div", {class: "pal-slot"}, h("span", {class: "pal-tag now", text: "Now"}),
          h("span", {class: card.now.inf ? "tx inf" : "tx"}, ...marked(card.now.text))) : null),
      h("div", {class: "pal-node-foot"}, h("span", {class: "w", text: card.foot || "—"}), h("span", {class: "st", text: card.state})));
  }

  function sessionHead(facts, form) {
    const card = cardOf(facts, form);
    const from = `Title from ${FROM[card.title.from] || "the folder"}${form ? ", as on its node." : card.note ? `. ${card.note}.` : "."}`;
    return [nodeCard(card), h("div", {class: "pal-from", text: from}),
      h("dl", {class: "pal-facts"}, factRows(facts, form, undefined, {indexed: c.st.indexed}).map(([k, v, cls]) => h("div", {class: "f"}, h("dt", {text: k}),
        h("dd", {class: cls}, ...marked(String(v))))))];
  }

  function fresh(ids) {
    const key = c.st.context.key;
    const old = seen.key === key ? seen.ids : null;
    seen = {key, ids: new Set(ids)};
    return (id) => Boolean(old && c.st.context.fresh && !old.has(id));
  }

  const moreButton = (label, hint, side) => h("button", {class: "pal-more", type: "button", onclick: () => c.more(side)}, label,
    h("span", {class: "k", text: hint}));

  function conversation(data) {
    const msgs = data.messages;
    const at = msgs.findIndex((m) => m.hit);
    const first = data.position - Math.max(0, at);
    const above = Math.max(0, first - 1), below = Math.max(0, data.total - (first + msgs.length - 1));
    const isNew = fresh(msgs.map((m) => m.key));
    return [h("div", {class: "pal-h"}, "Conversation", h("span", {class: "s", text: `message ${data.position} of ${data.total}`})),
      data.transcriptGone ? h("div", {class: "pal-note pal-warn", text: "The transcript is gone: this text is kept in search."}) : null,
      above ? moreButton("▲ Earlier", `${above} more · ⌘↑`, "above") : null,
      h("div", {class: "pal-convo"}, msgs.map((m) => h("div", {class: `pal-msg ${m.role}${m.hit ? " hit" : ""}${isNew(m.key) ? " new" : ""}`},
        h("span", {class: "who", text: `${m.role === "user" ? "You" : "Agent"}${m.at ? ` · ${ago(m.at)}` : ""}`}),
        ...spanned(m.text, m.highlights || [])))),
      below ? moreButton("▼ Later", `${below} more · ⌘↓`, "below") : null];
  }

  function fileLines(data) {
    const isNew = fresh(data.lines.map((l) => l.n));
    const out = [h("div", {class: "pal-h"}, "In the file", h("span", {class: "s",
      text: `${data.matched} ${data.matched === 1 ? "line matches" : "lines match"} · ${data.total} lines`}))];
    if (!data.lines.length) return [...out, h("div", {class: "pal-note", text: "No line of the file matches; its label does."})];
    if (data.above) out.push(moreButton(`▲ ${Math.min(LINE_STEP, data.above)} lines`, "⌘↑", "above"));
    const rowsOut = [];
    data.lines.forEach((l, i) => {
      const prev = data.lines[i - 1];
      if (prev && l.n > prev.n + 1) rowsOut.push(h("div", {class: "pal-gap", text: `${l.n - prev.n - 1} lines`}));
      rowsOut.push(h("div", {class: `pal-ln${l.hit ? " hit" : ""}${isNew(l.n) ? " new" : ""}`}, h("span", {class: "n", text: String(l.n)}),
        h("span", {}, ...spanned(l.text || " ", l.highlights))));
    });
    out.push(h("div", {class: "pal-lines"}, rowsOut));
    if (data.below) out.push(moreButton(`▼ ${Math.min(LINE_STEP, data.below)} lines`, "⌘↓", "below"));
    return out;
  }

  function labelsOf(data, title) {
    const rows = labelRows(data.labels || []);
    return [h("div", {class: "pal-h"}, title, h("span", {class: "s", text: `${rows.filter((l) => l.hit).length} of ${rows.length}`})),
      h("dl", {class: "pal-facts pal-labels"}, rows.map((l) => h("div", {class: `f${l.hit ? " hit" : ""}`}, h("dt", {text: l.label}),
        h("dd", {}, ...spanned(l.text, l.highlights)))))];
  }

  function plainCard(glyph, title, line, foot, state) {
    return h("div", {class: "pal-node"}, h("div", {class: "pal-ag"}, h("span", {class: "pal-ic file big", text: glyph})),
      h("div", {class: "pal-node-main"}, h("div", {class: "pal-ttl"}, ...marked(title)), line ? h("div", {class: "pal-slot"}, ...marked(line)) : null),
      h("div", {class: "pal-node-foot"}, h("span", {class: "w", text: foot}), h("span", {class: "st", text: state})));
  }

  function inspectorOf(hit) {
    if (!hit) return [h("div", {class: "pal-empty", text: "Pick a hit to see it here."})];
    const cx = c.st.context;
    const data = cx.key === hitKey(hit) ? cx.data : null;
    const waiting = cx.error ? h("div", {class: "pal-note pal-bad", text: cx.error}) : h("div", {class: "pal-note", text: "Reading…"});
    if (hit.kind === "tasks") {
      const description = data?.labels?.find((l) => l.label === "Description")?.text;
      return [plainCard("▦", hit.title, description, `${hit.sessionCount ?? 0} ${hit.sessionCount === 1 ? "session" : "sessions"}`, ago(hit.lastActivityAt)),
        ...(data ? labelsOf(data, "Matched labels") : [waiting])];
    }
    if (hit.kind === "artifacts") {
      const owner = data?.session;
      return [plainCard("¶", fileName(hit), data?.path, [hit.status, hit.missing ? "file gone" : null, owner?.name].filter(Boolean).join(" · "),
        ago(hit.lastActivityAt)),
      ...(owner ? [h("div", {class: "pal-h", text: "Made by"}), nodeCard(cardOf(owner, formOf(ctx, {sessionId: owner.sessionId})))] : []),
      ...(data ? fileLines(data) : [waiting])];
    }
    if (!data) return [nodeCard(cardOf({title: hit.title, titleFrom: hit.titleFrom, agent: hit.agent, cwd: hit.cwd, place: hit.place,
      lastActivityAt: hit.lastActivityAt}, formOf(ctx, hit))), waiting];
    const facts = data.session;
    const head = facts ? sessionHead(facts, formOf(ctx, {sessionId: facts.sessionId})) : [];
    return [...head, ...(hit.kind === "messages" ? conversation(data) : labelsOf(data, "Matched labels"))];
  }

  function actsOf(hit) {
    if (!hit) return [];
    const ids = actionsFor(hit, {indexed: c.st.indexed});
    const label = (id) => (c.st.busy.has(`${id}:${hitKey(hit)}`) ? "Working…" : (id === "reveal" && c.revealLabel()) || ACTION_LABEL[id]);
    return [...ids.map((id, i) => h("button", {class: `act${i === 0 ? " fill" : ""}`, type: "button", title: ACTION_TIP[id] || null,
      disabled: c.st.busy.has(`${id}:${hitKey(hit)}`) || null, onclick: () => c.act(id, hit), text: label(id)})),
    ];
  }

  // What Enter does now: search the new words, wait for the running search, or the selected hit's first action.
  function enterHint() {
    const hit = c.selected();
    const id = c.primary(hit);
    const says = c.dirty() ? "Search" : c.st.running ? "Wait" : id ? ACTION_LABEL[id] : null;
    return says ? h("span", {class: "pal-hint"}, h("kbd", {text: "↵"}), ` ${says}`) : null;
  }

  function footOf() {
    const said = c.st.said ? h("div", {class: `pal-said ${c.st.said.tone}`, role: "status", text: c.st.said.text}) : null;
    if (c.st.pick) return [said, h("div", {class: "pal-footrow"}, enterHint(), h("span", {class: "pal-spacer"}),
      h("button", {class: "act plain", type: "button", text: "Cancel", onclick: () => c.cancelPick()}))];
    const d = diskLine(c.st.disk.view);
    const indexing = indexingLine(c.st.result?.messages?.progress, c.st.disk.view);
    const diskError = c.st.disk.error ? h("div", {class: "pal-note pal-bad", text: c.st.disk.error}) : null;
    const meaning = meaningLine(c.st.result?.meaning);
    return [said, diskError,
      meaning ? h("div", {class: "pal-note pal-meaning-off", text: meaning}) : null,
      indexing ? h("div", {class: "pal-note pal-progress", text: indexing}) : null,
      h("div", {class: "pal-footrow"}, enterHint(),
        h("span", {class: "pal-note", text: d.scanned ? `Index set: ${d.indexSet} sessions on disk · ${d.text}${d.scanning ? " · scanning…" : ""}` : d.text}),
        h("span", {class: "pal-spacer"}),
        h("button", {class: "act plain", type: "button", text: d.scanned ? "Rescan" : "Scan disk", onclick: () => c.rescan(),
          disabled: d.scanning || null}),
        h("button", {class: "act plain", type: "button", text: "Index sessions on disk…", onclick: () => c.openPicker()}))];
  }

  function picker() {
    const p = c.pickerView();
    if (!p) return null;
    const v = pickerView(c.st.disk.view, {agent: p.agent, filter: p.filter, showIndexed: p.showIndexed});
    const agents = v.agents.map((a) => h("button", {class: `act pal-tab${a.agent === v.agent ? " on" : ""}`, type: "button",
      onclick: () => c.setPicker({agent: a.agent, open: new Set()}), text: `${a.agent} ${a.count}`}));
    const groupRow = (g, temp) => {
      const open = p.open.has(g.cwd ?? "temp");
      const t = tick(g, p.picked);
      const box = h("input", {type: "checkbox", "aria-label": `Pick ${g.cwd ?? "temporary folders"}`, checked: t === "all" || null,
        onclick: (e) => { e.stopPropagation(); c.tickGroup(g, e.target.checked); }});
      box.indeterminate = t === "some";
      return h("div", {class: `pal-grp${temp ? " temp" : ""}`},
        h("div", {class: "pal-grow", onclick: () => c.setPicker({open: toggleSet(p.open, g.cwd ?? "temp")})},
          box, h("span", {class: "pal-caret", "aria-hidden": "true", text: open ? "▾" : "▸"}),
          h("span", {class: "pal-folder", title: g.cwd ?? "Temporary folders", text: temp ? "Temporary folders" : folder(g.cwd) || "no folder"}),
          h("span", {class: "pal-m", text: `${g.sessions.length} sessions · ${g.indexed} indexed · ${g.inHage} in hage · ${ago(g.lastActivityAt)}`})),
        open ? h("div", {class: "pal-gsess"}, g.sessions.map((s) => h("label", {class: "pal-srow"},
          h("input", {type: "checkbox", checked: p.picked.has(s.key) || null, disabled: !pickable(s) || null,
            onchange: (e) => c.togglePick(s.key, e.target.checked)}),
          h("span", {class: "pal-t", text: s.title || s.agentSessionId}),
          h("span", {class: `pal-badge pal-${s.state}`, text: stateWord(s)}),
          h("span", {class: "pal-m", text: ago(s.lastActivityAt)})))) : null);
    };
    const sum = p.summary;
    return h("div", {class: "pal-sheet", role: "dialog", "aria-label": "Index sessions on disk"},
      h("div", {class: "pal-sh"}, h("b", {text: "Index sessions on disk"}), h("span", {class: "pal-spacer"}),
        h("button", {class: "act plain", type: "button", text: "Close", onclick: () => c.closePicker()})),
      h("div", {class: "pal-tabs"}, agents),
      h("div", {class: "pal-sfilter"},
        h("input", {class: "pal-q", type: "search", placeholder: "Filter by folder or title", value: p.filter, "aria-label": "Filter the picker",
          oninput: (e) => c.setPicker({filter: e.target.value})}),
        h("label", {class: "pal-srow"}, h("input", {type: "checkbox", checked: p.showIndexed || null,
          onchange: (e) => c.setPicker({showIndexed: e.target.checked})}), h("span", {text: "Show indexed sessions"}))),
      h("div", {class: "pal-glist"}, v.folders.map((g) => groupRow(g, false)),
        v.temporary.length ? groupRow({cwd: null, sessions: v.temporary.flatMap((g) => g.sessions), indexed: v.temporary.reduce((n, g) => n + g.indexed, 0),
          inHage: v.temporary.reduce((n, g) => n + g.inHage, 0), lastActivityAt: Math.max(...v.temporary.map((g) => g.lastActivityAt || 0))}, true) : null,
        !v.folders.length && !v.temporary.length ? h("div", {class: "pal-note", text: "No session to show for this agent and filter."}) : null),
      h("div", {class: "pal-sfoot"},
        h("span", {class: "pal-note", text: `Picked: ${sum.folders} folders and ${sum.sessions} sessions = about ${sum.sessions} transcripts to read. Nothing is adopted.`}),
        p.error ? h("span", {class: "pal-note pal-bad", text: p.error}) : null,
        h("span", {class: "pal-spacer"}),
        h("button", {class: "act plain", type: "button", text: "Cancel", onclick: () => c.closePicker()}),
        h("button", {class: "act fill", type: "button", disabled: !sum.sessions || p.busy || null, onclick: () => c.pickerIndex(),
          text: p.busy ? "Indexing…" : `Index ${sum.sessions}`})));
  }

  function resume() {
    const r = c.st.resume;
    if (!r) return null;
    const cat = c.catalog(r.agent) ?? r.catalog;
    const models = modelChoices(cat);
    const eff = effortChoices(cat, r.model);
    const failed = r.failed || [];
    const checks = (r.checks || []).map((k) => h("div", {class: `pal-check ${k.ok ? "ok" : "bad"}`},
      h("span", {text: k.ok ? "✓" : "✗"}), h("span", {text: k.name === "folder" ? "Working folder" : k.name === "transcript" ? "Conversation on disk" : "No process writes it now"}),
      k.ok ? null : h("span", {class: "pal-why", text: `${k.reason}. Next: ${k.next}`})));
    const chip = (text, on, press, title = null) => h("button", {class: `pal-chip${on ? " on" : ""}`, type: "button", title, "aria-pressed": String(Boolean(on)), onclick: press},
      h("span", {text}));
    const refused = {
      check: () => h("button", {class: "act", type: "button", text: "Check again", onclick: () => c.openResume(r.hit)}),
      adopt: () => h("button", {class: "act", type: "button", text: "Adopt this one", title: ACTION_TIP.adopt,
        onclick: () => c.adoptResume()}),
      restore: () => h("button", {class: "act", type: "button", text: "Restore only", title: ACTION_TIP.restore,
        onclick: () => c.restoreOnly()}),
    };
    const chooser = failed.length ? h("div", {class: "pal-refused", role: "alert"},
      h("b", {text: "Resume is off: a check failed."}),
      h("div", {class: "pal-note", text: "Fix the cause, or use one of the other buttons."}),
      h("div", {class: "pal-actions"}, c.refusalButtons().map((id) => refused[id]()))) : h("div", {class: "pal-choose"},
      h("div", {class: "pal-note", text: "Model"}),
      h("div", {class: "pal-chips"}, chip("Agent default", !r.model, () => c.chooseModel(null)),
        models.map((m) => chip(m.label + (m.isDefault ? " · default" : "") + (r.lastUsed?.model === m.id ? " · last used" : ""),
          r.model === m.id, () => c.chooseModel(m.id), m.id))),
      h("div", {class: "pal-note", text: "Effort"}),
      eff.none ? h("div", {class: "pal-note", text: "This model has no effort setting."}) : h("div", {class: "pal-chips"},
        chip("Agent default", !r.effort, () => c.chooseEffort(null)),
        eff.list.map((e) => chip(e + (r.lastUsed?.effort === e && r.lastUsed?.model === r.model ? " · last used" : ""),
          r.effort === e, () => c.chooseEffort(e)))));
    return h("div", {class: "pal-sheet pal-resume", role: "dialog", "aria-label": "Resume"},
      h("div", {class: "pal-sh"}, h("b", {text: `Resume «${r.hit.title || r.key}»`})),
      h("div", {class: "pal-note", text: resumeLead(r.where)}),
      r.checks ? h("div", {class: "pal-checks"}, checks) : null,
      r.error ? h("div", {class: "pal-note pal-bad", text: r.error}) : null,
      chooser,
      h("div", {class: "pal-sfoot"}, h("span", {class: "pal-spacer"}),
        h("button", {class: "act plain", type: "button", text: "Cancel", onclick: () => c.closeResume()}),
        h("button", {class: "act fill", type: "button", disabled: Boolean(failed.length) || r.busy || null, onclick: () => c.confirmResume(),
          text: r.busy ? "Resuming…" : "Resume"})));
  }

  function toggleSet(set, value) {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    return next;
  }

  function paint(force = false) {
    const sig = signature(c, ctx);
    if (!force && sig === drawn) return;
    drawn = sig;
    const editing = el.ownerDocument?.activeElement?.matches?.(".pal-tfilter, .pal-days input") ? el.ownerDocument.activeElement : null;
    const where = editing && [editing.className || "pal-days", editing.selectionStart];
    if (q.value !== c.st.field) q.value = c.st.field;
    topOf();
    const keepList = list.scrollTop;
    list.replaceChildren(...listOf().filter(Boolean));
    list.scrollTop = keepList;
    const hit = c.selected();
    const keep = scroll.scrollTop, fromBottom = scroll.scrollHeight - scroll.scrollTop;
    const same = shown === (hit ? hitKey(hit) : null);
    shown = hit ? hitKey(hit) : null;
    scroll.replaceChildren(h("div", {class: same ? "pal-insp-in still" : "pal-insp-in"}, ...inspectorOf(hit).filter(Boolean)));
    const fresh = same ? c.st.context.fresh : null;
    // Earlier keeps what was in view where it was; Later shows the new end.
    scroll.scrollTop = fresh === "below" ? scroll.scrollHeight : fresh === "above" ? scroll.scrollHeight - fromBottom : same ? keep : 0;
    acts.replaceChildren(...actsOf(hit).filter(Boolean));
    list.querySelector?.(".pal-hit.sel")?.scrollIntoView?.({block: "nearest"});
    foot.replaceChildren(...footOf().filter(Boolean));
    pop.replaceChildren(...(c.st.filtersOpen && filtersPlacement(c.filtersLayout()).pop ? [filtersPop()] : []));
    placePop();
    if (where) {
      const again = box.querySelector(where[0] === "pal-tfilter" ? ".pal-tfilter" : ".pal-days input");
      again?.focus();
      if (where[0] === "pal-tfilter") again?.setSelectionRange?.(where[1], where[1]);
    }
    const p = picker(), r = resume();
    const active = el.ownerDocument?.activeElement;
    const typing = Boolean(active) && sheet.contains(active) && active.matches("input[type=search]");
    const caret = typing ? [active.selectionStart, active.selectionEnd] : null;
    const opening = Boolean(p) && sheet.hidden;
    sheet.replaceChildren(...[p, r].filter(Boolean));
    sheet.hidden = !(p || r);
    if (typing || opening) {
      const filter = sheet.querySelector("input[type=search]");
      filter?.focus();
      if (caret) filter?.setSelectionRange(...caret);
    }
  }

  // The popover grows from its button, under it; the band spans the box under the search field.
  function placePop() {
    const p = pop.kids?.[0] ?? pop.firstElementChild, b = bar.querySelector?.(".pal-fbtn");
    if (!p?.style || !b?.getBoundingClientRect) return;
    const xr = box.getBoundingClientRect(), br = b.getBoundingClientRect();
    const at = filtersPlacement(c.filtersLayout());
    if (at.pop === "band") {
      const fr = box.querySelector(".pal-field").getBoundingClientRect();
      Object.assign(p.style, {top: `${fr.bottom - xr.top}px`, left: "16px", right: "16px"});
    } else if (at.button === "left") {
      Object.assign(p.style, {top: `${br.bottom - xr.top + 6}px`, left: `${br.left - xr.left}px`, right: "auto"});
    } else {
      Object.assign(p.style, {top: `${br.bottom - xr.top + 6}px`, right: `${xr.right - br.right}px`});
    }
  }

  // A press outside the popover and its button closes it.
  box.addEventListener?.("pointerdown", (e) => {
    if (c.st.filtersOpen && !e.target.closest?.(".pal-pop, .pal-fbtn")) c.toggleFilters(false);
  });

  const off = c.onChange(() => paint(true));
  paint(true);
  return {
    update: () => paint(),
    escape: () => {
      if (c.st.pick) return false;
      if (c.st.running) { c.stop(); return true; }
      if (c.st.stopped) return false;
      if (c.st.resume) { c.closeResume(); return true; }
      if (c.st.picker) { c.closePicker(); return true; }
      if (c.st.filtersOpen) { c.toggleFilters(false); return true; }
      if (c.st.field || c.st.text) { q.value = ""; c.setText(""); c.submit(); return true; }
      return false;
    },
    dispose: () => { off(); clearInterval(ticking); c.ui.close = () => {}; c.closePalette(); },
  };
}

// The session panel's actions after Close session…: Resume, Archive or Unarchive, and what a
// restored session lacks.
export function mountActions(c, el, ctx) {
  let now = ctx, ack = null;
  const draw = () => el.replaceChildren(...body(now).filter(Boolean));

  async function press(name, busy, fn) {
    const mine = {name, state: "busy", label: busy, said: null};
    ack = mine;
    draw();
    try {
      await fn();
      ack = null;
    } catch (error) {
      Object.assign(mine, {state: "failed", said: error.message});
    }
    draw();
  }

  function body(x) {
    const h = x.html;
    const s = x.session;
    const r = s.retained ?? {};
    const button = (name, text, busy, title, fn, disabled = false) => h("button", {class: `act${ack?.name === name ? ` ack-${ack.state}` : ""}`,
      type: "button", text: ack?.name === name && ack.state === "busy" ? busy : text, title, disabled: disabled || ack?.state === "busy" || null,
      onclick: () => press(name, busy, fn)});
    const notes = [...(r.missingMetadata?.length ? [`Not saved: ${r.missingMetadata.join(", ")}`] : []), ...(r.warnings ?? []),
      ...(r.nameConflicts ?? []).map((n) => `saved name «${n.name}» is held by another session`)];
    const gone = s.liveness !== "alive";
    return [h("div", {class: "pal-panel-actions"},
      gone ? (s.resumable
        ? button("resume", "Resume", "Resuming…", "start the agent again on the same conversation", () => c.resumeSession(s.id))
        : h("span", {class: "pal-noresume", text: s.notResumableReason ? `Cannot resume: ${s.notResumableReason}` : "Cannot resume"})) : null,
      s.archived
        ? button("archive", "Unarchive", "Unarchiving…", "show it in the fleet again", () => c.archive(s.id, true))
        : button("archive", "Archive", "Archiving…", "hide it from the fleet; it stays under Search → Archived", () => c.archive(s.id))),
    ack?.state === "failed" ? h("div", {class: "pal-said bad", text: ack.said}) : null,
    notes.length ? h("ul", {class: "pal-panel-notes"}, notes.map((n) => h("li", {text: n}))) : null];
  }

  draw();
  return {update: (next) => { now = next; draw(); }};
}
