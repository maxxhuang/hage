"use strict";
// The keep rule for a redraw's kids. An equal old child stays, a morphable one is brought up in
// place, and the rest is placed. A kept child is never moved or removed, so its hover and a press
// on it survive the draw.

const Keep = (() => {
  const CONTROLS = "input, textarea, select";
  const controls = (el) => [...(el.matches?.(CONTROLS) ? [el] : []), ...(el.querySelectorAll?.(CONTROLS) || [])];
  const focused = (el) => controls(el).includes(el.ownerDocument?.activeElement);

  // isEqualNode ignores typed and property values, so the controls' values are compared too.
  function same(old, kid) {
    if (!old.isEqualNode(kid) || focused(old)) return false;
    const mine = controls(old), theirs = controls(kid);
    return mine.length === theirs.length
      && mine.every((c, i) => c.value === theirs[i].value && c.checked === theirs[i].checked);
  }

  // The one core. The old child a kid answers is the child at its place, or with `keyOf`, the first
  // old child with the kid's key; each old child answers one kid. A kid already in the page is placed
  // as it is, unless `own` says the kids are a redraw's own (the children of a morphed element).
  function settle(parent, kids, {morphable = () => false, keyOf = null, own = false} = {}) {
    const list = kids.flat(Infinity).filter(Boolean);
    const old = [...parent.childNodes];
    const byKey = new Map();
    if (keyOf) for (const c of old) if (keyOf(c) != null && !byKey.has(keyOf(c))) byKey.set(keyOf(c), c);
    const answered = new Set();
    const next = list.map((kid, i) => {
      const k = keyOf?.(kid);
      const c = keyOf ? (k == null ? null : byKey.get(k)) : old[i];
      if (!c || answered.has(c) || (!own && kid.parentNode)) return kid;
      answered.add(c);
      return same(c, kid) ? c : morph(c, kid, morphable);
    });
    const kept = new Set(next);
    for (const child of old) if (!kept.has(child)) child.remove();
    next.forEach((node, i) => { if (parent.childNodes[i] !== node) parent.insertBefore(node, parent.childNodes[i] || null); });
    return next;
  }

  // Brings `old` up to `kid` in place when `morphable` holds for both: its attributes, then its children.
  // Otherwise `kid` is the node to place.
  function morph(old, kid, morphable) {
    if (!old || old.nodeName !== kid.nodeName || !morphable(old) || !morphable(kid)) return kid;
    for (const {name} of [...old.attributes]) if (!kid.hasAttribute(name)) old.removeAttribute(name);
    for (const {name, value} of [...kid.attributes]) if (old.getAttribute(name) !== value) old.setAttribute(name, value);
    settle(old, [...kid.childNodes], {morphable, own: true});
    return old;
  }

  const place = (parent, kids, keyOf) => settle(parent, kids, {keyOf});
  const refresh = (parent, kids, morphable) => settle(parent, kids, {morphable});
  return {place, morph, refresh};
})();

if (typeof module !== "undefined") module.exports = Keep;
