// Which skill uses a session node shows, and as what. Pure: rows in, groups and sizes out.

export const ORIGINS = ["human", "model", "scheduled"];
export const RAIL_FOLD = 4, CARD_FOLD = 6;
// Unscaled sizes: the rail's top gap, a pill and its gap, the "+N more" line, a pill's width range.
export const RAIL_TOP = 6, PILL = 21, MORE_H = 16, PILL_MIN = 78, PILL_MAX = 150;

const timeOf = (u) => (u.at === null || u.at === undefined ? Infinity : u.at);
const byTime = (a, b) => (timeOf(a) === timeOf(b) ? 0 : timeOf(a) < timeOf(b) ? -1 : 1);

// All keeps every use. Recent keeps those of the newest turn: from its start when the daemon
// knows it, else those of the turn of the last use.
export function shown(row, mode) {
  const all = row.skills || [];
  if (mode === "all") return all;
  if (mode !== "recent") return [];
  const turn = row.turnStartedAt;
  if (turn) return all.filter((u) => u.at !== null && u.at !== undefined && u.at >= turn);
  const last = [...all].sort(byTime).at(-1);
  if (!last || last.turn === null || last.turn === undefined) return all;
  return all.filter((u) => u.turn === last.turn);
}

// One group per skill, at its first use. The name is the longest one the uses found.
export function group(uses) {
  const by = new Map();
  for (const u of [...uses].sort(byTime)) {
    const key = String(u.short || u.name).toLowerCase();
    let g = by.get(key);
    if (!g) by.set(key, g = {key, short: u.short || u.name, name: u.name || u.short, count: 0, origins: [], inSub: false, first: u, uses: []});
    g.count += 1;
    g.uses.push(u);
    if (!g.origins.includes(u.origin)) g.origins.push(u.origin);
    if (u.subagentId) g.inSub = true;
    if (String(u.name || "").includes(":") && !g.name.includes(":")) g.name = u.name;
  }
  return [...by.values()];
}

// A fold that would hide only one pill shows it instead.
export function rail(groups) {
  if (groups.length <= RAIL_FOLD + 1) return {rows: groups, more: []};
  return {rows: groups.slice(0, RAIL_FOLD), more: groups.slice(RAIL_FOLD)};
}

export function card(groups, all = false) {
  if (all || groups.length <= CARD_FOLD + 1) return {rows: groups, more: []};
  return {rows: groups.slice(0, CARD_FOLD), more: groups.slice(CARD_FOLD)};
}

export function railHeight(groups) {
  if (!groups.length) return 0;
  const {rows, more} = rail(groups);
  return RAIL_TOP + rows.length * PILL + (more.length ? MORE_H : 0);
}
export const railWidth = (content) => Math.min(PILL_MAX, Math.max(PILL_MIN, Math.ceil(content)));

export const total = (groups) => groups.reduce((n, g) => n + g.count, 0);
export const words = (groups) => `${groups.length} skill${groups.length === 1 ? "" : "s"} · ${total(groups)} use${total(groups) === 1 ? "" : "s"}`;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (n) => String(n).padStart(2, "0");
// The clock; with the day before it when it is not today.
export function clock(at, now = Date.now() / 1000) {
  if (at === null || at === undefined) return "–";
  const d = new Date(at * 1000), n = new Date(now * 1000), hm = `${two(d.getHours())}:${two(d.getMinutes())}`;
  const today = d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
  return today ? hm : `${MONTHS[d.getMonth()]} ${d.getDate()} ${hm}`;
}
