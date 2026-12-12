# Session ask (#838)

The Session ask is the row's `sessionAsk`: the newest turn's ask, else the fallback. With no
model, it is null. The model call is faked here by a stand-in `claude` (rule-based replies), so
this recipe proves hage's plumbing and the row, not the model's wording.

## Steps

- **Fake model.** Write a `claude` that reads its system prompt and stdin, and prints
  `{"result": "<json>", "is_error": false}`. For the Request call (system prompt names
  `"session_ask"`), reply `{"request", "session_ask", "control"}` by rule: a turn that says
  `read handoff.md and continue` gives its own text and `no request`; a `yes` turn gives
  `control: true`. Put it in a folder outside the repo, and start with
  `"$VH" up --env HAGE_INFERENCE=on --env "PATH=<fake dir>:/usr/bin:/bin:/usr/sbin:/sbin"`.
- **Codex session.** `mkdir -p "$HV_ROOT/work/billing-fix/.git"` with `ref: refs/heads/main` in
  `.git/HEAD`, then `"$VH" hage new --agent codex --cwd "$HV_ROOT/work/billing-fix" --name billing-fix`.
- **Turns.** `"$VH" hage prompt "$S" "read handoff.md from session billing-fix and continue"`, then `"$VH" hage prompt "$S"
  "fix the flaky DB test"`. The fake codex writes no user message, so append each human turn to
  the rollout (`~/.codex/sessions/…/rollout-*.jsonl` under `$HV_ROOT/home`) as a `task_started`,
  a user `response_item` and a `task_complete`, with the turn id of the last `turn_context`.
- **Read.** `"$VH" hage discover`, then `"$VH" hage activity billing-fix`. The second turn shows
  `session ask (inferred): fix the flaky DB test (from billing-fix's handoff)`.
- **Row.** `"$VH" rpc session.list '{"span":"all","tempCwd":"show"}'` gives the row's `sessionAsk`:
  `{"text": "fix the flaky DB test (from billing-fix's handoff)", "from": "sessionAsk"}`.
- **Fallback.** A second session with `read handoff.md and continue` then `yes` (a control
  message): its row shows `{"text": "read handoff.md and continue", "from": "request"}`.
- **Model off.** Without `HAGE_INFERENCE=on`, the same session's row has `sessionAsk: null`, and
  `hage activity` says `(model is off)`.

## Gotchas

- A row with a pointer only (no work named, no control) shows the pointer as the fallback (#838).
- Run `"$VH" down` after each instance. Its evidence folder keeps the proof.
