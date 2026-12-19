# Scope

hage is a small, focused tool. It shows coding-agent sessions and lets one person drive them. The
maintainer judges each idea against the bar below. Use issues to track changes to hage. Use
GitHub Discussions for questions.

## The bar

An idea stays open only if it passes **both** parts:

1. **Observed failure.** It describes a real hage session where something went wrong. Say what
   you ran, what hage did, and what you expected. An idea of the form "it would be better if..."
   does not pass this part.
2. **Fit.** It fits the maps and the ADRs. It does not match a file in
   [`.out-of-scope/`](./.out-of-scope/) or an earlier rejection. It is not a setting or a branch
   that serves only one person's workflow. Put such a preference in your own `AGENTS.md`, or in a
   fork.

The size of a change does not matter. A one-word fix and a large feature pass the same bar. A
reaction or a +1 comment does not count.

## Already decided

Each file in [`.out-of-scope/`](./.out-of-scope/) records one rejected idea and the reason. Read
the files before you file an issue. An issue number in a "Prior requests" list from before the
public repo refers to the private archive, as in [`docs/research/README.md`](./docs/research/README.md).

- [`agent-answers-asks.md`](./.out-of-scope/agent-answers-asks.md)
- [`agent-message-steering.md`](./.out-of-scope/agent-message-steering.md)
- [`inferred-goals.md`](./.out-of-scope/inferred-goals.md)
- [`manual-lineage-links.md`](./.out-of-scope/manual-lineage-links.md)
- [`proving-the-human-caller.md`](./.out-of-scope/proving-the-human-caller.md)
- [`read-only-shows-do-not-act.md`](./.out-of-scope/read-only-shows-do-not-act.md)
- [`remote-agents-and-chat-channels.md`](./.out-of-scope/remote-agents-and-chat-channels.md)
- [`screen-scraping-and-tmux.md`](./.out-of-scope/screen-scraping-and-tmux.md)
- [`second-writer-on-a-live-session.md`](./.out-of-scope/second-writer-on-a-live-session.md)
- [`third-party-extensions.md`](./.out-of-scope/third-party-extensions.md)
- [`undocumented-agent-control-surfaces.md`](./.out-of-scope/undocumented-agent-control-surfaces.md)

[`docs/adr/`](./docs/adr/) holds the architecture decisions. An idea that reverses an ADR needs a
new observed failure and a new ADR.

## Unclear issues

An issue that the maintainer cannot judge against the bar gets one round of questions and the
`needs-info` label. If the reporter does not reply in 14 days, the issue is closed. A rejected
issue is closed as "not planned" with a link to the file in `.out-of-scope/`.
