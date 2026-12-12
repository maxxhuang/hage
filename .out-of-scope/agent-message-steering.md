# Agent messages that steer or interrupt a running turn

hage delivers an agent message to a session only when no turn runs and the human is not typing,
or into the agent's own queue that never steers. Delivery that steers a running turn, interrupts
it, or guesses that the human is idle is out of scope.

## Why this is out of scope

A steer changes work that a person may be watching. A guess about an idle editor can overwrite a
draft. For claude, the idle check and the send are two steps, and claude gives no signal that the
human is typing. The measured result: only the `later` queue never steers. See
[ADR 0003](../docs/adr/0003-claude-gets-agent-messages-only-through-its-own-queue.md). A message that
cannot be delivered safely stays held.

## Prior requests

- #274: how an agent message reaches a session in each state
- #360: delivery into a live pane through the agent's own channel
- #392: a claude channel for agent messages
