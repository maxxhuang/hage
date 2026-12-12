"use strict";
// A Needs you item flies to its session's node, in whatever view is shown (#628): every scroller
// that holds the node (the Constellation's field, a Lanes column row, the window) pans it to the
// centre of what you can see, as far as each can; a copy of the item flies onto the node's
// plate; and the plate pulses (as prototype #260). panTo() is pure; aim() measures by applying
// each scroller's move and putting it back, so it leaves the page where it found it.

const NodeFlight = (() => {
  const PULSE_MS = 1400;

  // The session's plate in the view that is shown: the Constellation's leaf, or the node in a
  // Lanes card or a Ledger row.
  const plateOf = (id, root = document) => root.querySelector(`#root g.leafg[data-key="${CSS.escape(id)}"] rect.plate`)
    || root.querySelector(`#root .xview [data-session="${CSS.escape(id)}"] rect.plate`);

  // The scroll that puts the plate's centre on the seen box's centre, kept inside the scroller.
  function panTo(scroll, plate, seen, max) {
    const clamp = (v, hi) => Math.max(0, Math.min(hi, v));
    return {left: clamp(scroll.left + plate.left + plate.width / 2 - (seen.left + seen.right) / 2, max.left),
      top: clamp(scroll.top + plate.top + plate.height / 2 - (seen.top + seen.bottom) / 2, max.top)};
  }

  // What a person can see: the window less a docked panel, the side column and the sticky toolbar.
  function seenBox() {
    const ctx = document.getElementById("ctx");
    const side = document.querySelector("body > .xside");
    const top = document.querySelector("#root > .top");
    const right = Math.min(innerWidth,
      ctx && !ctx.hidden && ctx.classList.contains("ctx-docked") ? ctx.getBoundingClientRect().left : innerWidth,
      side ? side.getBoundingClientRect().left : innerWidth);
    const under = top && getComputedStyle(top).position === "sticky" ? top.getBoundingClientRect().bottom : 0;
    return {left: 0, top: Math.max(0, under), right, bottom: innerHeight};
  }

  // Every ancestor that scrolls, innermost first, then the window.
  function scrollersOf(node) {
    const out = [];
    for (let n = node.parentElement; n; n = n.parentElement) {
      const st = getComputedStyle(n);
      const can = (axis) => /auto|scroll/.test(st[axis]);
      if ((can("overflowX") && n.scrollWidth > n.clientWidth) || (can("overflowY") && n.scrollHeight > n.clientHeight)) out.push(n);
    }
    out.push(document.scrollingElement);
    return out;
  }

  // Where each scroller goes to centre the plate: each move is applied before the next scroller
  // is measured, then every scroller is put back, so the moves can run together.
  function aim(plate, scrollers, seen) {
    const moves = scrollers.map((el) => {
      const from = {left: el.scrollLeft, top: el.scrollTop};
      const to = panTo(from, plate.getBoundingClientRect(), seen,
        {left: el.scrollWidth - el.clientWidth, top: el.scrollHeight - el.clientHeight});
      el.scrollLeft = to.left;
      el.scrollTop = to.top;
      return {el, from, to: {left: el.scrollLeft, top: el.scrollTop}};
    });
    for (const m of moves) { m.el.scrollLeft = m.from.left; m.el.scrollTop = m.from.top; }
    return moves;
  }

  function ghostOf(from, label) {
    const r = from.getBoundingClientRect();
    const g = document.createElement("div");
    g.className = "flight-ghost";
    g.setAttribute("aria-hidden", "true");
    g.textContent = label;
    Object.assign(g.style, {left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`});
    document.body.append(g);
    return {g, r};
  }

  const spring = (value, response) => Object.assign(Spring.make(value, () => {}), {response});
  const still = (sp) => Math.abs(sp.value - sp.target) < 0.5 && Math.abs(sp.velocity) < 4;

  let flight = 0, pulse = null;

  // `from` is the item clicked, or null for no copy; `label` the words its copy carries. Resolves
  // false with no plate drawn, or when a newer flight took over.
  async function fly(id, from, label) {
    const run = ++flight;
    const plate = () => plateOf(id);
    const p0 = plate();
    if (!p0) return false;
    const moves = aim(p0, scrollersOf(p0), seenBox());
    const ghost = from && document.body.contains(from) && !Spring.reduced.matches ? ghostOf(from, label) : null;
    if (Spring.reduced.matches) {
      for (const m of moves) { m.el.scrollLeft = m.to.left; m.el.scrollTop = m.to.top; }
    } else {
      const runs = moves.map((m) => ({m, x: spring(m.from.left, 0.42), y: spring(m.from.top, 0.42)}));
      for (const r of runs) { r.x.target = r.m.to.left; r.y.target = r.m.to.top; }
      const gs = ghost ? [ghost.r.left, ghost.r.top, ghost.r.width, ghost.r.height].map((v) => spring(v, 0.5)) : [];
      const all = [...runs.flatMap((r) => [r.x, r.y]), ...gs];
      let last = 0;
      await new Promise((done) => {
        const frame = (t) => {
          if (run !== flight) return done();
          const dt = last ? Math.min((t - last) / 1000, 0.05) : 0;
          last = t;
          all.forEach((sp) => Spring.step(sp, dt));
          // A poll redraws the view, so the scrollers are found again each frame, in the same order.
          const els = scrollersOf(plate() || p0);
          if (els.length === runs.length) runs.forEach((r, i) => { els[i].scrollLeft = r.x.value; els[i].scrollTop = r.y.value; });
          const p = plate()?.getBoundingClientRect();
          if (ghost && p) {
            [p.left, p.top, p.width, p.height].forEach((v, k) => { gs[k].target = v; });
            // Its box moves, not a scale: a wide, flat row would squash its words onto the plate.
            const [x, y, w, h] = gs.map((sp) => sp.value);
            Object.assign(ghost.g.style, {left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px`});
            // It fades as it lands, so the plate under it shows through.
            ghost.g.style.opacity = String(Math.min(1, 0.15 + Math.hypot(x - p.left, y - p.top) / 240));
          }
          if (all.every(still)) done(); else requestAnimationFrame(frame);
        };
        requestAnimationFrame(frame);
      });
    }
    ghost?.g.remove();
    if (run !== flight) return false;
    pulse = {key: id, at: performance.now()};
    setTimeout(() => { if (pulse && performance.now() - pulse.at >= PULSE_MS) { pulse = null; marked(document); } }, PULSE_MS + 50);
    marked(document);
    return true;
  }

  // A poll redraws the plate, so each draw puts the pulse back where it is in its run. The pulse
  // rides rect.plate, the one shape every view's node shares; a Ledger row washes with it.
  function marked(root) {
    for (const el of root.querySelectorAll(".flight-pulse, .flight-wash")) el.classList.remove("flight-pulse", "flight-wash");
    if (!pulse?.key) return;
    const p = plateOf(pulse.key, root);
    if (!p) return;
    const delay = `-${Math.round(performance.now() - pulse.at)}ms`;
    p.classList.add("flight-pulse");
    p.style.setProperty("--pulse-delay", delay);
    const row = p.closest("tr[data-session]");
    if (row) {
      row.classList.add("flight-wash");
      row.style.setProperty("--pulse-delay", delay);
    }
  }

  return {panTo, aim, plateOf, fly, marked};
})();

if (typeof module !== "undefined") module.exports = NodeFlight;
