# Doc map

Each tracked `*.md` and `*.html` file has one entry here: its kind, the code it describes, and the
checks that keep it true. `just concerns [base]` lists, under "Docs to recheck", the entries whose
`Describes` globs the diff touches. `app/tests/test_doc_map.py` keeps the map complete.

- **Kind**: `living` (kept true as the code changes) or `record` (true at its date, not updated).
- **Describes**: the code globs that a living entry documents, matched as the concern `Paths` are
  (`*` and `?` stay in one directory, `**` crosses directories). A record has none.
- **Checked by**: the tests that check the entry against the code, or `manual`, as a concern's
  `Enforced by`.
- **Sections**: `yes` on the entry of a doc that has one entry per `##` section, headed
  `<path> § <section>`. The section entries hold its `Describes`; the test keeps them and the
  doc's `##` headings in step.

An entry's heading is a doc path, or a glob for a group of records. Scripts, the `justfile` and CLI
`--help` text have no entry: they live in the code they describe.

## The entries

### .agents/skills/verify/SKILL.md

- **Kind**: living
- **Describes**: `.agents/skills/verify/scripts/vh`, `.agents/skills/verify/scripts/vh_guard.py`, `.agents/skills/verify/scripts/chrome.mjs`, `.agents/skills/verify/scripts/page_steps.mjs`, `.agents/skills/verify/scripts/page_steady.mjs`, `.agents/skills/verify/scripts/settings_open.mjs`, `.agents/skills/verify/fakes/launchctl`, `app/src/hage/web/__init__.py`, `app/tests/fake_codex.py`, `app/tests/fake_agy.py`
- **Checked by**: manual

### .agents/skills/verify/features/README.md

- **Kind**: living
- **Describes**: `.agents/skills/verify/scripts/vh`, `.agents/skills/verify/scripts/vh_guard.py`, `.agents/skills/verify/features/*.md`, `app/tests/test_verify_map.py`
- **Checked by**: manual

