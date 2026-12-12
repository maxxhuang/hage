"""Change the model and effort of a session hage drives (#595, decided in #557 and #580).

With no turn running a change applies at once; during a turn hage holds it and applies it
when the turn ends, before the next prompt. `row.config` has the change at once either way.
"""

from __future__ import annotations

import asyncio
import re
import time

import pytest
from conftest import FakeAdapter, FakeAgentSession, call, running_daemon

from hage import web
from hage.adapters.base import OperationUnavailable
from hage.cli import UpdatePrinter, _main
from hage.client import RemoteError
from hage.daemon import Daemon
from hage.extensions.codex.adapter import CodexAdapter
from hage.paths import Paths


async def until(check, what: str) -> None:
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


async def session(paths: Paths, adapter: FakeAdapter, **params) -> tuple[str, FakeAgentSession]:
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", **params})
    return created["sessionId"], adapter.created[-1]


async def row(paths: Paths, sid: str) -> dict:
    listed = await call(paths, "session.list", {"tempCwd": "show"})
    return next(r for r in listed["sessions"] if r["sessionId"] == sid)


async def running(paths: Paths, agent: FakeAgentSession, sid: str) -> asyncio.Future[str]:
    turn = agent.hold_turn()
    sent = await call(paths, "session.prompt", {"sessionId": sid, "text": "one", "wait": False})
    assert sent["sent"] == "started"
    await until(lambda: agent.prompts[-1:] == ["one"], "first prompt sent")
    return turn


def set_config(sid: str, **config) -> dict:
    return {"sessionId": sid, "config": config}


async def test_a_change_with_no_turn_running_applies_at_once(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter)

    reply = await call(paths, "session.setConfig", set_config(sid, model="opus", effort="high"))

    at = reply.pop("configAt")
    assert reply == {
        "sessionId": sid,
        "config": {"effort": "high", "model": "opus"},
        "status": "applied",
        "held": {},
    }
    assert at == (await row(paths, sid))["configAt"]
    assert agent.config == {"model": "opus", "effort": "high"}
    assert list(agent.config) == ["model", "effort"]
    assert (await row(paths, sid))["config"] == {"effort": "high", "model": "opus"}


async def test_a_change_during_a_turn_is_held_and_applied_before_the_next_prompt(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter)
    turn = await running(paths, agent, sid)
    order: list[str] = []
    stated = agent.set_config_option

    async def set_config_option(key: str, value: str) -> None:
        order.append(f"{key}={value}")
        await stated(key, value)

    agent.set_config_option = set_config_option
    prompt = agent.prompt

    async def prompt_logged(text: str) -> str:
        order.append(f"prompt {text}")
        return await prompt(text)

    agent.prompt = prompt_logged

    first = await call(paths, "session.setConfig", set_config(sid, model="sonnet"))
    second = await call(paths, "session.setConfig", set_config(sid, model="opus", effort="low"))

    assert first["status"] == "held"
    assert first["configAt"] <= second.pop("configAt") == (await row(paths, sid))["configAt"]
    assert second == {
        "sessionId": sid,
        "config": {"effort": "low", "model": "opus"},
        "status": "held",
        "held": {"model": "opus", "effort": "low"},
    }
    assert (await row(paths, sid))["config"] == {"effort": "low", "model": "opus"}
    assert agent.config == {}
    shown = await call(paths, "session.config", {"sessionId": sid})
    assert shown["held"] == {"model": "opus", "effort": "low"}
    assert (await row(paths, sid))["heldConfig"] == {"model": "opus", "effort": "low"}

    turn.set_result("end_turn")
    await until(lambda: agent.config == {"model": "opus", "effort": "low"}, "held change applied")
    await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})

    assert order == ["model=opus", "effort=low", "prompt two"]
    assert (await call(paths, "session.config", {"sessionId": sid}))["held"] == {}
    kinds = [
        (e["update"]["status"], e["update"]["held"])
        for e in daemon.journal.read(sid).entries
        if e["update"]["sessionUpdate"] == "config_update"
    ]
    assert kinds == [
        ("held", {"model": "sonnet"}),
        ("held", {"model": "opus", "effort": "low"}),
        ("applied", {}),
    ]


