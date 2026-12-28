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
  shows "+N"; hovering a corner that overflows expands the full row over the border, at the same bead
  spacing and size, and a pin seat at the end of the open row (or a press on its backing) pins it.
  The open row wraps at the width of the node's face, away from the card, so it stays within reach.
  A corner that fits never opens.
- **The open row draws above the page, not in its node.** A row drawn in the node would take the clip
  and the paint order of every view that holds the node. The collapsed row stays in the node; while a
  corner is open the host draws its whole row on one layer over the page, in the node's own
  coordinates under the node's screen matrix, and keeps it at the node's place. No view clips it.
  This is the host's own drawing: an extension still gives only marks.
- **A seat straddles the border.** Its disc lies mostly outside the card (a third of it inside,
  mirrored below the bottom border), so no mark covers the card's title or status line.
- **A corner mark is never placed by its extension.** Node edges stay for marks that are not at a
  corner (the subagent Rail and Tab, the skills rail) until a corner fits them.

Considered: an option on `hage.session.edge` that gives an extension the corner point and the
width used before it. It was smaller, but it kept spacing and overflow in each extension, and one
name would have meant two contracts.
