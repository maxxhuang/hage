"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const NeedsYou = require("../../src/hage/web/static/needs-you.js");

const OK = {installed: true, stale: false, disabledBy: null, shimPresent: true, partial: false, available: true, reach: "asks"};

test("one hook problem per agent whose hook fails; a working hook is none", () => {
  const items = NeedsYou.hookProblems({
    claude: OK,
    omp: {...OK, installed: false, shimPresent: false, available: false, reach: "liveness"},
    pi: {...OK, stale: true},
  });
  assert.deepEqual(items.map((i) => [i.key, i.kind, i.subject, i.dismissible]),
    [["hook:omp", "problem", "agent", true], ["hook:pi", "problem", "agent", true]]);
  assert.equal(items[0].action.command, "hage hook install --agent omp");
});

test("the hook text names the agent with no article before it", () => {
  const items = NeedsYou.hookProblems({
    omp: {...OK, installed: false, reach: "liveness"},
    pi: {...OK, stale: true},
    agy: {...OK, partial: true},
  });
  for (const i of items) assert.doesNotMatch(i.text, /\ban? (omp|pi|agy)\b/, i.text);
  assert.match(items.find((i) => i.key === "hook:omp").text, /omp sessions started outside hage are never shown live/);
  assert.match(items.find((i) => i.key === "hook:pi").text, /prompts in pi sessions started outside hage do not reach this page/);
  assert.match(items.find((i) => i.key === "hook:agy").text, /agy hook partial/);
});

test("a hook its agent does not trust is a problem that names why", () => {
  const problem = "codex does not trust hage's Interrupt entry (modified); run `hage hook install --agent codex` again";
  const [item] = NeedsYou.hookProblems({codex: {...OK, problem, available: false}});
  assert.equal(item.key, "hook:codex");
  assert.match(item.text, /codex hook not trusted: .*Interrupt entry/);
  assert.equal(item.action.command, "hage hook install --agent codex");
});

test("a hook problem's fingerprint is the agent and its failing flags; a change of flags changes it", () => {
  const one = NeedsYou.hookProblems({omp: {...OK, installed: false}})[0].fingerprint;
  const same = NeedsYou.hookProblems({omp: {...OK, installed: false, socket: "/other"}})[0].fingerprint;
  const more = NeedsYou.hookProblems({omp: {...OK, installed: false, stale: true}})[0].fingerprint;
  const other = NeedsYou.hookProblems({pi: {...OK, installed: false}})[0].fingerprint;
  assert.equal(one, same);
  assert.notEqual(one, more);
  assert.notEqual(one, other);
});

test("a hook disabled by a setting says so in place of the install command", () => {
  const [item] = NeedsYou.hookProblems({claude: {...OK, disabledBy: "disableAllHooks in settings.json"}});
  assert.equal(item.action.command, undefined);
  assert.equal(item.action.text, "disableAllHooks in settings.json");
});

test("live processes matched to no session: one problem per agent, its fingerprint the agent only", () => {
  const three = NeedsYou.unmatchedProblems({pi: 3, omp: 1});
  assert.deepEqual(three.map((i) => [i.key, i.text]),
    [["unmatched:omp", "1 live omp process matched to no session"], ["unmatched:pi", "3 live pi processes matched to no session"]]);
  const four = NeedsYou.unmatchedProblems({pi: 4});
  assert.equal(four[0].fingerprint, three[1].fingerprint);
  assert.deepEqual(NeedsYou.unmatchedProblems({pi: 0}), []);
});

test("the badge counts only what is not zero, warns on problems with no ask, and shows notices only as a dot", () => {
  const of = (...kinds) => kinds.map((kind, i) => ({key: `${kind}${i}`, kind}));
  assert.deepEqual(NeedsYou.badge(of("problem", "problem")), {text: "2 problems", hot: false, warn: true, dot: false});
  assert.deepEqual(NeedsYou.badge(of("ask", "ask", "problem", "problem")), {text: "2 waiting · 2 problems", hot: true, warn: false, dot: false});
  assert.deepEqual(NeedsYou.badge(of("ask", "notice")), {text: "1 waiting", hot: true, warn: false, dot: true});
  assert.deepEqual(NeedsYou.badge(of("problem")), {text: "1 problem", hot: false, warn: true, dot: false});
  assert.deepEqual(NeedsYou.badge(of("notice")), {text: "0 waiting", hot: false, warn: false, dot: true});
  assert.deepEqual(NeedsYou.badge([]), {text: "0 waiting", hot: false, warn: false, dot: false});
});

