# An agent answers an ask

A permission ask and a plan approval get an answer only from the human. An agent session, an
agent message or a trigger never answers an ask. One exception exists: the Assistant may answer a
Question ask under an acting rule that the human wrote ([ADR 0006](../docs/adr/0006-the-assistant-may-answer-a-question-ask-under-an-acting-rule.md)).
Requests to widen this are out of scope.

## Why this is out of scope

An ask is the gate. hage is a gate, not a policy engine. If an agent can open the gate for
itself or for another agent, the gate does no work. The one exception is bounded: the human
writes the rule, and the rule picks one of the options that the agent offered.

## Prior requests

- #276: limits on agent messages (an agent message never answers an ask)
- #402: hage refuses an answer from an agent session
