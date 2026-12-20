"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const StatusGlow = require("../../src/hage/web/static/status-glow.js");
const NeedsYou = require("../../src/hage/web/static/needs-you.js");

const read = (path) => fs.readFileSync(require.resolve(path), "utf8");

const {glow} = StatusGlow;
const DEFAULTS = {glowRunning: "lime", glowDecision: "sky", glowError: "ember", glowAction: "lavender", glowOffer: "gold", glowResult: "silver", glowJob: "mint"};
const quiet = {crimson: false, running: null, looseEnd: null, job: false, unseen: false};

test("a session in a turn glows running", () => {
  assert.equal(glow({...quiet, running: "turn"}, DEFAULTS), "running");
});

test("an idle session with nothing new has no glow", () => {
  assert.equal(glow(quiet, DEFAULTS), null);
});

test("a session that waits on you has no glow: its plate is crimson already", () => {
  for (const facts of [{running: "turn"}, {looseEnd: "offer"}, {looseEnd: "decision", unseen: true}]) {
    assert.equal(glow({...quiet, crimson: true, ...facts}, DEFAULTS), null, JSON.stringify(facts));
  }
});

test("a Result to review glows result, below an offer and above a job", () => {
  assert.equal(glow({...quiet, looseEnd: "result"}, DEFAULTS), "result");
  assert.equal(glow({...quiet, looseEnd: "result", job: true}, DEFAULTS), "result");
  assert.equal(glow({...quiet, looseEnd: "result", running: "writing"}, DEFAULTS), "result");
  assert.equal(glow({...quiet, looseEnd: "result", running: "turn"}, DEFAULTS), "running");
  for (const looseEnd of ["decision", "approval", "error", "interrupted", "action", "offer"]) {
    assert.notEqual(glow({...quiet, looseEnd}, DEFAULTS), "result", looseEnd);
  }
});

test("a Result glow set to off hides the glow and hands over to no other state", () => {
  assert.equal(glow({...quiet, looseEnd: "result", job: true}, {...DEFAULTS, glowResult: "off"}), null);
  assert.equal(glow({...quiet, looseEnd: "offer"}, {...DEFAULTS, glowResult: "off"}), "offer");
});

test("an offer from the Assistant glows offer, a promoted one too", () => {
  assert.equal(glow({...quiet, looseEnd: "offer"}, DEFAULTS), "offer");
});

test("an error or a cut turn from the Assistant glows error", () => {
  assert.equal(glow({...quiet, looseEnd: "error"}, DEFAULTS), "error");
  assert.equal(glow({...quiet, looseEnd: "interrupted"}, DEFAULTS), "error");
});

test("a decision or an approval from the Assistant glows decision", () => {
  assert.equal(glow({...quiet, looseEnd: "decision"}, DEFAULTS), "decision");
  assert.equal(glow({...quiet, looseEnd: "approval"}, DEFAULTS), "decision");
});

test("an action from the Assistant glows action", () => {
  assert.equal(glow({...quiet, looseEnd: "action"}, DEFAULTS), "action");
});

test("every loose end in the Assistant's queue glows its kind, seen or not", () => {
  const queue = read("../../src/hage/extensions/assistant/queue.py");
  const kinds = [...queue.match(/TIERS[^{]*\{([^}]*)\}/)[1].matchAll(/"(\w+)"/g)].map((m) => m[1])
    .filter((k) => k !== "ask");
  assert.deepEqual(kinds, ["decision", "approval", "error", "interrupted", "action", "offer", "result"]);
  for (const kind of kinds) for (const unseen of [true, false]) {
    assert.notEqual(glow({...quiet, looseEnd: kind, unseen}, DEFAULTS), null, `${kind} unseen=${unseen}`);
  }
});

test("a loose end breathes until you see it in the Assistant, then holds still until it leaves", () => {
  for (const state of ["decision", "error", "action", "offer", "result"]) {
    assert.equal(StatusGlow.steady({...quiet, unseen: true}, state), false, state);
    assert.equal(StatusGlow.steady({...quiet, unseen: false}, state), true, state);
  }
});

