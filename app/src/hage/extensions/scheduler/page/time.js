// Times and durations for the schedules page. Every time is shown in the schedule's own zone.

const MIN = 60e3;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const formats = new Map();

function parts(ts, zone) {
  if (!formats.has(zone)) {
    formats.set(zone, new Intl.DateTimeFormat("en-GB", {
      timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric",
      hour: "numeric", minute: "numeric", weekday: "short",
    }));
  }
  const out = {};
  for (const p of formats.get(zone).formatToParts(new Date(ts))) out[p.type] = p.value;
  return {
    day: Number(out.day), month: Number(out.month), year: Number(out.year),
    hour: Number(out.hour) % 24, minute: Number(out.minute), weekday: WEEKDAYS.indexOf(out.weekday),
  };
}

const two = (n) => String(n).padStart(2, "0");

export function clock(ts, zone) {
  const p = parts(ts, zone);
  return `${two(p.hour)}:${two(p.minute)}`;
}

export function day(ts, zone) {
  const p = parts(ts, zone);
  return `${WEEKDAYS[p.weekday]} ${p.day} ${MONTHS[p.month - 1]}`;
}

export function stamp(ts, zone) {
  return `${day(ts, zone)} ${clock(ts, zone)}`;
}

// "in 5 min", "in 3 h", "2 days ago", or "now" within 45 s.
export function rel(ts, now) {
  const d = ts - now, a = Math.abs(d);
  if (a < 45e3) return "now";
  const text = a < HOUR ? `${Math.round(a / MIN)} min` : a < 2 * DAY ? `${Math.round(a / HOUR)} h` : `${Math.round(a / DAY)} days`;
  return d > 0 ? `in ${text}` : `${text} ago`;
}

// A length of seconds in words: "45 s", "12 min", "3 h 5 min", "4 days".
export function span(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  const hh = Math.floor(m / 60), mm = m % 60;
  if (hh < 48) return mm ? `${hh} h ${mm} min` : `${hh} h`;
  return `${Math.round(hh / 24)} days`;
}

// A running clock: "0:42", "1:05:09".
export function elapsed(ms) {
  const t = Math.max(0, Math.floor(ms / 1000)), hh = Math.floor(t / 3600);
  const mm = Math.floor((t % 3600) / 60), ss = t % 60;
  return hh ? `${hh}:${two(mm)}:${two(ss)}` : `${mm}:${two(ss)}`;
}

export function clip(text, n) {
  const t = String(text ?? "");
  return t.length > n ? `${t.slice(0, n - 1)}…` : t;
}
