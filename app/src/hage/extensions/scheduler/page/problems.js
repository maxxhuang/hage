// The Needs you problems of the schedules (#842): one per schedule that the daemon's overview says
// has one (`problem`). Read by a watch on `overview`, so it runs with no view open.

export function create(hage, {open, pause, restart}) {
  const shown = new Map();

  return {
    sync(overview) {
      const wanted = new Map();
      for (const s of overview?.schedules || []) {
        if (s.problem) wanted.set(`schedule:${s.id}`, {id: s.id, problem: s.problem});
      }
      for (const key of [...shown.keys()]) {
        if (wanted.has(key)) continue;
        hage.notice("", {kind: "problem", key});
        shown.delete(key);
      }
      for (const [key, {id, problem}] of wanted) {
        if (shown.get(key) === problem.fingerprint) continue;
        const actions = [
          {label: "Open schedule", run: () => open(id)},
          {label: "Pause", run: () => pause(id)},
        ];
        if (problem.code === "kept-session-gone") actions.push({label: "Start a new kept session", run: () => restart(id)});
        hage.notice(problem.text, {kind: "problem", key, fingerprint: problem.fingerprint, actions});
        shown.set(key, problem.fingerprint);
      }
    },
  };
}
