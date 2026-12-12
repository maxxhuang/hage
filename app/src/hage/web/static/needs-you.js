"use strict";
// Core's problems for Needs you, the badge's words, and the stored dismissals. Pure: the fleet's
// facts in, items out. The host (ext-host.js) puts them in order with the extensions' items.

const NeedsYou = (() => {
  // Each flag that makes a hook fail, as words; `reach` is not a failure, but it decides the text.
  const FLAGS = [
    ["not installed", (hk) => !hk.installed],
    ["stale", (hk) => hk.stale],
    ["disabled by", (hk) => hk.disabledBy],
    ["shim missing", (hk) => !hk.shimPresent],
    ["partial", (hk) => hk.partial],
    ["not trusted", (hk) => hk.problem],
  ];
  const failing = (hk) => FLAGS.filter(([, test]) => test(hk)).map(([name]) => name);

  // One Needs you item. Only core makes an ask, and a person cannot dismiss one.
  const need = ({kind, ...fields}) => ({kind, since: null, action: null, dismissible: kind !== "ask", fingerprint: null, ...fields});
  const ofKind = (items, kind) => items.filter((i) => i.kind === kind);
  const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;

  // Installing writes the agent's own settings, so the action names the command and never runs it.
  function hookProblems(hooks) {
    return Object.entries(hooks || {}).sort(([a], [b]) => a.localeCompare(b)).flatMap(([agent, hk]) => {
      const flags = failing(hk);
      if (!flags.length) return [];
      const text = flags.length === 1 && flags[0] === "partial"
        ? `${agent} hook partial: an answer given at ${agent}'s own dialog stays "waiting on you" here.`
        : flags.length === 1 && flags[0] === "not trusted"
          ? `${agent} hook not trusted: ${hk.problem}.`
        : hk.reach === "liveness"
          ? `${agent} hook not working: ${agent} sessions started outside hage are never shown live.`
          : `${agent} hook not working: prompts in ${agent} sessions started outside hage do not reach this page.`;
      return [need({key: `hook:${agent}`, kind: "problem", subject: "agent", text,
        fingerprint: `${agent}|${flags.join(",")}|${hk.reach || ""}`,
        action: hk.disabledBy ? {text: hk.disabledBy} : {command: `hage hook install --agent ${agent}`}})];
    });
  }

  // The fingerprint is the agent only: a count that moves does not show a dismissed problem again.
  function unmatchedProblems(unattributed) {
    return Object.entries(unattributed || {}).filter(([, n]) => n > 0).sort(([a], [b]) => a.localeCompare(b))
      .map(([agent, n]) => need({key: `unmatched:${agent}`, kind: "problem", subject: "agent", fingerprint: agent,
        text: `${n} live ${agent} ${n === 1 ? "process" : "processes"} matched to no session`}));
  }

  function versionProblems(found) {
    return found ? [need({key: "version", kind: "problem", subject: "system", text: found.text,
      fingerprint: `${found.running}|${found.installed}`, action: {command: "hage update"}})] : [];
  }

  // A newer hage is out: a notice, closed until the next version. A version mismatch replaces it.
  function updateNotices(found) {
    return found ? [need({key: "update", kind: "notice", subject: "hage", text: found.text,
      fingerprint: found.fingerprint, action: found.url ? {label: "Release notes", href: found.url} : null})] : [];
  }

  function badge(items) {
    const asks = ofKind(items, "ask").length;
    const problems = ofKind(items, "problem").length;
    const parts = [asks ? `${asks} waiting` : null, problems ? count(problems, "problem", "problems") : null].filter(Boolean);
    return {text: parts.length ? parts.join(" · ") : "0 waiting", hot: asks > 0, warn: !asks && problems > 0,
      dot: ofKind(items, "notice").length > 0};
  }

  // A core problem that is gone takes its dismissal with it. An extension's problem may come
  // after the page loads, so its dismissal goes only with the extension; `loaded` is null
  // until the page halves are known.
  function prune(dismissed, items, loaded) {
    const keys = new Set(items.map((i) => i.key));
    return Object.fromEntries(Object.entries(dismissed || {}).filter(([key]) => {
      const ext = /^ext:([^:]+):/.exec(key);
      if (!ext) return keys.has(key);
      return loaded === null || keys.has(key) || loaded.includes(ext[1]);
    }));
  }

  const REASONS = {
    decision: "The agent needs an answer from you.",
    approval: "The agent waits for your go-ahead.",
    error: "The turn ended with an error.",
    interrupted: "The turn was interrupted.",
    action: "You must do something outside the agent.",
  };
  const QUOTE_CUT = 88;

  // The crimson predicate: an open ask, and only that.
  const waitsOnYou = (row) => row.attention === "blocked-on-you";

  // Needs you in Lanes: an open ask, else the Assistant's top loose end when it is `red` (a
  // decision, an approval, an error, an interrupted turn or an action; offers and results are
  // not). The tier is the Assistant's, so the lane can order by it.
  function laneNeed(row) {
    if (waitsOnYou(row)) return {kind: "ask", tier: 1};
    const top = row.ext?.assistant?.top;
    return top?.red ? {kind: top.kind, tier: top.tier} : null;
  }

  // `ask` is an `ask.pending` summary. hage answers it only when it offers options and has not
  // handed it back to the agent's own dialog.
  function askLine(ask, agent) {
    const what = ask.title || ask.name || "a tool";
    const line = ask.kinds.includes("answer") ? `asks: ${what}`
      : ask.command ? `wants to run: ${ask.command}`
      : ask.kind === "execute" ? `wants to run: ${what}`
      : ask.kind === "edit" ? `wants to edit: ${what}`
      : `wants to use: ${what}`;
    return ask.kinds.length && !ask.handedBackAt ? line : `${line} (answer in ${agent})`;
  }

  const quoted = (text) => `“${text.length > QUOTE_CUT ? `${text.slice(0, QUOTE_CUT - 1).trimEnd()}…` : text}”`;

  // The card's Needs line: the open ask (`ask`, or null), and only that.
  function cardNeeds(row, ask) {
    if (ask) return {kind: "ask", text: askLine(ask, row.agent)};
    if (row.attention === "blocked-on-you") return {kind: "ask", text: "waiting on you"};
    return null;
  }

  // A turn ended: hage drives the session and it is idle; else, while it lives, its newest
  // indexed turn is closed; or its last turn left a result you have not seen.
  function turnEnded(row) {
    if (row.attention === "unseen-result") return true;
    if (row.liveness !== "alive") return false;
    if (row.turn) return row.turn === "idle";
    return Boolean(row.trail) && !row.trail.open;
  }

  // A turn runs: hage drives the session and its turn runs; else, while it lives, its newest
  // indexed turn is open, or hage has no turn of it to tell.
  const turnRuns = (row) => row.liveness === "alive" && (row.turn ? row.turn === "running" : !(row.trail && !row.trail.open));

  const WITHOUT_QUOTE = {...REASONS, offer: "an offer from the agent", result: "your turn: read the result"};
  // The card's Next, by rules and with no model: none while an ask is open; else the
  // Assistant's top loose end or Result to review with its quote, else "your turn" when a turn
  // ended, else the plan's current item, else, on a done node, your next action (research §11).
  function cardNext(row) {
    if (waitsOnYou(row)) return null;
    const top = row.ext?.assistant?.top;
    if (top && Object.hasOwn(WITHOUT_QUOTE, top.kind)) {
      const quote = (top.quote || "").replace(/\s+/g, " ").trim();
      return {text: quote ? quoted(quote) : WITHOUT_QUOTE[top.kind], from: top.kind};
    }
    if (turnEnded(row)) return {text: "your turn: read the result", from: "turnEnd"};
    const plan = row.plan;
    if (plan?.current) return plan.stale ? {text: plan.current, from: "plan", stale: true} : {text: plan.current, from: "plan"};
    if (row.liveness !== "alive" && row.liveness !== "unknown") return {text: "your turn: resume it, or archive it", from: "done"};
    return null;
  }

  return {need, ofKind, count, hookProblems, unmatchedProblems, versionProblems, updateNotices, badge, prune, waitsOnYou, laneNeed, askLine, cardNeeds, cardNext, turnRuns};
})();

if (typeof module !== "undefined") module.exports = NeedsYou;
