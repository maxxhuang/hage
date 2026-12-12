"use strict";
// The fleet page's list logic (#728): what a read asks for, how a hint's rows merge in, which rows
// the board draws, the halo rule, and when the board polls. No DOM here: tests run it under node.

const SessionList = (() => {
  const POLL_MS = 2000;
  // A windowed board reads every row this often, as a safety net that reports what it had to fix
  // (`missedHints`); a hint reads the rows it names in between (#733).
  const SLOW_REFRESH_MS = 600_000;
  const DAY = 86400;
  // Row fields that change with no event, so a full read does not count them as missed.
  // `schedules`: its next fire is derived from the daemon's clock at read time.
  const UNHINTED = ["schedules"];

  // Every row, unless the board draws a window: then the rows it can draw, with the picked one.
  function listParams({temp, view, taskView, window, settingsOpen, picked}) {
    if (view !== "constellation" || taskView || settingsOpen || window === "all") return {tempCwd: temp};
    return {tempCwd: temp, window, keep: picked ? [picked] : []};
  }

  // The rows a hint names, read in the board's window.
  const hintParams = (board, ids) => ({...listParams(board), ids});

  // Each read takes a number when it starts. A row keeps the number of the read that set it, so a read
  // that started earlier cannot put back a copy older than one a later read already brought.
  function rowClock() {
    let last = 0;
    const set = new Map();
    const takes = (id, seq) => {
      if ((set.get(id) ?? 0) > seq) return false;
      set.set(id, seq);
      return true;
    };
    return {
      start: () => ++last,
      // `ids` are the rows the read is about; null means every row. The named rows take the read's copy,
      // a named row it does not return is gone, and the other rows stay; a row it returns is always taken.
      merge(rows, fresh, ids, seq) {
        const named = ids && new Set(ids);
        const freshById = new Map(fresh.map((x) => [x.sessionId, x]));
        const had = new Set(rows.map((x) => x.sessionId));
        const out = [];
        for (const x of rows) {
          const id = x.sessionId;
          if (freshById.has(id)) out.push(takes(id, seq) ? freshById.get(id) : x);
          else if (!((named === null || named.has(id)) && takes(id, seq))) out.push(x);
        }
        for (const x of fresh) if (!had.has(x.sessionId) && takes(x.sessionId, seq)) out.push(x);
        return out;
      },
    };
  }

  // A row that was in the last read wrote since it. A row the window had left is not in it: it lights
  // when it was made before the last read and wrote since.
  function haloMoved({before, id, wrote, made, since}) {
    return before.has(id) ? wrote > before.get(id) : made < since && wrote > since;
  }

  // A windowed list lacks the rows outside its window: their spots and tray states stay.
  const shouldPrune = ({windowed}) => !windowed;

  // Each field of a held row that the full read's copy changed: a change no hint brought. A row only one
  // side has is left out (it entered or left the window), and so is a row in `hinted`, named by a hint
  // since the full read started or still being read.
  function missedHints(held, fresh, hinted) {
    const freshById = new Map(fresh.map((x) => [x.sessionId, x]));
    const out = [];
    for (const x of held) {
      const y = freshById.get(x.sessionId);
      if (!y || hinted.has(x.sessionId)) continue;
      for (const field of new Set([...Object.keys(x), ...Object.keys(y)])) {
        if (UNHINTED.includes(field)) continue;
        if (JSON.stringify(x[field]) !== JSON.stringify(y[field])) out.push({sessionId: x.sessionId, field});
      }
    }
    return out;
  }

  // The full read's check (#733). A change the read saw can have its hint still on the way (the daemon
  // sends hints 250 ms apart at most), so each read compares HINT_SETTLE_MS after it answers, and skips
  // every id a hint named from its start until then.
  const HINT_SETTLE_MS = 1000;
  function hintAudit({report, later = setTimeout}) {
    const open = new Set();
    return {
      hinted(ids) { for (const seen of open) for (const id of ids) seen.add(id); },
      started() {
        const seen = new Set();
        open.add(seen);
        return {
          // `held`: the page's rows before the read merged in; `skip`: ids not answered yet.
          finished(held, fresh, skip) {
            for (const id of skip) seen.add(id);
            later(() => {
              open.delete(seen);
              const missed = missedHints(held, fresh, seen);
              if (missed.length) report(missed);
            }, HINT_SETTLE_MS);
          },
          dropped() { open.delete(seen); },
        };
      },
    };
  }

  // Silent: alive, and no write for more than a day. Derived from the clock at each draw; the daemon's
  // `session_window.silent` is the same rule, and tests/fixtures/silent.json holds the cases both pass.
  const silent = (row, now) => row.liveness === "alive" && now - (row.lastActivityAt || 0) > DAY;

  // How often each timer runs: every board polls its asks; a windowed one reads every row each SLOW_REFRESH_MS.
  const pollPlan = ({windowed}) => ({asksMs: POLL_MS, fullMs: windowed ? SLOW_REFRESH_MS : POLL_MS});

  // The rows a `sessions.changed` hint reads. A sweep's `all` reads none: the slow read brings the
  // fields that have no event, and a board that polls every row needs no hint.
  const changedRead = (hint) => hint.ids ?? [];

  // Hint reads, one at a time: the ids that come in while one is in flight go in the next read.
  function puller({read, apply, fail, clock}) {
    const want = new Set();
    let busy = false;
    let reading = [];
    async function run() {
      if (busy || !want.size) return;
      const ids = [...want];
      want.clear();
      busy = true;
      reading = ids;
      const seq = clock.start();
      try {
        apply(await read(ids), ids, seq);
      } catch (error) {
        fail(error, ids);
      } finally {
        busy = false;
        reading = [];
        run();
      }
    }
    return {
      ask(ids) {
        for (const id of ids) want.add(id);
        run();
      },
      pending: () => [...want],
      // The ids waiting for a read, and the ids of the read in flight.
      unanswered: () => [...new Set([...reading, ...want])],
    };
  }

  // The page's hint reads: a read's rows go into `page.list`; `page.asks` holds the ids asked for and
  // not yet answered, `page.absent` the ids the daemon did not return. A failed read leaves its ids in
  // `asks`, so they are not read again until a full read clears the set.
  function hintReads({read, page, applied, fail}) {
    return puller({
      read,
      clock: page.clock,
      fail,
      apply(got, ids, seq) {
        if (!page.list) return;
        for (const id of ids) page.asks.delete(id);
        for (const id of ids) if (!got.sessions.some((x) => x.sessionId === id)) page.absent.add(id);
        page.list = {...page.list, sessions: page.clock.merge(page.list.sessions, got.sessions, ids, seq), tasks: got.tasks};
        applied();
      },
    });
  }

  // A row an extension asked for that the page does not hold is read once, by id.
  function askRow(page, id, reads) {
    if (page.asks.has(id) || page.absent.has(id)) return;
    page.asks.add(id);
    reads.ask([id]);
  }

  // Whether a row is drawn in `window`: the page's exact cut. The daemon's `session_window.page_shows`
  // is the same rule; tests/fixtures/page_shows.json holds the cases both pass.
  function shows(row, {window, now, waiting}) {
    if (row.archived) return false;
    if (row.liveness === "alive" || waiting || row.interrupted) return true;
    // Until its agent is seen running, a pane session has written nothing, and would be hidden.
    if (row.runsIn === "pane" && !row.transcript && now - (row.createdAt || 0) < DAY) return true;
    if (window === "live") return false;
    if (window === "all") return true;
    const span = window === "24h" ? DAY : 7 * DAY;
    return (row.lastActivityAt || 0) >= now - span;
  }

  return {POLL_MS, SLOW_REFRESH_MS, UNHINTED, listParams, hintParams, rowClock, haloMoved, shouldPrune, pollPlan, changedRead, puller, hintReads, askRow, shows, missedHints, hintAudit, HINT_SETTLE_MS, silent};
})();

if (typeof module !== "undefined") module.exports = SessionList;
