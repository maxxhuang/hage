---
status: accepted
---

# A model catalog comes only from the agent's own report

To let a person pick a coding agent's model and effort, hage needs each agent's **model catalog**
(#554). hage takes it only from what the agent reports: codex's app-server `model/list`,
`omp models --json`, `pi --list-models`, `agy models`, and the ACP `configOptions` of the sessions
that hage drives. hage keeps no list that it writes itself. Agents add and remove models with each
release, and a list for five agents would go stale.

Consequences that can surprise a reader:

- claude has no offline source. Its catalog comes only from the `configOptions` of a claude
  session that hage starts or resumes, so on a new install the claude catalog can be empty.
- hage never refuses a stated model for being absent from the catalog. The picker and
  `hage new --model` accept a typed id, and the agent refuses a bad value. A custom or new model
  works before any catalog shows it.
- At Resume, hage warns when the catalog lists models but not the stated one. It still sends it;
  the agent decides. A refused value is not kept.
- An effort that hage does not know for a model is offered from the agent's union of reported
  efforts. The agent clamps or refuses a value that does not apply.

## Considered options

- **A list that hage maintains, with the agent's report as an update.** Rejected: hage would have
  to follow every agent's release to stay correct, and a stale list hides the real choices.
- **Check a stated model against the catalog.** Rejected: the catalog can be old or empty
  (claude), and the agent already refuses a bad value.
