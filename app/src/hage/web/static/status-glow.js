"use strict";
// The status glow on each session node: which state glows, and in which colour. Pure: facts in, names out.

const StatusGlow = (() => {
  const STATES = [
    {state: "running", key: "glowRunning", swatch: "lime",
      says: "A session in a turn. A session hage does not drive: while it writes."},
    {state: "decision", key: "glowDecision", swatch: "sky",
      says: "The Assistant has a decision or an approval from the session that waits on you."},
    {state: "error", key: "glowError", swatch: "ember",
      says: "The Assistant has a turn of the session that ended on an error, or was cut."},
    {state: "action", key: "glowAction", swatch: "lavender",
      says: "The Assistant has something from the session that you must do outside the agent."},
    {state: "offer", key: "glowOffer", swatch: "gold",
      says: "The Assistant has an offer from the session that waits for your reply."},
    {state: "result", key: "glowResult", swatch: "silver",
      says: "The Assistant has a result of the session for you to review."},
    {state: "job", key: "glowJob", swatch: "mint",
      says: "A background job or background subagent of the session runs while no turn does."},
  ];
  // Precedence. A real turn supersedes a loose end; a guess from the writes does not.
  const RANK = [
    ["running", (f) => f.running === "turn"],
    ["decision", (f) => f.looseEnd === "decision" || f.looseEnd === "approval"],
    ["error", (f) => f.looseEnd === "error" || f.looseEnd === "interrupted"],
    ["action", (f) => f.looseEnd === "action"],
    ["offer", (f) => f.looseEnd === "offer"],
    ["result", (f) => f.looseEnd === "result"],
    ["job", (f) => f.job],
    ["running", (f) => f.running === "writing"],
  ];
  const keyOf = Object.fromEntries(STATES.map((s) => [s.state, s.key]));
  // Colours kept for one meaning on the page, each with its CSS colour: a row shows them greyed, with why.
  const REFUSED = {
    crimson: {colour: "--signal", why: "Crimson means only one thing on this page: a human is needed."},
    violet: {colour: "--halo", why: "Violet means only one thing on this page: new activity (the halo)."},
  };
  // What a colour row offers, in order: each swatch is --swatch-<name> in style.css, with a light and
  // a dark value. settings.py accepts the same, without the refused ones.
  const CHOICES = ["lime", "gold", "ember", "rose", "mint", "sky", "lavender", "pearl", "silver", "crimson", "violet", "off"];
  const refused = (name) => REFUSED[name]?.why ?? null;
  const chip = (name) => (name === "off" ? null : `var(${REFUSED[name]?.colour ?? `--swatch-${name}`})`);
  const PERIOD_S = 4;

  // An ask has no glow: its plate is crimson already. A state set to off hides, it does not hand over.
  function glow(facts, settings) {
    if (facts.crimson) return null;
    const [state] = RANK.find(([, holds]) => holds(facts)) ?? [null];
    return state && settings[keyOf[state]] !== "off" ? state : null;
  }

  // These glow with a light that turns round the plate; the others breathe.
  const TURNS = new Set(["running", "job"]);
  // A loose end's glow breathes until you see it in the Assistant, then holds still until it leaves.
  const steady = (facts, state) => state !== null && !TURNS.has(state) && !facts.unseen;

  // hage sees the turn only of a session it drives; another live session counts as running
  // while it writes. Its write time can lag by the daemon's 60 s sweep, so the window is wider.
  const WRITING_S = 120;

  // The background-jobs row field (#585); absent while no job runs or the extension is off.
  const jobsOf = (x) => x.ext?.["background-jobs"]?.running || null;
  // A turn hage sees run: only a session it drives has `turn`.
  const realTurn = (x) => x.turn === "running";

  // `x` is a session.list row; `wrote` is in seconds.
  function facts(x, {now, wrote, crimson = false}) {
    const running = typeof x.turn === "string" ? (realTurn(x) ? "turn" : null)
      : (x.liveness === "alive" && now - wrote < WRITING_S ? "writing" : null);
    // The Assistant's row field (#503); absent while it is off or not installed.
    // `looseEnd` leaves out a Result to review; `top` holds it when nothing else is open.
    const assistant = x.ext?.assistant;
    const looseEnd = assistant?.looseEnd ?? (assistant?.top?.kind === "result" ? "result" : null);
    const job = Boolean(jobsOf(x)) || (x.subagents ?? []).some((s) => s.background && s.state === "running");
    return {crimson, running, looseEnd, job, unseen: x.attention === "unseen-result"};
  }

  // The page sets these on its root, so a change of theme or of a setting needs no redraw of a node.
  // The CSS breath (style.css, the Ledger's page.css) runs on this one period. `--glow-hue-<state>`
  // keeps the colour while the glow is off: the Assistant colours its kinds with it.
  const rootVars = (settings) => ({
    ...Object.fromEntries(STATES.map(({state, key}) =>
      [`--glow-${state}`, settings[key] === "off" ? "transparent" : `var(--swatch-${settings[key]})`])),
    ...Object.fromEntries(STATES.map(({state, key, swatch}) =>
      [`--glow-hue-${state}`, `var(--swatch-${settings[key] === "off" ? swatch : settings[key]})`])),
    "--glow-period": `${PERIOD_S}s`,
  });

  const style = (state) => `--glow-c:var(--glow-${state})`;

  // The glow and halo animations take their timing from the document clock, not from the markup: a
  // breath starts at the clock's origin, so all breathe in one phase; a halo's fade ends at its end,
  // which the halo's style carries as --halo-end (epoch ms). `timeOrigin` is performance.timeOrigin.
  const CLOCKED = new Set(["glow-breath", "glow-turn", "ledger-glow", "halo-spin", "halo-run"]);
  const HALO_FADE_MS = 600;
  function align(animations, timeOrigin = 0) {
    for (const a of animations) {
      if (CLOCKED.has(a.animationName)) a.startTime = 0;
      else if (a.animationName === "halo-out") {
        const end = Number(a.effect?.target?.closest?.("[style*='--halo-end']")?.style.getPropertyValue("--halo-end"));
        if (end) a.startTime = end - HALO_FADE_MS - timeOrigin;
      }
    }
  }

  // A blurred light outside the plate `box`; `held` while the halo runs on it, or the glow is steady.
  // Running and job do not breathe: a light turns round the plate, over a held bloom.
  function bloom(svg, {state, style: css, steady: glowSteady = false}, box, {pad, blur, rx, held = false}) {
    const at = {x: box.x - pad, y: box.y - pad, width: box.w + 2 * pad, height: box.h + 2 * pad, rx: rx + pad,
      style: `${css};--bloom-blur:${blur}px`, dataset: {glow: state}};
    if (!TURNS.has(state)) return svg("rect", {...at, class: held || glowSteady ? "bloom held" : "bloom"});
    return svg("g", {class: "bloom-turns"}, svg("rect", {...at, class: "bloom held"}),
      svg("rect", {...at, class: "bloom-turn", pathLength: 100, style: `${at.style};--turn-w:${pad}px`}));
  }

  return {STATES, CHOICES, refused, chip, glow, steady, facts, jobsOf, realTurn, rootVars, style, align, bloom};
})();

if (typeof module !== "undefined") module.exports = StatusGlow;
