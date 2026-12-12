"use strict";
// The page's list logic (#728): what a read asks for, how a hint's rows merge in, the sequence that
// keeps a late full read from putting back an older row, the halo rule, when a windowed page polls,
// which rows it draws, and that a hint read waits for the one in flight.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const SessionList = require("../../src/hage/web/static/session-list.js");

const row = (id, more = {}) => ({sessionId: id, agent: "claude", createdAt: 1000, lastActivityAt: 1000, ...more});
const tick = () => new Promise((r) => setTimeout(r, 0));

// The page's row state, as fleet.js keeps it: the list, the ids asked for, and the ids not found.
function page(rows) {
  return {list: {sessions: rows, tasks: []}, asks: new Set(), absent: new Set(), clock: SessionList.rowClock()};
}

test("the board asks for its window and the picked session; another view, a task panel, Settings and the all window ask for every row", () => {
  const board = {temp: "hide", view: "constellation", taskView: null, window: "7d", settingsOpen: false, picked: "s1"};
  assert.deepEqual(SessionList.listParams(board), {tempCwd: "hide", window: "7d", keep: ["s1"]});
  assert.deepEqual(SessionList.listParams({...board, picked: null}), {tempCwd: "hide", window: "7d", keep: []});
  assert.deepEqual(SessionList.listParams({...board, view: "ledger"}), {tempCwd: "hide"});
  assert.deepEqual(SessionList.listParams({...board, taskView: {taskId: "t1"}}), {tempCwd: "hide"});
  assert.deepEqual(SessionList.listParams({...board, settingsOpen: true}), {tempCwd: "hide"});
  assert.deepEqual(SessionList.listParams({...board, window: "all"}), {tempCwd: "hide"});
});

test("a hint's read names the ids and keeps the window of the board", () => {
  const board = {temp: "show", view: "constellation", taskView: null, window: "live", settingsOpen: false, picked: null};
  assert.deepEqual(SessionList.hintParams(board, ["s2", "s1"]), {tempCwd: "show", window: "live", keep: [], ids: ["s2", "s1"]});
  assert.deepEqual(SessionList.hintParams({...board, view: "ledger"}, ["s1"]), {tempCwd: "show", ids: ["s1"]});
});

test("a hint's rows replace the rows they name, drop a named row the daemon no longer returns, and keep the others", () => {
  const clock = SessionList.rowClock();
  const rows = [row("a", {line: "old"}), row("b"), row("c")];
  const fresh = [row("a", {line: "new"}), row("d")];
  const merged = clock.merge(rows, fresh, ["a", "b"], clock.start());
  assert.deepEqual(merged.map((x) => [x.sessionId, x.line ?? null]), [["a", "new"], ["c", null], ["d", null]]);
});

test("a row the daemon returns beside the named ones is taken as it is now, even when it was not named", () => {
  const clock = SessionList.rowClock();
  const rows = [row("parent", {name: "old"}), row("x")];
  const merged = clock.merge(rows, [row("parent", {name: "new"})], ["x"], clock.start());
  assert.deepEqual(merged.map((x) => [x.sessionId, x.name]), [["parent", "new"]]);
});

test("a full read that started before a hint read does not put back the row the hint read set", () => {
  const clock = SessionList.rowClock();
  const before = [row("a", {line: "old"})];
  const fullSeq = clock.start();
  const hintSeq = clock.start();
  const afterHint = clock.merge(before, [row("a", {line: "new"})], ["a"], hintSeq);
  const afterFull = clock.merge(afterHint, [row("a", {line: "old"})], null, fullSeq);
  assert.deepEqual(afterFull.map((x) => x.line), ["new"]);
});

test("a hint read that started before a full read that already set the row does not put back its older copy", () => {
  const clock = SessionList.rowClock();
  const hintSeq = clock.start();
  const fullSeq = clock.start();
  const afterFull = clock.merge([row("a", {line: "old"})], [row("a", {line: "new"})], null, fullSeq);
  const afterHint = clock.merge(afterFull, [row("a", {line: "old"})], ["a"], hintSeq);
  assert.deepEqual(afterHint.map((x) => x.line), ["new"]);
});

