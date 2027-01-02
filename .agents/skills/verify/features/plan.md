# Plan progress

hage reads the plan or todo list an agent keeps for a session (claude `TodoWrite` or `TaskCreate`/`TaskUpdate`, codex `update_plan`, omp `todo`, agy `task.md`, cursor the chat's root todo list, opencode `todowrite`) and gives it as done of total and the current item. `hage plan <session>` prints it, `session.plan` gives it, and each `session.list` row from hage web has `plan`. A plan that the newest turn did not change is `stale`. No plan is `null`, never "0/0".

## Sub-features

- `plan-none`: a session with no plan prints `no plan`.
- `plan-progress`: after an `update_plan`, `1/3  now: <item>` and one line per item.
- `plan-marks`: each item line has `[x]` (done), `[/]` (in progress), `[!]` (blocked) or `[ ]`.
  omp sends `blocked`.
- `plan-stale`: after a later turn that does not change the plan, the first line ends `(the newest turn did not change it)`.
- `plan-json`: `--json` prints the `session.plan` reply, with `stale`.
- `plan-web-row`: `session.list` through hage web has `plan` on the row.
- `plan-fresh`: a new `update_plan` clears `stale`; an `abandoned` step leaves the count.
- `plan-card`: the session-node card shows the plan.

## How to get to it (user POV)

- CLI: `hage plan <session>` and `hage plan <session> --json`.
- Page: the session-node card shows it in the **Plan** slot (or as a plan chip under the trail,
  setting **+ Plan progress**), and **Next** can show the current item with a `plan` tag.

## Driving it with vh

Preconditions: the baseline in `README.md`. The fake codex writes an `update_plan` call into its rollout for a turn
text `plan:<step>=<status>,...`.

- `mkdir -p "$HV_ROOT/work"`; `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name pl-one`.
- `"$VH" record plan-none "$VH" hage plan pl-one` prints `no plan`.
- `"$VH" hage prompt pl-one "plan:Read=completed,Write=in_progress,Test=pending"`, then
  `"$VH" record plan-progress "$VH" hage plan pl-one` prints `1/3  now: Write` and `[x] Read`, `[/] Write`, `[ ] Test`.
- `"$VH" hage prompt pl-one "hello"`, then `"$VH" record plan-stale "$VH" hage plan pl-one`: the first line ends
  `(the newest turn did not change it)`; `"$VH" record plan-json "$VH" hage plan pl-one --json` has `"stale": true`.
- `"$VH" record plan-web-row "$VH" rpc session.list '{"tempCwd":"show"}'`: the row has `"plan":{"done":1,"total":3,...}`.
- `"$VH" shot plan-card / 6000`, then open the PNG. Look for `1/3 · Write` in the Plan row of the
  `pl-one` card, dimmed because the plan is stale. The shot can cut the card: a `page_steps.mjs`
  `read:` of the leaf element whose text matches `1/3` finds `1/3 · Write` (an SVG text). **Next** shows the plan item only when no ask, no Assistant top item (an offer or a result to
  review) and no ended turn comes first (`cardNext` in `needs-you.js`).
- `"$VH" hage prompt pl-one "plan:Read=completed,Write=completed,Test=abandoned"`, then
  `"$VH" record plan-fresh "$VH" hage plan pl-one` prints `2/2` with no stale note.

## Gotchas

- The fake writes the plan only into the rollout; a real agent's shape per agent is in
  `docs/agents/adding-a-coding-agent.md`, row "Plan progress".
- `stale` needs a known newest turn start: a turn hage started, an open turn, or the turn index.
