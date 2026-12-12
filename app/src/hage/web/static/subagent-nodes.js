"use strict";
// Subagents in core (#225): the marks in a Tray row and the legend. The marks on a node's edge,
// the list and the press are the built-in `subagents` extension's (#341). These copies go when
// the Tray slot (#317) and legend items (#315) come (#343).

const SubagentNodes = (() => {
  const T = SubagentTree;
  const subsOf = (x) => T.shown(x, settings.subagentsTree);
  const font = (px, weight = 400) => `${weight} ${px}px ${SANS}`;

  function markShape(st, cx, cy, r) {
    const shape = T.mark(st);
    if (shape === "square") {
      return [s("rect", {class: `sm sm-${st}`, x: cx - r * 0.82, y: cy - r * 0.82, width: r * 1.64, height: r * 1.64, rx: r * 0.2})];
    }
    if (shape === "cut") {
      const k = r * 0.48;
      return [s("circle", {class: `sm sm-${st}`, cx, cy, r}),
        s("path", {class: "sm-cut", d: `M${cx - k} ${cy - k}L${cx + k} ${cy + k}M${cx + k} ${cy - k}L${cx - k} ${cy + k}`,
          "stroke-width": Math.max(1, r * 0.34)})];
    }
    return [s("circle", {class: `sm sm-${st}`, cx, cy, r: shape === "ring" ? r - 0.6 : r})];
  }
  const markIcon = (st) => s("svg", {class: "sm-icon", viewBox: "0 0 12 12", width: 11, height: 11, "aria-hidden": "true"},
    markShape(st, 6, 6, 4.4));

  // A Tray row is one line: up to five marks before its state, running first, then "+N".
  function trayMarks(x, py, right, sc) {
    const subs = subsOf(x);
    if (!subs.length) return null;
    const {shown, more} = T.tray(subs), pitch = 9 * sc;
    const moreW = more ? textWidth(`+${more}`, font(9.5 * sc)) + 4 * sc : 0;
    const start = right - moreW - shown.length * pitch;
    const g = s("g", {class: "subs subs-tray"});
    shown.forEach((sub, i) => g.append(...markShape(T.stateOf(sub), start + i * pitch + 4 * sc, py, 3.3 * sc)));
    if (more) g.append(s("text", {class: "sub-more", x: right - moreW + 2 * sc, y: py + 3.3 * sc, "font-size": 9.5 * sc, text: `+${more}`}));
    return {g, start};
  }

  const legend = () => (settings.subagentsTree === "off" ? null : h("span", {class: "sub-key"}, "subagents:",
    T.STATES.map((k) => h("span", {}, markIcon(k), ` ${k}`))));

  return {trayMarks, legend};
})();
