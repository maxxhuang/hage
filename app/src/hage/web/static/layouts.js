"use strict";
// What each Layout decides about the page. Pure: settings and sizes in, a decision out.

const Layouts = (() => {
  const LIST_MIN = 320;

  // Only Inset glass lets the Panel setting place the panel; Three panes always uses the inspector,
  // Focus + sheet the sheet.
  const placement = (s) => ({panes: "docked", focus: "sheet"}[s.layout] || s.placement);

  // How wide and tall a Conversation drag may make the panel. `side` is the sidebar's width; `rail` is
  // the side column's: the sheet sits above it, every other panel stays left of it (`.ctx` max-width).
  const convRoom = (layout, win, side, rail = 0) => {
    const w = layout === "panes" ? win.w - side - LIST_MIN : win.w - 32;
    return {w: layout === "focus" ? w : Math.min(w, win.w - rail - 16), h: win.h - 32};
  };

  const fieldHeight = (win, top, below) => Math.max(320, Math.round(win - top - below));

  return {placement, convRoom, fieldHeight};
})();

if (typeof module !== "undefined") module.exports = Layouts;
