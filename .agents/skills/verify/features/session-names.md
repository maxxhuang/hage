# Session names

A user gives a session a short name. Any command can then address the session by that name, and the name shows in `hage ls` and on the page. A former name stays an address of the same session until it is released.

## Sub-features

- `name-at-create`: `hage new --name` names the session.
- `name-rename`: `hage name <session> <new>` renames it. The old name still resolves to it.
- `name-self`: `hage name --self NAME` names the session that runs the command.
- `name-clear`: `--clear` removes the name. The cleared name stays a former name: it still
  addresses the session until a release.
- `name-unique`: a name that another session holds is refused, and the holder is named.
- `name-fixed`: a name that an extension fixed (`nameFixed`) has no **rename** button, and
  `session.name` refuses it: `the name … is fixed: the extension that created it keeps it`.
- `name-reservation`: Forgotten retains current and former names until a human releases them.
- `name-restore`: Restore returns the original id and unreleased names; it does not steal
  a legacy conflicting name from another holder.
- `name-advice`: bare `hage name <session>` prints the name, else the advised one (#487).
- `name-advice-web`: the page's naming dialog shows the advice as ghost text when the session has
  no name; Tab, or ArrowRight with the caret at the end, takes it (#488). The placeholder hides
  while the ghost shows.
- `name-suggest`: `hage name <session> --suggest` and the dialog's **Suggest with a model**
  ask the `inferred` extension's model; nothing is saved (#489).

## How to get to it (user POV)

- CLI: `hage new --name …` and `hage name <session> …`.
- Page: **name** or **rename** in the session panel header. The page sends `session.name`.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- **Name at create.** `S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name nm-one | tail -1)`.
  `"$VH" hage ls --temp` shows `nm-one` in the `NAME` column of `$S`.
- **Address by name.** `"$VH" record nm-prompt "$VH" hage prompt nm-one "echo:by name"`. It
  ends with `end_turn`.
- **Rename.** `"$VH" record nm-rename "$VH" hage name nm-one nm-two`. It prints `s_… nm-two`,
  and stderr says `'nm-one' stays an address of this session`. Then `"$VH" hage prompt nm-one "echo:old name"` still reaches `$S`.
- **Unique.** `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name nm-two` fails with
  `the name 'nm-two' is taken by session $S`.
- **Page.** `"$VH" rpc session.name "{\"sessionId\":\"$S\",\"name\":\"nm-three\",\"dryRun\":true}"`
  returns the warning and saves nothing. `"$VH" shot nm-fleet / 6000` shows the name on the node.
- **Forgotten reservations.** Stop `$S`, then `"$VH" hage forget "$S"`. `"$VH" hage forgotten` still
  shows its name and folder. Creating a different session with `nm-two` or its unreleased
  former names must fail; none may silently move to another session.
- **Release while forgotten.** As the human, use `"$VH" hage name "$S" --release nm-one`
  (`session.name` with `release`). It prints `<S> nm-two (nm-one released)`: the current name stays. Another session
  can now take `nm-one`; remaining reservations stay held. The daemon applies only the
  own-session rule: an agent can release a former name of its own live session, and is refused
  for another session's names and for a forgotten session. The human can also release the
  current name of a forgotten session. Prove it on a second session, because the steps below
  need `$S` to keep `nm-two`: start `nm-side`, stop it, `"$VH" hage forget` it, then
  `"$VH" hage name <side> --release nm-side` prints `<side> (no name) (nm-side released)`, and
  `"$VH" hage unforget <side>` brings the session back with no name. A live
  session refuses it: `'nm-two' is the current name of <S>: give it a new name or clear it first`.
- **Original-id Restore.** `"$VH" hage unforget "$S"` restores `$S` with `nm-two` and its
  unreleased former names, without starting a process. The released name remains with its
  new holder. Legacy collision coverage needs a legacy fixture: Restore leaves the existing
  holder unchanged, retains the old spelling as display information and warns.
  The ⌘K Palette's **Restore** on a forgotten hit sends the same `session.unforget`; its recipe
  is in `search.md` (`palette-restore`).
- **Clear.** `"$VH" record nm-clear "$VH" hage name "$S" --clear` prints `$S has no name`, with
  no stderr warning. `"$VH" hage ls --temp` shows `-` for `$S`. The old name still addresses it:
  `"$VH" hage name nm-two` prints `no name; advised: work (from directory)`.

- **Fixed name.** Of the built-in extensions, only the Assistant fixes a session's name. Run
  `"$VH" rpc settings.set '{"extensions":{"assistant":{"agent":"codex"}}}'`, then
  `"$VH" rpc ext.assistant.chat '{"text":"echo:hi"}'`: `"$VH" hage ls --temp` shows
  `hage-assistant` with `[fixed name]`. `"$VH" record nm-fixed "$VH" hage name <its id> other-name`
  exits 1 with `the name 'hage-assistant' of session <id> is fixed: the extension that created it
  keeps it`; `--clear` and `session.name` (also with `dryRun`) give the same refusal. On the page,
  `node scripts/page_steps.mjs "$PORT" "$HV_ROOT/chrome-n" "$EVIDENCE" nm-fixed nav:/
  'read:pick:(pick("<id>"), true)' wait:1500 'read:buttons:[...document.querySelectorAll(".ch button")].map(b => b.textContent)'`:
  the list has neither a `name` nor a `rename` button; a plain session's panel has one (`rename` when it has a name).

- **Advice.** `S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --description "Please fix the login bug in the API" | tail -1)`,
  then `"$VH" record na-advice "$VH" hage name "$S"` prints
  `no name; advised: fix-login-bug-api (from description)`. The page call
  `"$VH" rpc session.name "{\"sessionId\":\"$S\",\"advise\":true}"` returns
  `{sessionId, current, name, source, from}` and saves nothing. A session with no description in
  `"$HV_ROOT/work/Payments Service"` gets `payments-service (from directory)`. When another session
  holds the advised name, the advice ends in `-2`.
- **Advice on the page.** `vh shot` cannot open a dialog: drive headless Chrome with
  `scripts/page_steps.mjs` (a `read:` step runs page code). Call `pick("<id>")`, click
  `.ch button.rename`, then read `#namer`: `.name-ghost b` holds the grey rest and `.name-why`
  the source line. Send text with the `type:` step of `scripts/page_steps.mjs` (it sets the value and fires `input`) and keys with `key:`. Tab
  on an empty box takes the advice; Tab after other text moves the focus to **Save**. Esc saves
  nothing (`hage ls` shows `-`). A child named `<parent>-child-<n>` opens as **Rename**, with no
  ghost.
  The input's `placeholder` is `""` while a ghost shows.
- **Model suggestion.** `vh` keeps the model off: there `"$VH" hage name <session> --suggest` exits 1 with
  `hage name: no model: model summaries are off`. Start with
  `eval "$("$VH" up --env HAGE_INFERENCE=on)"`, then put a fake `claude` in `$HV_ROOT/bin` (it
  reads stdin and prints `{"result": "{\"name\": \"Login Bug Fix\"}", "is_error": false}`;
  sleep a few seconds so `Suggesting…` can be seen), as `search.md` does. A fake dir first in
  `--env PATH=…` also works: the fake codex still starts, as `vh` passes `HAGE_CODEX` as an
  absolute path.
  `"$VH" rpc ext.inferred.canSuggest '{}'` returns `{"ok": true}`;
  `"$VH" hage name "$S" --suggest` prints `login-bug-fix (suggested by a model)`, and bare
  `"$VH" hage name "$S"` still prints `no name; …`. In the dialog, click **Suggest with a model**: it
  says `Suggesting…` and is disabled, then the ghost is the model's name and `.name-why` says
  `Suggested by a model. Tab to take it.` Typed text that is not a prefix stays as it is. A named
  session shows no button. The fake's log shows only `Description:` … `Directory:` lines: no
  transcript. A real model needs `claude` logged in under the instance `HOME`; not proven here.

## Gotchas

- Names are lowercased, 1 to 64 characters of `a-z 0-9 - _`, and start with a letter or a digit.
  `assistant` is reserved.
- The guard compares names too: you cannot use a name that a foreign row holds.
- After `--clear`, the former name stays reserved for the session. Release it with `--release`
  before another session can take it.
