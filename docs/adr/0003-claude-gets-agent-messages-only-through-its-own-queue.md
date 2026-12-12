---
status: accepted
---

# claude gets agent messages only through its own queue

hage delivers an agent message into a live session it does not drive only when the agent says, in
one step, that no turn runs and the human's editor is empty (#360). claude has no such step: its
cross-session socket has no atomic idle check (`notify_when_idle` is a notice, the registry
`status` can be stale), no draft signal, and a default (`next`) send during a turn is folded in
between tool calls, which is a steer. The live tests (#391, claude 2.1.285) showed that a
`priority: "later"` send never steers (it waits for the turn's end, then starts its own turn) and
that a draft in the prompt box is kept. So (#392) hage sends to claude only into claude's own
`later` queue, for every send, idle or not, and only when the human turned on the queue behind a
turn (`queueInTurn`). Off, claude has no channel.

## Considered options

- **Idle delivery** ("check idle, then send"). Rejected: the check and the send are two steps, and
  claude cannot tell hage that the human is typing.
- **`next` or `now` priority.** Rejected: both reach a running turn, which is a steer.
- **Send a `hold`, or assert `from-mode="bypass"`, to make the human approve each message.**
  Rejected: the dialog takes the human's keyboard with Deny as the default, and a `hold` never
  expires. hage asserts no permission mode.
- **Borrow a session's `.key` or child token to look like a claude peer.** Rejected: hage is not
  a claude session.

## Consequences

- A claude message is delivered at the send ("queued in claude"); the human cannot see or clear
  claude's queue.
- Receipts come only on claude's hold path, on hage's own socket in claude's socket folder; a
  message claude lets go is held again with no automatic retry.
- The channel works only for the claude versions measured (2.1.285 to 2.1.293); a newer claude
  keeps it off until it is measured again.
