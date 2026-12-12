---
status: accepted
---

# A session's inferred prose has two axes, not one

A managed session carries several kinds of sentence, and until now they shared words:
`title` and `intent` were already tool-call fields in our own parser, `description`
existed only on a task, and `GLOSSARY.md`'s `Intent` described a **goal** while the code
produced an **action**. Measurement over the live fleet then showed that a sentence
inferred from a session's **whole transcript** and one inferred from its **recent turns**
are not the same sentence and are not confusable — the first names what the session is
about, the second names its last digression. So the glossary now carries **Subject**
(whole file, timeless) and **Activity** (recent turns, present) as separate terms,
`Intent` is retired, and `Declared intent` collapses into **Description**.

## Considered options

- **One inferred axis.** Rejected: a single term would have to describe two things that
  fail differently — a stale Subject is still true of the past, a stale Activity is a
  false claim about the present — and a term that spans both cannot warn about either.
- **Stretch `Intent` to cover the whole file.** Rejected: its definition rests on a
  reason that is still true (*"sessions run for weeks and dozens of turns, so intent is a
  property of the current turn"*), and a Subject is not a goal. The app infers no goals,
  because a goal is the one inference nothing on disk evidences.
- **Keep `title` for the whole-file line.** Rejected on the code: `title` is a tool
  call's label in three modules, and `intent` is `omp`'s name for a single tool call
  mapped into it.

## Consequences

- **The row shows two lines of prose, not one**, reversing an earlier decision made
  before the two axes were distinguished: a **name**
  (`Description → Subject → Reported title → first user message → blank`) over a
  **state** (`Activity → Quote`). The name chain is ordered by what each string is *for*,
  not by how many sessions it covers — an ask is not a name.
- **A Subject is timeless, which is a hazard as well as a feature.** It survives a long
  session where an Activity line goes stale, and for the same reason it can read as
  ongoing work. The guard is code-side: the post-model rule that strips completion claims
  also forbids progress verbs in a Subject, keeping it a noun phrase. The row's liveness
  and age axes carry the "is it running" question; the prose never does.
- **Both inferred lines carry one shared mark**, not one mark each. Two marks would
  oblige a reader to learn a vocabulary before the row is legible.
- **Caching a Subject is not the same problem as caching an Activity.** An Activity is
  keyed on an immutable tail; a Subject is a derivation over a file that grows, so it is
  permitted only over an immutable prefix, with the prefix-integrity check, and is
  discarded when the agent compacts. When the prefix must advance is not yet settled.
- **No inferred name is ever put on a task**, whose description is a human's own words by
  construction. The pile where a derived name would help is *Unassigned* — and that is
  the case that should prompt a human to declare a task, not the case for inventing one.
