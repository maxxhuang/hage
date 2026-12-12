---
status: accepted
---

# The human closes a task, and a stated goal is the human's words

The coordinator design (`docs/research/hage-coordinator-bot.md`) puts one Bot in front of hage:
the human talks to it about a task, and it hands parts of the task to worker sessions. To own a
task, the Bot needs two things that GLOSSARY.md and ADR 0008 ruled out: a goal on record, and a
way to say that the work may be finished. This ADR allows both, and keeps the reason behind each
rule.

- **hage never decides that a task is done. The human closes a task.** A Bot that owns a task may
  say that it is **ready for the human to check**. That is the Bot's own claim, attributed to its
  session, and the done-when items show beside the evidence that hage saw (commands and exit
  codes, files, commits, pushes). hage gives no verdict. Only the human sets **closed** or
  **dropped**, and a new message on the task opens it again. The reason behind "a task has no
  completion state" stands: "A false completion is the one error that would stop someone from
  looking". "Ready" asks the human to look, and only the human ends the looking.
- **A goal that the human states, or accepts in a brief, is the human's words.** ADR 0008
  rejected "a model-written goal" because "nothing on disk evidences a goal". Here the evidence is
  on disk: the human's own message, and the human's OK of the brief. hage stores those as the
  human's. The Bot's restatement of them is the Bot's message and is never stored as the human's.
  hage still infers no goal from a session.
- **The status of a task that the Bot owns is computed, never stored.** hage computes it at read
  time from attributed events: Shaping, Waiting for your OK, Working, Needs you, Stuck, Ready for
  you to check, Closed and Dropped. A task that no Bot owns has no such status. Its task status
  stays prose, as GLOSSARY.md says.
- **The unit is the hage Task.** The Bot's task is the hage Task with a brief, not a new grouping
  word above it. A task that no Bot owns, such as one that a filing rule made for terminal work,
  works as before.

## Considered options

- **Keep both rules.** Rejected: the Bot could then hold no goal and offer no "ready", so the
  human would still have to read sessions to learn where work stands, which is the design that
  the owner rejected.
- **Let the Bot set done.** Rejected: products that do this still warn that "a completed run
  doesn't by itself confirm that the requested result was achieved" (OpenAI dots), and OpenBot
  lets its Bot reach only `ready_for_review`, with `resolved` set by the person.
- **A new word above Task (for example "errand").** Rejected: the human would learn two grouping
  words for one idea.

## Consequences

- GLOSSARY.md "Task" and "Status" and ADR 0008 point here.
- Nothing is built yet. The Bot, its task record and its commands follow the order of work in the
  design note. Its first steps fix the attribution of an agent's Drive acts (#757, #758), so that
  the record never shows the Bot's acts as the human's.
