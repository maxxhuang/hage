// Lanes: a lane per kind of loose end (or per task), and in each lane a boxed group per task (or per
// kind); in a group a block per family: a session with its spawned sessions indented under it.
// The toolbar's choices are kept per browser (`hage.lanes.<key>`), never a Setting.

// The Assistant's `TIERS` (queue.py; the form gives a session's kinds in order, not their tiers),
// then the states of a session with no loose end.
const TIER = {ask: 1, decision: 2, approval: 2, error: 3, interrupted: 3, action: 4, offer: 5, result: 6, running: 7, idle: 8, done: 9};
const RED_TIER = 4;
const COLOUR = {ask: "var(--signal)", decision: "var(--glow-hue-decision)", approval: "var(--glow-hue-decision)",
  error: "var(--glow-hue-error)", interrupted: "var(--glow-hue-error)", action: "var(--glow-hue-action)",
  offer: "var(--glow-hue-offer)", result: "var(--glow-hue-result)", running: "var(--glow-hue-running)",
  idle: "var(--ink-soft)", done: "var(--ink-faint)"};

const lane = (key, title, kinds, says) => ({key, title, kinds, says, colour: COLOUR[kinds[0]]});
const OFFER = lane("offer", "Offers", ["offer"], "The agent offers more work. Accept it or dismiss it.");
const RESULT = lane("result", "Results to review", ["result"], "A turn ended with a result. Read it.");
const RUN = lane("run", "Running", ["running"], "A turn runs. Nothing to do.");
const IDLE = lane("idle", "Idle", ["idle"], "No turn runs: open and waiting for a prompt, or not seen running.");
const DONE = lane("done", "Done", ["done"], "Ended.");
export const LANE_SETS = {
  every: [lane("ask", "Asks", ["ask"], "The agent asks you. Answer it in the session."),
    lane("decide", "Decisions and approvals", ["decision", "approval"], "The agent waits for your choice or your approval."),
    lane("fix", "Errors and interruptions", ["error", "interrupted"], "A turn failed or stopped. Look at it."),
    lane("act", "Actions for you", ["action"], "A step that only you can do."),
    OFFER, RESULT, RUN, IDLE, DONE],
  asks: [lane("decide", "Decisions and approvals", ["ask", "decision", "approval"],
    "An open ask, or a choice or an approval the agent waits for."),
  lane("fix", "Errors and actions", ["error", "interrupted", "action"], "A failed or stopped turn, or a step that only you can do."),
  OFFER, RESULT, RUN, IDLE, DONE],
  needs: [lane("you", "Needs you", ["ask", "decision", "approval", "error", "interrupted", "action"],
    "An open ask first, then a decision, an error or an action the Assistant holds. Answer it, or dismiss it in the Assistant."),
  OFFER, RESULT, RUN, lane("rest", "Idle and done", ["idle", "done"], "No turn runs, or the session ended.")],
};
const laneSet = (o) => LANE_SETS[o.set] || LANE_SETS.every;

// The toolbar, in its order; the first value of each is the default. A `switch` is a segmented
// control before Collapse all; the rest are menus after it.
export const CHOICES = [
  {key: "by", label: "Lanes by", switch: true, values: [["kind", "Loose end"], ["task", "Task"]]},
  {key: "layout", label: "Layout", switch: true, values: [["columns", "Columns"], ["swimlanes", "Swimlanes"], ["matrix", "Matrix"]]},
  {key: "set", label: "Lane set", values: [["every", "Every kind (9)"], ["asks", "Asks with decisions (7)"], ["needs", "Needs you (5)"]]},
  {key: "multi", label: "Two kinds", values: [["top", "Top kind only"], ["each", "In each kind"]]},
  {key: "families", label: "Families", values: [["together", "One block"], ["apart", "Each session alone"]]},
  {key: "order", label: "Group order", values: [["urgent", "Most urgent first"], ["name", "By name"]]},
  {key: "scope", label: "Drag and collapse", values: [["lane", "This lane"], ["every", "Every lane"]]},
  {key: "newgrp", label: "New group", values: [["last", "Goes last"], ["urgent", "By urgency"]]},
  {key: "fold", label: "Collapsed shows", values: [["chips", "Kind counts"], ["count", "Count"], ["names", "Names"]]},
  {key: "empty", label: "Empty lanes", values: [["hide", "Hide"], ["show", "Show"]]},
  {key: "details", label: "Card details", values: [["full", "Full"], ["plain", "Plain"]]},
  {key: "wires", label: "Message wires", values: [["show", "Show"], ["hide", "Hide"]]},
];
export const defaults = () => Object.fromEntries(CHOICES.map((c) => [c.key, c.values[0][0]]));
const UNASSIGNED = "unassigned";
const STORE = "hage.lanes.";

const jobIdle = (x) => Boolean(x.jobs) && !x.realTurn;
const stateKind = (x) => (x.turnRuns || jobIdle(x) ? "running"
  : x.liveness === "alive" || x.liveness === "unknown" || x.mark === "unk" ? "idle" : "done");

// A session's kinds, by tier: an open ask, then each kind of the Assistant's open loose ends;
// with none, running (a turn or a background job), idle or done.
export function kindsOf(x) {
  const kinds = [...new Set([x.needsYou?.kind === "ask" ? "ask" : null, ...x.looseEnds].filter((k) => TIER[k]))];
  return kinds.length ? kinds.sort((a, b) => TIER[a] - TIER[b]) : [stateKind(x)];
}
const topKind = (x) => kindsOf(x)[0];

const recent = (x) => x.lastActivityAt || 0;
const before = (a, b) => TIER[topKind(a)] - TIER[topKind(b)] || recent(b) - recent(a);

