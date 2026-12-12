// The verbs the inspector offers for one hage schedule, from its state and its live run.

export function actionsOf(x, live) {
  return [
    live ? null : {id: "run-now", label: "Run now", cls: "act fill"},
    live ? {id: "cancel", label: "Cancel run", cls: "act stop", params: {run: live.id}} : null,
    x.state === "active" ? {id: "pause", label: "Pause"} : null,
    x.state === "paused" ? {id: "resume", label: "Resume"} : null,
    {id: "edit", label: "Edit"},
    {id: "duplicate", label: "Duplicate"},
    {id: "delete", label: "Delete…", cls: "act stop"},
  ].filter(Boolean);
}

export const envLines = (env) => Object.entries(env || {}).map(([k, v]) => `${k}=${v}`);
