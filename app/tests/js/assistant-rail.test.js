"use strict";
// The Assistant Rail's data rules (#498): tiers, a row's words, the marked quote, the strip, the width.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const MODEL = path.join(__dirname, "../../src/hage/extensions/assistant/rail-model.js");
const load = () => import(MODEL);

const item = (id, kind, tier, more = {}) => ({id, sessionId: `s_${id}`, kind, tier, at: 100, seenAt: null,
  items: [{kind, quote: `${kind} words`}], reason: "", found: "regex", rule: null, draft: null, tail: "", ask: null, ...more});

test("the queue groups by tier in rank order, and an empty tier is left out", async () => {
  const {tiers} = await load();
  const got = tiers([item("a", "ask", 1), item("d", "decision", 2), item("p", "approval", 2), item("o", "offer", 5)]);
  assert.deepEqual(got.map((t) => [t.title, t.items.map((i) => i.id)]),
    [["Asks", ["a"]], ["Decisions and approvals", ["d", "p"]], ["Offers", ["o"]]]);
});

test("an item has one chip per kind, with how many of its parts have it, in the order the parts come", async () => {
  const {chipGroups} = await load();
  const parts = ["action", "decision", "action", "action"].map((kind, i) => ({kind, quote: `w${i}`}));
  assert.deepEqual(chipGroups(item("x", "decision", 2, {items: parts})),
    [{kind: "action", mark: "action", n: 3}, {kind: "decision", mark: "decision", n: 1}]);
  assert.deepEqual(chipGroups(item("a", "ask", 1, {items: []})), [{kind: "ask", mark: "ask", n: 1}]);
  const promoted = item("p", "approval", 2, {rule: "r", items: [{kind: "approval", quote: "a"}, {kind: "approval", quote: "b"}]});
  assert.deepEqual(chipGroups(promoted), [{kind: "promoted", mark: "approval", n: 1}, {kind: "approval", mark: "approval", n: 1}]);
});

test("a Result to review has its own tier after Offers, its name and its provenance", async () => {
  const {tiers, KIND_NAMES, provenance} = await load();
  const got = tiers([item("r", "result", 6), item("o", "offer", 5)]);
  assert.deepEqual(got.map((t) => [t.title, t.items.map((i) => i.id)]), [["Offers", ["o"]], ["Results to review", ["r"]]]);
  assert.equal(KIND_NAMES.result, "result to review");
  assert.equal(provenance(item("r", "result", 6, {found: "report"})).found, "inferred · found by the turn's report");
  const {HUES, NAMES, icons} = await import(path.join(__dirname, "../../src/hage/extensions/assistant/icons.js"));
  assert.equal(NAMES.result, "result to review");
  assert.deepEqual(HUES.result, ["var(--k-result)", "var(--k-result)"]);
  const svg = (tag, attrs = {}, ...kids) => ({tag, attrs, kids: kids.flat().filter(Boolean)});
  assert.equal(icons(svg).icon("result").attrs.class, "ai-icon ai-result");
});

test("each part's words are marked where they stand in the turn's tail; an interrupted turn says it was cut", async () => {
  const {quoteParts} = await load();
  const tail = "Two ways to fix it. Which one do you want? Shall I push?";
  const q = quoteParts(tail, [{kind: "approval", quote: "Shall I push?"}, {kind: "decision", quote: "Which one do you want?"}]);
  assert.deepEqual(q.parts, [
    {text: "Two ways to fix it. ", kind: null}, {text: "Which one do you want?", kind: "decision"},
    {text: " ", kind: null}, {text: "Shall I push?", kind: "approval"}]);
  assert.equal(q.cut, false);
  const cut = quoteParts("Reading the lo", [{kind: "interrupted", quote: "Reading the lo"}], {interrupted: true});
  assert.deepEqual([cut.parts, cut.cut], [[{text: "Reading the lo", kind: "interrupted"}], true]);
});

test("words that are not in the tail, or an item with no tail, still show, marked", async () => {
  const {quoteParts} = await load();
  assert.deepEqual(quoteParts("", [{kind: "offer", quote: "Want tests?"}]).parts, [{text: "Want tests?", kind: "offer"}]);
  assert.deepEqual(quoteParts("All done.", [{kind: "action", quote: "run gcloud auth login"}]).parts,
    [{text: "run gcloud auth login", kind: "action"}, {text: "All done.", kind: null}]);
});

test("a row says the agent's words, or the ask's tool; a promoted offer has its own icon", async () => {
  const {whatOf, iconKind} = await load();
  assert.equal(whatOf(item("d", "decision", 2)), "decision words");
  assert.equal(whatOf(item("a", "ask", 1, {items: [], ask: {toolCall: {title: "git push --force"}}})), "git push --force");
  assert.equal(whatOf(item("a", "ask", 1, {items: [], ask: {toolCall: {rawInput: {command: "rm x"}}}})), "rm x");
  const promoted = item("p", "approval", 2, {rule: "A push offer is an approval."});
  assert.equal(iconKind(promoted), "promoted");
  assert.equal(iconKind(item("p", "approval", 2)), "approval");
});

