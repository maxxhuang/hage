"use strict";
// A task opens in the session panel. Pure: what the panel shows, where, and when its form is
// built again.

const TaskPanel = (() => {
  const isNew = (view) => view?.mode === "new";
  const key = (view) => (view ? `task:${isNew(view) ? "new" : view.taskId}` : null);

  // Where the session panel shows, except that an anchored task opens in the view's place for it
  // (the Ledger: under its header), if the view gives one.
  const place = (panelPlace, hasHere) => (panelPlace === "anchored" && hasHere ? "inline" : panelPlace);

  // A poll redraws the panel; building the form again then would drop what you type.
  const stale = (shown, want) => shown.key !== want.key || shown.place !== want.place || Boolean(want.dirty);

  const PLACED = {rule: " · placed by a rule, not by you",
    extension: " · placed by the extension that created it",
    agent: " · placed by the session, in the task it made"};
  const fact = (x) => (x.task ? `${x.task}${PLACED[x.taskAssignedBy] || ""}`
    : !x.taskId && x.taskAssignedBy === "human" ? "unassigned · kept out by hand, so no rule files it"
    : "unassigned");

  // The archive press's params, read from the panel's task at the press (its form may be older).
  const archive = (view) => ({task: view.taskId, undo: Boolean(view.task?.archived)});

  return {isNew, key, place, stale, fact, archive};
})();

if (typeof module !== "undefined") module.exports = TaskPanel;
