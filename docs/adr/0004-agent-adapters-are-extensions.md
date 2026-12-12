---
status: accepted
---

# Agent adapters are hage extensions, on a separate agent API, changed only at a restart

Each coding agent that hage knows (claude, omp, pi, agy) is an **adapter extension**: a built-in hage
extension that calls `hage.agents.register(adapter, order=n)`. hage's core names no agent: no
`default_adapters()`, no `DEFAULT_AGENT`, no per-agent table in the daemon or the page. Decided in
[Agent adapters as extensions (D4)](https://github.com/maxxhuang/hage/issues/308).

An adapter extension imports `hage.extension_api` and a second public module, **`hage.agent_api`**: the
adapter contract (a base class whose optional members have defaults) and the shared helpers (generic
transcript readers, the normalized update vocabulary, the ACP client, hook files, the omp/pi agent-extension
installer). Where core needs per-agent behaviour, it gets a hook point in the contract, never a branch on an
agent name.

A reload of an adapter extension, or a change to its on/off switch, takes effect at the next daemon start.

## Considered options

- **Let built-in adapters import any of core.** Rejected: the contract would stay implicit, and the
  import rule that `test_extension_load.py` checks would have an exception that only some extensions get.
- **Put the adapter contract in `hage.extension_api`.** Rejected: every extension would see a large
  surface that only adapter extensions use.
- **Swap adapters at a live reload.** Rejected: live drives, ACP clients and hook calls hold the adapter
  object; a swap under them is a risk for a rare action.

## Consequences

- `hage.agent_api` is a public surface: a change to it is an API change, like `hage.extension_api`.
- The extension host reports "restart needed" for an adapter extension that changed; other extensions
  still reload live.
- An agent that is off is not seen, but its store rows stay and its installed hook fails open.
