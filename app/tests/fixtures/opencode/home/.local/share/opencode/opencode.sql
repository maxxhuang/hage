-- Synthetic OpenCode v2.6.6 store for the #1010 done check. Schema copied from a v2.6.6 store; rows are made up.
CREATE TABLE "migration" (id TEXT PRIMARY KEY, time_completed INTEGER NOT NULL);
CREATE TABLE `project` (
          `id` text PRIMARY KEY,
          `worktree` text NOT NULL,
          `vcs` text,
          `name` text,
          `icon_url` text,
          `icon_url_override` text,
          `icon_color` text,
          `time_created` integer NOT NULL,
          `time_updated` integer NOT NULL,
          `time_initialized` integer,
          `time_active` integer DEFAULT 0 NOT NULL,
          `time_archived` integer,
          `sandboxes` text NOT NULL,
          `commands` text
        );
CREATE TABLE `session_v2` (
          `id` text PRIMARY KEY,
          `project_id` text NOT NULL,
          `workspace_id` text,
          `parent_id` text,
          `fork_session_id` text,
          `fork_boundary` text,
          `slug` text NOT NULL,
          `directory` text NOT NULL,
          `path` text,
          `title` text,
          `version` text NOT NULL,
          `share_url` text,
          `summary_additions` integer,
          `summary_deletions` integer,
          `summary_files` integer,
          `summary_diffs` text,
          `metadata` text,
          `cost` real DEFAULT 0 NOT NULL,
          `tokens_input` integer DEFAULT 0 NOT NULL,
          `tokens_output` integer DEFAULT 0 NOT NULL,
          `tokens_reasoning` integer DEFAULT 0 NOT NULL,
          `tokens_cache_read` integer DEFAULT 0 NOT NULL,
          `tokens_cache_write` integer DEFAULT 0 NOT NULL,
          `revert` text,
          `permission` text,
          `agent` text,
          `model` text,
          `time_created` integer NOT NULL,
          `time_updated` integer NOT NULL,
          `time_busy` integer,
          `time_idle` integer,
          `time_viewed` integer,
          `idle_outcome` text,
          `time_compacting` integer,
          `time_archived` integer,
          `time_suspended` integer,
          `resume_attempts` integer DEFAULT 0 NOT NULL,
          `doorbell` integer DEFAULT false NOT NULL,
          CONSTRAINT `fk_session_v2_project_id_project_id_fk` FOREIGN KEY (`project_id`) REFERENCES `project`(`id`) ON DELETE CASCADE
        );
CREATE INDEX `session_v2_project_idx` ON `session_v2` (`project_id`);
CREATE INDEX `session_v2_workspace_idx` ON `session_v2` (`workspace_id`);
CREATE INDEX `session_v2_parent_time_updated_idx` ON `session_v2` (`parent_id`,`time_updated`);
CREATE INDEX `session_v2_time_suspended_idx` ON `session_v2` (`time_suspended`) WHERE "session_v2"."time_suspended" is not null;
CREATE INDEX `session_v2_doorbell_idx` ON `session_v2` (`id`) WHERE "session_v2"."doorbell" = 1;
CREATE TABLE `session_message` (
          `id` text PRIMARY KEY,
          `session_id` text NOT NULL,
          `type` text NOT NULL,
          `seq` integer NOT NULL,
          `time_created` integer NOT NULL,
          `time_updated` integer NOT NULL,
          `data` text NOT NULL,
          CONSTRAINT `fk_session_message_session_id_session_v2_id_fk` FOREIGN KEY (`session_id`) REFERENCES `session_v2`(`id`) ON DELETE CASCADE
        );
CREATE UNIQUE INDEX `session_message_session_seq_idx` ON `session_message` (`session_id`,`seq`);
CREATE INDEX `session_message_session_type_seq_idx` ON `session_message` (`session_id`,`type`,`seq`);
CREATE INDEX `session_message_session_time_created_id_idx` ON `session_message` (`session_id`,`time_created`,`id`);
CREATE INDEX `session_message_time_created_idx` ON `session_message` (`time_created`);
CREATE TABLE `session_part` (
          `message_id` text NOT NULL,
          `session_id` text NOT NULL,
          `ordinal` integer NOT NULL,
          `type` text NOT NULL,
          `call_id` text,
          `time_created` integer NOT NULL,
          `time_updated` integer NOT NULL,
          `data` text NOT NULL,
          CONSTRAINT `session_part_pk` PRIMARY KEY(`message_id`, `ordinal`),
          CONSTRAINT `fk_session_part_message_id_session_message_id_fk` FOREIGN KEY (`message_id`) REFERENCES `session_message`(`id`) ON DELETE CASCADE,
          CONSTRAINT `fk_session_part_session_id_session_v2_id_fk` FOREIGN KEY (`session_id`) REFERENCES `session_v2`(`id`) ON DELETE CASCADE
        );
