# Model choice

A user picks the model and effort of a session: from the agent's model catalog when the session
starts, and again while it runs. hage shows one model for each session, the one the agent
reports when it is known, with a mark when the stated value is applying, held or not taken (#204).

## Sub-features

- `models-catalog`: `hage models <agent>` (`agent.models`) prints the agent's catalog; `--refresh`
  asks the agent again, `--json` prints the raw reply.
- `models-spawn`: `hage new --model <id> --set effort=<e>` starts a session with that config.
- `models-live`: `hage config <session> --model … --set effort=… --unset …` (`session.setConfig`)
  applies a change at once, or holds it for the end of the running turn. On a stopped session it
  stores the change for the next resume: `(applies when the session resumes)`.
- `models-reported`: `hage ls` (`MODEL` column), `hage ls --json` and `hage config <session>`
  show the reported model and the stated one. Only `hage ls` prints a mark: `*` (stated, not
  taken) or `>` (applying or held). `hage config <session>` puts a note in its `reported:` line
  (`(<age>; differs from stated)` or `(<age>; applying: model=…)`) and prints a held change on
  its own line, `held for the end of the running turn: …`. `hage ls --json` carries the raw
  `config`, `reported` and `heldConfig`, with no mark.
- `models-resume`: `hage resume <session> --model <id> --effort <e>` (`session.resume`) resumes
  with that config and stores it; without the flags the resume states the stored model, else the
  model the session last reported. `--model` and `--effort` are refused on a live session and with
  `--interrupted`.
- `models-spawn-picker`: hage web's spawn form offers the catalog in a sheet, a popover and the
  composer, a typed id, and a refresh.
- `models-live-popover`: the model popover on a session panel's header applies a change, holds it
  during a turn, and is read only where hage cannot change it. Its status line says `Applied.`,
  the turn-held line, or `Saved: it applies when the session resumes.` for a session that is not
  live. While the popover is open, the status line
  follows each poll: the turn line goes when the held change applies and comes when another client
  holds one (#972). A stopped session's conversation
  slot has a **Model & effort** button that saves a change for the next resume.
- `models-shown-web`: the panel header's agent icon label, the node icon's tooltip and a fork's
  **Default (parent: X)** show the shown value.

## How to get to it (user POV)

- CLI: `hage models`, `hage new --model`, `hage config`, `hage ls`.
- Page: **Model** in the spawn form; the agent icon on a session panel's header opens the live
  popover. The page sends `agent.models`, `session.new` and `session.setConfig`, and reads each
  session's config from the `session.list` rows.

## Driving it with vh

Preconditions: the baseline in `README.md`. The fake codex answers `model/list` with
`gpt-6.1-sol` (default, efforts low medium high), `gpt-6-luna` and `gpt-plain`; a thread with no
model runs `gpt-fake/medium`.

- **Catalog.** `"$VH" record mc-models "$VH" hage models codex --refresh` lists the three models,
  `*` on `gpt-6.1-sol`.
- **Spawn.** `S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --model gpt-6-luna --set effort=xhigh | tail -1)`,
  then `"$VH" hage prompt "$S" "echo:hi"`. `"$VH" record mc-ls "$VH" hage ls --temp` shows
  `gpt-6-luna/xhigh` in `MODEL`.
- **Live change.** `"$VH" record mc-config "$VH" hage config "$S" --model gpt-6.1-sol --set effort=low`
  prints `(applied)`. During `"$VH" hage prompt "$S" slow` (background), a change prints
  `(held: applies when the running turn ends)`, and `"$VH" hage config "$S"` shows the held line.
  `--unset effort` drops effort from the `stated:` line; the page calls this **Agent default**.
  After `"$VH" hage stop "$S"`, a `"$VH" hage config "$S" --set effort=medium` prints
  `(applies when the session resumes)`.
- **Resume with a model.** Stop `"$S"` (`"$VH" hage stop "$S"`), then
  `"$VH" record mc-resume-ok "$VH" hage resume "$S" --model gpt-6-luna --effort medium` resumes
  it, and `"$VH" hage config "$S"` shows `stated: effort=medium model=gpt-6-luna`. Now `"$S"` is
  live, and a resume of a live session is refused (`is live: change its model and effort with hage
  config`): stop it again first. The fake `gpt-6-luna` offers only `medium` and `xhigh`, so a resume
  with `--effort low` prints `warning: ... offers no effort 'low' in its catalog ... sent as typed`
  and goes on; codex takes `low` at its next prompt, so `"$VH" hage config "$S"` shows it held until then.
- **Held value kept after a failure that is not a refusal (#720).** With `"$S"` stopped, resume it
  with `--model gpt-6-luna --effort high` (it prints the same warning for `high`), then
  `"$VH" hage prompt "$S" "fail:serverOverloaded:Selected model is at capacity. Please try a different model."`:
  the fake ends the turn `failed` with that text and `codexErrorInfo` `serverOverloaded`. The text
  names the model, so the old rule reverted it; the prompt fails with that text and
  `"$VH" hage config "$S"` still shows `stated: effort=high model=gpt-6-luna`. A
  `"$VH" hage prompt "$S" echo:ok` after it runs with that value.
  `"$VH" hage resume "$S" --model nope` (stopped) prints `warning: codex has no model 'nope' in its
  catalog; sent as typed` and the resume goes on.
  `"$VH" hage resume --interrupted --model gpt-6-luna` fails with `--model and --effort name one
  session`; `"$VH" hage resume "$S" --model gpt-plain` on a live session fails with `is live`.
  A plain `"$VH" hage resume "$S"` after a stop states the stored `gpt-6-luna`.
- **Reported.** `"$VH" record mc-show "$VH" hage config "$S"` prints `stated:` (as `effort=… model=…`) and `reported:`.
  `"$VH" hage ls --json --temp` carries the raw `config`, `configAt`, `reported` and `heldConfig` on each row of `sessions`.
- **Spawn picker.** `. "$HV_ROOT/instance.env"; timeout 180 node .agents/skills/verify/scripts/spawn_picker_shots.mjs "$PORT" "$(mktemp -d)" "$EVIDENCE" "$HV_ROOT/work"`.
- **Live popover.** Make an idle codex session, a busy one (`slow`) and an agy session, then
  `timeout 180 node .agents/skills/verify/scripts/live_pick_shots.mjs "$PORT" "$(mktemp -d)" "$EVIDENCE" light <idle> <busy> <agy>`.
- **Popover and composer polish (#615).** On an idle codex session `"$S"`,
  `. "$HV_ROOT/instance.env"; timeout 180 node .agents/skills/verify/scripts/live_pick_polish.mjs "$PORT" "$TOKEN" "$(mktemp -d)" "$EVIDENCE" light "$S"`
  (and again with `dark`). It states the model `gpt-6.1-sol-extended-context-preview-2026-12` and
  the effort `max` through `/api/rpc`, opens the popover and prints four checks: the title stays on
  one line and a cut title has the full text as its hover title; the Effort row has a selected
  `max` chip (not in the catalog); after `session.setConfig {"model": "gpt-6-luna"}` from outside
  the page, the title reads `GPT-6 Luna` within 5 s; the composer's model chip is as wide as its
  label. Exit 0 when all four pass.
- **Shown model on the page.** Make a plain session, one with a change applying and one with a
  change held, then
  `timeout 180 node .agents/skills/verify/scripts/shown_model_shots.mjs "$PORT" "$(mktemp -d)" "$EVIDENCE" light <plain> <applying> <held>`.
- Each script prints its facts as JSON and writes its shots to the out folder. Open the PNGs.

### Picker states (#928)

Start the instance with a model list for the fake agy (agy's `<id>\t<label>` lines; without it
`agy models` prints nothing, the agy catalog is empty, and `"$VH" hage models agy` prints `agy: no models known yet`), then run the script:

```sh
L="$(mktemp -d)/agy-models.txt"; cp app/tests/fixtures/models/agy-models.txt "$L"
eval "$("$VH" up --env FAKE_AGY_MODELS="$L")"; source "$HV_ROOT/instance.env"
timeout 400 .agents/skills/verify/scripts/picker_states.sh "$EVIDENCE/ps"
```

It makes a codex and an agy session, writes the shots and `ps1.json` and `ps2.json` (each read),
and `agy-respawn.txt`.

State: spawn stale. `picker_states.sh`, shot `ps1-spawn-stale.png`. The page clock is set 25 h
ahead in the browser, as the daemon's codex list is always fresh. The codex status reads
`as of 1 d ago · from codex model/list`.

State: spawn failed. `picker_states.sh`, shot `ps2-spawn-failed.png`. The script moves the list
file away and presses ↻ with agy picked: `Last refresh failed: agy models exited 1: error: could
not list models. The list is as of 2 min ago.`, and the old list stays in the select.

State: spawn agy no effort. `picker_states.sh`, shot `ps1-spawn-agy-no-effort.png`. With agy
picked the Model select lists the five Gemini models and the form has no effort control.

State: live agy after respawn. `picker_states.sh`, shots `ps1-live-agy-picked.png` and
`ps2-live-agy-after-respawn.png`. The agy session's popover is not read only; a pick of
`gemini-4-carbon-high` says `Applied.`, the next turn's agy spawn in `agy-respawn.txt` carries
`--model gemini-4-carbon-high --conversation <id>`, and the popover then still shows the pick with
no effort row. The fake agy reports no model, so `hage config` says `reported: nothing yet`.

State: pane popover. `picker_states.sh`, shot `ps2-pane-popover.png`. `verify` never starts Herdr,
so the script opens the popover in the browser on the codex row with `runsIn` set to `pane`. It is
read only: Reported, Model and Effort rows and `Runs in a pane: change it there with /model`.

State: fork agent default. `shown_model_shots.mjs` (the **Shown model on the page** step), shot
`sm-light-fork.png`. The form offers the fork by itself on a fake codex session (`readable: true`):
the start is `fork` and the model select reads `Default (parent: gpt-fake)`, with
`Agent default (parent's model: gpt-fake)` as its hover title while Default is picked. The script
prints that title as `selectTitle` in the fork facts, and fails when the form does not offer the fork.

## Gotchas

- A daemon start refreshes each installed agent's catalog. `vh up` points codex and agy at their
  fakes; a real agent there would make a model call.
- A session in a Herdr pane refuses a change through `hage config` ("Runs in a pane: change it
  there with /model"). A plain `hage config <session>` read prints only the `reported:` line, then
  that note; the page shows only its reported model, with no mark.
- The shown-value rule has two copies (`hage/shown_model.py`, `web/static/shown-model.js`) and one
  case table (`app/tests/fixtures/shown_model.json`). Prove a rule change on both the CLI and the
  page.