test("provenance names the checks that found it, the promoting rule and a late turn", async () => {
  const {provenance} = await load();
  assert.deepEqual(provenance(item("p", "approval", 2, {found: "regex+model", rule: "R1", late: true})),
    {found: "inferred · found by the phrase check and the model", rule: "R1", late: true});
  assert.match(provenance(item("a", "ask", 1)).found, /not inferred/);
});

test("the strip has one group per kind in rank order, with counts and unseen counts", async () => {
  const {stripGroups} = await load();
  const got = stripGroups([item("a", "ask", 1), item("d1", "decision", 2), item("d2", "decision", 2, {seenAt: 5}),
    item("o", "offer", 5, {seenAt: 9})]);
  assert.deepEqual(got.map((g) => [g.kind, g.items.length, g.unseen]), [["ask", 1, 0], ["decision", 2, 1], ["offer", 1, 0]]);
});

test("the rail is 280 px at least and 60 % at most, the fleet keeps 400 px, and a drag far past the minimum collapses", async () => {
  const {clampWidth, dragged} = await load();
  assert.equal(clampWidth(100, 1600), 280);
  assert.equal(clampWidth(2000, 1600), 960);
  assert.equal(clampWidth(2000, 900), 476);
  assert.equal(clampWidth(500, 1600), 500);
  // The room a layout keeps beside the rail is core's (the page's `ctx.reserved()`), not the rail's.
  const {WIDTH} = await load();
  assert.equal(clampWidth(2000, 1440, 916), 524, "the rail leaves the room it is given");
  assert.equal(clampWidth(2000, 1000, 916), 280, "the rail's own minimum still wins");
  assert.equal("list" in WIDTH || "panel" in WIDTH, false, "the rail keeps no facts of the core layout");
  assert.deepEqual(dragged(600, 1600), {shown: 600, collapse: false});
  const near = dragged(260, 1600), far = dragged(200, 1600);
  assert.ok(near.shown > 260 && near.shown < 280 && !near.collapse);
  assert.equal(far.collapse, true);
});

test("each loose end's icon takes its kind's colour, from its node's glow, as a style", async () => {
  const {HUES, icons} = await import(path.join(__dirname, "../../src/hage/extensions/assistant/icons.js"));
  const group = {decision: "decision", approval: "decision", error: "error", interrupted: "error", action: "action", offer: "offer"};
  for (const [kind, state] of Object.entries(group)) assert.deepEqual(HUES[kind], [`var(--k-${state})`, `var(--k-${state})`], kind);
  assert.deepEqual(HUES.promoted, ["var(--k-offer)", "var(--k-decision)"]);
  const svg = (tag, attrs = {}, ...kids) => ({tag, attrs, kids: kids.flat().filter(Boolean)});
  const nodes = (n) => [n, ...(n.kids || []).flatMap(nodes)];
  const {icon} = icons(svg);
  for (const kind of ["error", "offer", "promoted"]) {
    for (const n of nodes(icon(kind))) {
      for (const prop of ["fill", "stroke"]) assert.ok(!String(n.attrs[prop] ?? "").startsWith("var("), `${kind} ${n.tag} ${prop}`);
    }
  }
});

test("a running turn is a row of its own tier, last, after every loose end", async () => {
  const {TIERS, tiers, runningRows} = await load();
  assert.deepEqual(TIERS.at(-1), {tier: 7, title: "Running", kind: "running"});
  const run = runningRows([{sessionId: "s_r", agent: "claude", startedAt: 50}]);
  assert.deepEqual(run, [{id: "running/s_r", sessionId: "s_r", agent: "claude", kind: "running", tier: 7, at: 50}]);
  const got = tiers([item("o", "offer", 5), item("r", "result", 6), ...run]);
  assert.deepEqual(got.map((t) => [t.title, t.items.map((i) => i.id)]),
    [["Offers", ["o"]], ["Results to review", ["r"]], ["Running", ["running/s_r"]]]);
});

test("a running row says how long the turn has run", async () => {
  const {ran} = await load();
  assert.equal(ran(100, 100), "0 s");
  assert.equal(ran(100, 142.7), "42 s");
  assert.equal(ran(100, 100 + 4 * 60 + 5), "4 min");
  assert.equal(ran(100, 100 + 2 * 3600 + 17 * 60), "2 h 17 min");
});

test("a running turn's icon takes the Running glow's colour and has its own glyph", async () => {
  const {HUES, NAMES, icons} = await import(path.join(__dirname, "../../src/hage/extensions/assistant/icons.js"));
  assert.deepEqual(HUES.running, ["var(--k-running)", "var(--k-running)"]);
  assert.equal(NAMES.running, "running turn");
  const svg = (tag, attrs = {}, ...kids) => ({tag, attrs, kids: kids.flat().filter(Boolean)});
  const {icon} = icons(svg);
  assert.equal(icon("running").attrs.class, "ai-icon ai-running");
});

