"use strict";
// Lineage: a session hage spawned from another one, drawn under its parent. Pure: rows in, shapes out.

const Lineage = (() => {
  function index(rows) {
    const byId = new Map(rows.map((x) => [x.sessionId, x])), children = new Map();
    for (const x of rows) {
      if (!x.parentId || !byId.has(x.parentId)) continue;
      if (!children.has(x.parentId)) children.set(x.parentId, []);
      children.get(x.parentId).push(x);
    }
    for (const k of children.values()) k.sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0));
    return {byId, children};
  }

  const kids = (ix, id) => ix.children.get(id) || [];
  // A forgotten parent has no row, so its children are roots; `ghosts` stands it up as a reference.
  const parent = (ix, x) => (x.parentId ? ix.byId.get(x.parentId) || null : null);

  // MissingRef {ref: "parent" | "task", id, label}: a relative a row still names after it went,
  // with the label saved then ({sessionId, name, description, agent, cwd}, or {taskId, name,
  // description}). A reference only: nothing to open, drag or pick, and no row is moved for it.
  function missing(x) {
    const out = [];
    if (x.missingParent) out.push({ref: "parent", id: x.missingParent.sessionId, label: x.missingParent});
    if (x.missingTask) out.push({ref: "task", id: x.missingTask.taskId, label: x.missingTask});
    return out;
  }
  // One ghost per forgotten parent among `rows`: the MissingRef with `rows`, the ones that name it.
  function ghosts(rows) {
    const byParent = new Map();
    for (const x of rows) {
      const ref = missing(x).find((r) => r.ref === "parent");
      if (!ref) continue;
      if (!byParent.has(ref.id)) byParent.set(ref.id, {...ref, rows: []});
      byParent.get(ref.id).rows.push(x);
    }
    for (const g of byParent.values()) g.rows.sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0));
    return [...byParent.values()];
  }
  // What a ghost says: its saved name, else its description, else its id.
  function words(ref) {
    const l = ref.label, short = ref.id.slice(2, 10), what = ref.ref === "parent" ? "forgotten parent" : "deleted task";
    const title = l.name || l.description || short, says = `${what} · ${short}`;
    const line = [says, l.agent, l.cwd].filter(Boolean).join(" · ");
    const hint = [title, l.name ? l.description : null, line,
      ref.ref === "parent" ? "A reference only: not a session to open." : "A reference only: no task was made for it."]
      .filter(Boolean).join("\n");
    return {title, says, hint};
  }
  const descendants = (ix, id) => kids(ix, id).flatMap((k) => [k, ...descendants(ix, k.sessionId)]);
  function root(ix, x) {
    let r = x;
    while (parent(ix, r)) r = parent(ix, r);
    return r;
  }

  // Children folded: a child stands alone, on a tether of its own, when it waits on you, when it
  // is a fork, or when it runs while its parent has ended, so live work does not hide (§13).
  function alone(ix, x, waiting) {
    const p = parent(ix, x);
    return Boolean(p) && (waiting(x) || Boolean(x.forked) || (x.liveness === "alive" && p.liveness !== "alive"));
  }

  // An ancestor of a shown session is drawn too, even archived or outside the window: `pulled`.
  function drawn(ix, rows, own) {
    const pulled = new Set();
    const out = rows.filter((x) => {
      if (own(x)) return true;
      if (!descendants(ix, x.sessionId).some(own)) return false;
      pulled.add(x.sessionId);
      return true;
    });
    return {rows: out, pulled};
  }

  function taskDir(task, sessions) {
    if (!task) return null;
    if (task.launchCwd) return {cwd: task.launchCwd, from: "the task's launch directory"};
    if (task.roots?.length) return {cwd: task.roots[0], from: "the task's first root"};
    const latest = sessions.filter((x) => x.taskId === task.taskId && x.cwd)
      .sort((a, b) => (b.lastActivityAt || 0) - (a.lastActivityAt || 0))[0];
    return latest ? {cwd: latest.cwd, sessionId: latest.sessionId, from: "where its latest session works"} : null;
  }

  // A ghost plate's height and its gap to the root under it, before scaling.
  const GHOST_H = 34, GHOST_GAP = 16;

  // A root and its drawn tree, as one block the hub layout places like one plate. Each item has
  // its offset (dx, dy) from the block's centre. geo: {sc, size(x), kids(x), waiting(x),
  // badgeWidth(badge), spot(id) → a child's [dx, dy] from its parent or null, trayOpen,
  // ghost(x) → the MissingRef of the forgotten parent this root carries the ghost of, or null}.
  // The ghost is an item `{ghost}` above the root, so the layout keeps room for it.
  function block(style, x, geo) {
    const {sc} = geo, items = [], edges = [];
    const ghost = geo.ghost?.(x) || null, gh = GHOST_H * sc, gap = GHOST_GAP * sc;
    if (style === "orbit") {
      // Only the root: its children get their spots once the hub layout has placed it.
      const l = geo.size(x);
      items.push({row: x, l: 0, t: 0, w: l.w, h: l.h, depth: 0, dx: 0, dy: 0});
      let rx = 0, ry = 0;
      if (ghost) {
        items.push({ghost, l: 0, t: -gap - gh, w: l.w, h: gh, dx: 0, dy: -(l.h / 2 + gap + gh / 2)});
        ry = gap + gh;
      }
      const walk = (r, ox, oy) => {
        for (const k of geo.kids(r)) {
          const at = geo.spot(k.sessionId) || [0, 200 * sc];
          const kx = ox + at[0], ky = oy + at[1], kl = geo.size(k);
          rx = Math.max(rx, Math.abs(kx) + kl.w / 2 - l.w / 2);
          ry = Math.max(ry, Math.abs(ky) + kl.h / 2 - l.h / 2);
          walk(k, kx, ky);
        }
      };
      walk(x, 0, 0);
      return {w: l.w + 2 * rx, h: l.h + 2 * ry, items, edges, orbit: true};
    }
    if (style === "branch") {
      const gx = 46 * sc, gy = 10 * sc;
      const walk = (r, left, top, depth) => {
        const l = geo.size(r), me = {row: r, l: left, w: l.w, h: l.h, depth};
        items.push(me);
        const from = items.length;
        let y = top;
        const subs = geo.kids(r).map((k) => {
          const sub = walk(k, left + l.w + gx, y, depth + 1);
          y += sub.h + gy;
          return sub;
        });
        const kh = subs.length ? y - gy - top : 0, H = Math.max(l.h, kh);
        me.t = top + (H - l.h) / 2;
        for (const it of items.slice(from)) it.t += (H - kh) / 2;
        for (const sub of subs) edges.push({a: me, b: sub.me});
        return {h: H, me};
      };
      walk(x, 0, 0, 0);
    } else if (style === "tray") {
      const l = geo.size(x);
      items.push({row: x, l: 0, t: 0, w: l.w, h: l.h, depth: 0});
      const all = [];
      const walk = (r, depth) => { for (const k of geo.kids(r)) { all.push({row: k, depth}); walk(k, depth + 1); } };
      walk(x, 1);
      if (all.length) {
        const b = {root: x.sessionId, n: all.length, open: Boolean(geo.trayOpen), sig: all.some((d) => geo.waiting(d.row))};
        const bw = geo.badgeWidth(b);
        items.push({badge: b, l: l.w - bw, t: l.h + 3 * sc, w: bw, h: 18 * sc});
        if (b.open) {
          const ch = 24 * sc, ind = 14 * sc;
          let y = l.h + 26 * sc;
          for (const d of all) {
            const off = 10 * sc + (d.depth - 1) * ind;
            items.push({row: d.row, chip: true, l: off, t: y, w: l.w - off, h: ch, depth: d.depth});
            y += ch + 4 * sc;
          }
        }
      }
    } else {
      const ind = 26 * sc, gy = 8 * sc;
      let y = 0;
      const walk = (r, depth) => {
        const l = geo.size(r), me = {row: r, l: depth * ind, t: y, w: l.w, h: l.h, depth};
        items.push(me);
        y += l.h + gy;
        for (const k of geo.kids(r)) edges.push({a: me, b: walk(k, depth + 1), elbow: true});
        return me;
      };
      walk(x, 0);
    }
    if (ghost) items.push({ghost, l: items[0].l, t: items[0].t - gap - gh, w: items[0].w, h: gh});
    const minL = Math.min(...items.map((i) => i.l)), maxR = Math.max(...items.map((i) => i.l + i.w));
    const minT = Math.min(...items.map((i) => i.t)), maxB = Math.max(...items.map((i) => i.t + i.h));
    const cx = (minL + maxR) / 2, cy = (minT + maxB) / 2;
    for (const i of items) { i.dx = i.l + i.w / 2 - cx; i.dy = i.t + i.h / 2 - cy; }
    return {w: maxR - minL, h: maxB - minT, items, edges};
  }

  // A ghost edge: from the ghost's foot down to the top of a child's plate. Each end can be moved by
  // its own offset, so the edge follows a drag of either block.
  function ghostPath(from, to, [fx, fy] = [0, 0], [tx, ty] = [0, 0]) {
    const x1 = from.x + fx, y1 = from.y + fy + from.h / 2, x2 = to.x + tx, y2 = to.y + ty - to.h / 2, my = (y1 + y2) / 2;
    return `M${x1} ${y1} C${x1} ${my} ${x2} ${my} ${x2} ${y2}`;
  }

  // Orbit: the nearest free spot round a parent, starting at `dir` (away from the parent's own
  // parent) and trying either side of it, ring by ring.
  function orbitSpot(px, py, pl, kl, dir, boxes, sc) {
    const pad = 10 * sc, free = (b) => boxes.every((c) =>
      Math.abs(b.x - c.x) * 2 >= b.w + c.w + 2 * pad || Math.abs(b.y - c.y) * 2 >= b.h + c.h + 2 * pad);
    for (let ring = 0; ring < 30; ring++) {
      const rx = (pl.w + kl.w) / 2 + 30 * sc + ring * 40 * sc, ry = (pl.h + kl.h) / 2 + 26 * sc + ring * 22 * sc;
      const n = 12 + ring * 4;
      for (let j = 0; j < n; j++) {
        const a = dir + (j % 2 ? 1 : -1) * Math.ceil(j / 2) * ((2 * Math.PI) / n);
        const b = {x: px + Math.cos(a) * rx, y: py + Math.sin(a) * ry, w: kl.w, h: kl.h};
        if (free(b)) return b;
      }
    }
    return {x: px, y: py + (pl.h + kl.h) / 2 + 20 * sc, w: kl.w, h: kl.h};
  }

  return {index, kids, parent, descendants, root, alone, drawn, taskDir, missing, ghosts, words, block, ghostPath, orbitSpot};
})();

if (typeof module !== "undefined") module.exports = Lineage;
