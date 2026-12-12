"use strict";
// The bottom sheet of Focus + sheet. Its position is an offset in px down from full height:
// 0 is full, offsetOf("half") is half, the sheet's height is closed. The pure part chooses
// where a drag ends; the rest moves the real panel.

const Sheet = (() => {
  const STOPS = {full: 0, half: 0.45, closed: 1};
  const clamp01 = (v) => Math.max(0, Math.min(1, v));

  const offsetOf = (stop, height) => STOPS[stop] * height;

  // Apple's projection: where a flick would come to rest, as scroll deceleration does.
  const project = (velocity, rate = 0.998) => (velocity / 1000) * rate / (1 - rate);

  const rubberband = (over, dim, c = 0.55) => (over * dim * c) / (dim + c * Math.abs(over));

  // 1:1 under the pointer; above full height it gives less and less.
  function follow(start, dy, height) {
    const y = start + dy;
    return y < 0 ? rubberband(y, height) : y;
  }

  function stopAfter(offset, velocity, height) {
    const landing = offset + project(velocity);
    const far = (stop) => Math.abs(offsetOf(stop, height) - landing);
    return Object.keys(STOPS).reduce((a, b) => (far(b) < far(a) ? b : a));
  }

  const shade = (offset, height) => clamp01(1 - offset / offsetOf("half", height));

  // Velocity (px/s) over the last 80 ms of pointer samples.
  function tracker() {
    const at = [];
    return {
      add(t, y) { at.push([t, y]); if (at.length > 6) at.shift(); },
      velocity(now) {
        const recent = at.filter(([t]) => now - t < 80);
        if (recent.length < 2) return 0;
        const [t0, y0] = recent[0], [t1, y1] = recent[recent.length - 1];
        return t1 > t0 ? (y1 - y0) / ((t1 - t0) / 1000) : 0;
      },
    };
  }

  // ---------------------------------------------------------------- the real panel

  const sheet = {el: null, spring: null, stop: null, wide: false, scrim: null};
  const height = () => sheet.el?.offsetHeight || innerHeight * 0.92;

  function paint(el, offset) {
    el.style.transform = `translateY(${offset}px)`;
    if (el !== sheet.el) return;
    tint(shade(offset, height()));
    // Toad's frame lies over the sheet but outside it, so it follows on every frame.
    if (el.classList.contains("conv-wide")) placeCtx();
  }

  function tint(alpha) {
    if (!sheet.scrim) {
      if (!alpha) return;
      sheet.scrim = document.createElement("div");
      sheet.scrim.className = "sheet-scrim";
      sheet.scrim.addEventListener("click", () => settle("closed", 0));
      document.body.append(sheet.scrim);
    }
    sheet.scrim.style.opacity = String(alpha);
    sheet.scrim.style.pointerEvents = alpha > 0.5 ? "auto" : "none";
  }

  function settle(stop, velocity) {
    sheet.stop = stop;
    // A flick carries momentum, so it may overshoot a little; a tap does not.
    Spring.to(sheet.spring, offsetOf(stop, height()), {damping: velocity ? 0.8 : 1, response: 0.3, velocity,
      onRest: stop === "closed" ? () => { if (sheet.el?.dataset.key) unpick(); } : null});
  }

  function reset() {
    if (sheet.spring) Spring.set(sheet.spring, 0);
    sheet.stop = null;
    sheet.wide = false;
    tint(0);
  }

  // drawCtx empties the panel and clears its inline style on every poll, so each draw comes here.
  // `on` is false in a layout without the sheet; `before` and `ghost` as PanelMotion.drawn.
  function drawn(el, before, ghost, on) {
    if (!on) { if (sheet.stop) reset(); return false; }
    sheet.el = el;
    sheet.spring ||= Spring.make(0, (v) => { if (sheet.el.classList.contains("ctx-sheet")) paint(sheet.el, v); });
    const now = el.hidden ? null : el.dataset.key;
    const wide = Boolean(now) && el.classList.contains("conv-wide");
    if (now && !sheet.stop) {
      Spring.set(sheet.spring, height());
      settle("half", 0);
    } else if (now) {
      paint(el, sheet.spring.value);
    } else if (before) {
      leave(ghost, sheet.spring.value);
      reset();
    }
    // Toad's prompt is at the foot of the sheet: opening the Conversation lifts it to full height.
    if (wide && !sheet.wide && now && !["full", "closed"].includes(sheet.stop)) settle("full", 0);
    sheet.wide = wide;
    return true;
  }

  // The live panel is already empty, so a copy slides down from where the sheet was.
  function leave(ghost, from) {
    const h = height();
    if (!ghost || from >= h - 1 || Spring.reduced.matches) return;
    ghost.removeAttribute("id");
    ghost.hidden = false;
    ghost.inert = true;
    ghost.setAttribute("aria-hidden", "true");
    ghost.classList.add("ctx-ghost");
    document.body.append(ghost);
    // The scrim lightens with the copy, not at once.
    const sp = Spring.make(from, (v) => { paint(ghost, v); tint(shade(v, h)); });
    paint(ghost, from);
    Spring.to(sp, h, {response: 0.3, onRest: () => ghost.remove()});
  }

  function grab(e) {
    if (e.button || e.target.closest("button")) return;
    e.preventDefault();
    const bar = e.currentTarget, h = height(), start = sheet.spring.value, y0 = e.clientY, track = tracker();
    try { bar.setPointerCapture(e.pointerId); } catch { /* a pointer the browser no longer tracks */ }
    ui.dragging = true;   // a poll's redraw would drop the bar mid-drag
    sheet.stop = "dragged";
    Spring.set(sheet.spring, start);
    track.add(e.timeStamp, e.clientY);
    const move = (m) => {
      track.add(m.timeStamp, m.clientY);
      Spring.set(sheet.spring, follow(start, m.clientY - y0, h));
    };
    const up = (u) => {
      bar.removeEventListener("pointermove", move);
      bar.removeEventListener("pointerup", up);
      bar.removeEventListener("pointercancel", up);
      ui.dragging = false;
      const v = track.velocity(u.timeStamp);
      settle(stopAfter(sheet.spring.value, v, h), v);
      if (ui.renderWaiting) render();
    };
    bar.addEventListener("pointermove", move);
    bar.addEventListener("pointerup", up);
    bar.addEventListener("pointercancel", up);
  }

  // A stop is a share of the sheet's height, so a resized window keeps the sheet at its stop.
  if (typeof addEventListener === "function") {
    addEventListener("resize", () => {
      if (sheet.spring && STOPS[sheet.stop] !== undefined) Spring.set(sheet.spring, offsetOf(sheet.stop, height()));
    });
  }

  return {offsetOf, project, follow, stopAfter, shade, tracker, drawn, grab};
})();

if (typeof module !== "undefined") module.exports = Sheet;
