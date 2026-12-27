// The clock on a session that a schedule started: a top-left corner mark, after the start mark.

// The mark of a session a schedule started, or none. The icon is drawn in a 12-unit box.
export function marks(session) {
  const by = session.startedBy;
  if (!by || by.extension !== "scheduler") return [];
  return [{
    key: "clock",
    title: `started by schedule ${by.label || ""}`.trim(),
    icon: (svg) => [svg("circle", {cx: 6, cy: 6, r: 4.2}), svg("path", {d: "M6 3.6V6h1.8"})],
  }];
}
