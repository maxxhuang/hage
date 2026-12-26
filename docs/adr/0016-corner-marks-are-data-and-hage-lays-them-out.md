---
status: accepted
---

# Corner marks are data, and hage lays them out

The start mark (fork, seeded or blank) was drawn by core at the top-left corner of a child's
plate, and skill beads must sit next to it. A **node edge** draws itself: each extension picks its
own coordinates and the host does no overlap control. A second mark beside the start mark would
then copy the start mark's geometry, and every later mark would have to know all the others. We
decided:

- **A corner anchor at each of the four corners of a session node's border.** An extension gives
  **corner marks** as data (a key, an icon, a title, an `order`); hage places them in one row along
  the top or bottom border, from the corner inwards, lowest `order` nearest the corner.
- **hage owns the overflow.** Each corner uses at most half of its border. The last seat that fits
  shows "+N"; hovering the corner expands the full row over the border, at the same bead spacing
  and size, and a press on "+N" pins it.
- **A corner mark is never placed by its extension.** Node edges stay for marks that are not at a
  corner (subagent beads, the skills rail) until a corner fits them.

Considered: an option on `hage.session.edge` that gives an extension the corner point and the
width used before it. It was smaller, but it kept spacing and overflow in each extension, and one
name would have meant two contracts.
