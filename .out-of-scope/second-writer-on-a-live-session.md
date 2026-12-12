# A second writer on a live session

hage never drives a session while another process has that conversation open. To drive a live
session, hage hands it over (Take over, or Fork into hage). It does not share it. Driving a live
terminal session in place is out of scope. Examples: keystrokes into a pane, a tty, or a second
ACP process on the same session id.

## Why this is out of scope

The measurement shows that two writers never see each other's turns, and they damage the record.
claude branches its transcript. omp rewrites the whole file and deletes the other writer's turns.
agy overwrites the other writer's steps. Keystrokes also race the typing of the human. See
[ADR 0002](../docs/adr/0002-drive-any-session-one-writer-at-a-time.md).

## Prior requests

- #145: driving a session from the browser
- #160: drive foreign sessions
- #156: hand over a live session
