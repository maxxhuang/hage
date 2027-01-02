# Session ask (#838)

The Session ask is the row's `sessionAsk`: the newest turn's ask, else the fallback. With no
model, it is null. The model call is faked here by a stand-in `claude` (rule-based replies), so
this recipe proves hage's plumbing and the row, not the model's wording.

## Sub-features

- `session-ask-turn`: each indexed turn gets one Request call that returns `request`,
  `session_ask` and `control`. `hage activity` prints `session ask (inferred): …` for a turn
  that has one.
- `session-ask-handoff`: when a session's first request only points to a handoff, the next
  turn's call gets `Handed-off work: …` as its first line, and its ask can carry
  `(from <session>'s handoff)`. A later turn's call gets `Session ask so far: …` instead.
- `session-ask-row`: the row's `sessionAsk` is the newest turn's ask (`from: "sessionAsk"`), else
  the fallback (`from: "request"`): the first request that names work and is not a control
  message, else the first handoff pointer.
- `session-ask-off`: with the model off, the row has `sessionAsk: null`.
- `session-ask-restored`: a forgotten session that is restored gets its saved ask back, until a
  newer turn has one.

## How to get to it (user POV)

- CLI: `hage activity <session>`.
- Page: the session card in hage web shows the ask only when `from` is `sessionAsk` and the text
  differs from the title: a second line marked `≈`, labelled **User**. It comes first only when
  the setting Title order is "≈ Session ask first" (`titleOrder`). A `request` fallback is never
  drawn.
- RPC: the `sessionAsk` field of each `session.list` row.

## Driving it with vh

- **Fake model.** Start with `"$VH" up --env HAGE_INFERENCE=on`. Then
  `cp scripts/fake_claude_session_ask.py "$HV_ROOT/bin/claude"`; `vh` puts `$HV_ROOT/bin` first
  in `PATH`, so do not override `PATH`. The fake takes the text after `--system-prompt` from its
  arguments, reads stdin, prints `{"result": "<json>", "is_error": false}` with exit 0 for every
  call, and logs each call to `$HV_ROOT/bin/claude.log`. Its rules:
  - For the Request call (the system prompt names `"session_ask"`), the turn text `t` is the
    last non-empty stdin line, without its `<who>: ` prefix. The first stdin line can be
    `Handed-off work: …` or `Session ask so far: A`.
  - Reply `{"request", "session_ask", "control"}` by rule: a `t` that names `handoff` gives
    `{"request": t, "session_ask": "no request", "control": false}`; `yes` gives
    `control: true` and, as its ask, `A` after `Session ask so far: A`, else `no request` (an ask of
    `yes` would be the newest ask, and the Fallback row would read `yes`); after `Handed-off work: … session X …`, the ask is `t (from X's handoff)`;
    after `Session ask so far: A`, the ask is `A`; else the ask is `t`.
  - Answer every other call (the Turn line call and the rest) with a JSON result such as
    `{"line": "done"}`. If one call fails, the job fails, and hage stores no ask.
- **Codex session.** `mkdir -p "$HV_ROOT/work/billing-fix/.git"` with `ref: refs/heads/main` in
  `.git/HEAD`, then `S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work/billing-fix" --name billing-fix | tail -1)`.
- **Turns.** The fake codex writes no user message, so after each prompt append the human turn
  to the rollout (`~/.codex/sessions/…/rollout-*.jsonl` under `$HV_ROOT/home`).
  `scripts/codex_user_turn.py "$HV_ROOT" <agentSessionId> "<text>"` does it: it appends an
  `event_msg` `task_started`, a user `response_item` with the text and an `event_msg`
  `task_complete`, with the turn id of the last `turn_context` line.
  First `"$VH" hage prompt "$S" "read handoff.md from session billing-fix and continue"`, append
  it, `"$VH" hage discover`, and run `"$VH" hage activity billing-fix` until turn 1 shows
  `asked (inferred): read handoff.md from session billing-fix and continue`. Only then
  `"$VH" hage prompt "$S" "fix the flaky DB test"` and append it: else turn 2 can be inferred
  first and never gets the `Handed-off work:` line.
- **Read.** `"$VH" hage discover`, then `"$VH" hage activity billing-fix`. The inference runs
  after the call, so the first run can say `(not inferred yet; run again)`. Run it again until
  the second turn shows `session ask (inferred): fix the flaky DB test (from billing-fix's handoff)`.
- **Row.** `"$VH" rpc session.list '{"tempCwd":"show"}'` gives the row's `sessionAsk`:
  `{"text": "fix the flaky DB test (from billing-fix's handoff)", "from": "sessionAsk"}`.
- **Restored.** `"$VH" hage stop "$S"`, `"$VH" hage forget "$S"`, then `"$VH" hage unforget "$S"`.
  The restored row (`session.list '{"tempCwd":"show"}'`) has the same `sessionAsk`
  (measured 2027-01-02).
- **Fallback.** A second session with `read handoff.md and continue` then `yes` (a control
  message): its row shows `{"text": "read handoff.md and continue", "from": "request"}`.
- **Model off.** `"$VH" down`, then `"$VH" up` again without `--env HAGE_INFERENCE=on`, and make
  a session with turns. Its row has `sessionAsk: null`, and `hage activity` says
  `asked (inferred): (model is off)`.

## Gotchas

- A row with a pointer only (no work named, no control) shows the pointer as the fallback (#838).
- The asks stay in the store. A restart of the same instance with the model off still shows the
  old ask, so prove the model-off row in a fresh instance.
- Run `"$VH" down` after each instance. Its evidence folder keeps the proof.
- hage keeps a `(from X's handoff)` suffix only when X names a session that the model was given
  (`handoff_text.py`, `drop_unnamed_source`). A fake that cuts the name short (`billing` for
  `billing-fix`) gets the bare ask `fix the flaky DB test`, with no suffix.
- The fake codex writes its rollouts below `$HV_ROOT/home/.codex/sessions`. Python's `glob` does
  not enter the hidden `.codex` folder from `$HV_ROOT`, so search from that folder.