test("a full read that started before a hint read keeps the hint's row and still brings the rows the hint did not name", () => {
  const clock = SessionList.rowClock();
  const fullSeq = clock.start();
  const hintSeq = clock.start();
  const afterHint = clock.merge([row("a"), row("b")], [row("a", {line: "new"})], ["a"], hintSeq);
  const afterFull = clock.merge(afterHint, [row("a"), row("b")], null, fullSeq);
  assert.deepEqual(afterFull.map((x) => x.sessionId), ["a", "b"]);
});

test("the halo lights for a row that was in the list and wrote since, and for a row that the window had left and wrote since it was made earlier", () => {
  const before = new Map([["a", 100]]);
  const since = 500;
  assert.equal(SessionList.haloMoved({before, id: "a", wrote: 600, made: 0, since}), true);
  assert.equal(SessionList.haloMoved({before, id: "a", wrote: 100, made: 0, since}), false);
  assert.equal(SessionList.haloMoved({before, id: "b", wrote: 600, made: 100, since}), true);
  assert.equal(SessionList.haloMoved({before, id: "b", wrote: 600, made: 700, since}), false);
  assert.equal(SessionList.haloMoved({before, id: "b", wrote: 300, made: 100, since}), false);
});

test("a windowed list never prunes the spots and lineage of the rows it left out", () => {
  assert.equal(SessionList.shouldPrune({windowed: false}), true);
  assert.equal(SessionList.shouldPrune({windowed: true}), false);
});

test("a windowed board polls its asks every 2 s and reads every row each 10 min; another view polls every row every 2 s", () => {
  assert.deepEqual(SessionList.pollPlan({windowed: true}), {asksMs: 2000, fullMs: 600000});
  assert.deepEqual(SessionList.pollPlan({windowed: false}), {asksMs: 2000, fullMs: 2000});
  assert.equal(SessionList.SLOW_REFRESH_MS, 600000);
  assert.equal(SessionList.POLL_MS, 2000);
});

test("a full read reports each field of a held row that differs from the reply as a missed hint", () => {
  const held = [row("a", {name: "old", liveness: "alive"}), row("b"), row("gone")];
  const fresh = [row("a", {name: "new", liveness: "exited"}), row("b"), row("new")];
  assert.deepEqual(SessionList.missedHints(held, fresh, new Set()), [
    {sessionId: "a", field: "name"},
    {sessionId: "a", field: "liveness"},
  ]);
});

test("a field that one copy lacks, and a nested change, count as missed", () => {
  const held = [row("a", {ext: {prose: {quote: "hi"}}})];
  const fresh = [row("a", {ext: {prose: {quote: "bye"}}, branch: "main"})];
  assert.deepEqual(SessionList.missedHints(held, fresh, new Set()).map((m) => m.field), ["ext", "branch"]);
});

test("a row a hint named since the full read started is not compared: its hint read brings it", () => {
  const held = [row("a", {name: "old"})];
  const fresh = [row("a", {name: "new"})];
  assert.deepEqual(SessionList.missedHints(held, fresh, new Set(["a"])), []);
});

test("the fields with no event are not compared", () => {
  for (const field of SessionList.UNHINTED) {
    const held = [row("a", {[field]: 1})];
    const fresh = [row("a", {[field]: 2})];
    assert.deepEqual(SessionList.missedHints(held, fresh, new Set()), [], field);
  }
});

test("a hint read's ids count as in flight until it answers", async () => {
  let release;
  const read = () => new Promise((resolve) => { release = () => resolve({sessions: []}); });
  const puller = SessionList.puller({read, apply: () => {}, fail: () => {}, clock: SessionList.rowClock()});
  puller.ask(["a"]);
  puller.ask(["b"]);
  assert.deepEqual(puller.unanswered().sort(), ["a", "b"]);
  release();
  await tick();
  release();
  await tick();
  assert.deepEqual(puller.unanswered(), []);
});

