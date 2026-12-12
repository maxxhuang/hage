"use strict";
// A spring in Apple's two numbers: damping ratio (1 = no overshoot) and response (seconds).
// A new target keeps the value and the speed on screen, so any motion can be turned or grabbed.

const Spring = (() => {
  const reduced = typeof matchMedia === "function"
    ? matchMedia("(prefers-reduced-motion: reduce)") : {matches: false};
  const running = new Set();
  let frame = 0, last = 0;

  const make = (value, onFrame) =>
    ({value, velocity: 0, target: value, damping: 1, response: 0.4, onFrame, onRest: null});

  function step(sp, dt) {
    const k = (2 * Math.PI / sp.response) ** 2, c = 4 * Math.PI * sp.damping / sp.response;
    const n = Math.max(1, Math.ceil(dt * 480));
    for (let i = 0; i < n; i++) {
      sp.velocity += (-k * (sp.value - sp.target) - c * sp.velocity) * (dt / n);
      sp.value += sp.velocity * (dt / n);
    }
  }

  // Close enough, in the panel's units (0..1) and in pixels alike, that a stop is not seen.
  const resting = (sp) => Math.abs(sp.value - sp.target) < 0.001 && Math.abs(sp.velocity) < 0.01;

  function settle(sp) {
    running.delete(sp);
    sp.value = sp.target;
    sp.velocity = 0;
    sp.onFrame(sp.value);
    const done = sp.onRest;
    sp.onRest = null;
    if (done) done();
  }

  function to(sp, target, opts = {}) {
    sp.target = target;
    sp.damping = opts.damping ?? 1;
    sp.response = opts.response ?? 0.4;
    if (opts.velocity !== undefined) sp.velocity = opts.velocity;
    sp.onRest = opts.onRest || null;
    if (reduced.matches) { settle(sp); return; }
    running.add(sp);
    if (!frame) { last = 0; frame = requestAnimationFrame(tick); }
  }

  function set(sp, value) {
    running.delete(sp);
    sp.value = sp.target = value;
    sp.velocity = 0;
    sp.onRest = null;
    sp.onFrame(value);
  }

  // The first frame only paints: the work that started the motion is not part of it. After that a
  // slow frame moves the spring by the time it took, so a busy page skips ahead, not slows down.
  function tick(t) {
    const dt = last ? Math.min((t - last) / 1000, 0.25) : 0;
    last = t;
    for (const sp of [...running]) {
      step(sp, dt);
      if (resting(sp)) settle(sp);
      else sp.onFrame(sp.value);
    }
    frame = running.size ? requestAnimationFrame(tick) : 0;
  }

  return {make, to, set, step, resting, reduced};
})();

if (typeof module !== "undefined") module.exports = Spring;
