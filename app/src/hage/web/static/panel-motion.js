"use strict";
// How the session panel comes and goes. pose() is pure: a placement and a spring value
// (0 gone, 1 shown) in, the panel's inline style out. The rest moves the real panel.

const PanelMotion = (() => {
  const clear = {transform: "", opacity: "", transformOrigin: ""};
  const seen = (v) => String(Math.max(0, Math.min(1, v)));

  function pose(placement, v, {side, arrowX, arrowY} = {}) {
    if (v === 1) return {...clear};
    if (placement === "docked") return {...clear, transform: `translateX(${(1 - v) * 100}%)`};
    if (placement === "inline") return {...clear, transform: `translateY(${(1 - v) * -8}px)`, opacity: seen(v)};
    if (placement === "floating") return {transform: `scale(${0.94 + 0.06 * v})`, opacity: seen(v), transformOrigin: "50% 0"};
    const y = arrowY || "40px", x = arrowX || "50%";
    const origin = {right: `0 ${y}`, left: `100% ${y}`, below: `${x} 0`}[side] || "50% 0";
    return {transform: `scale(${+(0.9 + 0.1 * v).toFixed(4)})`, opacity: seen(v), transformOrigin: origin};
  }

  const PLACES = ["anchored", "floating", "docked"];
  const placementOf = (el) => PLACES.find((p) => el.classList.contains(`ctx-${p}`)) || "anchored";

  // A docked panel takes its width from the page on each frame, so the list beside it narrows with it.
  const room = (el, v) => document.documentElement.style.setProperty("--ctx-room",
    placementOf(el) === "docked" ? `${Math.round(Math.max(0, v) * el.offsetWidth)}px` : "0px");

  function paint(el, v) {
    if (el.classList.contains("ctx-sheet")) return;
    Object.assign(el.style, pose(placementOf(el), v, {side: el.dataset.side,
      arrowX: el.style.getPropertyValue("--arrow-x"), arrowY: el.style.getPropertyValue("--arrow-y")}));
    if (el.id === "ctx" || document.getElementById("ctx").hidden) room(el, v);
    // Toad's frame lies over the panel but outside it, so it follows on every frame.
    if (el.id === "ctx" && el.classList.contains("conv-wide")) placeCtx();
  }

  // An anchored panel moves to each new session's node, so it opens there again. An open
  // Conversation does not: its fade would hold back the next Toad, which is often ready at once.
  const opens = ({before, now, placement, conversation = false}) =>
    Boolean(now && (!before || (now !== before && placement === "anchored" && !conversation)));

  let spring = null, inlineKey = null;

  // drawCtx empties the panel and clears its inline style on every poll, so each draw comes here.
  // `before` is the session the panel showed before the draw; `ghost`, a copy of it then.
  function drawn(el, before, ghost) {
    if (!spring) {
      spring = Spring.make(1, (v) => paint(el, v));
      // A wider Conversation, or a resized window, changes the docked panel's width.
      new ResizeObserver(() => { if (!el.hidden) room(el, spring.value); }).observe(el);
    }
    const now = el.hidden ? null : el.dataset.key;
    if (opens({before, now, placement: placementOf(el), conversation: el.classList.contains("conv-wide")})) {
      Spring.set(spring, 0);
      Spring.to(spring, 1, {response: placementOf(el) === "docked" ? 0.4 : 0.3});
    } else if (now) {
      paint(el, spring.value);
    } else if (before) {
      room(el, 0);
      leave(ghost, spring.value);
    }
  }

  // The live panel is already empty, so a copy leaves by the way it came in.
  function leave(ghost, from) {
    if (!ghost || from <= 0 || Spring.reduced.matches) return;
    ghost.removeAttribute("id");
    ghost.hidden = false;
    ghost.inert = true;
    ghost.setAttribute("aria-hidden", "true");
    ghost.classList.add("ctx-ghost");
    document.body.append(ghost);
    const sp = Spring.make(from, (v) => paint(ghost, v));
    paint(ghost, from);
    Spring.to(sp, 0, {response: 0.3, onRest: () => ghost.remove()});
  }

  function inline(el, key) {
    if (el && key !== inlineKey) {
      const sp = Spring.make(0, (v) => Object.assign(el.style, pose("inline", v)));
      Spring.set(sp, 0);
      Spring.to(sp, 1, {response: 0.3});
    }
    inlineKey = el ? key : null;
  }

  return {pose, opens, drawn, inline};
})();

if (typeof module !== "undefined") module.exports = PanelMotion;
