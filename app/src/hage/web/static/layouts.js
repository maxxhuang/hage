"use strict";
// What each Layout decides about the page. Pure: settings and sizes in, a decision out.

const Layouts = (() => {
  const LIST_MIN = 320, PANEL_MIN = 320, CTX_MARGIN = 16;

  // Only Inset glass lets the Panel setting place the panel; Three panes always uses the inspector,
  // Focus + sheet the sheet.
  const placement = (s) => ({panes: "docked", focus: "sheet"}[s.layout] || s.placement);

  const convDragMax = (layout, win, sidebar, rail = 0) => {
    const w = layout === "panes" ? Math.max(PANEL_MIN, win.w - sidebar - LIST_MIN - rail) : win.w - 32;
    return {w: placement({layout}) === "sheet" ? w : Math.min(w, win.w - rail - CTX_MARGIN), h: win.h - 32};
  };

  const fieldHeight = (win, top, below) => Math.max(320, Math.round(win - top - below));

  return {placement, convDragMax, fieldHeight};
})();

if (typeof module !== "undefined") module.exports = Layouts;
