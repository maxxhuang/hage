---
status: accepted
---

# The Assistant may answer a Question ask under an acting rule

Asks are hage's gate: only the human answers one, and hage refuses an answer from an agent session
(#402). [Notes, todos and triggers](https://github.com/maxxhuang/hage/issues/163) ruled that a
trigger never answers an ask. The Assistant's managed acting (#262) lets the human write
**acting rules**, and the first use is approvals to push, merge or commit. Since #263 tells agents
to ask decisions and approvals through their question tool, many of these approvals arrive as
**Question** asks, not as prose. A rule that could act only on prose would lose them. So (#262) the
Assistant, for the human, may answer a Question ask under an acting rule the human wrote, by
picking one of the agent's options by its label. This amends "only the human answers an ask" for
that one case.

What stays:

- A **permission** ask and a **plan approval** are answered only by the human.
- An agent message never answers an ask, from any sender, the Assistant included (#276). An act is
  not an agent message.
- A trigger never answers an ask.
- An agent session, the Assistant sessions included, cannot answer an ask or write or turn on an
  acting rule.

## Considered options

- **Acting on loose ends only.** Rejected: where the question tool reaches the human, the same
  approval is a Question ask, and the rule would not apply to it.
- **Any ask, permission asks and plan approvals included.** Rejected for now: a permission ask is
  the gate on what a tool may do. The human reviews this after using managed acting.
- **A free-text answer to a Question ask.** Rejected: a rule picks only an option the agent
  offered.

## Consequences

- Core gets a narrow `hage.asks.answer` for extensions that answers Question asks only and works
  only while `assistantActing` is on; core, not only the extension, checks the switch.
- Each answer is recorded as from "the Assistant, for the human", with the rule, and shows in the
  "Done as you" list.
- Matching a rule to a Question ask needs its own model call, made only when an acting rule that is
  on covers that session.
