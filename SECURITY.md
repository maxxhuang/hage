# Security policy

## Report a vulnerability

Use GitHub private vulnerability reporting: open the
[Security tab](https://github.com/maxxhuang/hage/security) of this repo and choose "Report a
vulnerability". Do not open a public issue for a vulnerability.

Tell us the hage version, your OS, the steps to reproduce, and the effect. We reply as soon as we
can. hage is a one-maintainer project, so we cannot promise a fixed time.

## Threat model

hage runs on one machine, for one user. It is not a multi-user service and it has no remote
access. The points below say what hage protects, and what it stores, opens and runs.

- **Daemon socket.** The daemon listens on a Unix socket, `daemon.sock` in the hage home
  (`~/.hage`, or `$HAGE_HOME`). The daemon sets its mode to `0600`, so only your user (and root)
  can connect. The CLI, `hage web` and the hook shims use this socket, and it has no other
  authentication. Any process that runs as your user can use it. The daemon creates the hage
  home with the default umask and does not restrict the folder mode.
- **Stored payloads.** hage stores the permission payloads and asks of agents verbatim in
  `hage.db` (SQLite) in the hage home. A payload can hold commands, file paths, file contents
  and prompts. Session journals and handoffs are also files in the hage home; a seeded child's
  journal keeps its handoff (the parent's context as text) with its first turn. The daemon's log
  files are there too: `daemon.log`, its rotated copies `daemon.log.1` to `daemon.log.3`, and
  `daemon.stderr`. A log line can name sessions, paths and errors of agents. hage does not
  redact or encrypt them, and it does not set a file mode on them. Protect the hage home as you
  protect your shell history. Do not share it or a copy of it. Before a schema migration the
  daemon copies `hage.db` to `backups/` in the hage home (the last three copies are kept); a backup
  holds the same payloads, and hage sets no file mode on it.
  Forgotten-session tombstones also retain session labels, names and reservations, cached
  Subject text and its time, filing and lineage references, and resume configuration in
  this database. They also keep the session's Session ask (the text of its newest ask, else of its
  first request). They do not copy the first prompt. Explicit disk inventory reads registered
  agents' session roots and bounded title/prompt excerpts with the daemon user's permissions;
  its snapshot stays in memory until a new scan or daemon exit. Restore and inventory
  adoption use the existing local socket and token-protected web RPC, not a new listener.
  With `HAGE_TRACE_OPENS=1`, `hage web` keeps the open trace in `trace/` in the hage home:
  session ids, open ids, times, process memory sizes and update counts, no session text. Its
  `POST /api/conversation/trace` is behind the web token, as every `/api/` route.
  The read cursor of each agent reader (`read_cursor`) holds two session ids, byte offsets,
  an inode and a hash of the transcript head; it holds no transcript text.
- **Search index.** `search.db` (SQLite) in the hage home holds the labels of sessions and tasks
  for the built-in `search` extension: names, subjects, descriptions, folders, agent titles, a
  first-message excerpt, task names and each session's Session ask. It also holds the labels of
  forgotten sessions, which the tombstones keep. It holds the labels of artifacts, and the text of
  each text file an artifact names (the first 512 KB, read with hage's permissions), including
  files that a session named but that are hidden or dismissed. A file that later changes is read
  again at the next search, and a deleted file's text is dropped. It also holds the text of each
  session's messages (the person's words and the agent's text, not tool input, tool results or
  injected text). That text stays after the agent's transcript is deleted, so it can outlive the
  agent's own file. The index is derived: deleting it removes these copies, and the labels stay in
  `hage.db`, the files stay on disk, and the messages return only from the transcripts still on
  disk. hage sets no file mode on it, opens no listener for it, and sends nothing with it. An agent
  session with the `read` access level can search the artifacts and the messages of every session,
  as it can the sessions. The sessions on disk that hage does not hold have their labels in it too
  (the agent's title or first prompt, the folder, the agent), from the last inventory scan. Those
  the person picked (the index set) also keep their messages, read from the transcript without
  adopting the session; their paths are kept in hage's extension state in `hage.db`. A session
  with the `read` access level can search these labels and messages; `organise` picks and unpicks
  them; `drive` adopts and resumes one.
  With the `hage[search]` extra, `search-vectors.f16` in the hage home holds float16 vectors of
  the same text, in 1,024-character chunks; it is derived too, and deleting it with `search.db`
  removes it. Meaning search downloads its model once from `huggingface.co`, pinned by revision
  and SHA-256; that request carries no session text.
- **Summary provider.** The daemon sends summary inputs (including transcript excerpts and
  task descriptions) to Claude by default. With `HAGE_INFERENCE_PROVIDER=codex` they go to
  OpenAI through the local Codex CLI. It reads JSON on stdin in a fresh temporary directory,
  runs ephemeral and read-only with user configuration, shell, hooks, apps, subagents and
  web search disabled, and discards stderr because it can echo the input. Set
  `HAGE_INFERENCE=off` to stop these calls.
- **Update restart.** `hage update` writes one flag to `update.json` in the hage home, and holds
  each new prompt in `hage.db` (the session, the prompt text and its sender) until the restart.
  A driven session's update runs in its own process and logs to `update.log`. The restart sends
  SIGTERM to the daemon pid that the socket reports, or runs `launchctl kickstart -k` or
  `systemctl --user restart`, with your permissions. The update socket methods have no access
  level, so an agent session can start an update; `hage update --now` is refused there. The
  update opens no listener.
- **Install step of `hage update`.** It runs `uv` (`tool upgrade`, `tool install`, `tool list`),
  `npm` for pi-acp and, for a source install, `git pull --ff-only` in your checkout (the hooks of
  that checkout run, as with any pull). It runs with your permissions and names each command
  itself; a checkout does not choose them. The companion step runs in a new process of the
  installed hage (`hage update-companions`), with your permissions. On a failed release start it
  puts back the store backup it made, over `hage.db`. The update opens no listener.
- **`hage web`.** The server binds to `127.0.0.1` only. It refuses a request whose `Host` header
  is not `127.0.0.1` or `localhost` with the server port (a guard against DNS rebinding). The
  page and its API calls use a random token that the server makes at each start. Do not put
  `hage web` behind a proxy or a tunnel that exposes it to other users.
- **The page socket.** Each page opens one WebSocket to `hage web`, `/api/page/ws`, on the same
  `127.0.0.1` port. It carries the page's API calls, the extension events and the journal follows
  that the HTTP routes also serve ([ADR 0014](docs/adr/0014-the-page-talks-to-hage-web-on-one-websocket.md)).
  `hage web` accepts it only when the `Host` header is its own and the `Origin` header is
  `http://127.0.0.1:<port>` or `http://localhost:<port>`, so a page of another site cannot open
  it. The first message must carry the page token (compared in constant time); without it the
  socket closes with no reply. A call on the socket goes through the same allow-list
  (`FORWARDED`) and the same parameter rewrites as `POST /api/rpc`, and gets the same refusals.
  Any process that runs as your user and reads the token from the page can use it, as with the
  HTTP routes. It stores nothing; a closed socket ends its calls and follows.
- **Conversation pages.** For a conversation page, `hage web` starts Toad (`toad acp ... --serve`)
  on a free port of `127.0.0.1`. The Toad server has no authentication of its own. Any process
  that runs as your user can connect to this port while the page is open. The browser reaches it
  only through `hage web`, under a random key that `hage web` gives to a holder of its token.
  The page loads hage's own `/static/toad-view.js` (public, no data in it), which holds typed
  text in the page until Toad takes input. Toad keeps the session's unsent prompt in
  `~/.hage/toad/sessions/<id>/hage-draft.txt` (mode 0600, under hage's home) until the prompt
  is empty. It is the person's own text; nothing serves it over HTTP. While a conversation page
  loads, the page reads `GET /api/sessions/<id>/recent` (with the token, like every API call):
  the last assistant text that the daemon has for the session, at most 4,000 characters, and
  the prompt before it, at most 400. It is read once from the daemon's journal and transcript,
  held only in the page's memory until Toad is ready, and stored nowhere.
  Each browser tab reports which views it keeps to `POST /api/conversation/views` (token
  needed); the reply has only session ids, the memory of the Toad processes `hage web`
  started, read with `ps`, and the pid, session id, owning `hage web` pid and owned flag of each
  recorded Toad server. The first report of a start also refills the free kept slots, from
  `~/.hage/opened-views.json`: the ids of the sessions the person opened last in a Conversation
  tab, nothing else. A refill starts a Toad only for a session hage drives and runs now, never
  resuming one. It runs nothing else. `hage web` keeps a Toad
  running after its browser view ends (a parked view, with no socket), so the Toad and its
  `hage acp-proxy` stay until the count, the age limit or memory pressure ends them, or until
  `hage web` stops. `POST /api/conversation/end` (token needed, body `{"view": key}`) ends one
  parked view and returns only whether it existed. Both endpoints act only on the processes
  this `hage web` started, under the same user.
  `hage web` records each Toad server it starts in `~/.hage/toad/servers.json` (mode 0600, under
  hage's home): its pid, its start time, its session id, its command line (which names the
  session's folder) and the pid of the `hage web` that started it. The record is dropped when the
  server's process group has ended. At start, and at each probe tick (every 60 s, when a tab reports), `hage web` ends
  each recorded server that no view of its own holds, each recorded server whose `hage web` no
  longer runs, and each `toad acp ... --serve` child of its own process that has no record. A
  server of a `hage web` that still runs is left alone. The signal path: it
  reads the pid's start time with `ps -o lstart=` (`LC_ALL=C`), and sends SIGTERM to the server's
  process group only while the pid and start time still match. Once the server's pid no longer
  runs, it signals, each by its own pid and from one `ps -ww` read, each process whose process
  group id is the server's pid and whose command line holds a word named `toad` or `acp-proxy`.
  The command only narrows that choice: a process of another program in the group is left alone,
  and a command alone never makes a process a target. It reads again before the SIGKILL that
  follows after 3 s. A server pid that runs with another start time was reused, and one whose record has
  no start time cannot be told from a reused pid: in both cases nothing is signalled and the record
  is dropped. A `ps` read that fails or is cut keeps the record for the next sweep. Matching never
  uses a parent, and a `hage web` reads only its own home's record.
- **Hook shims.** For some agents, hage installs a small Python script (the hook shim) into the
  agent's hook settings. The agent runs it inside its own process tree, with the permissions of
  the agent. The shim sends the hook payload to the daemon socket and prints the reply. It
  decides nothing, and on any failure it prints nothing, so the agent falls back to its own
  prompt. Cursor also runs claude's hook file, so claude's shim exits at once, with no call,
  for a Cursor payload. `hage hook install --agent cursor` adds entries that run hage's cursor shim
  from `~/.cursor/hooks.json` (or `HAGE_CURSOR_HOOKS`), keeping the file's other entries; Cursor runs
  them with your permissions, and they decide nothing. At session start the shim (and hage's omp and pi extension, before each turn) also
  asks `hook.standing` for the standing text, which goes into the model's context (hage's OpenCode
  plugin does the same at each model step). That text
  comes from the extensions loaded in the daemon; nothing of it is stored on disk.
- **Cursor sessions.** For a session hage creates in Cursor, hage starts `cursor-agent acp` (the
  binary `HAGE_CURSOR` names, else the one on your `PATH`) with your permissions, one process per
  session. It passes its own `CURSOR_CONFIG_DIR` (`<hage home>/cursor/config`), so the model and
  effort it sets stay out of `~/.cursor`. cursor-agent keeps each such chat in
  `<hage home>/cursor/config/acp-sessions/<id>/store.db`; hage reads it in place, read only. In
  `auto`, the default mode, cursor-agent runs its tool calls with no ask (`--force`). A session
  started in `default` or `plan` asks for a shell command, a write outside the folder and similar
  calls. hage starts such a gated session with `--trust`, because cursor-agent refuses to start a
  session in a folder that Cursor has not trusted. Thus in every mode, cursor-agent trusts the
  session's folder, so Cursor can load the folder's project hooks, rules and MCP servers (Cursor's
  trust model; hage did not measure it). `--force` trusts the folder for that process only.
  `--trust` also writes the marker `projects/<slug>/.workspace-trusted` in your Cursor data folder
  (`$CURSOR_DATA_DIR`, else `~/.cursor`), not in hage's config folder. The marker stays: a later
  `cursor-agent acp` in that folder starts with no trust flag (measured), and a later
  `cursor-agent` in a terminal shows no trust dialog (inferred). Start a Cursor session only in a
  folder whose project files you trust.
- **Cursor processes.** A stopped or dead driven cursor-agent session ends the `worker-server`
  and the processes it started, by SIGTERM then SIGKILL, each under its pid and start time as `ps`
  showed them. hage ends only a process that is a cursor worker, or that is under one, and only when
  no other cursor-agent in its folder uses it. It keeps the list of those workers in `processes.json`
  in hage's Cursor config folder (`<hage home>/cursor/config`), so a later daemon can end one whose
  acp died. The file holds pids, start times and folders; no session text. A `ps` read that exits
  non-zero ends nothing and drops no worker from the list. hage never signals a process group.
- **OpenCode store.** hage reads opencode's store, `opencode.db` (`OPENCODE_DB`, else
  `$XDG_DATA_HOME/opencode`, else `~/.local/share/opencode`), with the daemon user's permissions.
  It opens the file read-only (`mode=ro`) and writes nothing to it or beside it. The file holds the
  messages and tool output of every opencode session of the user, so a session's `read` access
  level, the search index and the journal see that text as they see any agent's. hage reads its
  own OpenCode store (below) in the same way.
- **OpenCode sessions.** For a session hage creates in OpenCode, hage starts `opencode acp` (the
  binary `HAGE_OPENCODE` names, else the one on your `PATH`) with your permissions, one process
  per session. The process gets hage's own folders as its four XDG folders,
  `<hage home>/opencode/{data,config,state,cache}` (created with mode 0700), so its store, config, saved
  "always" rows and sign-in are hage's, and hage never writes your OpenCode folders. hage removes
  every `OPENCODE_*` variable from the process environment, so an inherited `OPENCODE_DB` or
  `OPENCODE_CONFIG_CONTENT` cannot point it at your store or config, and sets its own
  `OPENCODE_CONFIG_CONTENT`. In `default` and `plan`, that config holds a policy that makes every
  tool ask, except the `question` tool, which asks through its own form. The policy beats your
  OpenCode rules and your saved "always" rows. hage offers only Allow and Deny, never an "always",
  so a session saves no rule. What stays: in `auto`, the default mode, hage sets no policy, and
  OpenCode's own rules decide (by default no tool asks, measured on v2.6.6). A Deny ends the whole
  OpenCode turn, not only the call. The policy is fixed when the process starts, so a change
  between `auto` and a gated mode is refused. The policy is an `experimental.` OpenCode setting,
  which a later OpenCode can change. The standing text is in a file of mode 0600, named for the hage
  session, in `<hage home>/opencode/standing/`. The config's `instructions` names it. hage writes it
  at each process start and removes it when the process ends. The doctor tells whether hage's store has a sign-in by a read-only SQLite query that
  reads no credential value.
  OpenCode's shared service keeps its server password in `$XDG_STATE_HOME/opencode/service.json`
  (mode 0600), and `opencode service set` writes another `service.json`, with a password, in
  `$XDG_CONFIG_HOME/opencode`. hage never reads either file and never sends a request to the
  shared service over its HTTP API. Each `opencode acp` that hage starts runs its own private
  server, with a random password that OpenCode makes, in hage's own folders. The
  `opencode -s <id>` that hage runs in a Herdr pane, or offers to reopen a session of your store,
  is OpenCode's own TUI: it uses the shared service as it does when you run it. A pane resume of
  a session of hage's own store (one that an `opencode acp` of hage made) is
  `opencode --standalone -s <id>` with hage's data folder: a private server, which still reads
  your OpenCode config, state and cache folders.
  The `claude-agent` provider runs your `claude` with your Claude Code
  sign-in, and Claude Code writes its own transcripts under `~/.claude/projects/` (measured).
- **OpenCode processes.** Each `opencode acp` starts its own server, the provider's process and a
  pty daemon. A stop first sends `session/cancel` when a turn runs and waits up to 10 s for the
  turn's end, so the store row is left idle and no later OpenCode service on that store takes the
  turn up. Then it closes the process. While an acp lives, hage records the processes under it in
  `<hage home>/opencode/processes.json`, each by pid and start time as `ps` showed them. After the
  acp exits, hage ends those that still run, by SIGTERM, then SIGKILL after 2 s, each only while
  its pid, start time and command still match. The daemon's 30 s sweep, and a later daemon, end
  what a dead acp left. The file holds pids, start times and command lines, and a command line can
  hold text the model wrote. A process that started after the file was last written is in no
  record: if the acp dies before the next sweep, hage does not end that process. A `ps` read that
  fails ends nothing and drops nothing from the file. hage never signals a process group.
- **OpenCode plugin.** `hage hook install --agent opencode` writes one TypeScript file, `hage.ts`
  (`hage-<8 hex>.ts` for another hage home), into `$XDG_CONFIG_HOME/opencode/plugins` (else
  `~/.config/opencode/plugins`; `HAGE_OPENCODE_PLUGINS` names another folder). It touches no other
  file of that folder. OpenCode loads every file there in its server, so the plugin runs with your
  permissions and with all that OpenCode can do; it is opt-in, and `hage hook uninstall --agent
  opencode` or `hage uninstall` removes only that file. The daemon rewrites the file at its start
  when it differs from the one this hage version ships. The plugin connects to the daemon's socket
  (your user's, in hage's home), which is baked into the file, and sends only: a session's id, its
  place in `opencode.db`, its folder, the server's pid, each tool-permission ask (the action, its
  resources such as a shell command, and the pattern OpenCode would remember), the text of a
  question OpenCode asks, and the turn's start and end. The journal and the ask log keep that text
  as they keep any agent's asks. From the daemon it takes the standing text, which it adds to the
  model's system text, and a person's answer to an ask. It passes that answer to OpenCode as
  `once` or `reject` and never as `always`, which would write a rule for the whole project. An ask
  stays open at OpenCode's own dialog, where it can be answered first. No hage action signals the
  process of a plugin connection, whatever else says it may: a server writes many sessions, so
  hage never ends it. hage writes the same file, with its own socket, into its own config home
  (`<hage home>/opencode/config/opencode/plugins/hage.ts`) at each create, resume and fork, so its
  own `opencode acp` processes load that copy and never yours. In a server that hage started
  (`HAGE_STARTED`), except the shared service, the plugin sends only its tool-permission asks and
  their ends, adds no standing text and holds no turn open (only an ask's own connection, while it
  waits). Any local process of your user can
  send such an ask for a session that hage drives, as for a foreign session; hage takes it only
  while no hage prompt is open, and a person must still answer it. The plugin catches every
  error, and with no daemon it does nothing. It never reads OpenCode's files or its credentials.
- **`hage uninstall`.** It runs with your user permissions. It sends SIGTERM to a process only
  after `ps` shows that the process is `hage daemon` or `hage web`, and it reads the pid of each
  `web-<port>.pid` file in the hage home. It runs `uv tool uninstall hage` (on the default home
  only), and with `--purge` it deletes the hage home. It removes the hook entries, shims and
  skill files that hage wrote into each agent's folders, and the LaunchAgent plists of the daemon
  and of `hage web` (after it unloads each job), and nothing else. An agent session cannot run it.
- **LaunchAgent (`hage web install`, macOS).** It writes `com.hage.web.plist` into
  `~/Library/LaunchAgents` (or `HAGE_LAUNCH_AGENTS_DIR`) and loads it, as the daemon's install does
  below. launchd then runs `python -m hage web --port <port>` as your user at each login and after
  each crash. The plist holds the `PATH` and the agent-binary paths of the install, and no secret.
  An agent session cannot run it or `hage web uninstall`.
- **LaunchAgent (`hage daemon install`, macOS).** It writes `com.hage.daemon.plist` into
  `~/Library/LaunchAgents` (or `HAGE_LAUNCH_AGENTS_DIR`) and loads it with `launchctl bootstrap`,
  with your permissions. launchd then runs `python -m hage daemon` as your user at each login and
  after each crash (`KeepAlive`), with the `PATH` and the agent-binary paths (`HAGE_CLAUDE_ACP`,
  `HAGE_OMP`, `HAGE_AGY`, `HAGE_CODEX`, `HAGE_CURSOR`, `HAGE_PI_ACP`, `HAGE_PI`) of the install in the plist. The
  plist names the Python of the install and holds no secret. An install does not replace a plist
  that differs unless you pass `--force`, and then keeps the old file as `.bak`. Anyone who can write
  that folder can run code as you at login, as with any LaunchAgent. The install stops a daemon that you started by hand. An agent
  session cannot run it or `hage daemon uninstall`.
- **Extensions.** Extensions load in the daemon process and have its full user permissions. The
  built-in extensions ship with hage. hage also loads an extension from `extensions/` in the
  hage home. Install only an extension whose code you trust. There is no sandbox.
- **Session node chips.** The built-in `session-node` keeps the paths that each session wrote
  (at most 200) in its extension state in `hage.db`, for **+ Files touched**. While the
  **+ PR / CI** setting is on (off by default), it runs `git symbolic-ref` and
  `gh pr view <branch>` (or `$HAGE_GH`) with the daemon's user permissions, in the folder of
  each live or recent session. gh sends the repo and the branch name to GitHub with your gh
  sign-in. hage keeps the answer (PR number, state, CI state, address) in memory only.
- **Schedules.** The built-in `scheduler` keeps each schedule and its runs in its extension
  state in `hage.db`: prompt texts, schedule session options, command strings with their cwd and env map,
  and for each run a copy of the action, up to 2 KB of the agent's reply, the path and the size
  of its output file. `run --follow` streams that file to the caller, as `run` shows it: an
  agent at Read sees a command run's output. A command run's output is `<hage home>/scheduler/output/<run-id>.log`. hage sets no file mode on
  the folder or the file, so with the usual umask (022) they are mode 0755 and 0644: any user who can
  enter the hage home can read them. Protect the home as the stored-payloads paragraph above says. Put no secret in a schedule's env map. A command schedule runs the command in
  the human's login shell as the daemon's user, with no sandbox and no agent ask; only the
  human creates, edits or runs one now (an agent may read and pause it). An agent creates or
  changes prompt and message schedules only at Drive or Talk (`agentAccess`), and a
  session a schedule spawned cannot create schedules. The Schedules switch is the human's.
- **Install channel.** `hage --version` reads the uv receipt and `direct_url.json` in hage's own
  environment. For a source install it runs `git rev-parse` and `git status` in the checkout
  that the receipt names, with your permissions. It changes no commit, branch or file of the tree.
- **Installer (`install.sh`).** You run it with your permissions, from the release page or from a
  copy that you have checked against `SHA256SUMS`. If uv is missing, it downloads astral's uv
  installer for the version the script pins, over HTTPS, and stops unless that installer's
  SHA-256 matches the script. The uv installer puts uv in your home and may add a line to your
  shell's startup files. Then `uv tool install` gets `hage==<version>` from PyPI, and if `hage`
  is on `PATH` the script runs `hage doctor --problems`. It opens no listener.
- **Update check.** At the daemon's start and once a day (off with `HAGE_NO_UPDATE_CHECK=1` or the
  Settings switch), the daemon makes one HTTPS request to `pypi.org` for a release install. For a
  checkout it runs `git fetch origin main` in that checkout, with your permissions and no
  terminal prompt, and counts commits. The request sends no session text. The result, with the
  version, the branch and the commit, is kept in `update-check.json` in the hage home. The CLI,
  hage web and `hage doctor` read that file and make no request.

## Out of scope

- What an agent does inside its own permissions. hage shows the asks and carries your answers.
  It does not limit an agent that you let run.
- An attacker that already runs code as your user, or as root, on the machine. That attacker can
  use the socket and read the hage home.
- A vulnerability in a coding agent or in a dependency. Report it to its own project.
