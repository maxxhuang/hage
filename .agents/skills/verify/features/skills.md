# Skill uses

hage reads the skills that a session loaded from the agent's own record: the person's slash command or `$name`, the model's own load, and a scheduled prompt. `hage skills <session>` prints one line per use in time order, and `session.skills` gives the same list to the page. In hage web the built-in `skills` extension draws a Rail or Tab on each session node's right edge, a timeline card, and a **skills** section in the panel.

## Sub-features

- `skills-human`: a `$name` skill block is a `human` use.
- `skills-model`: a read of a skill's `SKILL.md` is a `model` use, named from its plugin path.
- `skills-once`: a skill read again in one turn is one use. Unit tests prove it; vh cannot drive it.
- `skills-subagent`: a use inside a subagent ends in `  (in subagent <label>)` in the CLI, shows `in <subagent>` in the panel and a `↳` on the card. Unit tests prove it; vh cannot drive it.
- `skills-json`: `--json` prints the `session.skills` reply.
- `skills-none`: a session with no transcript yet prints `no transcript yet: skill uses not readable`.
- `skills-rail`: with Skills on the node All and Skill nodes Rail, a node shows one name pill per skill (`×N`, origin marks) outside its right border.
- `skills-tab`: with Skill nodes Tab, one `N skills` tab on the right edge and no extra room.
- `skills-card`: a press on a pill or the tab opens the timeline card; a row opens to each use.
- `skills-setting`: Skills on the node Off shows no mark and `session.list` has no `skills`; Recent shows the newest turn's skills.
- `skills-panel`: the panel's Activity tab has a **skills (N)** row only when the session has a use.

## How to get to it (user POV)

- CLI: `hage skills <session>` and `hage skills <session> --json`.
- Page: Settings → Fleet view → Skills on the node (off, recent, all) and Skill nodes (rail, tab); press a pill or the tab; pick a session and read **skills** under Activity.

## Driving it with vh

Preconditions: the baseline in `README.md`. The fake codex writes a skill use into its rollout for a turn
text `skill:human:<name>` or `skill:model:<path to a SKILL.md>`.

- **No transcript.** `S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name sk-one | tail -1)`, then
  `"$VH" record skills-none "$VH" hage skills sk-one`. It prints `no transcript yet: skill uses not readable`.
- **Human.** `"$VH" hage prompt sk-one "skill:human:grilling"`. Then `"$VH" record skills-human "$VH" hage skills sk-one`
  prints a line with `human` and `grilling`.
- **Model, named from the path.** In a new turn:
  `"$VH" hage prompt sk-one "skill:model:/x/.codex/plugins/cache/mk/tools/1.0/skills/wayfinder/SKILL.md"`. The list then has
  `model      tools:wayfinder`.
- **A new turn is a new use.** Send the same `skill:model:…` prompt again: the list has a second
  `tools:wayfinder` line. This does not prove `skills-once`: the fake codex writes one skill record
  per turn, so only the unit tests (`app/tests/test_*_skill_uses.py`) prove it.
- **JSON and the page method.** `"$VH" record skills-json "$VH" hage skills sk-one --json` and
  `"$VH" rpc session.skills "{\"sessionId\":\"$S\"}"` give the same `{readable, skills}`.

- **The page.** Make three codex sessions; prompt `skill:human:grilling`, then several `skill:model:/x/.codex/plugins/cache/mk/tools/1.0/skills/<n>/SKILL.md` turns on one, and none on another.
  `"$VH" shot skills-rail-all /` shows the Rail. Set the style or scope by writing `{"tempDirs":"show","skillNodes":"tab"}` or `{"tempDirs":"show","skillsTree":"recent"}` into `$HV_ROOT/h/web-settings.json` (the bridge reads it at each request), then `shot` again.
  `"$VH" rpc session.list '{"tempCwd":"show","skills":true}'` shows `skills` and `turnStartedAt` on each row.
- **Off.** Write `{"tempDirs":"show","skillsTree":"off"}`, then call `"$VH" rpc session.list '{"tempCwd":"show"}'`
  without `skills`: no row has `skills`. hage web keeps a caller's `"skills":true`, so do not send it here.
- **A press.** `shot` cannot click. Drive headless Chrome over its debugging port (press the element `g.skn` or `g.skx` with `Input.dispatchMouseEvent`) and capture with `Page.captureScreenshot`; `rpc` shows the data the press reads.

## Gotchas

- The fake agent only fakes the agent binary. A claim about what a real agent records needs a real
  transcript: run the readers read-only against one (see the research in #444) and report counts, not content.
- A session with a transcript and no skill use prints `no skill uses`.
- OpenCode skill uses need a real opencode: see `opencode.md` (`opencode_readers.sh`).
- The daemon keeps a transcript miss for 5 s. A `hage skills` within 5 s after `no transcript yet` can
  print it again after the first turn: wait more than 5 s.