// The family of `rootId` among `rows`, in tree order. The block goes in the lane of its most
// urgent member: the lowest tier, then the most recent; on a tie the member higher in the tree.
// `folded` (Children: Collapsed): the root alone; its strip counts the rest.
export function family(rows, rootId, {folded = false} = {}) {
  const byId = new Map(rows.map((x) => [x.id, x]));
  const kids = (id) => rows.filter((x) => x.parentId === id).sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0));
  const members = [];
  const walk = (x, depth) => { members.push({x, depth}); if (!folded) kids(x.id).forEach((k) => walk(k, depth + 1)); };
  walk(byId.get(rootId), 0);
  let urgent = members[0].x;
  for (const {x} of members) if (before(x, urgent) < 0) urgent = x;
  return {root: members[0].x, members, urgent};
}

// The task's repo: the folder most of its sessions run in.
function repoOf(rows) {
  const n = new Map();
  for (const x of rows) {
    const r = (x.cwd || "").split("/").filter(Boolean).at(-1);
    if (r) n.set(r, (n.get(r) || 0) + 1);
  }
  return [...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]?.[0] || null;
}

// The blocks: a family (or, with Families "apart", each session alone), once for each lane of the
// set that one of its kinds falls in (`multi` "each"), else once in the lane of its top kind.
// `also` names the other lanes a copy is in. Folded, a red child is a block of its own, so it does not hide.
function blocksOf(rows, set, {folded, multi, families}) {
  const byId = new Map(rows.map((x) => [x.id, x]));
  const apart = families === "apart";
  const heads = rows.filter((x) => apart || !(x.parentId && byId.has(x.parentId)) || (folded && TIER[topKind(x)] <= RED_TIER));
  const laneOfKind = (k) => set.find((l) => l.kinds.includes(k));
  return heads.flatMap((head) => {
    const fam = family(rows, head.id, {folded: folded || apart});
    const lanes = [...new Set((multi === "each" ? kindsOf(fam.urgent) : [topKind(fam.urgent)]).map(laneOfKind))];
    return lanes.map((l) => ({...fam, lane: l.key, colour: l.colour, also: lanes.filter((o) => o !== l).map((o) => o.title)}));
  });
}

// A forgotten parent (`missingParent`, the label saved when it went) is a ghost card before the
// blocks of its children: one card for a run of blocks that name the same parent. A reference
// only: nothing to pick, drag or assign.
export function ghostRuns(blocks) {
  const out = [];
  for (const b of blocks) {
    const ghost = b.root.missingParent || null, last = out.at(-1);
    if (last && (last.ghost?.sessionId ?? null) === (ghost?.sessionId ?? null)) last.blocks.push(b);
    else out.push({ghost, blocks: [b]});
  }
  return out;
}
function ghostWords(label) {
  const short = label.sessionId.slice(2, 10), says = `forgotten parent · ${short}`;
  const title = label.name || label.description || short;
  return {title, says, hint: [title, label.name ? label.description : null, [says, label.agent, label.cwd].filter(Boolean).join(" · "),
    "A reference only: not a session to open."].filter(Boolean).join("\n")};
}

// Where a drag and a collapse are kept: the lane's own key, or "*" for every lane (a layout whose
// row is one group across the lanes passes scope "every").
export const scopeKey = (scope, laneKey) => (scope === "every" ? "*" : laneKey);
export const foldKey = (scope, laneKey, groupKey) => `${scopeKey(scope, laneKey)}|${groupKey}`;

// `groups` in their order before a drag; `kept` the keys in the dragged order. A group the drag did
// not know goes last, or (`newgrp` "urgent") at its own place in the order before the drag.
// Lanes and cards use it too, by their own key.
function dragged(groups, kept, newgrp, keyOf = (g) => g.key) {
  if (!kept) return groups;
  const known = groups.filter((g) => kept.includes(keyOf(g))).sort((a, b) => kept.indexOf(keyOf(a)) - kept.indexOf(keyOf(b)));
  const fresh = groups.filter((g) => !kept.includes(keyOf(g)));
  if (newgrp !== "urgent") return [...known, ...fresh];
  const out = [...known];
  for (const g of fresh) out.splice(Math.min(groups.indexOf(g), out.length), 0, g);
  return out;
}

// Lanes and cards in a dragged order: one the drag did not know goes after the one before it.
const keptOrder = (items, kept, keyOf) => (kept ? dragged(items, mergeEvery(kept, items.map(keyOf)), "last", keyOf) : items);

// The lane's keys after `moved` is dropped before (or after) `target`.
export function moveGroup(keys, moved, target, after) {
  const out = keys.filter((k) => k !== moved);
  out.splice(out.indexOf(target) + (after ? 1 : 0), 0, moved);
  return out;
}
// Every lane: the one order, with each key of this lane it lacks put after the key shown before it,
// so a drag here keeps what a drag in another lane placed.
export function mergeEvery(prev, laneKeys) {
  const out = [...(prev || [])];
  laneKeys.forEach((k, i) => { if (!out.includes(k)) out.splice(i ? out.indexOf(laneKeys[i - 1]) + 1 : 0, 0, k); });
  return out;
}

// Where a card dropped at `to` goes. By loose end a lane is a kind and a group a task; by task the
// reverse. A card keeps its kind, so only a move to another task is an assign.
export function cardDrop(by, from, to) {
  const [kindOf, taskOf] = by === "task" ? ["group", "lane"] : ["lane", "group"];
  if (from.lane === to.lane && from.group === to.group) return {kind: "move"};
  if (from[kindOf] !== to[kindOf]) return {kind: "refuse", why: `Its loose end decides this ${kindOf}`};
  if (from.spawned) return {kind: "refuse", why: "A spawned session follows its root's task"};
  return {kind: "assign", task: to[taskOf] === UNASSIGNED ? null : to[taskOf]};
}
export const cardKey = (laneKey, groupKey) => `${laneKey}|${groupKey}`;