async def test_a_prompt_right_at_turn_end_runs_with_the_held_change(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter)
    turn = await running(paths, agent, sid)
    await call(paths, "session.setConfig", set_config(sid, effort="high"))
    seen: list[dict] = []
    prompt = agent.prompt

    async def prompt_seeing(text: str) -> str:
        seen.append(dict(agent.config))
        return await prompt(text)

    agent.prompt = prompt_seeing
    turn.set_result("end_turn")
    await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})

    assert seen == [{"effort": "high"}]


async def test_a_held_change_survives_a_stop(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter, config={"model": "sonnet"})
        turn = await running(paths, agent, sid)
        await call(paths, "session.setConfig", set_config(sid, model="opus"))
        await call(paths, "session.stop", {"sessionId": sid})
        turn.set_result("cancelled")
    async with running_daemon(paths, adapter):
        await call(paths, "session.resume", {"sessionId": sid})
    assert adapter.resumed[-1].config == {"model": "opus"}


async def test_a_session_that_is_not_live_takes_the_change_at_its_next_resume(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid, _ = await session(paths, adapter)
        await call(paths, "session.stop", {"sessionId": sid})
        reply = await call(paths, "session.setConfig", set_config(sid, effort="max"))
        await call(paths, "session.resume", {"sessionId": sid})
    assert (reply["status"], reply["config"]) == ("held", {"effort": "max"})
    assert reply["configAt"] > 0
    assert adapter.resumed[-1].config == {"effort": "max"}


CATALOG = {
    "source": "test",
    "models": [
        {"id": "opus", "default": False, "efforts": ["low", "high"], "defaultEffort": "high"},
        {"id": "sonnet", "default": True, "efforts": ["low", "medium"], "defaultEffort": "medium"},
    ],
}


async def test_agent_default_removes_the_key_and_states_the_default_the_catalog_knows(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, agent = await session(paths, adapter, config={"model": "opus", "effort": "low"})

    reply = await call(paths, "session.setConfig", set_config(sid, model=None, effort=None))

    assert reply["config"] == {}
    assert agent.config == {"model": "sonnet", "effort": "medium"}


async def test_agent_default_with_no_catalog_drops_the_key_from_the_session(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "opus", "effort": "low"})

    reply = await call(paths, "session.setConfig", set_config(sid, model=None))

    assert (reply["status"], reply["config"]) == ("applied", {"effort": "low"})
    assert agent.config == {"effort": "low"}


async def test_a_pane_session_is_refused(daemon: Daemon, paths: Paths) -> None:
    daemon.store.create_session(
        session_id="s_pane",
        agent_type="fake",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=1.0,
        runs_in="pane",
    )

    with pytest.raises(RemoteError, match="Runs in a pane: change it there with /model"):
        await call(paths, "session.setConfig", set_config("s_pane", model="opus"))


async def test_only_model_and_effort_change(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, _ = await session(paths, adapter)
    with pytest.raises(RemoteError, match="changes only model and effort, not thinking"):
        await call(paths, "session.setConfig", set_config(sid, thinking="high"))


async def test_a_refused_change_is_not_stored(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter)

    async def refuse(key: str, value: str) -> None:
        raise RuntimeError(f"no model {value}")

    agent.set_config_option = refuse
    with pytest.raises(RemoteError, match="no model nope"):
        await call(paths, "session.setConfig", set_config(sid, model="nope"))
    assert (await row(paths, sid))["config"] == {}


async def test_a_held_change_refused_at_turn_end_is_not_stored(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "opus", "effort": "low"})
    turn = await running(paths, agent, sid)

    async def refuse(key: str, value: str | None) -> None:
        raise RuntimeError(f"no model {value}")

    agent.set_config_option = refuse
    await call(paths, "session.setConfig", set_config(sid, model="nope", effort="high"))
    await call(paths, "session.setConfig", set_config(sid, model="nope2"))
    assert (await row(paths, sid))["config"] == {"effort": "high", "model": "nope2"}

    turn.set_result("end_turn")
    await until(
        lambda: any(
            e["update"].get("status") == "failed" for e in daemon.journal.read(sid).entries
        ),
        "held change refused",
    )
    assert (await row(paths, sid))["config"] == {"effort": "low", "model": "opus"}


async def test_the_web_page_may_change_and_read_a_live_config() -> None:
    assert {"session.setConfig", "session.config"} <= web.FORWARDED


async def hage(paths: Paths, *argv: str) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def test_hage_config_changes_and_prints_a_session_config(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    sid, agent = await session(paths, adapter)

    assert await hage(paths, "config", sid, "--model", "opus", "--set", "effort=high") == 0
    turn = await running(paths, agent, sid)
    assert await hage(paths, "config", sid, "--unset", "effort") == 0
    assert await hage(paths, "config", sid) == 0
    turn.set_result("end_turn")

    assert capsys.readouterr().out.splitlines() == [
        f"{sid}: effort=high model=opus (applied)",
        f"{sid}: model=opus (held: applies when the running turn ends)",
        f"{sid}",
        "  stated: model=opus",
        "  reported: nothing yet",
        "  held for the end of the running turn: effort=agent default",
    ]
    assert agent.config == {"model": "opus", "effort": "high"}


def test_hage_watch_says_a_config_change() -> None:
    out: list[str] = []
    printer = UpdatePrinter(out.append, color=False)
    update = {"sessionUpdate": "config_update", "config": {"model": "opus"}, "held": {}}
    printer({"update": {**update, "status": "held"}})
    printer({"update": {**update, "status": "failed", "error": "no model opus"}})
    assert "".join(out).splitlines() == [
        "[config] model=opus (held: applies when the running turn ends)",
        "[config] model=opus (not applied: no model opus)",
    ]


class Refusing(FakeAdapter):
    """An agent that knows no model "nope"."""

    async def resume_session(self, **kwargs):
        if (kwargs.get("config") or {}).get("model") == "nope":
            raise OperationUnavailable("agent refused config model='nope': unknown model")
        return await super().resume_session(**kwargs)


async def test_a_model_the_agent_refuses_shows_the_agents_error_at_resume(paths: Paths) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter) as d:
        d.store.save_model_catalog("fake", CATALOG, 1.0)
        sid, _ = await session(paths, adapter)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.setConfig", set_config(sid, model="nope"))
        with pytest.raises(RemoteError, match="agent refused config model='nope'"):
            await call(paths, "session.resume", {"sessionId": sid})


async def test_a_resume_states_the_model_and_effort_it_is_given(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})

    reply = await call(
        paths, "session.resume", {"sessionId": sid, "model": "opus", "effort": "high"}
    )

    assert reply["config"] == {"model": "opus", "effort": "high"}
    assert adapter.resumed[-1].config == {"model": "opus", "effort": "high"}
    assert (await row(paths, sid))["config"] == {"model": "opus", "effort": "high"}