test("a running glow always breathes", () => {
  assert.equal(StatusGlow.steady({...quiet, running: "turn", looseEnd: "decision"}, "running"), false);
  assert.equal(StatusGlow.steady({...quiet, running: "writing"}, "running"), false);
});

test("a session with nothing in the Assistant does not glow for its writes alone", () => {
  assert.equal(glow({...quiet, unseen: true}, DEFAULTS), null);
});

test("a running turn wins over a loose end the poll has not cleared yet", () => {
  assert.equal(glow({...quiet, running: "turn", looseEnd: "offer"}, DEFAULTS), "running");
  assert.equal(glow({...quiet, running: "turn", looseEnd: "error"}, DEFAULTS), "running");
});

test("a session running only by its writes does not hide an offer or an error", () => {
  assert.equal(glow({...quiet, running: "writing", looseEnd: "offer"}, DEFAULTS), "offer");
  assert.equal(glow({...quiet, running: "writing", looseEnd: "interrupted"}, DEFAULTS), "error");
  assert.equal(glow({...quiet, running: "writing", looseEnd: "action"}, DEFAULTS), "action");
  assert.equal(glow({...quiet, running: "writing"}, DEFAULTS), "running");
});

test("the state is chosen first; when its glow is off there is no glow, not the next state's", () => {
  assert.equal(glow({...quiet, running: "turn", looseEnd: "offer"}, {...DEFAULTS, glowRunning: "off"}), null);
  assert.equal(glow({...quiet, running: "writing", looseEnd: "offer"}, {...DEFAULTS, glowOffer: "off"}), null);
  assert.equal(glow({...quiet, looseEnd: "action"}, {...DEFAULTS, glowOffer: "off"}), "action");
});

test("an idle session with a running background job glows job", () => {
  assert.equal(glow({...quiet, job: true}, DEFAULTS), "job");
});

test("a real turn and every loose end win over a job; a job wins over a guess from the writes", () => {
  assert.equal(glow({...quiet, job: true, running: "turn"}, DEFAULTS), "running");
  for (const kind of ["decision", "approval", "error", "interrupted", "action", "offer"]) {
    assert.notEqual(glow({...quiet, job: true, looseEnd: kind}, DEFAULTS), "job", kind);
  }
  assert.equal(glow({...quiet, job: true, running: "writing"}, DEFAULTS), "job");
});

test("a job glow set to off hides; the writes do not take over", () => {
  assert.equal(glow({...quiet, job: true, running: "writing"}, {...DEFAULTS, glowJob: "off"}), null);
});

test("a job glow, as a running one, is never steady, seen or not", () => {
  assert.equal(StatusGlow.steady({...quiet, job: true, unseen: true}, "job"), false);
  assert.equal(StatusGlow.steady({...quiet, job: true, unseen: false}, "job"), false);
});

// ---------------------------------------------------------------- facts from a session.list row

const {facts} = StatusGlow;
const NOW = 1_000_000;

test("a session hage drives is running while its turn runs", () => {
  assert.equal(facts({turn: "running", liveness: "alive"}, {now: NOW, wrote: NOW - 600}).running, "turn");
  assert.equal(facts({turn: "idle", liveness: "alive"}, {now: NOW, wrote: NOW}).running, null);
});

test("a live session hage does not drive is running while it writes", () => {
  const row = {turn: null, liveness: "alive"};
  assert.equal(facts(row, {now: NOW, wrote: NOW - 30}).running, "writing");
  assert.equal(facts(row, {now: NOW, wrote: NOW - 600}).running, null);
  assert.equal(facts({...row, liveness: "ended"}, {now: NOW, wrote: NOW - 30}).running, null);
});