const NAME_WORDS = 4;
// What a collapsed group shows: a chip per kind (`[kind, count, colour]`, by tier), a count, or the names.
export function collapsedShows(g, fold) {
  const xs = g.blocks.flatMap((b) => b.members.map((m) => m.x));
  if (fold === "count") return {text: `${xs.length} session${xs.length === 1 ? "" : "s"}`};
  if (fold === "names") return {text: xs.map((x) => (x.line || "").split(/\s+/).slice(0, NAME_WORDS).join(" ")).join(" · ")};
  const n = new Map();
  for (const x of xs) n.set(topKind(x), (n.get(topKind(x)) || 0) + 1);
  return {chips: [...n].sort((a, b) => TIER[a[0]] - TIER[b[0]]).map(([k, c]) => [k, c, COLOUR[k]])};
}

const lastUnassigned = (a, b) => (a.key === UNASSIGNED) - (b.key === UNASSIGNED);
const byName = (a, b) => lastUnassigned(a, b) || a.name.localeCompare(b.name);

// One strategy per category (`by`). `cx` is one arrange's {set, blocks, taskKey, taskInfo}. `rank`
// is the group order before a drag, on groups already most urgent first (the sort is stable).
const CATEGORY = {
  kind: {
    lanes: (cx) => cx.set.map((l) => ({...l})),
    laneOf: (cx, b) => b.lane,
    groupOf: (cx, b) => cx.taskKey(b),
    group: (cx, k) => cx.taskInfo(k),
    rank: (o) => (o.order === "name" ? byName : lastUnassigned),
  },
  task: {
    lanes: (cx) => [...new Set(cx.blocks.map(cx.taskKey))].map(cx.taskInfo).sort(lastUnassigned)
      .map((t) => ({key: t.key, title: t.name, colour: t.colour, repo: t.repo})),
    laneOf: (cx, b) => cx.taskKey(b),
    groupOf: (cx, b) => b.lane,
    group: (cx, k) => {
      const l = cx.set.find((x) => x.key === k);
      return {key: k, name: l.title, colour: l.colour, repo: null, task: false};
    },
    rank: (o) => {
      const setOrder = laneSet(o).map((l) => l.key);
      return (a, b) => setOrder.indexOf(a.key) - setOrder.indexOf(b.key);
    },
  },
};
const categoryOf = (o) => CATEGORY[o.by] || CATEGORY.kind;

// The lanes of the choices (`defaults()` for any not given), each with its groups and blocks.
// By kind: a lane per kind of the set, a group per task. By task: a lane per task, a group per
// kind, in the set's order. A spawned session follows its root's task; Unassigned is last until a drag.
// `groupOrder` {scopeKey: [group keys]} is the dragged order and `collapsed` the fold keys, both of
// one category (`by`); `scope` picks which of them a lane reads. `laneOrder` [lane keys] and
// `cardOrder` {cardKey: [root ids]} are the dragged lanes and cards; a new one goes at its own place.
export function arrange(rows, tasks, opts = {}) {
  const o = {...defaults(), folded: false, groupOrder: {}, collapsed: [], laneOrder: null, cardOrder: {}, ...opts};
  const shut = new Set(o.collapsed);
  const set = laneSet(o);
  const byId = new Map(rows.map((x) => [x.id, x]));
  const rootOf = (x) => {
    const seen = new Set([x.id]);
    while (x.parentId && byId.has(x.parentId) && !seen.has(x.parentId)) { x = byId.get(x.parentId); seen.add(x.id); }
    return x;
  };
  const byTask = new Map(tasks.map((t) => [t.id, t]));
  const taskKey = (b) => {
    const id = rootOf(b.root).taskId;
    return byTask.has(id) ? id : UNASSIGNED;
  };
  const blocks = blocksOf(rows, set, o).sort((a, b) => before(a.urgent, b.urgent));
  const repos = new Map();
  for (const b of blocks) repos.set(taskKey(b), [...(repos.get(taskKey(b)) || []), ...b.members.map((m) => m.x)]);
  const taskInfo = (k) => {
    const t = byTask.get(k);
    return {key: k, name: t ? t.name : "Unassigned", colour: t ? t.colour : "var(--task-none)",
      repo: t ? repoOf(repos.get(k)) : null, task: Boolean(t)};
  };
  const cat = categoryOf(o), cx = {set, blocks, taskKey, taskInfo};
  const order = cat.rank(o);

  const lanes = cat.lanes(cx).map((l) => {
    const mine = blocks.filter((b) => cat.laneOf(cx, b) === l.key);
    const groups = new Map();
    for (const b of mine) {
      const k = cat.groupOf(cx, b);
      if (!groups.has(k)) groups.set(k, {...cat.group(cx, k), blocks: [], count: 0, collapsed: shut.has(foldKey(o.scope, l.key, k))});
      groups.get(k).blocks.push(b);
      groups.get(k).count += b.members.length;
    }
    for (const g of groups.values()) g.blocks = keptOrder(g.blocks, o.cardOrder[cardKey(l.key, g.key)], (b) => b.root.id);
    // The blocks come most urgent first, so the groups do too; the stable sort keeps that order.
    const ranked = [...groups.values()].sort(order);
    return {...l, count: mine.length, groups: dragged(ranked, o.groupOrder[scopeKey(o.scope, l.key)], o.newgrp)};
  });
  return keptOrder(lanes, o.laneOrder, (l) => l.key).filter((l) => o.empty === "show" || l.count);
}

// The Matrix: a row per group key across the `lanes` of `arrange` (scope "every"), with `cells`
// {laneKey: group}. The rows take the group order, then the one dragged order ("*").
export function matrixRows(lanes, opts = {}) {
  const o = {...defaults(), groupOrder: {}, ...opts};
  const rows = new Map();
  for (const l of lanes) {
    for (const g of l.groups) {
      const r = rows.get(g.key);
      if (!r) { rows.set(g.key, {...g, blocks: [...g.blocks], cells: {[l.key]: g}, urgent: g.blocks[0].urgent}); continue; }
      r.cells[l.key] = g;
      r.blocks.push(...g.blocks);
      r.count += g.count;
      if (before(g.blocks[0].urgent, r.urgent) < 0) r.urgent = g.blocks[0].urgent;
    }
  }
  const ranked = [...rows.values()].sort((a, b) => before(a.urgent, b.urgent)).sort(categoryOf(o).rank(o));
  return dragged(ranked, o.groupOrder[scopeKey("every")], o.newgrp);
}

