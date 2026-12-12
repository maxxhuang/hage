---
status: accepted
---

# Drive any session over ACP, one writer at a time

hage first adopted foreign sessions (started outside hage) **read-only**: only sessions it created could be
prompted, interrupted or stopped. For the cockpit (#145) Max wanted to drive every session the same way.
hage now drives a foreign session too, over the same route as its own (ACP; stream-json for agy), but
**never while another process has that conversation open**: an exited foreign session is resumed and then
driven; a live one is **handed over** (Take over: end it, wait for its exit, load it; or Fork into hage: a
new child session), never shared. `origin` stays a fact of birth; the derived term **Drives** decides what
hage may do.

## Considered options

- **Keep foreign sessions read-only.** Rejected: the browser would drive some sessions and only watch
  others, for a reason the user cannot see in the session itself.
- **Drive a live terminal session in place**, by Herdr keystrokes, a tty, or a second ACP process on the
  same session id. Rejected on measurement (`research/acp-two-writers`, 431eb78; claude 2.1.285, omp
  17.4.0, agy 1.3.3): a live terminal and a second writer never see each other's turns, and the record is
  damaged (claude branches the transcript and its ACP replay can show a branch the model does not follow;
  omp's full-file rewrites delete the other writer's turns; agy overwrites the other writer's steps).
  Keystrokes also race the human's typing and reach only sessions in a Herdr pane.
- **ACP for live sessions.** Not possible: ACP v1 is stdio to a process the client starts; no agent's
  terminal serves ACP (`research/acp-foreign-sessions`, 2c698c1).

## Consequences

- Before any resume or load, the daemon checks for a live process of the session and refuses if it finds
  one, for created sessions too. A wrong "not live" answer corrupts a conversation, so the liveness source
  per agent matters (#157).
- A live bridge (the omp/pi extension can steer with user authority) stays possible later, but it is not
  the route.
