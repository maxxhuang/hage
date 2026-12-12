# Screen scraping and a terminal multiplexer for control

hage reads structured data: agent records, hooks and protocol frames. It does not read a
terminal screen to learn a session's state, and it does not start agents inside tmux to give them
a terminal. A model or a timer that guesses a fact (for example "done" or "idle") is also out of
scope.

## Why this is out of scope

Screen scraping trades a structured approval frame for a guess. The approval path of hage rests
on structured frames, matched by tool-call id. A facts source that can be wrong makes the gate
wrong. For the same reason, hage never answers a trust dialog by keystrokes.

## Prior requests

- #29: The hage web UI (spawn into tmux)
- #360: delivery into a live pane (keystrokes)