const storage = () => { try { return typeof localStorage === "undefined" ? null : localStorage; } catch { return null; } };
export function loadChoices() {
  const s = storage(), out = defaults();
  for (const c of CHOICES) {
    let v = null;
    try { v = s?.getItem(STORE + c.key) ?? null; } catch { /* no storage: the defaults */ }
    if (c.values.some(([value]) => value === v)) out[c.key] = v;
  }
  return out;
}
function keepChoice(key, value) {
  try { storage()?.setItem(STORE + key, value); } catch { /* no storage: this page load only */ }
}

// The dragged order and the collapsed groups of a category (`by`): `hage.lanes.order.<by>`
// {scopeKey: [group keys]}, `hage.lanes.collapsed.<by>` [fold keys], `hage.lanes.laneorder.<by>`
// [lane keys] and `hage.lanes.cards.<by>` {cardKey: [root ids]}.
function loadJson(key, fallback, ok) {
  try {
    const v = JSON.parse(storage()?.getItem(STORE + key) ?? "null");
    return ok(v) ? v : fallback;
  } catch { return fallback; }
}
export function loadGroups(by) {
  const order = loadJson(`order.${by}`, {}, (v) => v && typeof v === "object" && !Array.isArray(v));
  const collapsed = loadJson(`collapsed.${by}`, [], Array.isArray);
  const lanes = loadJson(`laneorder.${by}`, null, Array.isArray);
  const cards = loadJson(`cards.${by}`, {}, (v) => v && typeof v === "object" && !Array.isArray(v));
  return {order, collapsed: new Set(collapsed), lanes, cards};
}
function keepGroups(by, g) {
  try {
    storage()?.setItem(`${STORE}order.${by}`, JSON.stringify(g.order));
    storage()?.setItem(`${STORE}collapsed.${by}`, JSON.stringify([...g.collapsed]));
    if (g.lanes) storage()?.setItem(`${STORE}laneorder.${by}`, JSON.stringify(g.lanes));
    if (Object.keys(g.cards).length) storage()?.setItem(`${STORE}cards.${by}`, JSON.stringify(g.cards));
  } catch { /* no storage: this page load only */ }
}

const WHY_CAP = 28;
function cut(text, cap) {
  if (text.length <= cap) return text;
  return text.slice(0, cap - 1).replace(/\s+\S*$/, "") + "…";
}
// Crimson (`att`) is an open ask only; a red loose end's card is marked with its kind.
const needClass = (x) => (!x.needsYou ? "" : x.needsYou.kind === "ask" ? "att" : `k-${x.needsYou.kind}`);

// A part is an element kept by its key and attributes, so the keep rule places only what changed.
// Its handlers outlive the draw that made them: they read `st.now` and `st.drag` by the keys they close over.
const MARKS = ["drop-before", "drop-after", "drop-end", "refuse", "assign"];
const LANE_MARKS = ["ldrop-before", "ldrop-after"];
const unmark = (box) => box.classList.remove(...MARKS);
const below = (box, e) => { const r = box.getBoundingClientRect(); return e.clientY > r.top + r.height / 2; };
const emptyNow = () => ({scope: "lane", grid: false, lanes: [], byLane: new Map(), byGroup: new Map(), cards: [],
  scrollerOf: new Map(), rowNames: null, laneBoxes: [], wires: null});

function beginDrag(st, d, e, image) {
  st.drag = d;
  st.c.hold(true);
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", d.type);
  if (image) { e.dataTransfer.setDragImage?.(image, 20, 14); image.classList.add("dragging"); }
}
function endDrag(st) {
  for (const node of st.nodes.values()) node.classList.remove(...MARKS, ...LANE_MARKS, "dragging");
  st.drag = null;
  st.c.hold(false);
  st.redraw();
}

// Folds (or opens) the groups at `pairs` ([lane key, group key]) in the drag and collapse scope.
function foldGroups(st, shut, pairs) {
  const kept = st.groups();
  for (const [lk, gk] of pairs) {
    const k = foldKey(st.now.scope, lk, gk);
    if (shut) kept.collapsed.add(k); else kept.collapsed.delete(k);
  }
  st.keep();
  st.redraw();
}
const laneShut = (st, l) => (st.now.grid ? st.groups().collapsed.has(`lane:${l.key}`)
  : l.groups.length > 0 && l.groups.every((g) => g.collapsed));
function foldLane(st, lk) {
  const l = st.now.byLane.get(lk), shut = laneShut(st, l);
  if (!st.now.grid) { foldGroups(st, !shut, l.groups.map((g) => [lk, g.key])); return; }
  const kept = st.groups();
  if (shut) kept.collapsed.delete(`lane:${lk}`); else kept.collapsed.add(`lane:${lk}`);
  st.keep();
  st.redraw();
}
function collapseAll(st, shut) {
  if (!shut) for (const k of [...st.groups().collapsed]) if (k.startsWith("lane:")) st.groups().collapsed.delete(k);
  foldGroups(st, shut, st.now.lanes.flatMap((l) => l.groups.map((g) => [l.key, g.key])));
}

