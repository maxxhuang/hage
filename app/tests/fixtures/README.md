# Normalizer fixtures

One small transcript per registered agent, `<agent>/**/transcript.jsonl`, hand-written in the
format measured for that agent. Do not copy a real transcript here: it holds real prompts and
paths. `tests/test_agent_guards.py` runs each adapter's normalizer on its fixture. See step 3 of
`docs/agents/adding-a-coding-agent.md`.

When the agent's identity comes from the path, mirror its layout below `<agent>/` (agy:
`agy/brain/<id>/.system_generated/logs/transcript.jsonl`, with `agy/history.jsonl` for the cwd).

`toad/tool-details.json` is a hand-written ACP replay (one tool card of each kind) for
`tests/test_toad_tool_details.py`; that test pins its digest.
