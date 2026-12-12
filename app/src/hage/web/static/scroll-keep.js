"use strict";
// A redraw builds new elements, or moves kept ones (extension mounts), and either way they
// come back scrolled to the top. take() notes each scrolled frame under a scope by its path;
// give() puts the frames at the same paths in the new tree back where they were.

const ScrollKeep = (() => {
  // A step is the element's data-key, else its tag and classes and which of its like siblings it is.
  function walk(el, path, visit) {
    const seen = new Map();
    for (const kid of el.children) {
      const sig = kid.dataset?.key ? `[${kid.dataset.key}]` : `${kid.tagName}.${String(kid.className?.baseVal ?? kid.className ?? "")}`;
      const n = seen.get(sig) || 0;
      seen.set(sig, n + 1);
      const at = `${path}/${sig}#${n}`;
      visit(kid, at);
      walk(kid, at, visit);
    }
  }

  function take(scope) {
    const kept = new Map();
    walk(scope, "", (el, at) => {
      if (el.scrollTop || el.scrollLeft) kept.set(at, [el.scrollLeft, el.scrollTop]);
    });
    return kept;
  }

  function give(scope, kept) {
    if (!kept?.size) return;
    walk(scope, "", (el, at) => {
      const was = kept.get(at);
      if (was) [el.scrollLeft, el.scrollTop] = was;
    });
  }

  return {take, give};
})();

if (typeof module !== "undefined") module.exports = ScrollKeep;