test("a stored dismissal whose problem is gone is removed; one whose owner is not known yet stays", () => {
  const dismissed = {"hook:omp": "a", "hook:pi": "b", "unmatched:pi": "pi", "ext:sync:index": "v1", "ext:gone:x": "1"};
  const items = [{key: "hook:omp", kind: "problem"}, {key: "ext:sync:index", kind: "problem"}];
  assert.deepEqual(NeedsYou.prune(dismissed, items, ["sync"]), {"hook:omp": "a", "ext:sync:index": "v1"});
  assert.deepEqual(NeedsYou.prune(dismissed, items, null), {"hook:omp": "a", "ext:sync:index": "v1", "ext:gone:x": "1"});
  assert.deepEqual(NeedsYou.prune(dismissed, [], []), {});
});

// ---------------------------------------------------------------- the Needs line (#572)

const row = (more = {}) => ({sessionId: "s_1", agent: "claude", attention: null, ...more});
// The Assistant marks a part `red` (queue.py RED_TIER); the page does not rank kinds itself.
const RED = ["decision", "approval", "error", "interrupted", "action"];
const TIER = {decision: 2, approval: 2, error: 3, interrupted: 3, action: 4, offer: 5, result: 6};
const top = (kind, quote = "Use the v2 index or rebuild v1?") => ({ext: {assistant: {top: {kind, quote, red: RED.includes(kind), tier: TIER[kind]}}}});
const ask = (more = {}) => ({askId: "a_1", sessionId: "s_1", kind: "execute", title: "Bash", name: "Bash",
  command: "docker volume rm test_db", kinds: ["allow_once", "reject_once"], handedBackAt: null, ...more});

test("only an open ask waits on you (crimson); a loose end of any kind does not", () => {
  assert.equal(NeedsYou.waitsOnYou(row({attention: "blocked-on-you"})), true);
  for (const kind of ["decision", "approval", "error", "interrupted", "action", "offer", "result"]) {
    assert.equal(NeedsYou.waitsOnYou(row(top(kind))), false, kind);
  }
  assert.equal(NeedsYou.waitsOnYou(row({attention: "unseen-result"})), false);
  assert.equal(NeedsYou.waitsOnYou(row()), false);
});

test("needs you in Lanes: an open ask, or a red loose end with its kind and tier; not an offer or a result", () => {
  assert.deepEqual(NeedsYou.laneNeed(row({attention: "blocked-on-you", ...top("decision")})), {kind: "ask", tier: 1});
  assert.deepEqual(NeedsYou.laneNeed(row(top("decision"))), {kind: "decision", tier: 2});
  assert.deepEqual(NeedsYou.laneNeed(row(top("interrupted"))), {kind: "interrupted", tier: 3});
  assert.deepEqual(NeedsYou.laneNeed(row(top("action"))), {kind: "action", tier: 4});
  for (const kind of ["offer", "result"]) assert.equal(NeedsYou.laneNeed(row(top(kind))), null, kind);
  assert.equal(NeedsYou.laneNeed(row()), null);
});

test("needs you in Lanes follows the Assistant's red flag and tier, not a copy of its tiers", () => {
  assert.equal(NeedsYou.laneNeed(row({ext: {assistant: {top: {kind: "decision", quote: "", red: false, tier: 2}}}})), null);
  assert.deepEqual(NeedsYou.laneNeed(row({ext: {assistant: {top: {kind: "offer", quote: "", red: true, tier: 9}}}})), {kind: "offer", tier: 9});
  assert.equal(NeedsYou.TIERS, undefined);
});

