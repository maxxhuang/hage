# Asks

When an agent in a gating mode wants to run a tool, it waits for the human. The ask shows in `hage pending` and in the page's **Needs you**. The human allows or denies it, and the turn continues.

## Sub-features

- `ask-raise`: a gated tool call becomes a pending ask, with its payload.
- `ask-allow`: allow once, and the turn ends normally.
- `ask-deny`: deny, and the agent does not run the tool.
- `ask-web`: the page answers the same ask through `ask.answer`.
- `ask-question`: an agent's question tool opens a Question ask (`kinds: answer, reject_once`
  with `questions`); `hage answer <a_…> 1=<choice>` or `ask.answer {kind: "answer", answers}`
  answers it, `hage deny` declines it (#425). The fake codex's `question` turn raises one; a
  real claude (`AskUserQuestion`), omp or pi (`ask_user`) raises one too; a created omp has no
  `ask` of its own (`omp_ask_off.yml` on its argv, #932). The unit path is
  `uv run pytest -q tests/test_elicitation.py tests/test_question_tool.py`, and the real path
  `uv run pytest -q -m real_agent -k question`.
- `ask-question-toad`: `hage acp-proxy` shows a Question in Toad as one dialog per question,
  each choice a button, plus **✎ Other: type my own answer** and **Decline** (#427); multiSelect choices are ☐/☑ check boxes with **Done (N checked)** (#428). The fake codex's
  `question` turn raises one (`blue`, `red`, with descriptions).
- `ask-question-steps`: on the page, a Question with 2+ questions is a stepper (#801): a bar
  with a segment per question and one for Review, **‹ Back** / **Next ›** (**Review ›** on the
  last question), a Review step with
  **Change** links, and **Send answers** only on Review once every question has an answer. A
  1-question Question keeps the plain form. To raise one, send `hook.permission` (`agent:
  "omp"`, `event: "question"`, and a `payload` with `sessionId` = the row's `agentSessionId`, the
  omp pid as `pid`, a `toolCallId` and `questions` at the top level (no top-level `parentPid`), as `hage_extension.ts` sends
  it; `omp/hook.py`) on a
  real omp session and keep the connection open; the reply carries the answers. Or prompt a fake
  codex session `questions:3`: it raises one Question ask with 3 questions. Drive the
  clicks in headless Chrome over CDP. The unit path is `just test-js ask-steps`.
- `ask-head-sight` (#805): in the Conversation tab at the default panel size, a stepped Question
  shows its current question and its buttons with no scroll; on Review no row is under the
  buttons, also after a scroll to the end. A permission ask with a long command keeps its buttons
  in sight on a short screen. See "Ask in the Conversation head" below.
- `ask-hook-view`: a hook ask (omp's or pi's `ask_user`, a claude hook ask) on a session hage
  drives reaches the views that are already open, as a gate ask does: `hage watch` prints
  `[blocked on you]` and `[answered]`, and Toad opens its dialog (#537).
- `ask-late-view`: a view that attaches after an ask opened opens a dialog only for an ask
  with `held: true` in `ask.pending`; an observed or handed-back ask gets none (#538).
- `ask-clears`: an ask answered anywhere leaves the page's ask block within about 2 s in every
  view, however slow the full read of every row is: the page reads `ask.pending` on its own timer.

## How to get to it (user POV)

- CLI: `hage pending [--session S] [--json]`, `hage show <ask-id>`, `hage allow <ask-id> [--always]`,
  `hage deny <ask-id> [--always] [-m/--feedback <text>]`, `hage answer <ask-id> N=<choice>...`, and
  `hage handback <ask-id>` (prints `<id> handed back: answer it at the agent's own dialog`).
- `hage pending` can also print a handed-back line, the ask rule, the agent's policy, the
  `hage handback` hint, `no answer in N s: the agent's own policy decides`, and a note on asks
  that it lost in the last 30 min.
- Page: the **Needs you** box, and the session panel's **Allow once** and **Deny** (also
  **Allow always** and **Deny always** when the ask offers them, and a feedback text for a deny).
  The page sends `ask.pending`, `ask.show`, `ask.answer` and `ask.handBack`.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- **Gated session.** `S=$("$VH" hage new --agent codex --mode default --cwd "$HV_ROOT/work" --name ask-demo | tail -1)`.
- **Raise.** `"$VH" hage prompt "$S" "ask" > "$HV_ROOT/ask-turn.txt" 2>&1 &`. The prompt
  waits, so put it in the background. After about 2 s, `"$VH" record ask-pending "$VH" hage
  pending` shows a line `a_… $S execute touch x` with `offers: allow_once, reject_once, cancel`.
- **Held (`ask-late-view`).** `"$VH" record ask-held "$VH" rpc ask.pending '{}'` gives the ask with
  `"held": true`: hage holds it, so a Toad view that attaches now opens its dialog.
- **Allow (CLI).** `"$VH" record ask-allow "$VH" hage allow <a_…>` prints `<a_…> allow_once (accept)`.
  Then `"$VH" hage pending` says `nothing waiting on you`.
- **Turn ended.** `"$VH" record ask-watch "$VH" hage watch "$S" --no-follow`. It shows
  `[blocked on you] a_…`, then `[answered] a_… accept`, then `■ turn ended: end_turn`.
- **Deny.** Raise again, then `"$VH" hage deny <a_…>`. It prints `<a_…> reject_once (decline)`.
  The `watch` replay shows `[answered] a_… decline`.
- **Question (CLI).** Prompt a codex session `question`, then `"$VH" hage answer <id> 1=blue`
  prints `<a_…> answer (answer)`. A wrong verb exits 2: `hage allow` on a Question prints
  `hage: <id> is a Question; answer it with hage answer <id> 1=<choice> ...` and `[exit 2]`;
  `hage answer` on another ask prints `hage: <id> is not a Question; use hage allow or hage deny`.
- **Page.** Raise again. `"$VH" rpc ask.pending '{}'` lists the ask, with `askId` and `kinds`.
  `"$VH" shot ask-needs-you / 6000` shows the header pill `1 waiting` (the default Needs you
  style is the badge; Settings > Look > Needs you = Strip shows the red **One session is waiting
  on you** bar instead), and the node says `waiting on you: touch x`. Then `"$VH" rpc ask.answer '{"askId":"a_…","kind":"allow_once"}'`
  replies `"optionId":"accept"`, and `watch` shows `[answered] a_… accept`.
- **Question in Toad.** Make a codex session (any mode), then `"$VH" hage prompt "$S" question &`.
  Drive a headless Toad with Toad's own Python (`head -1 "$(command -v toad)"`) and a script
  that runs `ToadApp(agent_data=…).run_test()`. Its `run_command` is
  `cd <worktree> && .agents/skills/verify/scripts/vh hage acp-proxy $S` (`vh` refuses outside
  the worktree), and it sets `HV_ROOT` and scratch `XDG_*_HOME` in `os.environ` before it
  imports `toad`. Save `render_strips()` text and `save_screenshot`. The dialog shows
  `Colour: Which colour?`, `blue: the sky`, `red: a rose` and four buttons. `down enter`
  picks `red`; `down down enter`, then typing `teal` and Enter, gives an own answer. The fake
  codex then replies `{"answers": {"colour": {"answers": ["red"]}}}` in the view, and `watch`
  shows `[answered] a_… answer`. `test_toad_shows_a_question_dialog_with_its_choices_and_answers_it`
  in `tests/test_acp_proxy.py` has a `ToadApp` script to start from.
- **Hook ask in an open view.** `"$VH" up --agents real`, then `"$VH" hage new --agent omp
  --cwd "$HV_ROOT/work"`. A new omp starts with no login under the scratch `HOME`, but it
  cannot run a model turn, so it cannot call `ask_user` itself. Stand in for the model: write
  the line that `adapters/hage_extension.ts` writes to `$HV_ROOT/h/daemon.sock`
  (`hook.permission`, `agent: "omp"`, `event: "question"`, the payload with `sessionId` set to
  the row's `agentSessionId`, the omp pid from `pgrep -P <daemon pid>`, `toolCallId` and
  `questions`, each with `options` as labels or `{label, description}` objects (#433)),
  and keep the connection open for the reply. Start `"$VH" hage watch "$S"` and the headless
  Toad (as in **Question in Toad**) first, then raise the ask. Toad shows the dialog. Enter
  picks the first choice, and the reply line has `"stdout": {"answers": …}`. `watch` shows
  `[blocked on you] a_…  other  <question>`, then `[answered] a_…  answer`.
- **Block clears after a Toad answer.** Raise a permission ask on a new session (one session per
  run: a Toad that was open over an ask declined from the CLI can keep its old dialog). Start
  `SLOW_MESSAGE='"session.list"' SLOW_UNLESS='"ids"' uv run --no-project --with aiohttp python
  .agents/skills/verify/scripts/slow_polls_proxy.py <p> "$PORT" 8`, which slows only the full read, as a big fleet on a
  loaded daemon does. Then `VIEW=lanes node .agents/skills/verify/scripts/ask_clear.mjs <p> "$HV_ROOT/chrome-1" "$EVIDENCE"
  "$S" toad`. It opens the Conversation tab, presses Enter at Toad's dialog and prints
  `daemonDoneMs` and `blockGoneMs`. `blockGoneMs` must be under 2500 in Lanes and in the
  Constellation (omit `VIEW`); before the fix it was over 15000 in Lanes and 7716 in the
  Constellation. Stop the proxy by its exact PID.

### Ask in the Conversation head

`scripts/ask_head_shots.mjs` opens the panel with a real click on a plate, then the Conversation
tab, and measures the ask in the head. Give each session its own folder, so the plate text names
one session:

```sh
mkdir -p "$HV_ROOT/steps" "$HV_ROOT/perm"
S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/steps" --name steps | tail -1)
"$VH" hage prompt "$S" "questions:3" > "$HV_ROOT/steps.txt" 2>&1 &
P=$("$VH" hage new --agent codex --mode default --cwd "$HV_ROOT/perm" --name perm | tail -1)
"$VH" hage prompt "$P" "ask:$(printf 'echo line %s && ' $(seq 40))true" > "$HV_ROOT/perm.txt" 2>&1 &
PORT=<the port that up printed>
node .agents/skills/verify/scripts/ask_head_shots.mjs "$PORT" "$HV_ROOT/chrome-a" "$EVIDENCE" 1440x900 /steps steps
node .agents/skills/verify/scripts/ask_head_shots.mjs "$PORT" "$HV_ROOT/chrome-b" "$EVIDENCE" 1440x480 /perm permission
```

A 7th argument `ledger` opens the panel from a Ledger row (the inline panel) instead of a plate.
Each run prints `PASS`, or `FAIL` and the checks that failed, and exits 1 on a fail. Use a new
Chrome profile folder for each run. It writes `<kind>-<view>-<WxH>-<step>.png` and
`<kind>-<view>-<WxH>.json` (the head, the slot, the question, the buttons and the Review rows, in
page pixels).

## Gotchas

- The fake codex raises an ask in every mode, `--mode auto` too.
- `vh` runs the CLI as the human, so `allow` is accepted. On the live daemon, an agent session
  is refused. That refusal is a separate feature, and `vh` cannot show it.
- `ask.answer` takes `kind`, one of the ask's `kinds`.