async def test_a_resume_warns_about_a_model_the_catalog_does_not_list_and_sends_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})

    reply = await call(paths, "session.resume", {"sessionId": sid, "model": "nope"})

    assert reply["warning"] == "fake has no model 'nope' in its catalog; sent as typed"
    assert adapter.resumed[-1].config == {"model": "nope"}
    assert (await row(paths, sid))["config"] == {"model": "nope"}


async def test_a_resume_warns_about_an_effort_the_model_does_not_offer_and_sends_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})

    reply = await call(
        paths, "session.resume", {"sessionId": sid, "model": "opus", "effort": "medium"}
    )

    assert reply["warning"] == (
        "fake's model 'opus' offers no effort 'medium' in its catalog; "
        "its efforts are low, high; sent as typed"
    )
    assert adapter.resumed[-1].config == {"model": "opus", "effort": "medium"}
    assert (await row(paths, sid))["config"] == {"model": "opus", "effort": "medium"}


async def test_a_resume_with_no_catalog_or_a_listed_choice_gives_no_warning(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})
    no_catalog = await call(paths, "session.resume", {"sessionId": sid, "model": "nope"})
    assert no_catalog.get("warning") is None

    daemon.store.save_model_catalog("fake", {"source": "test", "models": []}, 2.0)
    await call(paths, "session.stop", {"sessionId": sid})
    empty = await call(paths, "session.resume", {"sessionId": sid, "model": "nope"})
    assert empty.get("warning") is None

    daemon.store.save_model_catalog("fake", CATALOG, 3.0)
    await call(paths, "session.stop", {"sessionId": sid})
    listed = await call(
        paths, "session.resume", {"sessionId": sid, "model": "opus", "effort": "low"}
    )
    assert listed.get("warning") is None