test("a held row that came by a hint matches the full read after it: no miss (the hint path, end to end)", async () => {
  const p = page([row("a", {name: "old"}), row("b")]);
  const reads = SessionList.hintReads({
    read: async (ids) => ({sessions: ids.map((id) => row(id, {name: "new"})), tasks: []}),
    page: p, applied: () => {}, fail: () => {},
  });
  reads.ask(["a"]);
  await tick();
  const full = [row("a", {name: "new"}), row("b")];
  assert.deepEqual(SessionList.missedHints(p.list.sessions, full, new Set()), []);
});

// The audit's timer, run by hand.
function manualTimer() {
  const due = [];
  return {later: (fn) => due.push(fn), run: () => due.splice(0).forEach((fn) => fn())};
}

test("the audit reports a field the full read changed and no hint named", () => {
  const timer = manualTimer();
  const reports = [];
  const audit = SessionList.hintAudit({report: (m) => reports.push(m), later: timer.later});
  const read = audit.started();
  read.finished([row("a", {liveness: "alive"})], [row("a", {liveness: "exited"})], []);
  timer.run();
  assert.deepEqual(reports, [[{sessionId: "a", field: "liveness"}]]);
});

test("a hint that comes after the full read answers, for a change the read already saw, is no miss", () => {
  const timer = manualTimer();
  const reports = [];
  const audit = SessionList.hintAudit({report: (m) => reports.push(m), later: timer.later});
  const read = audit.started();
  read.finished([row("a", {name: "old"})], [row("a", {name: "new"})], []);
  audit.hinted(["a"]);
  timer.run();
  assert.deepEqual(reports, []);
});

test("the audit skips the ids still being read, and two full reads keep apart", () => {
  const timer = manualTimer();
  const reports = [];
  const audit = SessionList.hintAudit({report: (m) => reports.push(m), later: timer.later});
  const first = audit.started();
  const second = audit.started();
  audit.hinted(["b"]);
  first.finished([row("a", {name: "x"}), row("b", {name: "x"})], [row("a", {name: "y"}), row("b", {name: "y"})], ["a"]);
  second.finished([row("c", {name: "x"})], [row("c", {name: "y"})], []);
  timer.run();
  assert.deepEqual(reports, [[{sessionId: "c", field: "name"}]]);
});

test("a hint read that fails names its ids to fail", async () => {
  const failed = [];
  const puller = SessionList.puller({read: async () => { throw new Error("gone"); }, apply: () => {}, fail: (e, ids) => failed.push(ids), clock: SessionList.rowClock()});
  puller.ask(["a", "b"]);
  await tick();
  assert.deepEqual(failed, [["a", "b"]]);
});

test("the page and the Python rule call the same rows silent (tests/fixtures/silent.json)", () => {
  const cases = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "fixtures", "silent.json"), "utf8"));
  for (const c of cases.rows) {
    assert.equal(SessionList.silent(c.row, cases.now), c.silent, c.name);
  }
});

test("a sweep's changed hint reads its named rows only: it adds no full read, and the slow read brings the fields with no event", () => {
  assert.deepEqual(SessionList.changedRead({ids: ["a"], all: true}), ["a"]);
  assert.deepEqual(SessionList.changedRead({ids: [], all: true}), []);
  assert.deepEqual(SessionList.changedRead({ids: ["b"], all: false}), ["b"]);
});

test("a hint read that comes while one is in flight waits for it, then reads only the new ids", async () => {
  const reads = [];
  const applied = [];
  let release;
  const read = (ids) => new Promise((resolve) => { reads.push(ids); release = () => resolve({sessions: ids}); });
  const puller = SessionList.puller({read, apply: (got, ids) => applied.push([ids, got.sessions]), fail: () => {}, clock: SessionList.rowClock()});
  puller.ask(["a"]);
  puller.ask(["b", "a"]);
  assert.deepEqual(reads, [["a"]]);
  release();
  await tick();
  assert.deepEqual(reads, [["a"], ["b", "a"]]);
  release();
  await tick();
  assert.deepEqual(applied, [[["a"], ["a"]], [["b", "a"], ["b", "a"]]]);
  assert.deepEqual(puller.pending(), []);
});

