---
status: accepted
---

# A schedule prompts a session it starts, and forgets it after the run

A prompt schedule could target only a session the human picked before. When that session could
not take a prompt (foreign, or its transcript gone), every run failed and the schedule paused
itself. A spawn schedule started a new session at each run but left it live, so after
`maxSpawned` runs every later spawn was skipped. We decided:

- **One Prompt action, three targets.** A prompt goes to an **existing session**, a **new session
  for each run**, or **one kept session** that the schedule starts at its first run. Spawn is not
  a separate action any more: a spawn is a prompt to a session the schedule starts. These are
  **schedule sessions** (see `GLOSSARY.md`). Only a schedule session takes a mode, model, effort
  or fork from the schedule; an existing session keeps its own.
- **A per-run session is forgotten, not archived, after a run that succeeds.** At one run every
  2 minutes, archive keeps about 0.5 GB a day (journals) and adds 720 rows a day to the web's
  2-second session poll, and nothing prunes either. Forget keeps a small restorable record (about
  10 KB) and the agent's own transcript. Per-run sessions are also left out of the search index,
  which would otherwise hold about 115 MB a day of them. A run that fails keeps its session
  (stopped) so the human can open it. The schedule may choose archive or leave it open instead.
- **A target that is gone fails the run; hage does not replace it in silence.** A removed
  existing session, or a kept session that was closed, fails the run and raises a Needs you
  problem for the schedule. The human picks again, or for a kept session starts a new one. A
  silent replacement would hide that the human's own action stopped the schedule's target.

## Considered options

- **Keep spawn as its own action** and add a lifetime to it: two actions that differ only in
  where the session comes from, and the prompt action would still fail on a dead target.
- **Archive per-run sessions**: everything stays readable in place, at the storage and poll cost
  above.
- **Replace a gone kept session** at the next run: no failure, but no signal either.