async def test_hage_resume_prints_the_warning_on_stderr_and_resumes(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})
    capsys.readouterr()

    assert await hage(paths, "resume", sid, "--model", "nope") == 0

    captured = capsys.readouterr()
    assert (
        "warning: fake has no model 'nope' in its catalog; sent as typed"
        in captured.err.splitlines()
    )
    assert adapter.resumed[-1].config == {"model": "nope"}


class RefusingAtResume(FakeAdapter):
    """An ACP-style agent: it refuses "nope" while it takes the config at resume."""

    async def resume_session(self, **kwargs):
        if (kwargs.get("config") or {}).get("model") == "nope":
            raise OperationUnavailable("agent refused config model='nope': unknown model")
        return await super().resume_session(**kwargs)


async def test_a_model_refused_at_resume_is_not_kept_and_is_journaled(paths: Paths) -> None:
    adapter = RefusingAtResume()
    async with running_daemon(paths, adapter) as d:
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})

        with pytest.raises(RemoteError, match="agent refused config model='nope'"):
            await call(paths, "session.resume", {"sessionId": sid, "model": "nope"})

        assert (await row(paths, sid))["config"] == {"model": "sonnet"}
        failed = [
            e["update"]
            for e in d.journal.read(sid).entries
            if e["update"].get("sessionUpdate") == "config_update"
            and e["update"].get("status") == "failed"
        ]
        assert [f["error"] for f in failed] == ["agent refused config model='nope': unknown model"]


class AtNextPrompt(FakeAdapter):
    """A codex-style agent: it takes a model and effort at its next prompt, and refuses them
    by codex's rule (#720)."""

    config_at_next_prompt = True

    def config_refusal(self, error: str, code: str | None = None) -> bool:
        return CodexAdapter().config_refusal(error, code)


class RefusingAtPrompt(AtNextPrompt):
    """It refuses "nope" at its next prompt, as codex does for a model it does not have."""

    async def create_session(self, **kwargs):
        return refuse_nope_at_prompt(await super().create_session(**kwargs))

    async def resume_session(self, **kwargs):
        return refuse_nope_at_prompt(await super().resume_session(**kwargs))


def refuse_nope_at_prompt(session: FakeAgentSession) -> FakeAgentSession:
    prompt = session.prompt

    async def refusing(text: str) -> str:
        if session.config.get("model") == "nope":
            raise OperationUnavailable(
                "agent refused config model='nope': unknown model", code="modelNotFound"
            )
        return await prompt(text)

    session.prompt = refusing
    return session


async def test_a_model_held_at_resume_runs_at_the_next_prompt_and_is_kept(paths: Paths) -> None:
    adapter = RefusingAtPrompt()
    async with running_daemon(paths, adapter) as d:
        d.store.save_model_catalog("fake", CATALOG, 1.0)
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})

        await call(paths, "session.resume", {"sessionId": sid, "model": "opus"})
        assert adapter.resumed[-1].config == {"model": "sonnet"}
        assert (await row(paths, sid))["heldConfig"] == {"model": "opus"}

        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})

        assert adapter.resumed[-1].config == {"model": "opus"}
        assert (await row(paths, sid))["config"] == {"model": "opus"}
        assert (await row(paths, sid))["heldConfig"] == {}


async def test_a_model_held_at_resume_that_the_next_prompt_refuses_is_put_back(
    paths: Paths,
) -> None:
    adapter = RefusingAtPrompt()
    async with running_daemon(paths, adapter) as d:
        d.store.save_model_catalog("fake", CATALOG, 1.0)
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})
        reply = await call(paths, "session.resume", {"sessionId": sid, "model": "nope"})
        assert reply["warning"] == "fake has no model 'nope' in its catalog; sent as typed"
        agent = adapter.resumed[-1]

        await call(paths, "session.prompt", {"sessionId": sid, "text": "one", "wait": False})
        await until(
            lambda: any(e["update"].get("status") == "failed" for e in d.journal.read(sid).entries),
            "held model refused at the prompt",
        )
        assert (await row(paths, sid))["config"] == {"model": "sonnet"}
        assert (await row(paths, sid))["heldConfig"] == {}
        assert agent.config == {"model": "sonnet"}

        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        assert agent.prompts == ["two"]
        assert agent.config == {"model": "sonnet"}