### .agents/skills/verify/features/agent-cli.md

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/extensions/hage-for-agents/**`, `app/src/hage/daemon.py`
- **Checked by**: manual

### .agents/skills/verify/features/agent-messages.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/agent-messages/**`, `app/src/hage/extensions/lanes/page.js`, `app/src/hage/cli.py`, `.agents/skills/verify/scripts/agent_messages_card_shots.mjs`, `.agents/skills/verify/scripts/lanes_wires_shots.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/artifacts.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/artifacts/**`, `app/src/hage/extensions/artifact-notes/**`, `app/src/hage/artifact_view.py`, `.agents/skills/verify/scripts/artifacts_*_shots.mjs`, `.agents/skills/verify/scripts/agy_say.py`
- **Checked by**: manual

### .agents/skills/verify/features/asks.md

- **Kind**: living
- **Describes**: `app/src/hage/asks.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/adapters/elicitation.py`, `app/src/hage/adapters/hage_extension.ts`, `app/src/hage/web/static/ask-steps.js`, `app/src/hage/web/static/needs-you.js`, `.agents/skills/verify/scripts/ask_clear.mjs`, `.agents/skills/verify/scripts/ask_head_shots.mjs`, `.agents/skills/verify/scripts/slow_polls_proxy.py`
- **Checked by**: manual

### .agents/skills/verify/features/assistant.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/assistant/**`, `.agents/skills/verify/scripts/assistant_result_shots.mjs`, `.agents/skills/verify/scripts/artifacts_hidden_shots.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/cursor.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/cursor/**`, `.agents/skills/verify/scripts/toad_web_cards.mjs`, `.agents/skills/verify/scripts/toad_tool_cards.py`, `.agents/skills/verify/scripts/vh_guard.py`
- **Checked by**: manual

### .agents/skills/verify/features/daemon-control.md

- **Kind**: living
- **Describes**: `app/src/hage/control.py`, `app/src/hage/web_agent.py`, `app/src/hage/paths.py`, `app/src/hage/daemon.py`, `.agents/skills/verify/scripts/interrupted_continued_elsewhere.sh`, `.agents/skills/verify/scripts/silent_daemon_stop.sh`, `.agents/skills/verify/scripts/silent_daemon_status.sh`
- **Checked by**: manual

### .agents/skills/verify/features/daemon-launchd.md

- **Kind**: living
- **Describes**: `app/src/hage/launch_agent.py`, `app/src/hage/cli.py`
- **Checked by**: manual

### .agents/skills/verify/features/doctor.md

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/preflight.py`
- **Checked by**: manual

### .agents/skills/verify/features/fleet-page.md

- **Kind**: living
- **Describes**: `app/src/hage/web/static/fleet.js`, `app/src/hage/web/static/fleet.html`, `app/src/hage/web/static/style.css`, `app/src/hage/web/__init__.py`, `app/src/hage/extensions/session-node/**`, `app/src/hage/extensions/lanes/**`, `app/src/hage/extensions/ledger/**`, `app/src/hage/web/static/panel-motion.js`, `app/src/hage/web/static/conversation.js`, `.agents/skills/verify/scripts/page_steps.mjs`, `.agents/skills/verify/scripts/page_steady.mjs`, `app/src/hage/extensions/search/palette.js`, `.agents/skills/verify/scripts/vh`, `.agents/skills/verify/scripts/lanes_*.mjs`, `.agents/skills/verify/scripts/conversation_input.mjs`, `.agents/skills/verify/scripts/conversation_recent.mjs`, `.agents/skills/verify/scripts/conversation_switch.mjs`, `.agents/skills/verify/scripts/corner_anchor_*.mjs`, `.agents/skills/verify/scripts/rail_panel_clear.mjs`, `.agents/skills/verify/scripts/settings_open.mjs`, `.agents/skills/verify/scripts/ledger_panel_fit.sh`
- **Checked by**: manual

### .agents/skills/verify/features/install-channel.md

- **Kind**: living
- **Describes**: `app/src/hage/install.py`, `app/src/hage/cli.py`
- **Checked by**: manual

### .agents/skills/verify/features/install-sh.md

- **Kind**: living
- **Describes**: `install.sh`, `app/src/hage/install.py`
- **Checked by**: manual

### .agents/skills/verify/features/model-choice.md

- **Kind**: living
- **Describes**: `app/src/hage/models.py`, `app/src/hage/shown_model.py`, `app/src/hage/web/static/shown-model.js`, `app/src/hage/web/static/model-pick.js`, `app/src/hage/web/static/live-pick.js`, `app/src/hage/web/static/spawn.js`, `app/src/hage/web/static/catalogs.js`, `.agents/skills/verify/scripts/picker_states.sh`, `.agents/skills/verify/scripts/shown_model_shots.mjs`, `.agents/skills/verify/scripts/spawn_picker_shots.mjs`, `.agents/skills/verify/scripts/live_pick_*.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/opencode.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/opencode/**`, `.agents/skills/verify/scripts/opencode_*`, `.agents/skills/verify/scripts/claude_agent_sessions.sh`, `.agents/skills/verify/scripts/vh_guard.py`
- **Checked by**: manual

### .agents/skills/verify/features/own-session.md

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/preflight.py`
- **Checked by**: manual

### .agents/skills/verify/features/page-socket.md

- **Kind**: living
- **Describes**: `app/src/hage/web/page_socket.py`, `app/src/hage/web/static/page-socket.js`, `.agents/skills/verify/scripts/slow_polls_proxy.py`, `.agents/skills/verify/scripts/conversation_slow_polls.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/plan.md

- **Kind**: living
- **Describes**: `app/src/hage/adapters/plan_progress.py`, `app/src/hage/extensions/claude/plan.py`, `app/src/hage/extensions/cursor/plan.py`, `app/src/hage/cli.py`, `.agents/skills/verify/scripts/page_steps.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/scheduler.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/scheduler/**`, `app/src/hage/web/settings.py`, `app/src/hage/agent_schedules.py`, `app/src/hage/schedule_time.py`, `.agents/skills/verify/scripts/scheduler_*.mjs`, `.agents/skills/verify/scripts/opencode_schedules.sh`, `.agents/skills/verify/scripts/page_steps.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/search.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/search/**`, `.agents/skills/verify/scripts/page_steps.mjs`, `.agents/skills/verify/scripts/agy_say.py`
- **Checked by**: manual

### .agents/skills/verify/features/session-ask.md

- **Kind**: living
- **Describes**: `app/src/hage/inference.py`, `app/src/hage/extensions/session-node/page.js`, `app/src/hage/cli.py`, `app/src/hage/daemon.py`
- **Checked by**: manual

### .agents/skills/verify/features/session-lifecycle.md

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/store.py`
- **Checked by**: manual

### .agents/skills/verify/features/session-names.md

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/store.py`, `.agents/skills/verify/scripts/artifacts_hidden_shots.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/setup.md

- **Kind**: living
- **Describes**: `app/src/hage/setup.py`, `app/src/hage/autofix.py`, `app/src/hage/cli.py`, `app/src/hage/preflight.py`
- **Checked by**: manual

### .agents/skills/verify/features/skills.md

- **Kind**: living
- **Describes**: `app/src/hage/adapters/skill_uses.py`, `app/src/hage/extensions/skills/**`, `app/src/hage/extensions/skill-beads/**`, `.agents/skills/verify/scripts/skill_beads_shots.mjs`, `.agents/skills/verify/scripts/skill_beads_fold_shots.mjs`, `.agents/skills/verify/scripts/corner_anchor_toggle.mjs`
- **Checked by**: manual

### .agents/skills/verify/features/toad-views.md

- **Kind**: living
- **Describes**: `app/src/hage/web/toad_patch/sitecustomize.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/toad.py`, `app/src/hage/web/conversation.py`, `app/src/hage/web/retention.py`, `app/src/hage/web/fences.py`, `app/src/hage/web/recent.py`, `app/src/hage/toad_themes.json`, `app/src/hage/web/static/conversation.js`, `app/src/hage/web/static/toad-view.js`, `.agents/skills/verify/scripts/conversation_*.mjs`, `.agents/skills/verify/scripts/toad_*`, `.agents/skills/verify/scripts/vh`, `.agents/skills/verify/scripts/web_stop_check.sh`
- **Checked by**: manual

### .agents/skills/verify/features/uninstall.md

- **Kind**: living
- **Describes**: `app/src/hage/uninstall.py`
- **Checked by**: manual

### .agents/skills/verify/features/update-notice.md

- **Kind**: living
- **Describes**: `app/src/hage/update_check.py`, `app/src/hage/web/static/needs-you.js`, `app/src/hage/web/static/fleet.js`, `app/src/hage/cli.py`
- **Checked by**: manual

### .agents/skills/verify/features/update.md

- **Kind**: living
- **Describes**: `app/src/hage/update.py`, `app/src/hage/version_check.py`
- **Checked by**: manual

### .agents/skills/verify/features/upgrade.md

- **Kind**: living
- **Describes**: `app/src/hage/upgrade.py`, `app/src/hage/update.py`, `app/src/hage/toad.py`
- **Checked by**: manual

### .agents/skills/verify/features/version-mismatch.md

- **Kind**: living
- **Describes**: `app/src/hage/version_check.py`, `app/src/hage/daemon.py`, `app/src/hage/web/static/fleet.js`
- **Checked by**: manual

### .agents/skills/verify/features/web-launchd.md

- **Kind**: living
- **Describes**: `app/src/hage/launch_agent.py`, `app/src/hage/web_agent.py`
- **Checked by**: manual

### .agents/skills/verify/maintain-brief.md

- **Kind**: living
- **Describes**: `.agents/skills/verify/scripts/vh`
- **Checked by**: manual

### .github/pull_request_template.md

- **Kind**: living
- **Describes**: `justfile`, `.agents/skills/verify/SKILL.md`
- **Checked by**: manual

### .out-of-scope/**

- **Kind**: record
- **Checked by**: manual

### AGENTS.md

- **Kind**: living
- **Describes**: `justfile`, `app/tests/test_extension_load.py`, `app/tests/test_concern_lint.py`, `app/tests/test_fixed_sleeps.py`, `app/tests/test_process_reads.py`, `app/tests/test_ci_matches_check.py`, `scripts/check-private-paths.sh`, `app/tests/test_agent_guards.py`, `app/tests/test_agent_docs.py`
- **Checked by**: `app/tests/test_agent_docs.py`; partly manual

### CHANGELOG.md

- **Kind**: record
- **Checked by**: manual

### CLAUDE.md

- **Kind**: living
- **Describes**: `AGENTS.md`
- **Checked by**: `app/tests/test_agent_docs.py`; partly manual

### CONTRIBUTING.md

- **Kind**: living
- **Describes**: `justfile`, `.github/ISSUE_TEMPLATE/*.yml`, `.github/pull_request_template.md`, `.agents/skills/verify/SKILL.md`
- **Checked by**: manual

### GLOSSARY.md

- **Kind**: living
- **Describes**: `app/src/hage/store.py`, `app/src/hage/agents.py`, `app/src/hage/daemon.py`, `app/src/hage/extension_host.py`, `app/src/hage/extensions/assistant/**`, `app/src/hage/extensions/agent-messages/**`, `app/src/hage/hops.py`, `app/src/hage/extensions/hage-for-agents/daemon.py`, `app/src/hage/preflight.py`, `app/src/hage/grants.py`, `app/src/hage/web/static/status-glow.js`, `app/src/hage/discovery.py`, `app/src/hage/update.py`, `app/src/hage/web/static/drive-model.js`, `app/src/hage/web/static/needs-you.js`, `app/src/hage/web/static/fleet.js`, `app/src/hage/web/static/session-list.js`, `app/src/hage/extensions/lanes/**`, `app/src/hage/session_window.py`, `app/src/hage/adapters/base.py`, `app/src/hage/tasks.py`, `app/src/hage/web/static/task-panel.js`, `app/src/hage/web/static/task-lines.js`, `app/src/hage/web/static/drive.js`, `app/src/hage/herdr.py`, `app/src/hage/web/terminal.py`, `app/src/hage/extensions/terminal-actions/**`, `app/src/hage/models.py`, `app/src/hage/adapters/models.py`, `app/src/hage/shown_model.py`, `app/src/hage/web/static/shown-model.js`, `app/src/hage/web/static/session-naming.js`, `app/src/hage/agent_api.py`, `app/src/hage/extensions/opencode/store.py`, `app/src/hage/extensions/opencode/adapter.py`, `app/src/hage/adapters/processes.py`, `app/src/hage/extensions/inferred/**`, `app/src/hage/inference.py`, `app/src/hage/history.py`, `app/src/hage/extensions/history/**`, `app/src/hage/extensions/session-node/**`, `app/src/hage/turns.py`, `app/src/hage/adapters/transcripts.py`, `app/src/hage/extensions/scheduler/**`, `app/src/hage/schedule_time.py`, `app/src/hage/agent_schedules.py`, `app/src/hage/adapters/files.py`, `app/src/hage/extensions/cursor/store.py`, `app/src/hage/extensions/cursor/adapter.py`, `app/src/hage/cli.py`, `app/src/hage/web/static/ext-host.js`, `app/src/hage/asks.py`, `app/src/hage/web/static/ask-steps.js`, `app/src/hage/adapters/elicitation.py`, `app/src/hage/web/static/lineage.js`, `app/src/hage/subagent_lists.py`, `app/src/hage/adapters/subagent_steps.py`, `app/src/hage/extensions/subagents/**`, `app/src/hage/extensions/background-jobs/**`, `app/src/hage/extensions/claude/jobs.py`, `app/src/hage/adapters/skill_uses.py`, `app/src/hage/extensions/skill-beads/**`, `app/src/hage/extensions/skills/**`, `app/src/hage/dependencies.py`, `app/src/hage/extension_api.py`, `app/src/hage/adapters/hage_extension.ts`, `app/src/hage/adapters/extension_hook.py`, `app/src/hage/extensions/opencode/hage_plugin.ts`, `app/src/hage/extensions/pi/pi_gate.ts`, `app/src/hage/extensions/claude/adapter.py`, `app/src/hage/extensions/artifacts/**`, `app/src/hage/extensions/artifact-notes/**`, `app/src/hage/artifact_view.py`, `app/src/hage/install.py`, `app/src/hage/update_check.py`, `app/src/hage/upgrade.py`, `app/src/hage/version_check.py`, `app/src/hage/extensions/search/**`
- **Checked by**: manual

### README.md

- **Kind**: living
- **Describes**: `install.sh`, `justfile`, `LICENSE`, `app/src/hage/cli.py`, `app/src/hage/extensions/*/adapter.py`
- **Checked by**: manual

### SCOPE.md

- **Kind**: living
- **Describes**: `.out-of-scope/*.md`, `.github/workflows/needs-info.yml`
- **Checked by**: manual

### SECURITY.md

- **Kind**: living
- **Describes**: `.github/ISSUE_TEMPLATE/config.yml`, `app/src/hage/daemon.py`, `app/src/hage/store.py`, `app/src/hage/paths.py`, `app/src/hage/daemon_log.py`, `app/src/hage/open_trace.py`, `app/src/hage/update.py`, `app/src/hage/update_check.py`, `app/src/hage/upgrade.py`, `app/src/hage/install.py`, `app/src/hage/uninstall.py`, `app/src/hage/launch_agent.py`, `app/src/hage/hook_shim.py`, `app/src/hage/adapters/hook_files.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/toad.py`, `app/src/hage/web/**`, `app/src/hage/extension_host.py`, `app/src/hage/extensions/search/**`, `app/src/hage/extensions/session-node/**`, `app/src/hage/extensions/scheduler/**`, `app/src/hage/extensions/cursor/**`, `app/src/hage/extensions/opencode/**`, `install.sh`, `app/src/hage/asks.py`
- **Checked by**: manual

### app/README.md

- **Kind**: living
- **Sections**: yes
- **Checked by**: `app/tests/tested_with.py`, `app/tests/test_agent_guards.py`, `app/tests/test_tested_with.py`; partly manual

### app/README.md § Status

- **Kind**: living
- **Describes**: `app/src/hage/extensions/*/adapter.py`, `app/src/hage/adapters/base.py`, `app/src/hage/web/__init__.py`, `app/src/hage/hook_shim.py`, `app/src/hage/extensions/codex/hook.py`
- **Checked by**: manual

### app/README.md § Install

- **Kind**: living
- **Describes**: `install.sh`, `app/pyproject.toml`, `app/src/hage/install.py`, `app/src/hage/update.py`, `app/src/hage/update_check.py`, `app/src/hage/upgrade.py`, `app/src/hage/uninstall.py`, `app/src/hage/version_check.py`, `app/src/hage/dependencies.py`, `app/src/hage/preflight.py`, `app/src/hage/launch_agent.py`, `app/src/hage/hook_shim.py`, `app/src/hage/agent_skill.py`, `app/src/hage/agent_skill.md`, `app/src/hage/adapters/hook_files.py`, `app/src/hage/adapters/extension_hook.py`, `app/src/hage/adapters/hage_extension.ts`, `app/src/hage/extensions/*/hook.py`, `app/src/hage/extensions/*/tested.json`, `app/src/hage/extensions/*/doctor.py`, `app/src/hage/cli.py`
- **Checked by**: `app/tests/tested_with.py`, `app/tests/test_agent_guards.py`, `app/tests/test_tested_with.py`; partly manual

### app/README.md § Use

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/client.py`, `app/src/hage/daemon.py`, `app/src/hage/daemon_log.py`, `app/src/hage/control.py`, `app/src/hage/launch_agent.py`, `app/src/hage/ids.py`, `app/src/hage/paths.py`, `app/src/hage/discovery.py`, `app/src/hage/history.py`, `app/src/hage/tail.py`, `app/src/hage/grants.py`, `app/src/hage/agent_schedules.py`, `app/src/hage/extensions/*/cli.py`, `app/src/hage/agent_skill.md`
- **Checked by**: manual

### app/README.md § The session journal

- **Kind**: living
- **Describes**: `app/src/hage/journal.py`, `app/src/hage/turns.py`, `app/src/hage/tail.py`, `app/src/hage/history.py`, `app/src/hage/cli.py`, `app/src/hage/extensions/omp/own_turns.py`, `app/src/hage/extensions/claude/transcripts.py`, `app/src/hage/adapters/transcripts.py`
- **Checked by**: manual

### app/README.md § Views: any ACP client

- **Kind**: living
- **Describes**: `app/src/hage/acp_proxy.py`, `app/src/hage/toad.py`, `app/src/hage/session_window.py`, `app/src/hage/journal.py`, `app/src/hage/open_trace.py`, `app/src/hage/adapters/transcripts.py`, `app/src/hage/web/toad_patch/**`, `app/src/hage/cli.py`
- **Checked by**: manual

### app/README.md § Model catalogs

- **Kind**: living
- **Describes**: `app/src/hage/models.py`, `app/src/hage/adapters/models.py`, `app/src/hage/extensions/*/models.py`, `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/store.py`, `app/src/hage/preflight.py`
- **Checked by**: manual

### app/README.md § Change the model of a live session

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/models.py`, `app/src/hage/adapters/models.py`, `app/src/hage/adapters/base.py`, `app/src/hage/extensions/*/adapter.py`, `app/src/hage/web/static/model-pick.js`, `app/src/hage/web/static/catalogs.js`
- **Checked by**: manual

