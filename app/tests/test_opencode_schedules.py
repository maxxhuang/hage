"""OpenCode's own automations in `session.list {schedules: true}` (#1089): the rows of v2.6.6 in
`docs/research/opencode-column.md` section 9. An `automation` row holds the trigger and action as
JSON text; a prompt fire is a `synthetic` message `msg_<automation id>_<run>` whose
`metadata.source` is `automation`."""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_opencode_adapter import T0, Db, adapter_of, db, read  # noqa: F401

from hage.agent_schedules import view
from hage.schedule_time import local_zone
from hage.turns import TurnScan, public_turns

AUTOMATION_TABLE = """
CREATE TABLE `automation` (
  `id` text PRIMARY KEY, `project_id` text NOT NULL, `session_id` text,
  `directory` text NOT NULL, `name` text NOT NULL, `trigger` text NOT NULL, `tz` text NOT NULL,
  `action` text NOT NULL, `status` text DEFAULT 'active' NOT NULL, `next_due_at` integer,
  `expires_at` integer, `run_count` integer DEFAULT 0 NOT NULL, `failures` integer DEFAULT 0
  NOT NULL, `last_run_at` integer, `last_message_id` text, `last_outcome` text,
  `last_output` text, `timeout` text, `retry_at` integer, `state` text, `event_position` text,
  `time_created` integer NOT NULL, `time_updated` integer NOT NULL
);
"""
S, OTHER = "ses_owner", "ses_other"


def automation(
    db: Db,
    aid: str,
    trigger: dict[str, Any],
    action: dict[str, Any],
    *,
    session: str | None = S,
    name: str = "probe",
    status: str = "active",
    next_due: int | None = None,
    expires: int | None = None,
    last_run: int | None = None,
    updated: int | None = None,
) -> None:
    db.db.execute(
        "insert into automation (id, project_id, session_id, directory, name, trigger, tz, action,"
        " status, next_due_at, expires_at, last_run_at, time_created, time_updated)"
        " values (?, 'p', ?, '/work/example', ?, ?, 'Asia/Taipei', ?, ?, ?, ?, ?, ?, ?)",
        (
            aid,
            session,
            name,
            json.dumps(trigger),
            json.dumps(action),
            status,
            next_due,
            expires,
            last_run,
            T0 + 10,
            updated or T0 + 10,
        ),
    )


def fire(db: Db, sid: str, aid: str, run: int, at: int) -> None:
    meta = {"source": "automation", "automation": {"id": aid, "name": "probe", "run": run}}
    db.message(sid, f"msg_{aid}_{run}", "synthetic", {"metadata": meta, "text": "ping"}, at)


def schedules(db: Db, sid: str = S) -> list[dict[str, Any]] | None:
    return adapter_of(db).schedules(f"{db.path}/{sid}", sid)


def by_id(rows: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in rows or []}


@pytest.fixture
def owned(db):
    db.db.executescript(AUTOMATION_TABLE)
    db.session(S, title="owner")
    return db


def prompt_action(text: str = "ping") -> dict[str, Any]:
    return {"type": "prompt", "prompt": text, "to": {"session": S}}


def test_a_store_whose_automation_table_has_no_zone_column_still_lists_its_rows(db):
    db.db.executescript(AUTOMATION_TABLE.replace(" `tz` text NOT NULL,", ""))
    db.session(S, title="owner")
    db.db.execute(
        "insert into automation (id, project_id, session_id, directory, name, trigger, action,"
        " status, time_created, time_updated)"
        " values ('aut_z', 'p', ?, '/w', 'probe', ?, ?, 'active', ?, ?)",
        (S, json.dumps({"type": "cron", "cron": "* * * * *"}), json.dumps(prompt_action()), T0, T0),
    )
    [row] = schedules(db)
    assert (row["id"], row["tz"]) == ("aut_z", None)


