---
status: accepted
---

# hage may act on a clock with no human present

[The hage web UI](https://github.com/maxxhuang/hage/issues/29) ruled trigger automation out of
scope: hage acted only when a human or an agent asked. The
[scheduler map](https://github.com/maxxhuang/hage/issues/644) reverses that for the clock. A
**schedule** fires once or on a recurring clock and prompts a session, spawns a session, sends an
agent message or runs a command, with nobody watching. These limits
([#168](https://github.com/maxxhuang/hage/issues/168)) make that safe:

- **Asks stay the gate.** A schedule never answers an ask. An ask in a scheduled run waits for the
  human with no added deadline; the run shows as waiting on you and counts as running. The
  Assistant may still answer a Question ask there under an acting rule the human wrote (ADR 0006).
- **One writer at a time** (ADR 0002). A prompt reaches any session hage drives at fire time, or an
  exited one hage can resume. A session live in a terminal or pane is never written to, also not
  through the agent's channel; the firing fails as "not driven". hage checks at fire time.
- **Access.** An agent reads schedules at Read, sends a message schedule at Talk, and adds, edits,
  deletes, runs now, pauses, resumes or cancels at Drive. A session a schedule spawned can never
  create schedules, so schedules cannot multiply.
- **A command action is the human's.** It runs with no agent and no ask, so only the human
  creates, edits or runs one now (Never for agents; an agent may read and pause it). It runs as
  the daemon's user, in the human's login shell and a cwd that must exist, with an optional
  env map that is not secret plus `HAGE_SCHEDULE_ID` and `HAGE_RUN_ID` ([#169](https://github.com/maxxhuang/hage/issues/169)), stdin closed and output capped. No sandbox; `SECURITY.md`
  says so.
- **Permission mode.** A spawn names its mode from the agent's modes, else the agent's default; a
  prompt uses the session's mode. Only a schedule the human made may name a bypass mode.
- **Stops.** A global **Schedules on/off** switch (human only, from the CLI and hage web, checked
  by core) and a per-schedule pause. Both are kept in the store and survive a restart. A fire time
  that falls while off or paused is skipped, recorded and never fired late; turning off does not cancel
  a run in progress.
- **Budgets.** A recurring interval of at least 1 minute; at most 5 scheduled runs at once and 5
  live sessions that schedules spawned (settings), a firing above a cap waits in order inside its
  grace window, then is recorded as skipped ([#649](https://github.com/maxxhuang/hage/issues/649)),
  and a run now above a cap is refused at once ([#651](https://github.com/maxxhuang/hage/issues/651));
  an optional max runs per schedule; auto-pause after 5 failed runs in a row. No token budget: the
  agents report tokens unevenly and hage cannot stop a turn at a limit.
- **Attribution.** A scheduled prompt is recorded as from "schedule ‹name›", never from the human,
  never an Act and never an agent message. A spawned session shows "started by schedule ‹name›". A
  message action uses the `trigger` sender kind and starts at hop 0.

## Considered options

- **Keep automation out.** Rejected: the agents already keep their own schedules (claude `/loop`
  and crons, agy `schedule`), out of hage's sight and control.
- **Let agents create command schedules.** Rejected: the command would run with none of the
  agent's own permission asks.
- **Catch up the fire times missed while off or paused.** Rejected: turning a switch back on must not
  release a burst of firings.