### app/README.md § Model and effort at resume

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/models.py`, `app/src/hage/adapters/models.py`, `app/src/hage/extensions/*/adapter.py`, `app/src/hage/store.py`
- **Checked by**: manual

### app/README.md § The reported model

- **Kind**: living
- **Describes**: `app/src/hage/shown_model.py`, `app/src/hage/web/static/shown-model.js`, `app/src/hage/adapters/records.py`, `app/src/hage/models.py`, `app/src/hage/store.py`, `app/src/hage/cli.py`
- **Checked by**: manual

### app/README.md § Durability

- **Kind**: living
- **Describes**: `app/src/hage/store.py`, `app/src/hage/daemon.py`, `app/src/hage/update.py`, `app/src/hage/upgrade.py`, `app/src/hage/paths.py`, `app/src/hage/web/spare.py`, `app/src/hage/web/retention.py`, `app/src/hage/extensions/scheduler/store.py`
- **Checked by**: manual

### app/README.md § Prompt during a turn

- **Kind**: living
- **Describes**: `app/src/hage/daemon.py`, `app/src/hage/adapters/base.py`, `app/src/hage/adapters/acp_client.py`, `app/src/hage/extensions/*/adapter.py`, `app/src/hage/extensions/claude/channel.py`, `app/src/hage/extensions/omp/own_turns.py`, `app/src/hage/live_channel.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/discovery.py`, `app/src/hage/cli.py`
- **Checked by**: `app/tests/test_agent_guards.py`; partly manual

### app/README.md § Configuration

- **Kind**: living
- **Describes**: `app/src/hage/paths.py`, `app/src/hage/preflight.py`, `app/src/hage/inference.py`, `app/src/hage/launch_agent.py`, `app/src/hage/update_check.py`, `app/src/hage/daemon.py`, `app/src/hage/web/settings.py`, `app/src/hage/web/spare.py`, `app/src/hage/open_trace.py`, `app/src/hage/extensions/*/doctor.py`, `app/src/hage/extensions/assistant/notify.py`, `app/src/hage/extensions/claude/channel.py`, `app/src/hage/extensions/*/hook.py`, `app/src/hage/agent_skill.py`, `install.sh`
- **Checked by**: manual

### app/README.md § hage extensions

- **Kind**: living
- **Describes**: `app/src/hage/extension_api.py`, `app/src/hage/extension_host.py`, `app/src/hage/agent_api.py`, `app/src/hage/web/static/ext-host.js`, `app/src/hage/extensions/**`, `app/src/hage/daemon.py`, `app/src/hage/cli.py`, `docs/agents/adding-a-hage-extension.md`, `docs/agents/extension-migration-checklist.md`
- **Checked by**: manual

### app/README.md § Scheduler

- **Kind**: living
- **Describes**: `app/src/hage/extensions/scheduler/**`, `app/src/hage/agent_schedules.py`, `app/src/hage/schedule_time.py`, `app/src/hage/extensions/claude/schedules.py`, `app/src/hage/extensions/agy/schedules.py`, `app/src/hage/extensions/opencode/schedules.py`, `app/src/hage/cli.py`
- **Checked by**: manual

### app/README.md § Tasks: the grouping

- **Kind**: living
- **Describes**: `app/src/hage/tasks.py`, `app/src/hage/store.py`, `app/src/hage/daemon.py`, `app/src/hage/cli.py`, `app/src/hage/herdr.py`, `app/src/hage/launch_agent.py`, `app/src/hage/tempcwd.py`, `app/src/hage/artifact_view.py`, `app/src/hage/extensions/artifacts/**`, `app/src/hage/extensions/handoff/**`, `app/src/hage/handoff.py`, `app/src/hage/handoff_text.py`, `app/src/hage/web/static/lineage.js`, `app/src/hage/web/static/task-panel.js`, `app/src/hage/web/static/task-lines.js`
- **Checked by**: manual

### app/README.md § Foreign sessions

- **Kind**: living
- **Describes**: `app/src/hage/discovery.py`, `app/src/hage/exitwatch.py`, `app/src/hage/live_channel.py`, `app/src/hage/hook_shim.py`, `app/src/hage/extensions/codex/**`, `app/src/hage/adapters/processes.py`, `app/src/hage/daemon.py`, `app/src/hage/cli.py`
- **Checked by**: manual

### app/README.md § The browser view

- **Kind**: living
- **Describes**: `app/src/hage/web/**`, `app/src/hage/toad.py`, `app/src/hage/toad_themes.json`, `app/src/hage/open_trace.py`, `app/src/hage/session_window.py`, `app/src/hage/web_agent.py`, `app/src/hage/herdr.py`, `app/src/hage/extensions/*/page.js`, `app/src/hage/extensions/*/page.css`
- **Checked by**: manual

### app/README.md § Shape

- **Kind**: living
- **Describes**: `app/src/hage/adapters/*.py`, `app/src/hage/discovery.py`, `app/src/hage/store.py`, `app/src/hage/daemon.py`, `app/src/hage/client.py`, `app/src/hage/cli.py`, `app/src/hage/web/__init__.py`, `app/src/hage/extension_api.py`, `app/src/hage/extension_host.py`, `app/src/hage/web/static/ext-host.js`, `app/src/hage/web/static/fleet.js`
- **Checked by**: manual

### app/README.md § Permission modes and the approval path

- **Kind**: living
- **Describes**: `app/src/hage/asks.py`, `app/src/hage/grants.py`, `app/src/hage/control.py`, `app/src/hage/hook_shim.py`, `app/src/hage/adapters/elicitation.py`, `app/src/hage/adapters/hage_extension.ts`, `app/src/hage/extensions/claude/rules.py`, `app/src/hage/extensions/*/hook.py`, `app/src/hage/extensions/omp/omp_gate.yml`, `app/src/hage/extensions/omp/omp_ask_off.yml`, `app/src/hage/extensions/pi/pi_gate.ts`, `app/src/hage/extensions/*/adapter.py`, `app/src/hage/daemon.py`, `app/src/hage/cli.py`
- **Checked by**: manual

### app/README.md § Development

- **Kind**: living
- **Describes**: `justfile`, `app/pyproject.toml`, `scripts/*.py`, `scripts/*.sh`, `scripts/private-paths-allow.txt`, `.github/workflows/ci.yml`, `app/src/hage/toad_themes.json`, `.git-blame-ignore-revs`
- **Checked by**: manual

### app/README.md § Tests

- **Kind**: living
- **Describes**: `justfile`, `app/tests/REAL_AGENTS.md`, `.agents/skills/verify/**`, `.github/workflows/ci.yml`, `app/pyproject.toml`
- **Checked by**: manual

### app/README.md § License

- **Kind**: living
- **Describes**: `app/LICENSE`
- **Checked by**: manual

### app/src/hage/agent_skill.md

- **Kind**: living
- **Describes**: `app/src/hage/agent_skill.py`, `app/src/hage/cli.py`, `app/src/hage/grants.py`
- **Checked by**: manual

### app/src/hage/extensions/AGENTS.md

- **Kind**: living
- **Describes**: `app/src/hage/extension_api.py`, `app/src/hage/agent_api.py`, `app/src/hage/extensions/*/extension.json`, `app/tests/test_extension_load.py`
- **Checked by**: `app/tests/test_agent_docs.py`; partly manual

### app/src/hage/extensions/CLAUDE.md

- **Kind**: living
- **Describes**: `app/src/hage/extensions/AGENTS.md`
- **Checked by**: `app/tests/test_agent_docs.py`; partly manual

### app/src/hage/extensions/README.md

- **Kind**: living
- **Describes**: `app/src/hage/extension_host.py`, `app/src/hage/extensions/*/extension.json`, `app/tests/test_extension_load.py`
- **Checked by**: manual

### app/src/hage/web/static/fleet.html

- **Kind**: living
- **Describes**: `app/src/hage/web/__init__.py`, `app/src/hage/web/settings.py`, `app/src/hage/web/static/*.js`, `app/src/hage/web/static/*.css`
- **Checked by**: `app/tests/test_web.py`; partly manual

### app/tests/AGENTS.md

- **Kind**: living
- **Describes**: `app/tests/conftest.py`, `app/tests/waits.py`, `app/tests/test_fixed_sleeps.py`, `justfile`
- **Checked by**: `app/tests/test_agent_docs.py`; partly manual

### app/tests/CLAUDE.md

- **Kind**: living
- **Describes**: `app/tests/AGENTS.md`
- **Checked by**: `app/tests/test_agent_docs.py`; partly manual

### app/tests/REAL_AGENTS.md

- **Kind**: living
- **Describes**: `justfile`, `app/tests/conftest.py`, `app/tests/test_real_agents.py`, `app/tests/test_real_schedule_sessions.py`, `app/tests/tested_with.py`, `app/tests/test_tested_with.py`, `app/tests/ask_lifecycle.py`, `app/src/hage/ledger.py`, `app/src/hage/hook_shim.py`, `app/src/hage/extensions/claude/hook.py`, `app/src/hage/cli.py`, `app/tests/test_ask_lifecycle.py`, `app/tests/test_launch_agent_real.py`, `app/src/hage/launch_agent.py`
- **Checked by**: manual

### app/tests/fixtures/README.md

- **Kind**: living
- **Describes**: `app/tests/fixtures/**`, `app/tests/test_agent_guards.py`, `app/tests/test_toad_tool_details.py`
- **Checked by**: `app/tests/test_agent_guards.py`; partly manual

### docs/adr/**

- **Kind**: record
- **Checked by**: manual

### docs/agents/adding-a-coding-agent.md

- **Kind**: living
- **Sections**: yes
- **Checked by**: `app/tests/test_agent_guards.py`, `app/tests/test_tested_with.py`; partly manual

### docs/agents/adding-a-coding-agent.md § The adapter extension

- **Kind**: living
- **Describes**: `app/src/hage/agent_api.py`, `app/src/hage/agents.py`, `app/src/hage/adapters/base.py`, `app/src/hage/extension_host.py`, `app/src/hage/extensions/*/adapter.py`, `app/src/hage/extensions/*/extension.json`
- **Checked by**: `app/tests/test_agent_guards.py`; partly manual

### docs/agents/adding-a-coding-agent.md § Part 1: the procedure

- **Kind**: living
- **Describes**: `app/src/hage/agent_api.py`, `app/src/hage/agents.py`, `app/src/hage/adapters/**`, `app/src/hage/discovery.py`, `app/src/hage/preflight.py`, `app/src/hage/extensions/agy/**`, `app/src/hage/extensions/claude/**`, `app/src/hage/extensions/codex/**`, `app/src/hage/extensions/cursor/**`, `app/src/hage/extensions/omp/**`, `app/src/hage/extensions/opencode/**`, `app/src/hage/extensions/pi/**`, `app/tests/test_agent_guards.py`, `app/tests/fixtures/**`
- **Checked by**: `app/tests/test_agent_guards.py`; partly manual

### docs/agents/adding-a-coding-agent.md § Part 2: the support matrix

- **Kind**: living
- **Describes**: `app/src/hage/agent_api.py`, `app/src/hage/adapters/**`, `app/src/hage/extensions/agy/**`, `app/src/hage/extensions/claude/**`, `app/src/hage/extensions/codex/**`, `app/src/hage/extensions/cursor/**`, `app/src/hage/extensions/omp/**`, `app/src/hage/extensions/opencode/**`, `app/src/hage/extensions/pi/**`, `app/src/hage/extensions/*/tested.json`
- **Checked by**: `app/tests/test_agent_guards.py`, `app/tests/test_tested_with.py`; partly manual

### docs/agents/adding-a-hage-extension.md

- **Kind**: living
- **Sections**: yes
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 1. Choose the id and the halves

- **Kind**: living
- **Describes**: `app/src/hage/extension_host.py`, `app/src/hage/extensions/*/extension.json`
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 2. Write `extension.json`

- **Kind**: living
- **Describes**: `app/src/hage/extension_host.py`, `app/src/hage/extensions/*/extension.json`
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 3. Write the daemon half

- **Kind**: living
- **Describes**: `app/src/hage/extension_api.py`, `app/src/hage/extension_host.py`, `app/src/hage/extensions/*/daemon.py`
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 4. Write the page half

- **Kind**: living
- **Describes**: `app/src/hage/web/static/ext-host.js`, `app/src/hage/web/static/keep.js`, `app/src/hage/web/static/scroll-keep.js`, `app/src/hage/web/static/catalogs.js`, `app/src/hage/web/__init__.py`, `app/src/hage/extensions/*/page.js`
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 5. Test it

- **Kind**: living
- **Describes**: `app/tests/conftest.py`, `app/tests/test_extension_load.py`, `app/tests/test_extension_daemon.py`, `app/tests/test_extension_page_convention.py`, `app/tests/js/ext-host.test.js`
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 6. Document it

- **Kind**: living
- **Describes**: `app/src/hage/extensions/*/extension.json`
- **Checked by**: manual

### docs/agents/adding-a-hage-extension.md § 7. When the API lacks a point

- **Kind**: living
- **Describes**: `app/src/hage/extension_api.py`, `app/src/hage/web/static/ext-host.js`
- **Checked by**: manual

### docs/agents/cross-cutting-concerns.md

- **Kind**: living
- **Describes**: `scripts/concerns.py`, `scripts/concern_diff.py`, `scripts/concern_lint.py`, `scripts/doc_map.py`, `justfile`
- **Checked by**: `app/tests/test_agent_docs.py`, `app/tests/test_concern_paths.py`; partly manual

### docs/agents/doc-map.md

- **Kind**: living
- **Describes**: `scripts/doc_map.py`
- **Checked by**: `app/tests/test_doc_map.py`

### docs/agents/domain.md

- **Kind**: living
- **Describes**: `GLOSSARY.md`, `docs/adr/*.md`
- **Checked by**: manual

### docs/agents/extension-migration-checklist.md

- **Kind**: living
- **Describes**: `app/src/hage/extension_api.py`, `app/src/hage/extension_host.py`, `app/src/hage/web/static/ext-host.js`, `app/src/hage/extensions/*/extension.json`, `app/src/hage/daemon.py`, `app/src/hage/store.py`, `app/src/hage/cli.py`, `app/src/hage/asks.py`, `app/src/hage/inference.py`, `app/src/hage/herdr.py`, `app/src/hage/install.py`, `app/src/hage/preflight.py`, `app/src/hage/subagent_lists.py`, `app/src/hage/adapters/hage_extension.ts`, `app/src/hage/web/__init__.py`, `app/src/hage/web/terminal.py`, `app/src/hage/web/settings.py`, `app/src/hage/web/static/fleet.js`, `app/src/hage/web/static/drive.js`, `app/src/hage/web/static/conversation.js`, `app/src/hage/web/static/needs-you.js`, `app/src/hage/web/static/task-panel.js`, `app/src/hage/web/static/spawn.js`, `app/src/hage/web/static/subagent-tree.js`
- **Checked by**: manual

### docs/agents/issue-tracker.md

- **Kind**: living
- **Describes**: `.github/ISSUE_TEMPLATE/*.yml`, `.github/workflows/triage-label.yml`
- **Checked by**: manual

### docs/agents/releasing.md

- **Kind**: living
- **Describes**: `justfile`, `scripts/release.py`, `scripts/release-smoke.sh`, `.github/workflows/release*.yml`, `install.sh`, `app/tests/tested_with.py`
- **Checked by**: manual

### docs/agents/triage-labels.md

- **Kind**: living
- **Describes**: `.github/workflows/triage-label.yml`, `.github/workflows/needs-info.yml`, `.github/ISSUE_TEMPLATE/*.yml`
- **Checked by**: manual

### docs/explainers/**

- **Kind**: record
- **Checked by**: manual

### docs/research/**

- **Kind**: record
- **Checked by**: manual

### docs/testing/ask-lifecycle-scenarios.md

- **Kind**: living
- **Describes**: `app/tests/test_ask_lifecycle.py`, `app/tests/ask_lifecycle.py`, `app/src/hage/asks.py`, `app/src/hage/adapters/base.py`, `app/tests/test_ask_surfaces.py`
- **Checked by**: `app/tests/test_ask_surfaces.py`; partly manual

### docs/testing/results/**

- **Kind**: record
- **Checked by**: manual