test("the loose end is the Assistant's row field; with no Assistant there is none", () => {
  assert.equal(facts({ext: {assistant: {looseEnd: "offer"}}}, {now: NOW, wrote: 0}).looseEnd, "offer");
  assert.equal(facts({ext: {}}, {now: NOW, wrote: 0}).looseEnd, null);
  assert.equal(facts({}, {now: NOW, wrote: 0}).looseEnd, null);
});

test("a job runs while the background-jobs row field says one runs; with no field there is none", () => {
  const running = {count: 1, newest: "just check", jobs: [{id: "4242", label: "just check", startedAt: NOW - 30, subagentLabel: null}]};
  assert.equal(facts({ext: {"background-jobs": {running}}}, {now: NOW, wrote: 0}).job, true);
  assert.equal(facts({ext: {}}, {now: NOW, wrote: 0}).job, false);
  assert.equal(facts({}, {now: NOW, wrote: 0}).job, false);
});

test("a running background subagent with no turn glows job; a Result to review and a turn rank above it (#936)", () => {
  const row = {turn: "idle", liveness: "alive", subagents: [{background: true, state: "running"}]};
  const of = (x) => glow(facts(x, {now: NOW, wrote: 0}), DEFAULTS);
  assert.equal(of(row), "job");
  assert.equal(of({...row, subagents: [{background: false, state: "running"}]}), null);
  assert.equal(of({...row, subagents: [{background: true, state: "done"}]}), null);
  assert.equal(of({...row, ext: {assistant: {looseEnd: "result"}}}), "result");
  assert.equal(of({...row, turn: "running"}), "running");
});

test("the page session form takes its jobs and its real turn from StatusGlow, as the glow does", () => {
  const running = {count: 1, newest: "just check", jobs: [{id: "4242", label: "just check", startedAt: NOW - 30, subagentLabel: null}]};
  assert.equal(StatusGlow.jobsOf({ext: {"background-jobs": {running}}}), running);
  assert.equal(StatusGlow.jobsOf({ext: {}}), null);
  assert.equal(StatusGlow.realTurn({turn: "running", liveness: "alive"}), true);
  assert.equal(StatusGlow.realTurn({turn: "idle", liveness: "alive"}), false);
  assert.equal(StatusGlow.realTurn({turn: null, liveness: "alive"}), false);
  const host = read("../../src/hage/web/static/ext-host.js");
  assert.match(host, /jobs: StatusGlow\.jobsOf\(x\)/);
  assert.match(host, /realTurn: StatusGlow\.realTurn\(x\)/);
  assert.doesNotMatch(host, /ext\?\.\["background-jobs"\]/);
});

test("a session is unseen while the Assistant has a loose end of it you have not seen", () => {
  assert.equal(facts({attention: "unseen-result"}, {now: NOW, wrote: 0}).unseen, true);
  assert.equal(facts({attention: "blocked-on-you"}, {now: NOW, wrote: 0}).unseen, false);
  assert.equal(facts({attention: null}, {now: NOW, wrote: NOW}).unseen, false);
});

// A row as session.list gives it: crimson is what the page draws, from NeedsYou.waitsOnYou.
const card = (row) => {
  const crimson = NeedsYou.waitsOnYou(row);
  return {crimson, glow: glow(facts(row, {now: NOW, wrote: 0, crimson}), DEFAULTS)};
};
const loose = (kind, red) => ({ext: {assistant: {looseEnd: kind, top: {kind, red}}}, attention: "unseen-result"});

test("a red loose end's card is not crimson: a normal plate that glows its kind's colour", () => {
  const want = {decision: "decision", approval: "decision", error: "error", interrupted: "error", action: "action"};
  for (const [kind, state] of Object.entries(want)) assert.deepEqual(card(loose(kind, true)), {crimson: false, glow: state}, kind);
});

test("a running turn wins over a red loose end", () => {
  assert.deepEqual(card({...loose("decision", true), turn: "running"}), {crimson: false, glow: "running"});
});

