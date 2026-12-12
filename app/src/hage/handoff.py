"""What core knows of the `handoff` extension, which seeds a child with its parent's context
(#148, #176, #304). Core keeps the child's handoff folder under `paths.handoffs`."""

ID = "handoff"
OFF = (
    "the handoff extension is off, so a child cannot be seeded;"
    " switch it on with `hage extensions on handoff`"
)


def handoff_line(seed: str) -> str:
    """The seed's first paragraph: where the child's context is, not the context itself."""
    return seed.split("\n\n", 1)[0].strip()
