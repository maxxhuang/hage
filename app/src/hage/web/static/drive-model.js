"use strict";
// What the prompt box and the drive controls show for a session row. Pure: rows in, words out.

const DriveModel = (() => {
  // A session hage does not drive is read-only while another process may write it: its pid
  // is known, or it runs in a Herdr pane that has not ended.
  const inTerminal = (x) => Boolean(x.pid) || (x.runsIn === "pane" && !x.exitedAt);

  // `pending`: what this page asked and waits for, "resuming" or "stopping". A stopped
  // agent takes seconds to exit, and until then its pid still reads as a terminal.
  function mode(x, cap, pending = null) {
    if (!cap?.create) return "cannot";
    if (x.drives) return x.turn === "running" ? "turn" : "idle";
    if (pending === "resuming") return "resuming";
    if (inTerminal(x)) return pending === "stopping" ? "stopping" : "terminal";
    return x.resumable ? "exited" : "unready";
  }

  function sends(e, sendKey) {
    if (e.key !== "Enter" || e.isComposing) return false;
    return sendKey === "mod" ? e.metaKey || e.ctrlKey : !e.shiftKey && !e.metaKey && !e.ctrlKey;
  }

  // The daemon's `duringTurn`: what a Send does while a turn runs.
  const DURING_TURN = {
    steer: {note: "steers the turn", says: "The message joins the running turn: the agent reads it at its next step."},
    interrupt: {note: "interrupts the turn, then sends", says: "This agent cannot steer: the running turn stops, and the message starts a new one."},
    queue: {note: "queued, next turn", says: "This agent cannot steer: the message waits and starts the next turn. Interrupt drops what waits, and it comes back to the box."},
  };
  const duringTurn = (how) => DURING_TURN[how] || null;

  const SENT = {
    started: "a new turn",
    steered: "steered the running turn",
    queued: "queued · starts the next turn",
    interrupted: "interrupted the turn, then sent",
    held: "held · hage is updating; sent after the update",
  };
  const outcome = (reply) => (reply.resumed ? "resumed, then sent" : SENT[reply.sent] || reply.sent);

  const backToBox = (draft, notSent) => [...(notSent || []), draft].filter(Boolean).join("\n\n");

  function where(x) {
    if (x.terminal?.pane && x.terminal.inferred) {
      return `in Herdr pane ${x.terminal.pane} (inferred: the one ${x.agent} pane in its folder)`;
    }
    if (x.terminal?.pane) return `in Herdr pane ${x.terminal.pane}`;
    if (x.terminal?.tty) return `on ${x.terminal.tty}`;
    return "in a terminal";
  }

  // A process that writes many sessions with no terminal of its own (a shared daemon).
  const noKnownTerminal = (x) => x.noTerminal && !x.terminal?.pane;

  function stateLine(x, m) {
    return {
      cannot: `hage cannot drive ${x.agent} sessions`,
      unready: x.notResumableReason ? `not resumable · it ${x.notResumableReason}`
        : "not resumable yet: it has no conversation on disk",
      terminal: noKnownTerminal(x) ? `live with no known terminal: a shared ${x.agent} process writes it`
        : `live ${where(x)}: one writer at a time`,
      resuming: "resuming…",
      stopping: "stopping…",
      exited: x.origin === "foreign" ? "exited · started outside hage; Resume and send brings it under hage"
        : "exited · Resume and send brings it back",
      turn: "in a turn",
      idle: "idle · waits for a prompt",
    }[m];
  }

  // Hand over (#156): what the adapter's facts and the row allow. Take over and Move to Herdr
  // for a session live in a terminal (Move not where it runs in a pane already); Move to Herdr
  // also for a session hage drives, between turns. Fork into hage for a terminal, unless the row
  // says a fork would be refused.
  function handOvers(x, cap, herdr) {
    const inAPane = x.runsIn === "pane" || Boolean(x.terminal?.pane);
    const move = Boolean(herdr && cap?.moveToHerdr);
    if (x.drives) return {takeOver: false, moveToHerdr: move && !inAPane, fork: false};
    if (!inTerminal(x)) return {takeOver: false, moveToHerdr: false, fork: false};
    // hage never ends a shared writer (#385): only a fork leaves it running.
    // Unless the agent's pane only views it: then a move ends nothing.
    const fork = x.fork !== false;
    if (x.sharedWriter) return {takeOver: false, moveToHerdr: move && Boolean(cap?.paneViewsSharedWriter) && !inAPane, fork};
    return {takeOver: Boolean(cap?.takeOver) && x.takeOver !== false, moveToHerdr: move && !inAPane, fork};
  }

  function handOverLine(x, can) {
    const facts = [x.pid ? `pid ${x.pid}` : null, x.terminal?.tty ? `tty ${x.terminal.tty}` : null]
      .filter(Boolean).join(" · ");
    const offers = [can.takeOver ? "take it over" : null, can.moveToHerdr ? "move it" : null,
      can.fork ? "write to a fork" : null].filter(Boolean);
    const said = offers.length > 1 ? `${offers.slice(0, -1).join(", ")}, or ${offers.at(-1)}` : offers[0] || "";
    const offer = said ? ` ${said[0].toUpperCase()}${said.slice(1)}.` : "";
    if (x.sharedWriter) {
      return `A shared ${x.agent} process writes it${facts ? ` (${facts})` : ""}, with other sessions;`
        + ` hage never ends it.${offer}`;
    }
    return `Its terminal is its one writer${facts ? ` (${facts})` : ""}.${offer}`;
  }

  const MODE_FROM = {terminal: "kept from its terminal", hage: "the mode hage runs it in",
    default: "the agent's default: its terminal states none"};

  // The dialog's lines: what ends, where the conversation goes, the mode, and an open turn.
  function handOverSays(x, to, plan) {
    const mode = (to === "pane" && plan.paneMode) || plan.mode;
    const modeLine = `Mode: ${mode || "the agent's default"} (${MODE_FROM[plan.modeFrom] || plan.modeFrom}).`;
    if (plan.refused) {
      return [`It cannot be handed over: it ${plan.refused}.`, x.fork === false ? null : "Fork into hage leaves it running."]
        .filter(Boolean);
    }
    if (to === "pane" && plan.paneRefused) {
      return [`It cannot move to a Herdr pane: ${plan.paneRefused}.`, "Nothing ends: it keeps running where it is."];
    }
    if (plan.endsNothing) {
      return [
        `hage ends nothing: the shared ${x.agent} process keeps writing the conversation.`,
        "A new Herdr tab opens it as a second view; the process stays its one writer, and hage never drives it.",
        modeLine,
        "Its origin, task and lineage stay.",
      ];
    }
    const proc = plan.pid ? `process ${plan.pid}${x.terminal?.tty ? ` on ${x.terminal.tty}` : ""}` : "process";
    const ends = plan.drives ? `hage ends its own ${x.agent} process.`
      : `hage ends its ${x.agent} ${proc} (SIGTERM) and waits up to 10 s for the exit.`
        + (x.terminal?.pane || x.runsIn === "pane" ? " The pane stays open at a shell prompt."
          : " The terminal stays open at a shell prompt.");
    return [
      ends,
      to === "hage" ? "Then hage resumes the conversation and drives it: you write to it here."
        : "Then a new Herdr tab resumes the conversation. That tab is its one writer; hage stops driving it.",
      modeLine,
      plan.turnRunning && !plan.drives ? "A turn seems to be running. It will be stopped." : null,
      "Its origin, task and lineage stay.",
    ].filter(Boolean);
  }

  function canHandOver(plan, to) {
    return Boolean(plan) && !plan.refused && !(to === "pane" && plan.paneRefused);
  }

  // The button while the request runs: the pid on the row goes when the exit is seen.
  function handOverPhase(x, to, plan) {
    if (plan.pid && x?.pid === plan.pid) return "Ending…";
    return to === "hage" ? "Loading…" : "Opening the pane…";
  }

  return {mode, sends, duringTurn, outcome, backToBox, stateLine, handOvers, handOverLine, handOverSays,
    canHandOver, handOverPhase};
})();

if (typeof module !== "undefined") module.exports = DriveModel;