test("a session's title is its line as its node shows it, never its name", async () => {
  const {sessionTitle} = await load();
  const line = "Request-too-old gate design";
  assert.equal(sessionTitle({lineFrom: "description", line, name: "s_x-child-4"}, "s_abcdef123456"), line);
  assert.equal(sessionTitle({lineFrom: null, line: "~/worktree/DEV-1-x", name: "n"}, "s_abcdef123456"), "worktree/DEV-1-x");
  assert.equal(sessionTitle(null, "s_abcdef123456"), "abcdef12");
  const long = "x".repeat(60);
  assert.equal(sessionTitle({lineFrom: "firstMessage", line: long}, "s_abcdef123456"), `${"x".repeat(51)}…`);
});

// A session form as ext-host gives it (level 78: `jobs`, the background-jobs row field).
const jobForm = (id, more = {}) => ({id, agent: "codex", turnRuns: false, realTurn: false,
  jobs: {count: 1, newest: "just check", jobs: [{id: "4242", label: "just check", startedAt: 70, subagentLabel: null}]}, ...more});

test("a running job of a session whose turn is idle is a Running row that names the job", async () => {
  const {jobRows, jobWhat, tiers} = await load();
  const rows = jobRows([jobForm("s_j"), {id: "s_none", agent: "claude", turnRuns: false, jobs: null}]);
  assert.deepEqual(rows, [{id: "job/s_j", sessionId: "s_j", agent: "codex", kind: "job", tier: 7, at: 70, labels: ["just check"]}]);
  assert.equal(jobWhat(rows[0]), "running a job: just check");
  const got = tiers([item("o", "offer", 5, {sessionId: "s_j"}), ...rows]);
  assert.deepEqual(got.map((t) => [t.title, t.items.map((i) => i.id)]), [["Offers", ["o"]], ["Running", ["job/s_j"]]]);
});

test("a job row goes while a real turn runs and when the job ends", async () => {
  const {jobRows} = await load();
  assert.deepEqual(jobRows([jobForm("s_j", {turnRuns: true, realTurn: true})]), []);
  assert.deepEqual(jobRows([jobForm("s_j", {jobs: null})]), []);
  assert.deepEqual(jobRows([{id: "s_old", agent: "claude"}]), []);
});

test("a job row stays for a live session hage does not drive, as its Job glow does", async () => {
  const {jobRows} = await load();
  const rows = jobRows([jobForm("s_t", {agent: "claude", drives: false, turnRuns: true, realTurn: false})]);
  assert.deepEqual(rows.map((r) => r.id), ["job/s_t"]);
});

test("the rows that are not queue items are the running and job rows", async () => {
  const {notQueued, jobRows, runningRows} = await load();
  const [job] = jobRows([jobForm("s_j")]);
  const [run] = runningRows([{sessionId: "s_r", agent: "codex", startedAt: 1}]);
  assert.equal(notQueued(job), true);
  assert.equal(notQueued(run), true);
  assert.equal(notQueued(item("o", "offer", 5)), false);
  assert.equal(notQueued(item("a", "ask", 1)), false);
});

test("a job row with more jobs says how many first and names them all on hover; a job with no start time has no age", async () => {
  const {jobRows, jobWhat, jobTitle} = await load();
  const two = {count: 2, newest: "npm test", jobs: [{id: "b", label: "npm test", startedAt: null, subagentLabel: null},
    {id: "a", label: "just check", startedAt: 40, subagentLabel: null}]};
  const [row] = jobRows([jobForm("s_j", {jobs: two})]);
  assert.equal(row.at, null);
  assert.equal(jobWhat(row), "running 2 jobs, newest: npm test");
  assert.equal(jobTitle(row), "npm test\njust check");
});

test("a running job's icon takes the job glow's colour, and the colour falls back when no job glow is set", async () => {
  const {HUES, NAMES, icons} = await import(path.join(__dirname, "../../src/hage/extensions/assistant/icons.js"));
  assert.deepEqual(HUES.job, ["var(--k-job)", "var(--k-job)"]);
  assert.equal(NAMES.job, "running job");
  const svg = (tag, attrs = {}, ...kids) => ({tag, attrs, kids: kids.flat().filter(Boolean)});
  assert.equal(icons(svg).icon("job").attrs.class, "ai-icon ai-job");
  const css = require("node:fs").readFileSync(path.join(__dirname, "../../src/hage/extensions/assistant/page.css"), "utf8");
  assert.match(css, /--k-job:color-mix\(in oklab,var\(--glow-hue-job,#[0-9A-Fa-f]{6}\)/);
  assert.match(css, /\.ext-assistant \.k-job\{--k:var\(--k-job\)\}/);
});