test("a failed hint read goes to fail, and the ids it named are not read again", async () => {
  const failed = [];
  const puller = SessionList.puller({read: async () => { throw new Error("gone"); }, apply: () => {}, fail: (e) => failed.push(e.message), clock: SessionList.rowClock()});
  puller.ask(["a"]);
  await tick();
  assert.deepEqual(failed, ["gone"]);
  assert.deepEqual(puller.pending(), []);
});

test("a hint read's rows reach the page list through the real apply: the named row is replaced by the read, with no full read", async () => {
  const p = page([row("a", {line: "old"}), row("b")]);
  const reads = [];
  const hints = SessionList.hintReads({
    read: async (ids) => { reads.push(ids); return {sessions: [row("a", {line: "renamed"})], tasks: [{taskId: "t"}]}; },
    page: p,
    applied: () => {},
    fail: () => { throw new Error("no failure expected"); },
  });
  hints.ask(["a"]);
  await tick();
  assert.deepEqual(reads, [["a"]]);
  assert.deepEqual(p.list.sessions.map((x) => [x.sessionId, x.line ?? null]), [["a", "renamed"], ["b", null]]);
  assert.deepEqual(p.list.tasks, [{taskId: "t"}]);
});

test("a hint read that comes back without a named row takes the row out of the list and marks it absent", async () => {
  const p = page([row("a"), row("b")]);
  const hints = SessionList.hintReads({read: async () => ({sessions: [], tasks: []}), page: p, applied: () => {}, fail: () => {}});
  p.asks.add("a");
  hints.ask(["a"]);
  await tick();
  assert.deepEqual(p.list.sessions.map((x) => x.sessionId), ["b"]);
  assert.deepEqual([...p.absent], ["a"]);
  assert.deepEqual([...p.asks], []);
});

test("a row asked for is not asked again while its read is pending, and not again after that read fails", async () => {
  const p = page([]);
  const reads = [];
  const failed = [];
  let fail = true;
  const hints = SessionList.hintReads({
    read: async (ids) => { reads.push(ids); if (fail) throw new Error("boom"); return {sessions: [], tasks: []}; },
    page: p,
    applied: () => {},
    fail: (e) => failed.push(e.message),
  });
  SessionList.askRow(p, "x", hints);
  SessionList.askRow(p, "x", hints);
  await tick();
  SessionList.askRow(p, "x", hints);
  SessionList.askRow(p, "x", hints);
  await tick();
  assert.deepEqual(reads, [["x"]]);
  assert.deepEqual(failed, ["boom"]);
  assert.deepEqual([...p.asks], ["x"]);
});

test("after a full read clears the asks, a row is asked once more; an absent row waits for that read", async () => {
  const p = page([]);
  const reads = [];
  const hints = SessionList.hintReads({
    read: async (ids) => { reads.push(ids); return {sessions: [], tasks: []}; },
    page: p,
    applied: () => {},
    fail: () => {},
  });
  SessionList.askRow(p, "x", hints);
  await tick();
  SessionList.askRow(p, "x", hints);
  await tick();
  assert.deepEqual(reads, [["x"]]);
  p.asks.clear();
  p.absent.clear();
  SessionList.askRow(p, "x", hints);
  await tick();
  assert.deepEqual(reads, [["x"], ["x"]]);
});

test("the page and the Python rule draw the same rows in every window (tests/fixtures/page_shows.json)", () => {
  const cases = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "fixtures", "page_shows.json"), "utf8"));
  for (const c of cases.rows) {
    for (const window of cases.windows) {
      const got = SessionList.shows(c.row, {window, now: cases.now, waiting: c.waiting});
      assert.equal(got, c.want[window], `${c.name} in ${window}`);
    }
  }
});