test("an ask's card is crimson and has no glow, a red loose end of it too", () => {
  assert.deepEqual(card({attention: "blocked-on-you"}), {crimson: true, glow: null});
  assert.deepEqual(card({...loose("decision", true), attention: "blocked-on-you"}), {crimson: true, glow: null});
});

test("an offer's card is not crimson and glows offer", () => {
  assert.deepEqual(card(loose("offer", false)), {crimson: false, glow: "offer"});
});

test("a session that waits on you is crimson", () => {
  assert.equal(facts({}, {now: NOW, wrote: 0, crimson: true}).crimson, true);
  assert.equal(facts({}, {now: NOW, wrote: 0}).crimson, false);
});

// ---------------------------------------------------------------- the colour settings

const {CHOICES, refused, rootVars, style} = StatusGlow;
const STYLE = read("../../src/hage/web/static/style.css");
const LEDGER = read("../../src/hage/extensions/ledger/page.css");

test("each state starts on its own swatch", () => {
  assert.deepEqual(Object.fromEntries(StatusGlow.STATES.map((s) => [s.key, s.swatch])), DEFAULTS);
});

test("the swatch list shows crimson and violet, refused, each with why", () => {
  assert.deepEqual(CHOICES, ["lime", "gold", "ember", "rose", "mint", "sky", "lavender", "pearl", "silver", "crimson", "violet", "off"]);
  assert.match(refused("crimson"), /a human is needed/);
  assert.match(refused("violet"), /new activity/);
  assert.equal(refused("lime"), null);
});

test("a swatch's chip shows its colour; a refused one shows the colour it is kept for", () => {
  assert.equal(StatusGlow.chip("lime"), "var(--swatch-lime)");
  assert.equal(StatusGlow.chip("crimson"), "var(--signal)");
  assert.equal(StatusGlow.chip("violet"), "var(--halo)");
  assert.equal(StatusGlow.chip("off"), null);
});

test("each state's glow colour is its swatch's, off is no colour, and the breath has one period", () => {
  const vars = rootVars({...DEFAULTS, glowAction: "pearl", glowError: "off"});
  assert.deepEqual(Object.fromEntries(Object.entries(vars).filter(([k]) => !k.startsWith("--glow-hue-"))), {
    "--glow-running": "var(--swatch-lime)", "--glow-decision": "var(--swatch-sky)",
    "--glow-error": "transparent", "--glow-action": "var(--swatch-pearl)", "--glow-offer": "var(--swatch-gold)",
    "--glow-result": "var(--swatch-silver)", "--glow-job": "var(--swatch-mint)", "--glow-period": "4s"});
});

test("each state's hue is its swatch, and stays while its glow is off: the Assistant colours its kinds with it", () => {
  const vars = rootVars({...DEFAULTS, glowAction: "pearl", glowError: "off"});
  assert.equal(vars["--glow-hue-decision"], "var(--swatch-sky)");
  assert.equal(vars["--glow-hue-action"], "var(--swatch-pearl)");
  assert.equal(vars["--glow-hue-error"], "var(--swatch-ember)");
  assert.equal(vars["--glow-hue-offer"], "var(--swatch-gold)");
  assert.equal(vars["--glow-hue-result"], "var(--swatch-silver)");
  assert.equal(rootVars({...DEFAULTS, glowResult: "off"})["--glow-result"], "transparent");
  assert.equal(rootVars({...DEFAULTS, glowResult: "off"})["--glow-hue-result"], "var(--swatch-silver)");
});