test("an ask keeps a template from its tool call", () => {
  assert.equal(NeedsYou.askLine(ask(), "claude"), "wants to run: docker volume rm test_db");
  assert.equal(NeedsYou.askLine(ask({command: null, title: "make test"}), "claude"), "wants to run: make test");
  assert.equal(NeedsYou.askLine(ask({kind: "other", command: null, title: "Which index name?", kinds: ["answer"]}), "claude"),
    "asks: Which index name?");
  assert.equal(NeedsYou.askLine(ask({kind: "edit", command: null, title: "Edit src/app.py"}), "claude"), "wants to edit: Edit src/app.py");
  assert.equal(NeedsYou.askLine(ask({kind: "fetch", command: null, title: null, name: "WebFetch"}), "claude"), "wants to use: WebFetch");
});

test("an ask hage cannot answer says where to answer it", () => {
  assert.equal(NeedsYou.askLine(ask({handedBackAt: 5}), "codex"), "wants to run: docker volume rm test_db (answer in codex)");
  assert.equal(NeedsYou.askLine(ask({kinds: []}), "pi"), "wants to run: docker volume rm test_db (answer in pi)");
});

test("the Needs line is the open ask only; a loose end is not a Needs line", () => {
  const both = row({attention: "blocked-on-you", ...top("decision")});
  assert.deepEqual(NeedsYou.cardNeeds(both, ask()), {kind: "ask", text: "wants to run: docker volume rm test_db"});
  assert.deepEqual(NeedsYou.cardNeeds(row({attention: "blocked-on-you"}), null), {kind: "ask", text: "waiting on you"});
  for (const kind of ["decision", "error", "action", "offer"]) assert.equal(NeedsYou.cardNeeds(row(top(kind)), null), null, kind);
  assert.equal(NeedsYou.cardNeeds(row(), null), null);
});

test("with the Assistant off, the Needs line falls back to open asks", () => {
  assert.equal(NeedsYou.waitsOnYou(row({ext: {}})), false);
  assert.equal(NeedsYou.laneNeed(row({ext: {}})), null);
  const off = row({attention: "blocked-on-you", ext: {}});
  assert.deepEqual(NeedsYou.cardNeeds(off, ask({kinds: ["answer"], kind: "other", command: null, title: "Name?"})),
    {kind: "ask", text: "asks: Name?"});
});

const plan = (more = {}) => ({plan: {done: 1, total: 3, current: "Write the fix", stale: false, ...more}});
const alive = (more = {}) => row({liveness: "alive", ...more});

test("Next by rules: none while an ask is open; then a loose end, then a turn that ended, then the plan item", () => {
  assert.equal(NeedsYou.cardNext(row({attention: "blocked-on-you", ...top("offer"), ...plan()})), null);
  assert.deepEqual(NeedsYou.cardNext(alive({turn: "idle", ...top("offer", "Want me to open a PR?"), ...plan()})),
    {text: "“Want me to open a PR?”", from: "offer"});
  assert.deepEqual(NeedsYou.cardNext(alive({turn: "idle", ...plan()})), {text: "your turn: read the result", from: "turnEnd"});
  assert.deepEqual(NeedsYou.cardNext(row({liveness: "exited", attention: "unseen-result"})),
    {text: "your turn: read the result", from: "turnEnd"});
  assert.deepEqual(NeedsYou.cardNext(alive({turn: "running", ...plan()})), {text: "Write the fix", from: "plan"});
});

test("a red loose end is Next with its kind and the agent's quote; with no quote it says what its kind means", () => {
  assert.deepEqual(NeedsYou.cardNext(alive({turn: "idle", ...top("decision"), ...plan()})),
    {text: "“Use the v2 index or rebuild v1?”", from: "decision"});
  assert.deepEqual(NeedsYou.cardNext(row({liveness: "exited", ...top("error", "")})), {text: "The turn ended with an error.", from: "error"});
  const long = NeedsYou.cardNext(row(top("action", "x".repeat(300)))).text;
  assert.ok(long.length <= 92 && long.endsWith("…”"), long);
});

test("a Result to review is Next with its quote, after an offer and before a turn that ended (#572)", () => {
  assert.deepEqual(NeedsYou.cardNext(row({liveness: "exited", attention: "unseen-result", ...top("result", "Fixed the flaky test in 3 files.")})),
    {text: "“Fixed the flaky test in 3 files.”", from: "result"});
  assert.deepEqual(NeedsYou.cardNext(alive({turn: "idle", ...top("result", "")})), {text: "your turn: read the result", from: "result"});
  assert.equal(NeedsYou.cardNext(row({attention: "blocked-on-you", ...top("result")})), null);
});

