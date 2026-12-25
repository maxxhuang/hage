"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const Drive = require("../../src/hage/web/static/drive-model.js");

const claude = {agent: "claude", create: true};
const OURS = "is not in hage's OpenCode store, so hage cannot resume it";
const row = (over) => ({sessionId: "s_1", agent: "claude", drives: false, turn: null, duringTurn: null,
  pid: null, runsIn: "hage", exitedAt: 1, resumable: true, ...over});

test("a session hage drives is idle or in a turn; one it does not drive is exited, in a terminal, or out of reach", () => {
  assert.equal(Drive.mode(row({drives: true, turn: "idle"}), claude), "idle");
  assert.equal(Drive.mode(row({drives: true, turn: "running"}), claude), "turn");
  assert.equal(Drive.mode(row({}), claude), "exited");
  assert.equal(Drive.mode(row({pid: 4242, resumable: false}), claude), "terminal");
  assert.equal(Drive.mode(row({runsIn: "pane", exitedAt: null, resumable: false}), claude), "terminal");
  assert.equal(Drive.mode(row({resumable: false}), claude), "unready");
  assert.equal(Drive.mode(row({agent: "codex"}), {agent: "codex", create: false}), "cannot");
  assert.equal(Drive.mode(row({}), undefined), "cannot");
});

test("Enter sends by default and Shift+Enter makes a new line; with ⌘/Ctrl+Enter, only that sends", () => {
  const key = (over) => ({key: "Enter", shiftKey: false, metaKey: false, ctrlKey: false, isComposing: false, ...over});
  assert.equal(Drive.sends(key({}), "enter"), true);
  assert.equal(Drive.sends(key({shiftKey: true}), "enter"), false);
  assert.equal(Drive.sends(key({}), "mod"), false);
  assert.equal(Drive.sends(key({metaKey: true}), "mod"), true);
  assert.equal(Drive.sends(key({ctrlKey: true}), "mod"), true);
  assert.equal(Drive.sends(key({isComposing: true}), "enter"), false);
  assert.equal(Drive.sends(key({key: "a"}), "enter"), false);
});

test("during a turn Send keeps its label, and a note says what it does on this agent", () => {
  assert.equal(Drive.duringTurn("steer").note, "steers the turn");
  assert.equal(Drive.duringTurn("queue").note, "queued, next turn");
  assert.equal(Drive.duringTurn("interrupt").note, "interrupts the turn, then sends");
  assert.equal(Drive.duringTurn(null), null);
});

test("the trail says what a send became, from the daemon's reply", () => {
  assert.equal(Drive.outcome({sent: "started", resumed: false}), "a new turn");
  assert.equal(Drive.outcome({sent: "started", resumed: true}), "resumed, then sent");
  assert.equal(Drive.outcome({sent: "steered", resumed: false}), "steered the running turn");
  assert.equal(Drive.outcome({sent: "queued", resumed: false}), "queued · starts the next turn");
  assert.equal(Drive.outcome({sent: "interrupted", resumed: false}), "interrupted the turn, then sent");
});

test("prompts that were never sent go back to the box, before what you wrote since", () => {
  assert.equal(Drive.backToBox("", ["first", "second"]), "first\n\nsecond");
  assert.equal(Drive.backToBox("new words", ["first"]), "first\n\nnew words");
  assert.equal(Drive.backToBox("new words", []), "new words");
  assert.equal(Drive.backToBox("new words", undefined), "new words");
});

test("the state line names where the session is and what writing to it does", () => {
  assert.equal(Drive.stateLine(row({drives: true, turn: "idle"}), "idle"), "idle · waits for a prompt");
  assert.equal(Drive.stateLine(row({drives: true, turn: "running"}), "turn"), "in a turn");
  assert.equal(Drive.stateLine(row({}), "exited"), "exited · Resume and send brings it back");
  assert.equal(Drive.stateLine(row({origin: "foreign"}), "exited"),
    "exited · started outside hage; Resume and send brings it under hage");
  assert.equal(Drive.stateLine(row({pid: 7, terminal: {pane: "w1-p2"}}), "terminal"),
    "live in Herdr pane w1-p2: one writer at a time");
  assert.equal(Drive.stateLine(row({pid: 7, terminal: {tty: "ttys004"}}), "terminal"),
    "live on ttys004: one writer at a time");
  assert.equal(Drive.stateLine(row({pid: 7}), "terminal"), "live in a terminal: one writer at a time");
  assert.equal(Drive.stateLine(row({resumable: false}), "unready"),
    "not resumable yet: it has no conversation on disk");
  assert.equal(Drive.stateLine(row({resumable: false, notResumableReason: OURS}), "unready"),
    "not resumable · it is not in hage's OpenCode store, so hage cannot resume it");
  assert.equal(Drive.stateLine(row({agent: "codex"}), "cannot"), "hage cannot drive codex sessions");
});