def test_a_cron_prompt_automation_is_a_recurring_row_with_its_cron_and_prompt(owned):
    automation(
        owned,
        "aut_c",
        {"type": "cron", "cron": "* * * * *"},
        prompt_action("AUTOFIRE cron"),
        name="probe-cron",
        next_due=T0 + 60_000,
        expires=T0 + 7_200_000,
    )
    assert schedules(owned) == [
        {
            "id": "aut_c",
            "source": "opencode-automation",
            "name": "probe-cron",
            "action": "prompt",
            "cron": "* * * * *",
            "prompt": "AUTOFIRE cron",
            "every": None,
            "at": None,
            "tz": "Asia/Taipei",
            "periodSeconds": None,
            "command": None,
            "paused": False,
            "recurring": True,
            "createdAt": (T0 + 10) / 1000,
            "nextFireAt": (T0 + 60_000) / 1000,
            "expiresAt": (T0 + 7_200_000) / 1000,
            "endState": None,
            "endedAt": None,
            "fires": [],
            "createdBySessionId": S,
        }
    ]


def test_an_every_shell_automation_has_no_cron_and_no_prompt(owned):
    automation(
        owned,
        "aut_e",
        {"type": "every", "every": "1 minute"},
        {"type": "shell", "command": "echo x"},
    )
    [row] = schedules(owned)
    assert (row["action"], row["cron"], row["prompt"], row["recurring"]) == (
        "shell",
        None,
        None,
        True,
    )


def test_an_at_automation_is_not_recurring(owned):
    automation(owned, "aut_a", {"type": "at", "at": "2026-12-24T15:59:38.520Z"}, prompt_action())
    [row] = schedules(owned)
    assert (row["recurring"], row["cron"], row["expiresAt"]) == (False, None, None)


def test_a_done_automation_ended_when_its_row_was_last_written(owned):
    automation(
        owned, "aut_a", {"type": "at", "at": "x"}, prompt_action(), status="done", updated=T0 + 99
    )
    [row] = schedules(owned)
    assert (row["endState"], row["endedAt"]) == ("done", (T0 + 99) / 1000)


def test_a_paused_automation_is_paused_and_not_ended(owned):
    automation(
        owned, "aut_p", {"type": "every", "every": "1 hour"}, prompt_action(), status="paused"
    )
    [row] = schedules(owned)
    assert (row["paused"], row["endState"], row["endedAt"]) == (True, None, None)


def test_an_active_automation_is_not_paused(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    [row] = schedules(owned)
    assert row["paused"] is False


def test_an_every_trigger_gives_its_text_and_its_period_in_seconds(owned):
    automation(owned, "aut_e", {"type": "every", "every": "5 minutes"}, prompt_action())
    [row] = schedules(owned)
    assert (row["every"], row["periodSeconds"], row["at"]) == ("5 minutes", 300.0, None)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("1 hour", 3600.0),
        ("2 days", 172800.0),
        ("1 week", 604800.0),
        ("30 seconds", 30.0),
        ("1.5 hours", 5400.0),
        ("500 millis", 0.5),
        ("not a duration", None),
        ("5", None),
        ("5 fortnights", None),
    ],
)
def test_the_period_is_the_every_text_parsed_or_none(owned, text, seconds):
    automation(owned, "aut_e", {"type": "every", "every": text}, prompt_action())
    [row] = schedules(owned)
    assert row["periodSeconds"] == seconds


def test_an_at_trigger_gives_its_text(owned):
    automation(owned, "aut_a", {"type": "at", "at": "2026-12-24T15:59:38.520Z"}, prompt_action())
    [row] = schedules(owned)
    assert (row["at"], row["every"], row["periodSeconds"]) == (
        "2026-12-24T15:59:38.520Z",
        None,
        None,
    )


def test_the_zone_is_the_one_of_the_trigger_else_the_one_of_the_row(owned):
    automation(owned, "aut_t", {"type": "cron", "cron": "0 9 * * *", "tz": "UTC"}, prompt_action())
    automation(owned, "aut_r", {"type": "cron", "cron": "0 9 * * *"}, prompt_action())
    found = by_id(schedules(owned))
    assert (found["aut_t"]["tz"], found["aut_r"]["tz"]) == ("UTC", "Asia/Taipei")


def test_a_shell_action_gives_its_command_and_a_prompt_action_none(owned):
    automation(
        owned,
        "aut_s",
        {"type": "every", "every": "1 minute"},
        {"type": "shell", "command": "echo x"},
    )
    automation(owned, "aut_p", {"type": "every", "every": "1 minute"}, prompt_action())
    found = by_id(schedules(owned))
    assert (found["aut_s"]["command"], found["aut_p"]["command"]) == ("echo x", None)