// A card drop on a box of group (lk, gk): on a block (`rootId`, the block it lands on) or on the group's end.
function cardTarget(st, box, lk, gk, rootId) {
  const verdict = () => cardDrop(st.choices.by, st.drag.from, {lane: lk, group: gk});
  box.addEventListener("dragover", (e) => {
    if (st.drag?.type !== "card") return;
    e.stopPropagation();
    unmark(box);
    const v = verdict();
    if (v.kind === "move" && rootId === st.drag.from.root) return;
    e.preventDefault();
    box.classList.add(v.kind === "move" ? (!rootId ? "drop-end" : below(box, e) ? "drop-after" : "drop-before") : v.kind);
  });
  box.addEventListener("dragleave", () => unmark(box));
  box.addEventListener("drop", (e) => {
    if (st.drag?.type !== "card") return;
    e.stopPropagation();
    e.preventDefault();
    unmark(box);
    const v = verdict(), from = st.drag.from, {l, g} = st.now.byGroup.get(cardKey(lk, gk));
    const placed = (ids) => {
      const out = ids.filter((id) => id !== from.root);
      out.splice(rootId ? out.indexOf(rootId) + (below(box, e) ? 1 : 0) : out.length, 0, from.root);
      return out;
    };
    const save = () => { st.groups().cards[cardKey(lk, gk)] = placed(g.blocks.map((b) => b.root.id)); };
    if (v.kind === "refuse") return st.say({text: v.why, ms: 2500});
    if (v.kind === "move") {
      if (rootId === from.root) return;
      save();
      return st.keep();
    }
    const where = st.choices.by === "task" ? l.title : g.name;
    const assign = (task, then) => st.assign(from.root, task).then(then, (err) => st.say({text: `Not assigned: ${err.message}`, ms: 2500}));
    st.say({text: `Assign “${from.name}” to task ${where}?`, actions: [
      ["Assign", () => {
        save();
        st.keep();
        assign(v.task, () => st.say({text: `Assigned to ${where}.`, actions: [["Undo", () => assign(from.task, () => st.say(null))]]}));
      }],
      ["Cancel", () => st.say(null)]]});
  });
}

// A group drop: a dragged group moves in its lane (before or after this group, by the pointer's side).
function droppable(st, box, lk, gk) {
  const after = (e) => {
    const r = box.getBoundingClientRect();
    return st.choices.layout === "swimlanes" ? e.clientX > r.left + r.width / 2 : e.clientY > r.top + r.height / 2;
  };
  const mine = () => st.drag?.type === "group" && st.drag.lane === lk && st.drag.group !== gk;
  box.addEventListener("dragover", (e) => {
    if (!mine()) return;
    e.preventDefault();
    box.classList.toggle("drop-after", after(e));
    box.classList.toggle("drop-before", !after(e));
  });
  box.addEventListener("dragleave", () => box.classList.remove("drop-before", "drop-after"));
  box.addEventListener("drop", (e) => {
    box.classList.remove("drop-before", "drop-after");
    if (!mine()) return;
    e.preventDefault();
    const keys = st.now.byLane.get(lk).groups.map((x) => x.key), sk = scopeKey(st.now.scope, lk), kept = st.groups();
    kept.order[sk] = moveGroup(sk === "*" ? mergeEvery(kept.order[sk], keys) : keys, st.drag.group, gk, after(e));
    st.keep();
  });
  return box;
}

// A lane drop lands by the lane nearest the pointer along the lanes' axis, so a drop in a gap or the
// margin counts (before the first lane makes a lane first).
function nearLane(st, e) {
  const ax = st.choices.layout === "swimlanes" ? "y" : "x", p = ax === "y" ? e.clientY : e.clientX;
  let best = null;
  for (const [key, box] of st.now.laneBoxes) {
    const r = box.getBoundingClientRect(), lo = ax === "y" ? r.top : r.left, hi = ax === "y" ? r.bottom : r.right;
    const d = p < lo ? lo - p : p > hi ? p - hi : 0;
    if (!best || d < best.d) best = {key, box, d, after: p > (lo + hi) / 2};
  }
  return best;
}
function laneDragOver(st, e) {
  if (st.drag?.type !== "lane") return;
  st.now.laneBoxes.forEach(([, b]) => b.classList.remove(...LANE_MARKS));
  const t = nearLane(st, e);
  if (!t || t.key === st.drag.lane) return;
  e.preventDefault();
  t.box.classList.add(t.after ? "ldrop-after" : "ldrop-before");
}
function laneDragDrop(st, e) {
  if (st.drag?.type !== "lane") return;
  st.now.laneBoxes.forEach(([, b]) => b.classList.remove(...LANE_MARKS));
  const t = nearLane(st, e);
  if (!t || t.key === st.drag.lane) return;
  e.preventDefault();
  const kept = st.groups();
  kept.lanes = moveGroup(mergeEvery(kept.lanes, st.now.lanes.map((l) => l.key)), st.drag.lane, t.key, t.after);
  st.keep();
}

// Message wires: from each shown card (the first of its session in view) to the wire layer.
function inView(now, x, r) {
  const s = now.scrollerOf.get(x).getBoundingClientRect();
  const left = Math.max(s.left, now.rowNames ? now.rowNames.getBoundingClientRect().right : -Infinity);
  const mx = r.left + r.width / 2, my = r.top + r.height / 2;
  return mx >= left && mx <= s.right && my >= s.top && my <= s.bottom;
}
function placeWires(el, st) {
  const now = st.now;
  if (!now.wires) return;
  const o = el.getBoundingClientRect?.();
  if (!o) return;
  const boxes = new Map();
  for (const x of now.cards) {
    const r = boxes.has(x.dataset.session) ? null : x.getBoundingClientRect?.();
    if (r?.width && inView(now, x, r)) {
      boxes.set(x.dataset.session, {x: r.left - o.left + (el.scrollLeft || 0) + r.width / 2,
        y: r.top - o.top + (el.scrollTop || 0) + r.height / 2, w: r.width, h: r.height});
    }
  }
  const g = st.c.wires?.((sid) => boxes.get(sid) || null);
  now.wires.replaceChildren(...(g ? [g] : []));
}

const pressArtifacts = (st, taskId, target) => st.c.taskBadges(taskId)
  .find((x) => x.ext === "artifacts" && x.key === "found")?.press?.(target);

