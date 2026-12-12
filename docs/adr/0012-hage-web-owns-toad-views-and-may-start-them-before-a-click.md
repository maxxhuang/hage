---
status: accepted
---

# hage web owns Toad views and may start them before a click

The [Toad loading map](https://github.com/maxxhuang/hage/issues/558) kept recent Toad views per
browser tab and ruled that hage starts no view before a click. Its work cut replay and daemon cost.
A cold open still takes about 1.2 s on a small session and 3.4-3.8 s on a large one, and a new or
closed tab loses every kept view. The process start and first paint (about 0.8 s) are part of each
cold open, and no tab-scoped cache can remove them. So the map changes two rules:

- **hage web, not the tab, owns kept conversations.** A Toad app stays alive when its socket
  closes, and a later socket from any tab reattaches to it with a full redraw. The count and the
  memory limit apply once for all tabs. When two tabs show the same session at the same time,
  the second tab gets its own app.
- **hage web may start a Toad view before a click.** That includes one **spare**, bound to no
  session, which the next cold open binds. It also includes a refill of free kept slots with the
  sessions opened last. A started view never evicts a view that the person used, and the
  memory limit applies to it. A started view never starts or resumes a coding agent. The one-writer
  rule (ADR 0002) and the resume-on-click rule are unchanged.

## Considered Options

- **A warm pool of several spares.** Rejected: one spare covers a single tab that switches between
  sessions, and the trace must first show that one spare saves at least 0.4 s.
- **Prewarm from guesses** (pending asks, recent turns, pointer hover). Rejected: a guess is
  wrong too often to justify the memory. Only the person's own last-opened list fills free slots.
- **Keep views per tab and make the cold path faster.** Rejected as the only route: it cannot help
  the new-tab case.

## Consequences

- A Toad app can live for hours. hage web recycles a hidden view when its memory use or latency
  doubles. The spare is new after each use.
- A hage web restart still ends every view. The refill brings back the last-opened views when the
  first tab connects, because a Toad app needs that tab's screen size.