class FailingAtPrompt(AtNextPrompt):
    """Its prompts fail with `errors`, in order, and then run."""

    def __init__(self, *errors: OperationUnavailable) -> None:
        super().__init__()
        self.errors = list(errors)

    async def create_session(self, **kwargs):
        return self.fail_prompts(await super().create_session(**kwargs))

    async def resume_session(self, **kwargs):
        return self.fail_prompts(await super().resume_session(**kwargs))

    def fail_prompts(self, session: FakeAgentSession) -> FakeAgentSession:
        prompt = session.prompt

        async def failing(text: str) -> str:
            if self.errors:
                raise self.errors.pop(0)
            return await prompt(text)

        session.prompt = failing
        return session


async def test_a_network_failure_at_the_next_prompt_keeps_the_held_model(paths: Paths) -> None:
    adapter = FailingAtPrompt(OperationUnavailable("unexpected status 503 Service Unavailable"))
    async with running_daemon(paths, adapter) as d:
        d.store.save_model_catalog("fake", CATALOG, 1.0)
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.resume", {"sessionId": sid, "model": "opus"})

        with pytest.raises(RemoteError, match="503"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        assert (await row(paths, sid))["config"] == {"model": "opus"}

        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        assert adapter.resumed[-1].config == {"model": "opus"}
        assert (await row(paths, sid))["config"] == {"model": "opus"}


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("You've hit your usage limit for gpt-6.1-sol.", "usageLimitExceeded"),
        ("Selected model is at capacity. Please try a different model.", "serverOverloaded"),
        ("Input exceeds the model's context window.", "badRequest"),
    ],
)
async def test_a_real_failure_at_the_first_prompt_keeps_the_held_model_and_effort(
    paths: Paths, text: str, code: str
) -> None:
    adapter = FailingAtPrompt(OperationUnavailable(text, code=code))
    async with running_daemon(paths, adapter):
        sid, _ = await session(paths, adapter)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.resume", {"sessionId": sid, "model": "opus", "effort": "high"})

        with pytest.raises(RemoteError, match=re.escape(text)):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        assert (await row(paths, sid))["config"] == {"model": "opus", "effort": "high"}


async def test_a_model_refusal_after_a_network_failure_puts_the_old_model_back(
    paths: Paths,
) -> None:
    adapter = FailingAtPrompt(
        OperationUnavailable("connection reset by peer"),
        OperationUnavailable("agent refused config model='opus': unknown model", "modelNotFound"),
    )
    async with running_daemon(paths, adapter) as d:
        d.store.save_model_catalog("fake", CATALOG, 1.0)
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.resume", {"sessionId": sid, "model": "opus"})

        with pytest.raises(RemoteError, match="connection reset"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        with pytest.raises(RemoteError, match="unknown model"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        assert (await row(paths, sid))["config"] == {"model": "sonnet"}
        assert adapter.resumed[-1].config == {"model": "sonnet"}

        await call(paths, "session.prompt", {"sessionId": sid, "text": "three"})
        assert adapter.resumed[-1].prompts == ["three"]
        assert (await row(paths, sid))["config"] == {"model": "sonnet"}


async def test_a_failed_prompt_reports_the_agents_error_when_its_adapter_cannot_be_read(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = FailingAtPrompt(OperationUnavailable("connection reset by peer"))
    async with running_daemon(paths, adapter) as d:
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.resume", {"sessionId": sid, "model": "opus"})

        readable = d._adapter_of

        def unreadable_once_the_prompt_failed(agent_type):
            if not adapter.errors:
                raise RuntimeError("no adapter for the agent")
            return readable(agent_type)

        monkeypatch.setattr(d, "_adapter_of", unreadable_once_the_prompt_failed)
        with pytest.raises(RemoteError, match="connection reset by peer"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})


async def test_a_later_change_is_not_put_back_by_a_refusal_of_the_resume_hold(paths: Paths) -> None:
    adapter = FailingAtPrompt(
        OperationUnavailable("connection reset by peer"),
        OperationUnavailable(
            "agent refused config model='gpt-new': unknown model", "modelNotFound"
        ),
    )
    async with running_daemon(paths, adapter) as d:
        d.store.save_model_catalog("fake", CATALOG, 1.0)
        sid, _ = await session(paths, adapter, config={"model": "sonnet"})
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.resume", {"sessionId": sid, "model": "opus"})
        with pytest.raises(RemoteError, match="connection reset"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})

        await call(paths, "session.setConfig", set_config(sid, model="gpt-new"))
        with pytest.raises(RemoteError, match="unknown model"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})

        assert (await row(paths, sid))["config"] == {"model": "gpt-new"}


