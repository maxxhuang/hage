---
status: accepted
---

# The Subject titles the session node and the Session ask is its second line

ADR 0008 made the Session ask the title of the session node (#576). On a real store that title was
long (60 to 85 characters when right, with workflow steps in it), often "/context" for a session
whose first turn was a command, and the fallback was one turn, not the session. The Subject
(2 to 5 words over the whole transcript) was the better title in each compared session. This ADR
replaces the **display part** of ADR 0008. The Session ask itself (its call, the keep, widen and
replace rule, its storage on each turn, the no-goals rule) stays.

## Decision (#617)

1. **The title is the line again**: your Description, else the ≈ Subject, else the agent's
   reported title, else what you wrote first (`lineOf`, `fleet.js`).
2. **The second line is the ≈ Session ask**: one line at the title's size, in the Request ink (#620), only when a model inferred
   it (`from: "sessionAsk"`) and it differs from the title. A Request or "you wrote" stand-in
   never shows on the node.
3. **Title order** stays, with new options: the line first (default), or the ≈ Session ask first.
4. **A child's label** ("child of ...") uses the line, not the ask.
5. **A shorter Session ask**: the prompt asks for at most 10 words (`SESSION_ASK_WORDS`, 16 before)
   and leaves out workflow steps (commit, merge, push, clean up, open a PR) and agent commands
   (/context, /exit). A widening that does not fit keeps the earlier ask, shortened, and gives
   the new thing at most one word; a step that serves the ask (re-run, check, verify) keeps it.
   Only a move to different work replaces it (#623).

## Consequences

- The row keeps its shape: `line`, `lineFrom`, and `ask` (`{text, from}`). Only the page half of
  the `session-node` extension changes how it shows them.
- A reply over 10 words is dropped, and the Session ask before it stands, as with 16 words before.
- `just ask-accuracy` compares the prior prompt with the current one on the same turns: the
  Request must not get worse, and the ask words and the replies the limit rejects are counted.