test("the Assistant colours each kind with the hue of its node's glow", () => {
  const css = read("../../src/hage/extensions/assistant/page.css");
  for (const [kind, state] of [["decision", "decision"], ["error", "error"], ["action", "action"], ["offer", "offer"], ["result", "result"]]) {
    assert.match(css, new RegExp(`--k-${kind}:color-mix\\(in oklab,var\\(--glow-hue-${state}[,)]`), kind);
  }
  for (const [kind, as] of [["approval", "decision"], ["promoted", "decision"], ["interrupted", "error"]]) {
    assert.match(css, new RegExp(`--k-${kind}:var\\(--k-${as}\\)`), kind);
  }
  assert.doesNotMatch(css, /--k-(decision|approval|action|error|interrupted|offer|promoted|result):#/);
});

test("every swatch has a light and a dark value in style.css", () => {
  const css = STYLE;
  const [light, dark] = [css.indexOf(":root{"), css.indexOf(':root[data-theme="dark"]{')];
  assert.ok(light >= 0 && dark > light);
  for (const name of CHOICES.filter((n) => n !== "off" && !refused(n))) {
    const at = [...css.matchAll(new RegExp(`--swatch-${name}:#[0-9A-Fa-f]{6}`, "g"))].map((m) => m.index);
    assert.equal(at.length, 2, name);
    assert.ok(at[0] < dark && at[1] > dark, name);
  }
});

test("a glow's markup has no clock: its style is the same at any time", () => {
  assert.equal(style("offer"), "--glow-c:var(--glow-offer)");
  assert.equal(style("running"), "--glow-c:var(--glow-running)");
});

test("align starts every glow on the document clock, so all breathe in one phase", () => {
  const anim = (animationName) => ({animationName, effect: {target: {closest: () => null}}, startTime: undefined});
  const glows = ["glow-breath", "glow-turn", "ledger-glow", "halo-spin", "halo-run"].map(anim);
  const other = anim("waits-breathe");
  StatusGlow.align([...glows, other], 1_000);
  for (const a of glows) assert.equal(a.startTime, 0, a.animationName);
  assert.equal(other.startTime, undefined);
});

test("align ends a halo's fade at its end, which the halo's style carries", () => {
  const halo = {closest: (sel) => (sel === "[style*='--halo-end']" ? halo : null), style: {getPropertyValue: (n) => (n === "--halo-end" ? "9000" : "")}};
  const fade = {animationName: "halo-out", effect: {target: halo}, startTime: undefined};
  StatusGlow.align([fade], 1_000);
  assert.equal(fade.startTime, 9_000 - 600 - 1_000);
});

test("no glow or halo timing is written into a style: the clock is set on the animation, not the markup", () => {
  for (const css of [STYLE, LEDGER]) {
    assert.doesNotMatch(css, /--glow-phase|--halo-phase|--halo-left/);
  }
});

test("a running glow does not breathe: a light turns round the plate, over a held bloom", () => {
  const svg = (tag, attrs = {}, ...kids) => ({tag, attrs, kids});
  const box = {x: 0, y: 0, w: 100, h: 40}, opts = {pad: 4, blur: 6, rx: 10};
  const run = StatusGlow.bloom(svg, {state: "running", style: style("running")}, box, opts);
  assert.equal(run.tag, "g");
  assert.deepEqual(run.kids.map((k) => k.attrs.class), ["bloom held", "bloom-turn"]);
  assert.equal(run.kids[1].attrs.pathLength, 100);
  assert.match(run.kids[1].attrs.style, /--glow-c:var\(--glow-running\).*--turn-w:4px/);
  for (const state of ["decision", "error", "action", "offer", "result"]) {
    const b = StatusGlow.bloom(svg, {state, style: style(state)}, box, opts);
    assert.deepEqual([b.tag, b.attrs.class], ["rect", "bloom"], state);
  }
});

test("a job glow has the running glow's turning light, in the job's own colour", () => {
  const svg = (tag, attrs = {}, ...kids) => ({tag, attrs, kids});
  const box = {x: 0, y: 0, w: 100, h: 40}, opts = {pad: 4, blur: 6, rx: 10};
  const job = StatusGlow.bloom(svg, {state: "job", style: style("job")}, box, opts);
  assert.deepEqual([job.tag, job.attrs.class], ["g", "bloom-turns"]);
  assert.deepEqual(job.kids.map((k) => k.attrs.class), ["bloom held", "bloom-turn"]);
  assert.match(job.kids[1].attrs.style, /--glow-c:var\(--glow-job\).*--turn-w:4px/);
  assert.equal(job.kids[0].attrs.dataset.glow, "job");
});

test("the turning light runs once a period from the clock, and not with reduced motion", () => {
  assert.match(STYLE, /rect\.bloom-turn\{display:none;/);
  assert.match(STYLE, /@media \(prefers-reduced-motion:no-preference\)\{rect\.bloom-turn\{display:inline;animation:glow-turn var\(--glow-period\) linear infinite\}\}/);
});

test("on a node that glows, the halo runs in the glow's colour; violet on one that does not", () => {
  assert.match(STYLE, /rect\.halo-run\{stroke:var\(--halo-c,var\(--halo\)\)/);
  assert.match(STYLE, /rect\.halo-base\{stroke:color-mix\(in srgb,var\(--halo-c,var\(--halo\)\)/);
  assert.match(LEDGER, /tr\[data-glow\]\{--halo-c:var\(--glow-c\)\}/);
  assert.match(LEDGER, /conic-gradient\(from var\(--halo-a\),color-mix\(in srgb,var\(--halo-c,var\(--halo\)\)/);
});

test("every glow animation, the Ledger's too, takes its breath from the one period", () => {
  for (const [file, css] of [["style.css", STYLE], ["ledger/page.css", LEDGER]]) {
    const runs = [...css.matchAll(/animation:\s*(?:glow-breath|ledger-glow|glow-turn)[^;}]*/g)].map((m) => m[0]);
    assert.ok(runs.length > 0, file);
    for (const run of runs) assert.match(run, /^animation:\s*\S+ (calc\(var\(--glow-period\) \/ 2\)|var\(--glow-period\)) /, `${file}: ${run}`);
  }
});

test("held still (reduced motion, or under the halo) a bloom is at three quarters of its breath's peak", () => {
  assert.match(STYLE, /@keyframes glow-breath\{from\{opacity:var\(--bloom-low\)\}to\{opacity:var\(--bloom-peak\)\}\}/);
  assert.match(STYLE, /rect\.bloom\{[^}]*opacity:calc\(var\(--bloom-peak\) \* \.75\)/);
  assert.match(STYLE, /@media \(prefers-reduced-motion:no-preference\)\{rect\.bloom:not\(\.held\)\{animation:/);
  const peak = (theme) => Number(STYLE.match(new RegExp(`${theme} rect\\.bloom\\{--bloom-low:[.0-9]+;--bloom-peak:([.0-9]+)`))[1]);
  assert.ok(peak(":root") > peak(':root\\[data-theme="dark"\\]'));
});

test("the Ledger dot's steady glow is written once, at three quarters of the peak's colour", () => {
  assert.equal(LEDGER.match(/box-shadow:var\(--glow-steady\)/g)?.length, 1);
  assert.match(LEDGER, /--glow-steady:0 0 0 2px color-mix\(in srgb,var\(--glow-c\) 75%,transparent\),0 0 12px 5px color-mix\(in srgb,var\(--glow-c\) 75%,transparent\)/);
  assert.match(LEDGER, /to\{box-shadow:0 0 0 2px var\(--glow-c\),0 0 12px 5px var\(--glow-c\)\}/);
  assert.match(LEDGER, /tr\[data-glow\]:not\(\.halo\):not\(\[data-glow-steady\]\) i\.dot\{animation:/);
  assert.doesNotMatch(LEDGER, /view-node\)\) i\.dot/);
});

test("a session whose top Assistant item is a Result to review reads as a result; a loose end wins", () => {
  const at = {now: NOW, wrote: NOW - 600};
  const row = (assistant) => ({liveness: "ended", ext: {assistant}});
  assert.equal(facts(row({looseEnd: null, top: {kind: "result"}}), at).looseEnd, "result");
  assert.equal(facts(row({looseEnd: "offer", top: {kind: "offer"}}), at).looseEnd, "offer");
  assert.equal(facts(row({looseEnd: null, top: null}), at).looseEnd, null);
});
