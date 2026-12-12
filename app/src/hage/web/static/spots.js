"use strict";
// Where each Constellation node is drawn. A node gets a spot from the layout once, the first
// time it is drawn; after that only a drag, a reset, or a nudge (a plate that grew into
// another) moves it. A hub spot is absolute, from the field centre; a plate spot is relative
// to its hub, so a hub drag carries its task. No DOM here: tests run it under node.

const Spots = (() => {
  const empty = () => ({sc: null, sp: null, hubs: {}, plates: {}});

  function load(text) {
    try {
      const s = JSON.parse(text);
      if (s && typeof s.hubs === "object" && typeof s.plates === "object") return {...empty(), ...s};
    } catch { /* unreadable: start again */ }
    return empty();
  }

  const dump = (store) => JSON.stringify(store);

  // Keys are the ones the field draws: "hub:<task key>" for a hub, the session id for a plate.
  function get(store, key) {
    if (key.startsWith("hub:")) return store.hubs[key.slice(4)];
    const p = store.plates[key];
    return p && [p.x, p.y];
  }

  function put(store, key, [x, y]) {
    if (key.startsWith("hub:")) store.hubs[key.slice(4)] = [x, y];
    else if (store.plates[key]) Object.assign(store.plates[key], {x, y, hand: true});
  }

  // A size or spacing change scales every spot from the field centre, so the shape stays.
  function rescale(store, sc, sp) {
    if (store.sc && store.sp && (store.sc !== sc || store.sp !== sp)) {
      const f = (sc * sp) / (store.sc * store.sp);
      for (const v of Object.values(store.hubs)) { v[0] *= f; v[1] *= f; }
      for (const v of Object.values(store.plates)) {
        v.x *= f; v.y *= f;
        if (v.w !== undefined) { v.w *= sc / store.sc; v.h *= sc / store.sc; }
      }
    }
    Object.assign(store, {sc, sp});
  }

  // A spot outlives a session that is only out of the window; it goes with the session.
  function prune(store, sessionIds, taskKeys) {
    for (const id of Object.keys(store.plates)) if (!sessionIds.has(id)) delete store.plates[id];
    for (const k of Object.keys(store.hubs)) if (k !== "unassigned" && !taskKeys.has(k)) delete store.hubs[k];
  }

  function resetTask(store, key) {
    delete store.hubs[key];
    for (const [id, p] of Object.entries(store.plates)) if (p.hub === key) delete store.plates[id];
  }

  function resetAll(store) {
    store.hubs = {};
    store.plates = {};
  }

  // Placed boxes in a grid, so a candidate is tested only against its neighbours.
  function field(cell) {
    const grid = new Map();
    const cells = (b, m, f) => {
      const x0 = Math.floor((b.x - b.w / 2 - m) / cell), x1 = Math.floor((b.x + b.w / 2 + m) / cell);
      const y0 = Math.floor((b.y - b.h / 2 - m) / cell), y1 = Math.floor((b.y + b.h / 2 + m) / cell);
      for (let i = x0; i <= x1; i++) for (let j = y0; j <= y1; j++) if (f(i + "," + j) === false) return false;
      return true;
    };
    const clash = (b, c, m) => !(Math.abs(b.x - c.x) * 2 >= b.w + c.w + 2 * m || Math.abs(b.y - c.y) * 2 >= b.h + c.h + 2 * m);
    return {
      add: (b) => cells(b, 0, (k) => { (grid.get(k) || grid.set(k, []).get(k)).push(b); }),
      free: (b, m) => cells(b, m, (k) => !(grid.get(k) || []).some((c) => clash(b, c, m))),
    };
  }

  // A new task's plates, fanned out from its hub over 300° centred on `ang`.
  function arrange(items, ang, PW, PH, inner, gapR, size) {
    const pad = 8;
    // Boxes kept in a grid, so a spot is tested against its neighbours only.
    const grid = new Map(), C = Math.max(PW, ...items.map((it) => size(it).w)) + pad;
    const put = (b) => {
      for (let i = Math.floor((b.x - b.w / 2) / C); i <= Math.floor((b.x + b.w / 2) / C); i++)
        for (let j = Math.floor((b.y - b.h / 2) / C); j <= Math.floor((b.y + b.h / 2) / C); j++)
          (grid.get(i + "," + j) || grid.set(i + "," + j, []).get(i + "," + j)).push(b);
    };
    const near = (x, y) => {
      const out = [];
      for (let i = Math.floor(x / C) - 1; i <= Math.floor(x / C) + 1; i++)
        for (let j = Math.floor(y / C) - 1; j <= Math.floor(y / C) + 1; j++) out.push(...(grid.get(i + "," + j) || []));
      return out;
    };
    const boxes = {push: put};
    boxes.push({x: 0, y: -PH * 0.35, w: PW * 0.7, h: PH * 1.9});   // the hub and its label
    const clear = (x, y, w, h) => near(x, y).every((b) =>
      Math.abs(x - b.x) * 2 >= w + b.w + pad || Math.abs(y - b.y) * 2 >= h + b.h + pad);
    const out = [];
    const arc = (300 / 180) * Math.PI, base = ang - arc / 2;
    for (let k = 0, i = 0; i < items.length; k++) {
      const R = inner + gapR * k;
      const steps = Math.max(12, Math.ceil((arc * R) / (PH * 0.4)));
      for (let j = 0; j < steps && i < items.length; j++) {
        const a = base + ((j + 0.5) / steps) * arc;
        const x = Math.cos(a) * R, y = Math.sin(a) * R;
        const {w, h} = size(items[i]);
        if (!clear(x, y, w, h)) continue;
        boxes.push({x, y, w, h});
        out.push({it: items[i++], x, y, w, h});
      }
    }
    return out;
  }

  // geo: {sc, sp, PW, PH, inner, gapR, size(x) → {w, h}, order(a, b)}.
  // Returns one entry per group, in group order: {g, at, hub, placed: [{it, x, y, w, h, hand}]}.
  // Saved spots are drawn as saved; new plates and new tasks are added to `store`.
  function layout(store, groups, geo) {
    const {sc, sp, PW, PH, inner, gapR, size} = geo;
    const gap = 40 * sp, pad = 8, STEP = Math.max(24, PH * 0.75), DIRS = 8;
    const hub = {x: 0, y: -PH * 0.35, w: PW * 0.7, h: PH * 1.9};
    const boxes = field(Math.max(PW, 1));
    boxes.add({x: 0, y: 0, w: 60 * sc, h: 60 * sc});   // the fleet node

    const known = [], fresh = [];
    for (const g of groups) {
      const at = store.hubs[g.key];
      if (!at) { fresh.push(g); continue; }
      const hb = {g, at: {x: at[0], y: at[1]}, hub, placed: []};
      boxes.add({...hub, x: hb.at.x + hub.x, y: hb.at.y + hub.y});
      for (const x of g.rows) {
        const p = store.plates[x.sessionId];
        if (!p || p.hub !== g.key) continue;
        const {w, h} = size(x);
        hb.placed.push({it: x, x: p.x, y: p.y, w, h, hand: Boolean(p.hand)});
        boxes.add({x: hb.at.x + p.x, y: hb.at.y + p.y, w, h});
      }
      known.push(hb);
    }

    // A new session: the nearest free spot near its hub, outward first.
    for (const hb of known) {
      const have = new Set(hb.placed.map((p) => p.it.sessionId));
      const away = hb.at.x || hb.at.y ? Math.atan2(hb.at.y, hb.at.x) : -Math.PI / 2;
      for (const x of hb.g.rows.slice().sort(geo.order)) {
        if (have.has(x.sessionId)) continue;
        const {w, h} = size(x);
        let spot = null;
        for (let r = inner; !spot; r += STEP) {
          const n = Math.max(12, Math.ceil((2 * Math.PI * r) / STEP));
          for (let k = 0; k < n && !spot; k++) {
            const a = away + (k % 2 ? 1 : -1) * Math.ceil(k / 2) * ((2 * Math.PI) / n);
            const b = {x: hb.at.x + Math.cos(a) * r, y: hb.at.y + Math.sin(a) * r, w, h};
            if (boxes.free(b, pad) || r > 50000) spot = b;
          }
        }
        boxes.add(spot);
        const p = {it: x, x: spot.x - hb.at.x, y: spot.y - hb.at.y, w, h, hand: false};
        hb.placed.push(p);
        store.plates[x.sessionId] = {hub: hb.g.key, x: p.x, y: p.y};
      }
    }

    // A new task: its hub and plates as one shape, at the free spot nearest the centre.
    const made = fresh.map((g) => {
      const rows = g.rows.slice().sort(geo.order);
      const shapes = [];
      for (let q = 0; q < DIRS; q++) {
        const placed = arrange(rows, (q / DIRS) * 2 * Math.PI, PW, PH, inner, gapR, size);
        const all = [hub, ...placed];
        // A spread-out sample first: a spot that clashes is usually rejected within a few tests.
        shapes.push({placed, boxes: [...all.filter((_, i) => i % 16 === 0), ...all.filter((_, i) => i % 16 !== 0)]});
      }
      for (let rho = 0; ; rho += STEP) {
        const n = Math.max(1, Math.ceil((2 * Math.PI * rho) / STEP));
        for (let k = 0; k < n; k++) {
          const a = -Math.PI / 2 + (k / n) * 2 * Math.PI, x = Math.cos(a) * rho, y = Math.sin(a) * rho;
          const q = ((Math.round((a / (2 * Math.PI)) * DIRS) % DIRS) + DIRS) % DIRS;
          const moved = shapes[q].boxes.map((b) => ({x: b.x + x, y: b.y + y, w: b.w, h: b.h}));
          if (!moved.every((b) => boxes.free(b, gap)) && rho < 50000) continue;
          moved.forEach(boxes.add);
          store.hubs[g.key] = [x, y];
          const placed = shapes[q].placed.map((p) => ({...p, hand: false}));
          for (const p of placed) store.plates[p.it.sessionId] = {hub: g.key, x: p.x, y: p.y};
          return {g, at: {x, y}, hub, placed};
        }
      }
    });

    const byKey = new Map([...known, ...made].map((hb) => [hb.g.key, hb]));
    return groups.map((g) => byKey.get(g.key));
  }

  // A plate that grew since its saved size (or, with `all`, any plate) and now covers another
  // moves alone to the nearest free spot; past a short reach the rings widen, so a crowded hub
  // stays quick. A dragged plate with no saved size (an older store) is not seen as grown.
  function settle(store, hubs, sc, {all = false} = {}) {
    const pad = 8, step = 6 * sc, near = all ? 0 : 240 * sc, reach = 4000 * sc, boxes = [];
    const grew = (was, p) => (was.w === undefined ? !was.hand : Math.abs(was.w - p.w) >= 1 || Math.abs(was.h - p.h) >= 1);
    for (const hb of hubs) {
      boxes.push({x: hb.at.x + hb.hub.x, y: hb.at.y + hb.hub.y, w: hb.hub.w, h: hb.hub.h});
      for (const p of hb.placed) {
        const was = store.plates[p.it.sessionId];
        boxes.push({x: hb.at.x + p.x, y: hb.at.y + p.y, w: p.w, h: p.h, p, hb,
          changed: all || (Boolean(was) && grew(was, p))});
        if (was) Object.assign(was, {w: p.w, h: p.h});
      }
    }
    const covers = (b) => boxes.some((c) => c !== b
      && Math.abs(b.x - c.x) * 2 < b.w + c.w + pad && Math.abs(b.y - c.y) * 2 < b.h + c.h + pad);
    for (const b of boxes.filter((b) => b.changed && covers(b))) {
      if (!covers(b)) continue;
      const [x0, y0] = [b.x, b.y];
      let free = false;
      for (let r = step; r <= reach && !free; r += r < near ? step : Math.max(step, r / 12)) {
        const n = Math.min(Math.ceil((2 * Math.PI * r) / step), r < near ? Infinity : 120);
        for (let k = 0; k < n && !free; k++) {
          b.x = x0 + Math.cos((k / n) * 2 * Math.PI) * r;
          b.y = y0 + Math.sin((k / n) * 2 * Math.PI) * r;
          free = !covers(b);
        }
      }
      if (!free) [b.x, b.y] = [x0, y0];
      b.p.x = b.x - b.hb.at.x;
      b.p.y = b.y - b.hb.at.y;
      Object.assign(store.plates[b.p.it.sessionId] ?? {}, {x: b.p.x, y: b.p.y});
    }
    return hubs;
  }

  return {load, dump, get, put, rescale, prune, resetTask, resetAll, layout, settle};
})();

if (typeof module !== "undefined") module.exports = Spots;