def test_a_row_with_bad_json_in_its_trigger_or_action_is_skipped_and_the_others_list(owned):
    automation(owned, "aut_ok", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    for aid, trigger, action in (
        ("aut_t", "{not json", json.dumps(prompt_action())),
        ("aut_a", json.dumps({"type": "cron", "cron": "* * * * *"}), "[1, 2]"),
    ):
        owned.db.execute(
            "insert into automation (id, project_id, session_id, directory, name, trigger, tz,"
            " action, status, time_created, time_updated)"
            " values (?, 'p', ?, '/w', 'bad', ?, 'UTC', ?, 'active', ?, ?)",
            (aid, S, trigger, action, T0 + 20, T0 + 20),
        )
    assert [r["id"] for r in schedules(owned)] == ["aut_ok"]


def test_a_synthetic_message_with_bad_json_does_not_hide_the_fires(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    fire(owned, S, "aut_c", 1, T0 + 1000)
    owned.db.execute(
        "insert into session_message values ('msg_bad', ?, 'synthetic', 99, ?, ?, '{not json')",
        (S, T0 + 2000, T0 + 2000),
    )
    [row] = schedules(owned)
    assert [f["turnId"] for f in row["fires"]] == ["msg_aut_c_1"]


def test_a_stored_fire_is_a_scheduled_hage_turn_that_the_fire_links_to(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    owned.turn(S, 1, "hello", "hi")
    fire(owned, S, "aut_c", 1, T0 + 100_000)
    owned.message(S, "a2", "assistant", {"content": []}, T0 + 101_000)
    owned.part(S, "a2", 0, "text", {"text": "pong"}, T0 + 102_000)
    owned.message(S, "i2", "idle", {"outcome": "succeeded"}, T0 + 103_000)
    adapter = adapter_of(owned)
    scan = TurnScan(adapter.steers_by_position)
    scan.feed(read(adapter, S).updates)
    stored = sorted(scan.changed.values(), key=lambda t: t["start_offset"])
    assert [(t["source"], t["record_id"]) for t in stored] == [
        ("human", None),
        ("scheduled", "msg_aut_c_1"),
    ]
    [row] = view(schedules(owned), alive=True, now=T0 / 1000 + 200, turns=public_turns(S, stored))
    [linked] = row["fires"]
    assert linked["hageTurnId"] == public_turns(S, stored)[1]["id"]


def test_the_fires_are_the_automation_messages_of_the_session(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    automation(owned, "aut_d", {"type": "cron", "cron": "0 * * * *"}, prompt_action())
    fire(owned, S, "aut_c", 1, T0 + 1000)
    fire(owned, S, "aut_c", 2, T0 + 2000)
    fire(owned, S, "aut_d", 1, T0 + 3000)
    owned.message(S, "u1", "user", {"text": "hello"}, T0 + 4000)
    found = by_id(schedules(owned))
    assert found["aut_c"]["fires"] == [
        {"at": (T0 + 1000) / 1000, "turnId": "msg_aut_c_1"},
        {"at": (T0 + 2000) / 1000, "turnId": "msg_aut_c_2"},
    ]
    assert found["aut_d"]["fires"] == [{"at": (T0 + 3000) / 1000, "turnId": "msg_aut_d_1"}]


def test_a_synthetic_message_of_another_source_is_not_a_fire(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    meta = {"source": "subagent", "automation": {"id": "aut_c", "run": 1}}
    owned.message(S, "msg_other", "synthetic", {"metadata": meta, "text": "x"}, T0 + 1000)
    [row] = schedules(owned)
    assert row["fires"] == []


def test_a_fire_message_in_another_session_is_not_this_sessions_fire(owned):
    owned.session(OTHER)
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    fire(owned, S, "aut_c", 1, T0 + 1000)
    fire(owned, OTHER, "aut_c", 2, T0 + 2000)
    [row] = schedules(owned)
    assert [f["turnId"] for f in row["fires"]] == ["msg_aut_c_1"]


@pytest.mark.parametrize("automation_meta", ["aut_c", 5, ["aut_c"], {"id": 7}, {"name": "x"}])
def test_a_message_whose_automation_metadata_has_no_text_id_is_not_a_fire(owned, automation_meta):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    meta = {"source": "automation", "automation": automation_meta}
    owned.message(S, "msg_odd", "synthetic", {"metadata": meta, "text": "x"}, T0 + 1000)
    [row] = schedules(owned)
    assert row["fires"] == []


def test_only_the_newest_fifty_fires_are_kept(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    for run in range(1, 61):
        fire(owned, S, "aut_c", run, T0 + run * 1000)
    [row] = schedules(owned)
    assert len(row["fires"]) == 50
    assert row["fires"][0]["turnId"] == "msg_aut_c_11"
    assert row["fires"][-1]["turnId"] == "msg_aut_c_60"


def test_a_busy_automation_does_not_push_out_the_fires_of_another(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    automation(owned, "aut_d", {"type": "cron", "cron": "0 9 * * *"}, prompt_action())
    fire(owned, S, "aut_d", 1, T0)
    for run in range(1, 61):
        fire(owned, S, "aut_c", run, T0 + run * 1000)
    rows = {r["id"]: r for r in schedules(owned)}
    assert rows["aut_d"]["fires"] == [{"at": T0 / 1000, "turnId": "msg_aut_d_1"}]
    assert len(rows["aut_c"]["fires"]) == 50


def test_a_shell_fire_has_no_message_so_last_run_at_is_the_one_fire(owned):
    automation(
        owned,
        "aut_s",
        {"type": "every", "every": "1 minute"},
        {"type": "shell", "command": "echo x"},
        last_run=T0 + 5000,
    )
    [row] = schedules(owned)
    assert row["fires"] == [{"at": (T0 + 5000) / 1000, "turnId": None}]


def test_a_message_fire_wins_over_the_last_run_fallback(owned):
    automation(
        owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action(), last_run=T0 + 1000
    )
    fire(owned, S, "aut_c", 1, T0 + 1000)
    [row] = schedules(owned)
    assert row["fires"] == [{"at": (T0 + 1000) / 1000, "turnId": "msg_aut_c_1"}]


def test_a_deleted_automation_is_gone_and_its_old_fires_do_not_show(owned):
    automation(owned, "aut_c", {"type": "cron", "cron": "* * * * *"}, prompt_action())
    fire(owned, S, "aut_c", 1, T0 + 1000)
    owned.db.execute("delete from automation where id = 'aut_c'")
    assert schedules(owned) == []


def test_an_automation_of_another_session_is_not_listed(owned):
    owned.session(OTHER)
    automation(
        owned, "aut_o", {"type": "cron", "cron": "* * * * *"}, prompt_action(), session=OTHER
    )
    automation(owned, "aut_n", {"type": "cron", "cron": "* * * * *"}, prompt_action(), session=None)
    assert schedules(owned) == []
    assert [r["id"] for r in schedules(owned, OTHER)] == ["aut_o"]


def test_a_store_without_the_automation_table_has_no_schedules(db):
    db.session(S)
    assert schedules(db) == []


def test_a_store_that_is_not_there_gives_none(db):
    assert adapter_of(db).schedules(None, None) is None


def test_the_cancel_prompt_asks_for_the_execute_tool_with_the_delete_code(db):
    prompt = adapter_of(db).cancel_schedule_prompt({"id": "aut_x", "source": "opencode-automation"})
    assert prompt == (
        'Call the execute tool once with the code `return await tools.automation.delete({id: "aut_x"})`,'
        " then reply OK."
    )


def test_an_id_with_quotes_is_escaped_inside_the_cancel_code(db):
    prompt = adapter_of(db).cancel_schedule_prompt(
        {"id": 'a"}); throw 1; ({x: "', "source": "opencode-automation"}
    )
    assert 'delete({id: "a\\"}); throw 1; ({x: \\""})' in prompt


def test_a_row_of_another_source_has_no_cancel_prompt(db):
    assert adapter_of(db).cancel_schedule_prompt({"id": "t1", "source": "session-cron"}) is None


NOW = 1_798_130_000.0


def read_row(**more: Any) -> dict[str, Any]:
    return {
        "id": "aut_c",
        "source": "opencode-automation",
        "cron": "* * * * *",
        "recurring": True,
        "createdAt": NOW - 60,
        "nextFireAt": NOW + 30,
        "expiresAt": None,
        "endState": None,
        "endedAt": None,
        "fires": [],
        **more,
    }


def test_an_automation_of_a_session_that_is_not_alive_is_asleep_and_says_it_fires_in_opencode():
    [row] = view([read_row()], alive=False, now=NOW)
    assert row["state"] == "asleep"
    assert row["resumeNote"] == "Fires in any opencode that uses its store."


def test_an_automation_of_a_live_session_is_active():
    [row] = view([read_row()], alive=True, now=NOW)
    assert row["state"] == "active"


def test_an_automation_expires_at_its_own_time_not_after_a_week():
    [soon] = view([read_row(expiresAt=NOW - 1)], alive=True, now=NOW)
    assert (soon["state"], soon["expiresAt"]) == ("ended", NOW - 1)
    [later] = view([read_row(createdAt=NOW - 30 * 86400)], alive=True, now=NOW)
    assert later["state"] == "active"


def test_an_automation_made_before_the_process_started_is_not_ended_by_it():
    [row] = view([read_row()], alive=True, now=NOW, process_started=NOW - 10)
    assert row["state"] == "active"


def test_a_paused_automation_is_paused_with_no_next_fire():
    [row] = view([read_row(paused=True)], alive=True, now=NOW)
    assert (row["state"], row["nextFireAt"]) == ("paused", None)


def test_a_paused_automation_can_be_cancelled_only_in_a_live_session():
    [live] = view([read_row(paused=True, cancellable=True)], alive=True, now=NOW)
    [dormant] = view([read_row(paused=True, cancellable=True)], alive=False, now=NOW)
    assert (live["state"], live["cancellable"]) == ("paused", True)
    assert (dormant["state"], dormant["cancellable"]) == ("paused", False)


def test_an_ended_automation_is_ended_even_when_its_row_says_paused():
    [row] = view([read_row(paused=True, endState="done")], alive=True, now=NOW)
    assert row["state"] == "ended"


def test_a_cron_with_a_zone_fires_in_that_zone_when_the_agent_gives_no_next_fire():
    row = read_row(cron="0 9 * * *", nextFireAt=None, tz="Asia/Taipei")
    [taipei] = view([row], alive=True, now=NOW)
    [utc] = view([{**row, "tz": "UTC"}], alive=True, now=NOW)
    assert taipei["nextFireAt"] != utc["nextFireAt"]
    assert taipei["nextFireAt"] % 86400 == (9 - 8) * 3600
    assert utc["nextFireAt"] % 86400 == 9 * 3600


def test_a_cron_with_a_bad_zone_falls_back_to_the_local_zone():
    [bad] = view([read_row(cron="0 9 * * *", nextFireAt=None, tz="Not/AZone")], alive=True, now=NOW)
    [local] = view(
        [read_row(cron="0 9 * * *", nextFireAt=None, tz=local_zone())], alive=True, now=NOW
    )
    assert bad["nextFireAt"] == local["nextFireAt"] is not None


def test_an_every_with_a_past_next_fire_gets_the_first_period_step_after_now():
    [row] = view(
        [read_row(cron=None, every="1 minute", periodSeconds=60.0, nextFireAt=NOW - 150)],
        alive=True,
        now=NOW,
    )
    assert (row["nextFireAt"], row["nextFireApprox"]) == (NOW - 150 + 3 * 60, True)


def test_an_every_with_a_live_next_fire_keeps_it():
    [row] = view(
        [read_row(cron=None, every="1 minute", periodSeconds=60.0, nextFireAt=NOW + 5)],
        alive=True,
        now=NOW,
    )
    assert (row["nextFireAt"], row["nextFireApprox"]) == (NOW + 5, False)


def test_an_every_with_no_period_and_no_next_fire_has_none():
    [row] = view([read_row(cron=None, periodSeconds=None, nextFireAt=NOW - 5)], alive=True, now=NOW)
    assert row["nextFireAt"] is None
