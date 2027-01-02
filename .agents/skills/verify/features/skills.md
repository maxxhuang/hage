# Skill uses

hage reads the skills that a session loaded from the agent's own record: the person's slash command or `$name`, the model's own load, and a scheduled prompt. `hage skills <session>` prints one line per use in time order, and `session.skills` gives the same list to the page. In hage web the built-in `skills` extension draws a Rail or Tab on each session node's right edge, a timeline card, and a **skills** section in the panel. The built-in `skill-beads` extension draws one bead on the node's top-left corner for each skill icon rule that matched.

## Sub-features

- `skills-human`: a `$name` skill block is a `human` use.
- `skills-model`: a read of a skill's `SKILL.md` is a `model` use, named from its plugin path.
- `skills-once`: a skill read again in one turn is one use. Unit tests prove it; vh cannot drive it.
- `skills-subagent`: a use inside a subagent ends in `  (in subagent <label>)` in the CLI, shows `in <subagent>` in the panel and a `↳` on the card. Unit tests prove it; vh cannot drive it.
- `skills-json`: `--json` prints the `session.skills` reply.
- `skills-none`: a session with no transcript yet prints `no transcript yet: skill uses not readable`.
- `skills-rail`: with Skills on the node All and Skill nodes Rail, a node shows one name pill per skill (`×N`, origin marks) outside its right border.
- `skills-tab`: with Skill nodes Tab, one `N skills` tab (`1 skill` for one) on the right edge and no extra room.
- `skills-card`: a press on a pill or the tab opens the timeline card; a row opens to each use.
- `skills-setting`: Skills on the node Off shows no mark; `session.list` has no `skills` only when no loaded extension declares `sessionData: ["skills"]` (skill-beads does). Recent shows the newest turn's skills.
- `skills-panel`: the panel's Activity tab has a **skills (N)** row only when the session has a use.
- `skill-beads-tab`: Settings -> Skill beads says that no beads show with no rules; rows add, remove and move, show a live preview and an error line for a bad pattern, and save; Try a skill name says which rule matches.
- `skill-beads-node`: a session that used a skill that a rule matches has one bead for the rule, after the start mark, in the Constellation and in the Lanes and the Ledger at Full; none on a plain session.
- `skill-beads-card`: hovering a bead shows the pattern and the skills with count, first and last use and origins; a press pins the card with every use; Esc or a press outside closes it.
- `skill-beads-rail-off`: with Skills on the node Off the beads stay and the Rail is gone, because the extension declares `sessionData`.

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
  `"$VH" rpc session.skills "{\"sessionId\":\"$S\"}"` give the same `{sessionId, readable, skills}`.

- **The page.** Make three codex sessions; prompt `skill:human:grilling`, then several `skill:model:/x/.codex/plugins/cache/mk/tools/1.0/skills/<n>/SKILL.md` turns on one, and none on another.
  `"$VH" shot skills-rail-all /` shows the Rail. Set the style or scope by writing `{"tempDirs":"show","skillNodes":"tab"}` or `{"tempDirs":"show","skillsTree":"recent"}` into `$HV_ROOT/h/web-settings.json` (the bridge reads it at each request), then `shot` again.
  `"$VH" rpc session.list '{"tempCwd":"show","skills":true}'` shows `skills` and `turnStartedAt` on each row.
- **Off.** Write `{"tempDirs":"show","skillsTree":"off"}`, then call `"$VH" rpc session.list '{"tempCwd":"show"}'`
  without `skills`. With skill-beads on, every row still has `skills` (it declares `sessionData`); turn it
  off first with `"$VH" rpc extensions.setOn '{"id":"skill-beads","on":false}'` (at once; the CLI toggle
  can take 30 s, see Gotchas). Then no row has `skills`. hage web keeps a caller's `"skills":true`, so do
  not send it here.
- **A press.** `shot` cannot click. Drive headless Chrome over its debugging port (press the element `g.skn` or `g.skx` with `Input.dispatchMouseEvent`) and capture with `Page.captureScreenshot`; `rpc` shows the data the press reads.

- **Skill beads.** Sessions `skilled` (prompts `skill:human:grilling`, then `skill:model:<plugin path>/pstack/1.0/skills/tdd/SKILL.md`, `.../why/...`, `.../tdd/...` again, and a `tools` plugin `wayfinder`),
  `lead` with its child `review` (`--parent lead --start blank`, prompt `skill:human:grilling`) and `plain`. With no saved rules
  run `node .agents/skills/verify/scripts/skill_beads_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" <prefix>`: real mouse and keyboard input
  writes two rules and a bad one in the tab (a shot of the empty tab and the filled one), removes and moves rows, checks the saved
  `skill-beads.rules` text after each, then hovers a bead (card), presses it (pinned card, with polls and a pointer move), closes it with Esc
  and with a press outside, and reads the corner marks in the Lanes and the Ledger at Full. `STEP=off` skips the tab part and reuses the saved rules:
  write `{"tempDirs": "show", "skillsTree": "off"}` into `$HV_ROOT/h/web-settings.json` first and the report has `rail: 0` with the beads still drawn.
  `EXT=skill-beads node .agents/skills/verify/scripts/corner_anchor_toggle.mjs ...` counts its marks after `"$VH" hage extensions off skill-beads`, `on` and `reload`.
  Reset the rules with `"$VH" rpc settings.set '{"extensions":{"skill-beads":{"rules":""}}}'`. Restart hage web after a change to the page scripts.
- **Skill beads past the fold, and a live session.** A session `many` with twelve prompts `skill:human:s01` .. `s12` and the saved rules
  `[{"pattern":"^s01$","icon":"A"}, … {"pattern":"^s12$","icon":"L"}]` (one `settings.set` call with the list as a JSON string): the corner shows
  eight beads and `+4`. With `VH` and `HV_ROOT` exported, `node .agents/skills/verify/scripts/skill_beads_fold_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" fold`
  hovers the corner, presses the last bead (it sits only in the expanded row) and moves the pointer away: the card stays at its bead and the row
  stays open across four polls, while two prompts about 6 s apart (`LIVE=off` skips them) makes the session change under the card; Esc closes the card and the row.

## Gotchas

- The fake agent only fakes the agent binary. A claim about what a real agent records needs a real
  transcript: run the readers read-only against one (see the research in #444) and report counts, not content.
- A session with a transcript and no skill use prints `no skill uses`.
- OpenCode skill uses need a real opencode: see `opencode.md` (`opencode_readers.sh`).
- The daemon keeps a transcript miss for 5 s. A `hage skills` within 5 s after `no transcript yet` can
  print it again after the first turn: wait more than 5 s.
- The web bridge keeps the answer to "does a loaded extension declare `sessionData`" for up to 30 s after a change made with the CLI (`hage extensions off`); a toggle through hage web (`extensions.setOn`) updates it at once.
