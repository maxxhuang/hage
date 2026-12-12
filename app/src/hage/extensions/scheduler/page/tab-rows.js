// The rows of a session's Schedules tab: the hage schedules it owns or targets, and its agent
// schedules. Pure, so the tab and its title read the same list.

import {bucketOf} from "./agenda.js";
import {ownerGroup} from "./cards.js";

export function targetOf(s) {
  const a = s.action || {};
  if (a.kind === "prompt") return a.sessionId || a.forkOf || null;
  if (a.kind === "message") return a.to || null;
  if (a.kind === "spawn") return a.forkOf || null;
  return null;
}

// "owns", "targets", "owns · targets", or null when the schedule has no part in the session.
export function roleOf(s, sid) {
  const owns = s.owner?.kind === "session" && s.owner.id === sid;
  const targets = targetOf(s) === sid;
  if (owns) return targets ? "owns · targets" : "owns";
  return targets ? "targets" : null;
}

// `model` is base.model(). The tab's own Done chip (`done`) decides whether a done schedule shows.
export function rowsOf(sid, model, {done = false} = {}) {
  const hage = model.schedules.filter((s) => done || s.state !== "done").flatMap((s) => {
    const role = roleOf(s, sid);
    return role ? [{s, role}] : [];
  });
  const agents = model.agents.filter((a) => a.sessionId === sid);
  return {hage, agents};
}

export function titleOf(rows) {
  const n = rows.hage.length + rows.agents.length;
  return n ? `Schedules ${n}` : "Schedules";
}

export function summaryOf(rows) {
  const owned = rows.hage.filter((r) => r.role.includes("owns")).length;
  const targets = rows.hage.filter((r) => r.role.includes("targets")).length;
  return `${owned} owned · ${targets} target it · ${rows.agents.length} agent`;
}

// The session crons that come back when the session resumes (#650): its asleep ones, by name.
export function resumeLineOf(agents) {
  const back = agents.filter((a) => a.state === "asleep" && a.source === "session-cron");
  if (!back.length) return null;
  const names = back.map((a) => a.prompt || a.id).join(", ");
  return `Resume brings back ${back.length} session cron${back.length === 1 ? "" : "s"}: ${names}`;
}

const UNSCHEDULED = "Not scheduled";

// The tab's rows in the chosen Look's sections. `items`: {next, zone, owner, label}, `owner` null for
// an agent schedule. Table is one list; Agenda groups by fire time; Cards groups by owner.
export function sectionsOf(look, items, now) {
  if (look === "table") return [{label: null, items}];
  const label = (item) => {
    if (look === "agenda") return item.next == null ? UNSCHEDULED : bucketOf(item.next, now, item.zone);
    return item.owner ? ownerGroup(item.owner).label : "Agent schedules";
  };
  const groups = new Map();
  for (const item of items) {
    const key = label(item);
    if (!groups.has(key)) groups.set(key, {label: key, items: []});
    groups.get(key).items.push(item);
  }
  return [...groups.values()];
}
