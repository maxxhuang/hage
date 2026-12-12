---
status: accepted
---

# The session ask restates the human and infers no goal

> Its display part (the Session ask as the node's title, and the fallback shown there) is
> replaced by [ADR 0009](0009-the-subject-titles-the-session-node-and-the-session-ask-is-its-second-line.md).
>
> [ADR 0013](0013-the-human-closes-a-task-and-a-stated-goal-is-the-humans-words.md) adds: a goal
> that the human states, or accepts in a brief, is the human's words and is stored as such. hage
> still infers no goal from a session.

The intent card on hage web (#566) leads with "≈ you asked for": one line that says what the human
has asked for across the whole session. `GLOSSARY.md` says the app infers no goals, because a goal
is the one inference nothing on disk evidences. So (#568) the line is a **Session ask**: it
restates the human's own messages, the same ones a Request reads, and never what the session is
trying to achieve. The no-goals rule stands.

The Request call (`REQUEST_SYSTEM`, `inference.py`) gets one more key. It receives the session ask
of the nearest earlier turn with one, and returns `{"request", "session_ask", "control"}`. With no
ask so far, it reads the session's first handoff pointer as the source of the work (#838). A
"(from ...)" source stays only when it names a session the call read; a file or a bare "handoff" is
dropped in code (#838). The model may:

- **keep** the previous text when the turn is a follow-up or a detail of the same ask;
- **widen** it when the human adds a second thing to do;
- **replace** it only when the human moves to a different ask.

It changes the words for no other reason, so the card does not flicker.

The session ask is stored on each turn, next to its Request; the node shows the newest one. With no
inferred text (model calls off, or a session that ended before this change), the first Request that
names work stands in. The fallback skips a Request that only points to a handoff (read handoff.md and
continue) and a control message. With no such Request, the first handoff pointer stands in, so a
session whose every Request points to a handoff shows that pointer (#838). The first human message
as written, labelled "you wrote" without "≈", stands in only when no Request exists.

## Considered options

- **A new call on each human turn that reads all human messages.** Rejected: about $0.50/day
  against about $0.02/day, and a new human turn makes the session live, so the Request call
  already runs at each point where the ask can change.
- **No model: the latest Request or the latest human message.** Rejected as the main source: the
  latest message is usually a follow-up ("also run the Python ones"), not the ask. Kept as the
  fallback, first turn first.
- **A model-written goal.** Rejected: nothing on disk evidences a goal.
- **One field on the session that each call overwrites.** Rejected: turns are inferred out of
  order (the History queue, the whole-session read), so the previous value would be wrong.

## Consequences

- The Request prompt changes, so the build compares Request text before and after on about 60
  recent turns (it must not get worse) and has the owner rate the session ask against the
  fallback on about 20 sessions (it must win). It also measures the real added cost.
- No backfill: an old session shows the fallback until a whole-session read, which computes
  Request for each turn and so fills the session ask at no extra cost.
