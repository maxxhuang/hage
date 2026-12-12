# Built-in extensions

- A built-in imports only `hage.extension_api`, `hage.agent_api` (for a coding-agent adapter),
  the standard library and pydantic. It never imports hage core.
  `app/tests/test_extension_load.py` checks this. The one exception is `search`: numpy and
  model2vec (the `hage[search]` extra), imported inside the functions that use them, so the
  extension loads without the extra.
- One folder for each extension: `<id>/extension.json`, and its daemon half, its page half or
  both. See `README.md`.
- To build a feature as an extension, read `docs/agents/adding-a-hage-extension.md`. To move a
  core feature onto one, read `docs/agents/extension-migration-checklist.md`. To add a coding
  agent, read `docs/agents/adding-a-coding-agent.md`. These paths are from the repo root.