test("a turn runs: a driven session's turn; else, while it lives, its newest indexed turn is open or unknown", () => {
  assert.equal(NeedsYou.turnRuns(alive({turn: "running"})), true);
  assert.equal(NeedsYou.turnRuns(alive({turn: "idle"})), false);
  assert.equal(NeedsYou.turnRuns(alive({trail: {steps: [], open: false}})), false);
  assert.equal(NeedsYou.turnRuns(alive({trail: {steps: [], open: true}})), true);
  assert.equal(NeedsYou.turnRuns(alive()), true);
  assert.equal(NeedsYou.turnRuns(row({liveness: "exited", turn: "running"})), false);
});

test("a done node with nothing else gets your next action as Next (§11); a live or unknown one does not", () => {
  assert.deepEqual(NeedsYou.cardNext(row({liveness: "exited"})), {text: "your turn: resume it, or archive it", from: "done"});
  assert.equal(NeedsYou.cardNext(row({liveness: "exited", ...plan()})).from, "plan");
  assert.equal(NeedsYou.cardNext(row({liveness: "exited", ...top("result")})).from, "result");
  assert.equal(NeedsYou.cardNext(row({liveness: "exited", attention: "blocked-on-you"})), null);
  assert.equal(NeedsYou.cardNext(row({liveness: "unknown"})), null);
  assert.equal(NeedsYou.cardNext(alive({turn: "running"})), null);
});

test("a turn ended: a driven session is idle; else its newest indexed turn is closed while it lives", () => {
  assert.equal(NeedsYou.cardNext(alive({turn: null, trail: {steps: [{text: "did it", at: 1}], open: false}})).from, "turnEnd");
  assert.equal(NeedsYou.cardNext(alive({turn: null, trail: {steps: [{text: "did it", at: 1}], open: true}})), null);
  assert.equal(NeedsYou.cardNext(alive({turn: "running", trail: {steps: [], open: false}})), null);
  assert.equal(NeedsYou.cardNext(row({liveness: "exited", trail: {steps: [{text: "did it", at: 1}], open: false}})).from, "done");
});

test("a plan item is Next while the plan is not done; out of date, it is marked stale", () => {
  assert.deepEqual(NeedsYou.cardNext(alive({turn: "running", ...plan({stale: true})})), {text: "Write the fix", from: "plan", stale: true});
  assert.equal(NeedsYou.cardNext(alive({turn: "running", ...plan({current: null, done: 3})})), null);
  assert.equal(NeedsYou.cardNext(alive({turn: "running", plan: null})), null);
  assert.deepEqual(NeedsYou.cardNext(row({liveness: "exited", ...plan()})), {text: "Write the fix", from: "plan"});
});

test("a version mismatch is one problem with the daemon's text; its fingerprint is the pair", () => {
  const found = {running: "0.1.0", installed: "0.2.0", text: "hage is running 0.1.0, installed is 0.2.0. Run `hage update` to finish."};
  const [item] = NeedsYou.versionProblems(found);
  assert.deepEqual([item.key, item.kind, item.subject, item.dismissible, item.text], ["version", "problem", "system", true, found.text]);
  assert.equal(item.action.command, "hage update");
  assert.equal(item.fingerprint, "0.1.0|0.2.0");
  assert.notEqual(item.fingerprint, NeedsYou.versionProblems({...found, installed: "0.3.0"})[0].fingerprint);
  assert.deepEqual(NeedsYou.versionProblems(null), []);
});

test("a newer hage is a closable notice with a link, held by its version", () => {
  const [item] = NeedsYou.updateNotices({text: "hage 0.3.0 is available (installed 0.2.1). Run: hage update",
    fingerprint: "0.3.0", url: "https://example.com/v0.3.0"});
  assert.equal(item.kind, "notice");
  assert.equal(item.key, "update");
  assert.equal(item.dismissible, true);
  assert.equal(item.action.href, "https://example.com/v0.3.0");
  assert.equal(item.fingerprint, "0.3.0");
  assert.deepEqual(NeedsYou.updateNotices(null), []);
});