test("after a Stop from this page the session is stopping, not live in a terminal, until its process ends", () => {
  assert.equal(Drive.mode(row({pid: 55, resumable: false}), claude, "stopping"), "stopping");
  assert.equal(Drive.mode(row({}), claude, "stopping"), "exited");
  assert.equal(Drive.mode(row({}), claude, "resuming"), "resuming");
  assert.equal(Drive.stateLine(row({pid: 55}), "stopping"), "stopping…");
});

test("a session live in a terminal offers Take over, Move to Herdr and Fork into hage from the agent's facts", () => {
  const cap = {agent: "claude", create: true, takeOver: true, moveToHerdr: true};
  const live = row({pid: 4242, resumable: false});
  assert.deepEqual(Drive.handOvers(live, cap, true), {takeOver: true, moveToHerdr: true, fork: true});
  assert.deepEqual(Drive.handOvers(live, cap, false), {takeOver: true, moveToHerdr: false, fork: true},
    "Move to Herdr only with Herdr");
  assert.equal(Drive.handOvers(row({pid: 4242, terminal: {pane: "w1:p2"}}), cap, true).moveToHerdr, false,
    "not where it runs in a pane already");
  assert.equal(Drive.handOvers(live, {...cap, takeOver: false}, true).takeOver, false);
  assert.deepEqual(Drive.handOvers(row({drives: true}), cap, true), {takeOver: false, moveToHerdr: true, fork: false});
  assert.deepEqual(Drive.handOvers(row({}), cap, true), {takeOver: false, moveToHerdr: false, fork: false});
});

test("a row that hage could not resume but for its terminal offers no Take over", () => {
  const cap = {agent: "opencode", create: true, takeOver: true, moveToHerdr: true};
  const live = row({agent: "opencode", pid: 4242, resumable: false});
  assert.equal(Drive.handOvers({...live, takeOver: false}, cap, true).takeOver, false);
  assert.equal(Drive.handOvers({...live, takeOver: true}, cap, true).takeOver, true);
  assert.equal(Drive.handOverLine({...live, takeOver: false}, Drive.handOvers({...live, takeOver: false}, cap, true)),
    "Its terminal is its one writer (pid 4242). Move it, or write to a fork.");
});

test("a row whose fork the daemon would refuse offers no Fork into hage", () => {
  const cap = {agent: "opencode", create: true, takeOver: true, moveToHerdr: true, paneViewsSharedWriter: true};
  const live = row({agent: "opencode", pid: 4242, resumable: false, takeOver: false, fork: false});
  assert.deepEqual(Drive.handOvers(live, cap, true), {takeOver: false, moveToHerdr: true, fork: false});
  assert.equal(Drive.handOverLine(live, Drive.handOvers(live, cap, true)), "Its terminal is its one writer (pid 4242). Move it.");
  assert.equal(Drive.handOvers({...live, noTerminal: true, sharedWriter: true}, cap, true).fork, false);
  assert.equal(Drive.handOvers({...live, fork: undefined}, cap, true).fork, true, "a row that does not say keeps it");
});

test("a thread codex's shared daemon writes offers only Fork into hage: hage never ends the daemon", () => {
  const cap = {agent: "codex", create: true, takeOver: true, moveToHerdr: true};
  const daemon = row({agent: "codex", pid: 40204, resumable: false, noTerminal: true, sharedWriter: true});
  assert.deepEqual(Drive.handOvers(daemon, cap, true), {takeOver: false, moveToHerdr: false, fork: true});
  const shown = row({agent: "codex", pid: 40204, resumable: false, sharedWriter: true, terminal: {tty: "ttys009"}});
  assert.deepEqual(Drive.handOvers(shown, cap, true), {takeOver: false, moveToHerdr: false, fork: true});
});

test("a session a shared process writes offers Move to Herdr only when the agent's pane just views it", () => {
  const cap = {agent: "opencode", create: true, takeOver: true, moveToHerdr: true, paneViewsSharedWriter: true};
  const service = row({agent: "opencode", pid: 7, resumable: false, noTerminal: true, sharedWriter: true});
  assert.deepEqual(Drive.handOvers(service, cap, true), {takeOver: false, moveToHerdr: true, fork: true});
  assert.equal(Drive.handOvers(service, cap, false).moveToHerdr, false, "only with Herdr");
  assert.equal(Drive.handOvers({...service, runsIn: "pane"}, cap, true).moveToHerdr, false, "not in a pane already");
  assert.equal(Drive.handOvers(service, {...cap, paneViewsSharedWriter: false}, true).moveToHerdr, false);
});

test("the hand-over line names only what is offered, and a shared writer as shared", () => {
  const all = {takeOver: true, moveToHerdr: true, fork: true};
  assert.equal(Drive.handOverLine(row({pid: 4242, terminal: {tty: "ttys003"}}), all),
    "Its terminal is its one writer (pid 4242 · tty ttys003). Take it over, move it, or write to a fork.");
  assert.equal(Drive.handOverLine(row({pid: 4242}), {takeOver: true, moveToHerdr: false, fork: true}),
    "Its terminal is its one writer (pid 4242). Take it over, or write to a fork.");
  assert.equal(Drive.handOverLine(row({agent: "codex", pid: 19057, noTerminal: true, sharedWriter: true}),
    {takeOver: false, moveToHerdr: false, fork: true}),
    "A shared codex process writes it (pid 19057), with other sessions; hage never ends it. Write to a fork.");
});