async def test_a_resume_without_a_choice_states_the_model_it_last_reported(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    daemon.store.set_reported(sid, "sonnet", "low", 2.0)
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid})

    assert adapter.resumed[-1].config == {"model": "sonnet", "effort": "low"}
    assert (await row(paths, sid))["config"] == {}


async def test_a_resume_without_a_choice_keeps_the_stored_config(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter, config={"model": "opus", "effort": "high"})
    daemon.store.set_reported(sid, "sonnet", "low", 2.0)
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid})

    assert adapter.resumed[-1].config == {"model": "opus", "effort": "high"}


async def test_a_new_model_drops_a_stored_effort_it_does_not_offer(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter, config={"model": "opus", "effort": "high"})
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid, "model": "sonnet"})

    assert adapter.resumed[-1].config == {"model": "sonnet"}
    assert (await row(paths, sid))["config"] == {"model": "sonnet"}


async def test_a_resume_with_a_model_of_a_live_session_is_refused(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)

    with pytest.raises(RemoteError, match="is live"):
        await call(paths, "session.resume", {"sessionId": sid, "model": "opus"})


async def test_hage_resume_takes_a_model_and_an_effort(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})

    assert await hage(paths, "resume", sid, "--model", "opus", "--effort", "high") == 0

    assert adapter.resumed[-1].config == {"model": "opus", "effort": "high"}


async def test_hage_resume_interrupted_takes_no_model(paths: Paths) -> None:
    with pytest.raises(SystemExit, match="--model and --effort name one session"):
        await hage(paths, "resume", "--interrupted", "--model", "opus")


async def test_a_resume_with_no_catalog_states_the_model_and_the_agent_decides(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid, "model": "anything", "effort": "x"})

    assert adapter.resumed[-1].config == {"model": "anything", "effort": "x"}


async def test_a_config_set_after_the_last_report_is_the_default_at_resume(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    daemon.store.set_reported(sid, "sonnet", "low", 2.0)
    daemon.store.set_config(sid, {"model": "opus"}, changed_at=time.time())
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid})

    assert adapter.resumed[-1].config == {"model": "opus"}


async def test_a_model_reported_after_the_config_is_the_default_at_resume(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    daemon.store.set_config(sid, {"model": "opus", "effort": "high"}, changed_at=2.0)
    daemon.store.set_reported(sid, "sonnet", "low", time.time())
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid})

    assert adapter.resumed[-1].config == {"model": "sonnet", "effort": "low"}


async def test_a_resume_with_no_catalog_states_the_model_it_last_reported(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, _ = await session(paths, adapter)
    daemon.store.set_reported(sid, "sonnet", "low", time.time())
    await call(paths, "session.stop", {"sessionId": sid})

    await call(paths, "session.resume", {"sessionId": sid})

    assert adapter.resumed[-1].config == {"model": "sonnet", "effort": "low"}


async def test_the_resume_at_start_states_the_model_it_last_reported(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    daemon.store.set_reported(sid, "sonnet", "low", time.time())
    await call(paths, "session.stop", {"sessionId": sid})
    daemon.store.set_interrupted(sid, {"turnCut": False})

    await daemon._resume_interrupted()

    assert adapter.resumed[-1].config == {"model": "sonnet", "effort": "low"}


async def test_a_prompt_that_wakes_a_session_states_the_model_it_last_reported(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    daemon.store.save_model_catalog("fake", CATALOG, 1.0)
    sid, _ = await session(paths, adapter)
    daemon.store.set_reported(sid, "sonnet", "low", time.time())
    await call(paths, "session.stop", {"sessionId": sid})

    woke = await call(paths, "session.prompt", {"sessionId": sid, "text": "hi", "wait": False})

    assert woke["resumed"] is True
    assert adapter.resumed[-1].config == {"model": "sonnet", "effort": "low"}
