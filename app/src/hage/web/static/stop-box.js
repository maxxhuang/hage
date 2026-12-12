"use strict";
// The box of sessions a daemon stop ended: which ones Resume all takes, and what each row says.
// Pure: rows and the run in, words out. The reasons are the daemon's.

const StopBox = (() => {
  const RUN = {waiting: "waits to resume", busy: "resuming…", done: "resumed", failed: "not resumed"};

  const toResume = (rows) => rows.filter((x) => x.resumable);

  // `null`: the row's own stop text.
  function rowState(x, run) {
    const state = run?.rows.get(x.sessionId);
    if (RUN[state]) return RUN[state];
    if (x.interrupted?.notResumed) return `not resumed: ${x.interrupted.notResumed}`;
    if (!x.resumable) return x.notResumableReason;
    return null;
  }

  return {toResume, rowState};
})();

if (typeof module !== "undefined") module.exports = StopBox;