export default function register(hage) {
  function toolbar(h, choices, st) {
    const seg = (c) => h("span", {class: "seg"}, c.values.map(([value, word]) =>
      h("button", {type: "button", class: choices[c.key] === value ? "on" : null, dataset: {choice: c.key, value}, text: word,
        onclick: () => st.choose(c.key, value)})));
    const menu = (c) => {
      const why = c.key === "order" && choices.by === "task" ? "By task, the groups keep the lane set's order."
        : c.key === "scope" && choices.layout === "matrix" ? "In the Matrix, drag and collapse apply to the whole row." : null;
      return h("select", {disabled: Boolean(why), title: why, dataset: {choice: c.key},
        onchange: (e) => st.choose(c.key, e.target.value)},
      c.values.map(([value, word]) => h("option", {value, selected: choices[c.key] === value, text: word})));
    };
    const opt = (c) => h("span", {class: "opt", dataset: {choice: c.key}}, h("span", {class: "lb", text: c.label}),
      c.switch ? seg(c) : menu(c));
    const allSeg = h("span", {class: "seg"}, [["collapse", "Collapse all"], ["expand", "Expand all"]].map(([which, word]) =>
      h("button", {type: "button", class: "all", dataset: {all: which}, text: word, onclick: () => st.collapseAll(which === "collapse")})));
    return h("nav", {class: "lanebar"}, CHOICES.filter((c) => c.switch).map(opt), allSeg,
      CHOICES.filter((c) => !c.switch).map(opt));
  }

  // `st`: {choices, groups (the category's dragged order and collapsed groups), choose, keep, redraw, now, drag, nodes}.
  function draw(el, c, st) {
    const h = c.html, rows = c.shown(), choices = st.choices, kept = st.groups();
    // A Matrix row is one group across every lane, so its drag and collapse are Every lane's; the
    // kept Drag and collapse choice stays for the other layouts.
    const grid = choices.layout === "matrix";
    const scope = grid ? "every" : choices.scope;
    const across = choices.layout === "swimlanes", banded = !grid;
    const opts = {...choices, scope, folded: c.children === "collapsed", groupOrder: kept.order, collapsed: [...kept.collapsed],
      laneOrder: kept.lanes, cardOrder: kept.cards};
    const lanes = rows.length ? arrange(rows, c.tasks(), opts) : [];
    const prev = st.nodes, made = new Map(), shape = `${choices.by}|${choices.layout}|${choices.wires}`;
    const now = st.now = emptyNow();
    Object.assign(now, {scope, grid, lanes});
    st.c = c;
    // A part's key is in its markup, so a new part never equals a sibling the keep rule would keep.
    const part = (key, props, kids, {tag = "div", svg = false, vars = {}, init} = {}) => {
      props = {...props, dataset: {...props.dataset, part: `${shape}|${key}`}};
      const id = `${tag}|${shape}|${key}|${JSON.stringify([props, vars], (k, v) => (typeof v === "function" ? undefined : v))}`;
      let node = prev.get(id);
      if (!node) {
        node = svg ? c.svg(tag, props) : h(tag, props);
        for (const [k, v] of Object.entries(vars)) node.style.setProperty(k, v);
        init?.(node);
      }
      made.set(id, node);
      if (kids) hage.keep(node, kids);
      return node;
    };
    const bar = toolbar(h, choices, st);
    if (!rows.length) {
      hage.keep(el, [bar, h("div", {class: "empty", text: "No session in this window."})]);
      st.nodes = made;
      return;
    }
    for (const l of lanes) {
      now.byLane.set(l.key, l);
      for (const g of l.groups) now.byGroup.set(cardKey(l.key, g.key), {l, g});
    }
    now.wires = choices.wires === "hide" ? null : part("wires", {class: "lwires"}, undefined, {tag: "svg", svg: true});

    const ghostCard = (label) => {
      const {title, says, hint} = ghostWords(label);
      return h("div", {class: "lghost", role: "img", title: hint, "aria-label": hint},
        h("div", {class: "nm", text: title}), h("div", {class: "qt", text: says}));
    };
    const artChip = (taskId) => {
      const b = c.taskBadges(taskId).find((x) => x.ext === "artifacts" && x.key === "found");
      if (!b?.data) return null;
      const clip = c.svg("svg", {viewBox: "0 0 16 16", width: 14, height: 14, "aria-hidden": "true"},
        c.svg("path", {d: "M10.6 4.6 5.9 9.3a1.4 1.4 0 0 0 2 2l5.1-5.1a2.9 2.9 0 0 0-4.1-4.1L3.8 7.2a4.3 4.3 0 0 0 6.1 6.1l4-4"}));
      return h("button", {type: "button", class: `art-chip tone-${b.tone}` + (b.data.new ? " has-new" : ""), draggable: "false",
        dataset: {task: taskId}, title: b.title, "aria-label": b.title,
        onclick: (e) => { e.stopPropagation?.(); pressArtifacts(st, taskId, e.currentTarget); }},
      clip, h("span", {class: "n", text: String(b.data.kept)}), b.data.new ? h("span", {class: "nw", text: `+${b.data.new}`}) : null);
    };

    const plateOf = (face) => {
      const ph = Number(face?.dataset?.plateH);
      return ph > 0 ? {h: ph, room: Number(face.getAttribute("height")) - ph} : null;
    };

    function card(x, depth, urgent, blockKey) {
      const pulled = c.pulled(x.id), picked = c.picked === x.id;
      const face = c.node(x.id, {under: depth > 0, view: "lanes", plain: choices.details === "plain"}) || [h("div", {class: "nm", text: x.line}), h("div", {class: "qt", text: x.said})];
      const plate = plateOf(face);
      const box = part(`${blockKey}|${x.id}|${depth}`, {class: ["lcard", depth ? "kid" : "", urgent ? "urg" : "", needClass(x), picked ? "picked" : "",
        pulled ? "dimmed" : ""].filter(Boolean).join(" "), title: pulled, dataset: {session: x.id},
      onclick: (e) => st.c.pick(x.id, e)}, [face], {vars: plate ? {"--plate-h": `${plate.h}px`} : {}});
      now.cards.push(box);
      return {box, plate};
    }

    function block(b, l, g) {
      const lk = l.key, gk = g.key, rootId = b.root.id, marked = b.urgent !== b.root;
      const key = `fam|${lk}|${gk}|${rootId}`;
      let next = 0;
      function branch(up) {
        const {x, depth} = b.members[next++];
        const {box, plate} = card(x, depth, marked && x === b.urgent, key);
        const children = [];
        while (b.members[next]?.depth > depth) children.push(branch(plate));
        return part(`${key}|branch|${x.id}`, {class: "lbranch"}, [box, children], {vars: up ? {"--up-room": `${up.room}px`} : {}});
      }
      let self = null;
      const kids = [marked ? h("div", {class: "famwhy", style: `color:${b.colour}`, text: `in this lane for its child ↓ ${cut(b.urgent.line, WHY_CAP)}`}) : null,
        branch(),
        b.also.length ? h("div", {class: "lnote", text: `also in ${b.also.join(", ")}`}) : null];
      self = part(key, {class: "fam", draggable: "true", dataset: {fam: rootId, lane: lk, group: gk},
        ondragstart: (e) => {
          // A press on a part of the node (a bead, a rail, the eraser) is that part's, never a drag.
          if (e.target?.closest?.(".xpart, .xpress")) { e.preventDefault(); return; }
          e.stopPropagation?.();
          const root = st.now.byGroup.get(cardKey(lk, gk)).g.blocks.find((x) => x.root.id === rootId).root;
          // A child of a forgotten parent is a root of its own: it takes a task of its own.
          beginDrag(st, {type: "card", from: {lane: lk, group: gk, root: rootId, name: root.line,
            task: root.taskId ?? null, spawned: Boolean(root.parentId) && !root.missingParent}}, e, self);
        },
        ondragend: () => endDrag(st)}, kids, {init: (node) => cardTarget(st, node, lk, gk, rootId)});
      return self;
    }

    // A ghost and its run of blocks are one box, so a dashed rail joins each block to the ghost.
    const blocks = (g, l) => ghostRuns(g.blocks).flatMap((r) => (r.ghost
      ? [part(`ghostrun|${l.key}|${g.key}|${r.blocks[0].root.id}`, {class: "lghostrun"}, [ghostCard(r.ghost), r.blocks.map((b) => block(b, l, g))])]
      : r.blocks.map((b) => block(b, l, g))));

    function groupHead(g, l, box) {
      const lk = l.key, gk = g.key;
      const toggle = () => foldGroups(st, !st.now.byGroup.get(cardKey(lk, gk))?.g.collapsed, [[lk, gk]]);
      return h("h3", {},
        h("span", {class: "grip", draggable: "true", title: "drag to move this group", "aria-hidden": "true", text: "⋮⋮",
          ondragstart: (e) => { e.stopPropagation?.(); beginDrag(st, {type: "group", lane: lk, group: gk}, e, box()); },
          ondragend: () => endDrag(st)}),
        h("button", {type: "button", class: "chev", "aria-expanded": String(!g.collapsed),
          "aria-label": g.collapsed ? `expand ${g.name}` : `collapse ${g.name}`, text: "▾", onclick: toggle}),
        h("i", {class: "rd", style: `background:${g.colour}`, title: g.repo || g.name}),
        h("span", {class: "nm", text: g.name, onclick: toggle}), g.repo ? h("small", {text: `· ${g.repo}`}) : null,
        choices.by === "kind" && g.task ? artChip(gk) : null, h("span", {class: "cnt", text: String(g.count)}));
    }

    function summary(g) {
      const shows = collapsedShows(g, choices.fold);
      return h("div", {class: "sum"}, shows.text ?? shows.chips.map(([kind, n, colour]) =>
        h("span", {class: "chip", style: `--kc:${colour}`, text: `${kind} ${n}`})));
    }

    // Swimlanes: a folded group is a narrow strip (no summary) that opens at a press anywhere but its grip.
    function group(g, l) {
      const lk = l.key, gk = g.key, strip = across && g.collapsed;
      const box = part(`grp|${lk}|${gk}`, {class: ["tgrp", g.collapsed ? "shut" : "", strip ? "strip" : ""].filter(Boolean).join(" "),
        dataset: {group: gk, task: g.task ? gk : null, lane: lk},
        onclick: strip ? (e) => { if (!e.target.closest(".grip")) foldGroups(st, false, [[lk, gk]]); } : null},
      [groupHead(g, l, () => box), strip ? [] : g.collapsed ? [summary(g)] : blocks(g, l)],
      {vars: {"--hue": choices.by === "task" ? l.colour : g.colour},
        init: (node) => cardTarget(st, droppable(st, node, lk, gk), lk, gk, null)});
      return box;
    }

    function laneHead(l, box) {
      const lk = l.key, shut = laneShut(st, l);
      const cnt = h("span", {class: "cnt", text: String(l.count)});
      const foldIcon = h("button", {type: "button", class: "lfold", draggable: "false", "aria-expanded": String(!shut), text: shut ? "⊞" : "⊟",
        dataset: {lane: lk}, title: shut ? "expand every group in this lane" : "collapse every group in this lane",
        "aria-label": shut ? `expand ${l.title}` : `collapse ${l.title}`,
        onclick: (e) => { e.stopPropagation?.(); foldLane(st, lk); }});
      const act = (key, text, title, run) => h("button", {type: "button", class: "lact", draggable: "false", dataset: {act: key, lane: lk},
        text, title, "aria-label": title, onclick: (e) => { e.stopPropagation?.(); run(lk, e); }});
      const acts = choices.by === "task" && lk !== UNASSIGNED
        ? [act("edit", "✎", `open the task ${l.title}`, (k, e) => st.c.editTask(k, e)),
          act("new", "+", `new session in ${l.title}`, (k, e) => st.c.newSession(k, e)), artChip(lk)] : [];
      const head = h("div", {class: banded ? "lhd banded" : "lhd", draggable: "true", title: "drag to move this lane",
        ondragstart: (e) => {
          if (e.target?.closest?.(".lfold, .lact, .art-chip")) { e.preventDefault(); return; }
          beginDrag(st, {type: "lane", lane: lk}, e, box());
        },
        ondragend: () => endDrag(st)},
      banded
        ? [h("h2", {class: "band", text: l.title}),
          h("div", {class: "lrow"}, cnt, l.repo ? h("small", {text: l.repo}) : null, h("span", {class: "gap"}), acts, foldIcon)]
        : h("div", {class: "lttl"},
          h("h2", {}, h("span", {class: "ttl"}, h("span", {text: l.title}), cnt), l.repo ? h("small", {text: `· ${l.repo}`}) : null),
          acts, foldIcon),
      l.says ? h("p", {class: "says", text: l.says}) : null);
      head.style.setProperty("--lc", l.colour);
      return head;
    }

    // Keeps the cards of a scroller: a scroll places the wires again.
    const scroller = (key, props, build) => {
      const from = now.cards.length, kids = build();
      const box = part(key, props, kids, {init: now.wires ? (node) => node.addEventListener("scroll", () => st.placeWires()) : undefined});
      for (const x of now.cards.slice(from)) now.scrollerOf.set(x, box);
      return box;
    };
    function laneBox(l, kids) {
      let box = null;
      const head = laneHead(l, () => box);
      box = part(`lane|${l.key}`, {class: `lane${l.count ? "" : " empty"}`, dataset: {lane: l.key}}, [head, kids], {tag: "section"});
      now.laneBoxes.push([l.key, box]);
      return box;
    }

    const columns = () => scroller(`columns`, {class: "lanes columns"}, () => lanes.map((l) => laneBox(l, l.groups.map((g) => group(g, l)))));
    const swimlanes = () => part("swimlanes", {class: "lanes swimlanes"}, lanes.map((l) =>
      laneBox(l, scroller(`row|${l.key}`, {class: "row"}, () => l.groups.map((g) => group(g, l))))));
    const matrix = () => {
      const all = {key: "*", groups: matrixRows(lanes, opts)};
      now.byLane.set("*", all);
      for (const r of all.groups) {
        now.byGroup.set(cardKey("*", r.key), {l: all, g: r});
        for (const l of lanes) now.byGroup.set(cardKey(l.key, r.key), {l, g: r.cells[l.key] || {key: r.key, name: r.name, blocks: []}});
      }
      const heads = lanes.map((l) => {
        let th = null;
        const head = laneHead(l, () => th);
        th = part(`mhead|${l.key}`, {class: "mhead", dataset: {lane: l.key}}, [head], {tag: "th"});
        now.laneBoxes.push([l.key, th]);
        return th;
      });
      const headRow = part("mhead-row", {}, [h("th", {class: "corner"}), heads], {tag: "tr"});
      const row = (r) => {
        let tr = null;
        const rowHead = part(`rowh|${r.key}`, {class: "tgrp rowh"}, [groupHead(r, all, () => tr), r.collapsed ? summary(r) : null], {tag: "th"});
        now.rowNames ||= rowHead;
        const cells = lanes.map((l) => {
          const g = r.cells[l.key];
          const shut = r.collapsed || kept.collapsed.has(`lane:${l.key}`);
          return part(`cell|${r.key}|${l.key}`, {class: "cell", dataset: {lane: l.key, group: r.key}},
            g ? (shut ? [h("span", {class: "n", text: String(g.count)})] : blocks(g, l)) : [],
            {tag: "td", init: (node) => cardTarget(st, node, l.key, r.key, null)});
        });
        tr = part(`row|${r.key}`, {class: r.collapsed ? "mrow shut" : "mrow", dataset: {group: r.key, task: r.task ? r.key : null}},
          [rowHead, cells], {tag: "tr", vars: {"--hue": r.colour}, init: (node) => droppable(st, node, "*", r.key)});
        return tr;
      };
      return scroller("matrix", {class: "lanes matrix"}, () => [part("table", {}, [
        part("thead", {}, [headRow], {tag: "thead"}),
        part("tbody", {}, all.groups.map(row), {tag: "tbody"})], {tag: "table"})]);
    };

    const toast = st.toast ? h("div", {class: "ltoast", role: "status"}, h("span", {text: st.toast.text}),
      (st.toast.actions || []).map(([word, act]) => h("button", {type: "button", text: word, onclick: act}))) : null;
    const body = grid ? matrix() : across ? swimlanes() : columns();
    hage.keep(el, [bar, body, toast, now.wires]);
    st.nodes = made;
    placeWires(el, st);
    if (now.wires && typeof requestAnimationFrame === "function") requestAnimationFrame(() => st.placeWires());
  }

  // Order 5: after the Constellation, before the Ledger (10).
  hage.view({key: "lanes", title: "Lanes", order: 5, mount: (el, ctx) => {
    const choices = loadChoices(), byCategory = {};
    let last = ctx;
    const st = {
      choices,
      nodes: new Map(), drag: null, c: ctx, now: emptyNow(),
      groups: () => (byCategory[choices.by] ||= loadGroups(choices.by)),
      keep: () => keepGroups(choices.by, st.groups()),
      redraw: () => draw(el, last, st),
      choose: (key, value) => { choices[key] = value; keepChoice(key, value); st.redraw(); },
      collapseAll: (shut) => collapseAll(st, shut),
      toast: null,
      // A line at the foot of the view; an ask (with actions) stays 10 s, a note `ms`.
      say: (t) => {
        clearTimeout(st.toastTimer);
        st.toast = t;
        if (t) st.toastTimer = setTimeout(() => { st.toast = null; st.redraw(); }, t.ms || 10000);
        st.redraw();
      },
      assign: (sessionId, task) => hage.core.call("session.assign", {sessionId, task}),
      placeWires: () => placeWires(el, st),
    };
    el.addEventListener("dragover", (e) => laneDragOver(st, e));
    el.addEventListener("drop", (e) => laneDragDrop(st, e));
    const placeWiresOnResize = typeof ResizeObserver === "function" ? new ResizeObserver(() => st.placeWires()) : null;
    placeWiresOnResize?.observe(el);
    draw(el, ctx, st);
    return {update: (c) => { last = c; draw(el, c, st); }, dispose: () => placeWiresOnResize?.disconnect()};
  }});
}