CREATE INDEX `session_part_session_message_idx` ON `session_part` (`session_id`,`message_id`,`ordinal`);
INSERT INTO migration VALUES ('20261210063519_automation_timeout',1797000000000);
INSERT INTO migration VALUES ('20261211112203_session_asset',1797000000000);
INSERT INTO migration VALUES ('20261218030000_session_doorbell',1797000000000);
INSERT INTO project (id, worktree, vcs, time_created, time_updated, sandboxes) VALUES ('0000000000000000000000000000000000000001','/work/example','git',1797000000000,1797000000000,'[]');
-- A finished session: prompt, reasoning, a completed shell call, a reply, idle.
INSERT INTO session_v2 (id, project_id, slug, directory, title, version, model, time_created, time_updated, time_busy, time_idle, idle_outcome) VALUES ('ses_d6bc19000001AbCdEfGhIjKlMn','0000000000000000000000000000000000000001','mighty-tiger','/work/example','Fix the failing test','2.6.6','{"id":"haiku","providerID":"claude-agent"}',1797000001000,1797000009000,1797000001000,1797000009000,'succeeded');
INSERT INTO session_message VALUES ('msg_0001','ses_d6bc19000001AbCdEfGhIjKlMn','user',4,1797000001000,1797000001000,'{"time":{"created":1797000001000},"text":"Fix the failing test in billing-api","files":[]}');
INSERT INTO session_message VALUES ('msg_0002','ses_d6bc19000001AbCdEfGhIjKlMn','assistant',5,1797000002000,1797000005000,'{"time":{"created":1797000002000,"completed":1797000005000},"agent":"build","model":{"id":"haiku","providerID":"claude-agent","variant":"default"},"content":[],"finish":"tool-calls"}');
INSERT INTO session_part VALUES ('msg_0002','ses_d6bc19000001AbCdEfGhIjKlMn',0,'reasoning',NULL,1797000002000,1797000002000,'{"type":"reasoning","text":"Run the tests first."}');
INSERT INTO session_part VALUES ('msg_0002','ses_d6bc19000001AbCdEfGhIjKlMn',1,'tool','toolu_example0001',1797000003000,1797000005000,'{"type":"tool","id":"toolu_example0001","name":"shell","executed":true,"state":{"status":"completed","input":{"command":"just test"},"content":[{"type":"text","text":"1 failed, 41 passed"}],"metadata":{"status":"completed","truncated":false,"exit":1},"time":{"created":1797000003000,"ran":1797000003100,"completed":1797000005000}}}');
INSERT INTO session_message VALUES ('msg_0003','ses_d6bc19000001AbCdEfGhIjKlMn','assistant',15,1797000006000,1797000008000,'{"time":{"created":1797000006000,"completed":1797000008000},"agent":"build","model":{"id":"haiku","providerID":"claude-agent","variant":"default"},"content":[],"finish":"stop"}');
INSERT INTO session_part VALUES ('msg_0003','ses_d6bc19000001AbCdEfGhIjKlMn',0,'text',NULL,1797000007000,1797000008000,'{"type":"text","text":"One test fails: BILL-1042 rounding. I fixed it."}');
INSERT INTO session_message VALUES ('msg_0004','ses_d6bc19000001AbCdEfGhIjKlMn','idle',23,1797000009000,1797000009000,'{"time":{"created":1797000009000},"outcome":"succeeded"}');
-- A session in a turn: its shell call is still running.
INSERT INTO session_v2 (id, project_id, slug, directory, title, version, model, time_created, time_updated, time_busy, time_suspended) VALUES ('ses_d6bbe2000002NoPqRsTuVwXyZa','0000000000000000000000000000000000000001','brave-otter','/work/example',NULL,'2.6.6','{"id":"haiku","providerID":"claude-agent"}',1797000020000,1797000023000,1797000020000,1797000020000);
INSERT INTO session_message VALUES ('msg_0101','ses_d6bbe2000002NoPqRsTuVwXyZa','user',1,1797000020000,1797000020000,'{"time":{"created":1797000020000},"text":"Run the slow suite","files":[]}');
INSERT INTO session_message VALUES ('msg_0102','ses_d6bbe2000002NoPqRsTuVwXyZa','assistant',2,1797000021000,1797000021000,'{"time":{"created":1797000021000},"agent":"build","model":{"id":"haiku","providerID":"claude-agent","variant":"default"},"content":[]}');
INSERT INTO session_part VALUES ('msg_0102','ses_d6bbe2000002NoPqRsTuVwXyZa',0,'tool','toolu_example0002',1797000022000,1797000022000,'{"type":"tool","id":"toolu_example0002","name":"shell","executed":false,"state":{"status":"running","input":{"command":"sleep 25"},"metadata":{}},"time":{"created":1797000022000}}');
-- A subagent child of the first session: hage must not list it as its own session.
INSERT INTO session_v2 (id, project_id, parent_id, slug, directory, title, version, agent, time_created, time_updated, time_idle, idle_outcome) VALUES ('ses_d6bb91000003BcDeFgHiJkLmNo','0000000000000000000000000000000000000001','ses_d6bc19000001AbCdEfGhIjKlMn','quiet-heron','/work/example','Look up the rounding rule','2.6.6','general',1797000004000,1797000004500,1797000004500,'succeeded');