test("the state line says a thread has no known terminal, and marks an inferred pane", () => {
  assert.equal(Drive.stateLine(row({agent: "codex", pid: 40204, noTerminal: true}), "terminal"),
    "live with no known terminal: a shared codex process writes it");
  assert.equal(Drive.stateLine(row({agent: "codex", pid: 40204, noTerminal: true,
    terminal: {pane: "w7:p1", inferred: true}}), "terminal"),
    "live in Herdr pane w7:p1 (inferred: the one codex pane in its folder): one writer at a time");
});

test("the hand-over dialog says what ends, the mode it keeps, and an open turn", () => {
  const x = row({pid: 4242, terminal: {tty: "ttys004"}});
  const says = Drive.handOverSays(x, "hage", {pid: 4242, mode: "plan", modeFrom: "terminal", turnRunning: true, drives: false});
  assert.match(says[0], /process 4242 on ttys004/);
  assert.match(says[0], /terminal stays open/);
  assert.ok(says.includes("Mode: plan (kept from its terminal)."));
  assert.ok(says.includes("A turn seems to be running. It will be stopped."));
  const moved = Drive.handOverSays(row({drives: true}), "pane", {pid: null, mode: "auto", modeFrom: "hage", turnRunning: false, drives: true});
  assert.match(moved[0], /its own claude process/);
  assert.match(moved[1], /new Herdr tab/);
});

test("the dialog of a move that only opens a second view says nothing ends", () => {
  const x = row({agent: "opencode", pid: 7, sharedWriter: true});
  const says = Drive.handOverSays(x, "pane", {pid: null, endsNothing: true, mode: "default", modeFrom: "terminal", turnRunning: true, drives: false});
  assert.match(says[0], /ends nothing/);
  assert.doesNotMatch(says.join(" "), /SIGTERM|stops driving|will be stopped/);
  assert.match(says[1], /second view/);
});

test("the dialog of a hand-over that will be refused says why, names no signal and disables its button", () => {
  const x = row({agent: "opencode", pid: 7, sharedWriter: true});
  const plan = {pid: null, endsNothing: false, refused: "process 7 writes many sessions, and hage never ends it",
    mode: "default", modeFrom: "terminal", turnRunning: false, drives: false};
  const says = Drive.handOverSays(x, "pane", plan);
  assert.match(says.join(" "), /process 7 writes many sessions/);
  assert.doesNotMatch(says.join(" "), /SIGTERM|new Herdr tab/);
  assert.equal(Drive.canHandOver(plan), false);
  assert.equal(Drive.canHandOver({...plan, refused: null}), true);
  assert.equal(Drive.canHandOver(null), false);
});

test("the dialog of a refused hand-over points to a fork only where the row offers one", () => {
  const plan = {pid: null, endsNothing: false, refused: "process 7 writes many sessions, and hage never ends it",
    mode: "default", modeFrom: "terminal", turnRunning: false, drives: false};
  const x = row({agent: "opencode", pid: 7, sharedWriter: true});
  assert.match(Drive.handOverSays(x, "pane", plan).join(" "), /Fork into hage leaves it running/);
  assert.doesNotMatch(Drive.handOverSays({...x, fork: false}, "pane", plan).join(" "), /Fork/);
});

test("a move whose pane start is refused says why and disables only the move", () => {
  const x = row({pid: 4242});
  const plan = {pid: 4242, refused: null, paneRefused: "an OpenCode pane has no plan mode",
    mode: "plan", modeFrom: "terminal", turnRunning: false, drives: false};
  const says = Drive.handOverSays(x, "pane", plan);
  assert.match(says[0], /cannot move to a Herdr pane: an OpenCode pane has no plan mode/);
  assert.doesNotMatch(says.join(" "), /SIGTERM|new Herdr tab/);
  assert.equal(Drive.canHandOver(plan, "pane"), false);
  assert.equal(Drive.canHandOver(plan, "hage"), true);
  assert.match(Drive.handOverSays(x, "hage", plan)[0], /SIGTERM/);
});

test("a move's dialog states the mode its pane runs; a take over's the mode hage runs", () => {
  const plan = {pid: 4242, mode: "bypassPermissions", paneMode: "plan", modeFrom: "default", drives: false};
  assert.ok(Drive.handOverSays(row({}), "pane", plan).some((l) => l.startsWith("Mode: plan ")));
  assert.ok(Drive.handOverSays(row({}), "hage", plan).some((l) => l.startsWith("Mode: bypassPermissions ")));
});

test("while it hands over, the button says Ending until the pid goes, then Loading", () => {
  const plan = {pid: 4242};
  assert.equal(Drive.handOverPhase(row({pid: 4242}), "hage", plan), "Ending…");
  assert.equal(Drive.handOverPhase(row({pid: null}), "hage", plan), "Loading…");
  assert.equal(Drive.handOverPhase(row({pid: null}), "pane", plan), "Opening the pane…");
});

