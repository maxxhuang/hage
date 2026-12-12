"""Loose-end detection at a turn end (#495, decided in #255, #258, #261): the regex and Jev
gate a model call that lists typed items, applies promotion rules and writes a draft. No real
model or Jev: fakes answer."""

from __future__ import annotations

import json

import pytest

from hage.extension_api import ModelUnavailable
from hage.extensions.assistant.detect import DEFAULT_RULE, Checks, JevAnswer, detect

# Recorded final texts (endings of real turns, names changed).
DONE = (
    "Changed `retry.py` to back off with jitter and added three tests.\n\n"
    "All 214 tests pass. The fix is in commit 4be1c0a on `fix/retry-jitter`."
)
GATE = (
    "The migration is ready on `feat/ledger-v2` and the tests pass.\n\n"
    "I did not push. Say the word and I will push and open the PR."
)
OFFER = (
    "Added the CSV export and a test for empty reports.\n\n"
    "Do you want me to also add an XLSX export?"
)
LANDING_OFFER = (
    "The docs fix is committed on `docs/typo` (1 file).\n\nWant me to push it and open a PR?"
)
ACTION = "The new hook is installed. You need to restart the daemon so it loads the new hook."
QUIET = "Updated the parser. It now keeps blank lines inside code blocks."


class Model:
    """A fake loose-end model: one JSON reply, or an exception."""

    def __init__(self, reply=None, fail: bool = False) -> None:
        self.reply = reply
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if self.fail:
            raise ModelUnavailable("no login")
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def jev(leaves: float, kind: str | None = None):
    asked: list[str] = []

    def ask(text: str) -> JevAnswer:
        asked.append(text)
        return JevAnswer(leaves, kind)

    ask.asked = asked
    return ask


def run(text, ended="completed", *, model=None, jev_=None, rules=(DEFAULT_RULE,)):
    return detect(text, ended, list(rules), Checks(jev=jev_, model=model))


def kinds(found) -> list[str]:
    return [i["kind"] for i in found.items]


def test_a_done_turn_leaves_nothing_and_the_model_is_not_asked():
    model = Model({"leaves": True, "items": [{"kind": "offer", "words": "x"}]})
    assert run(DONE, model=model, jev_=jev(0.05)) is None
    assert model.calls == []


def test_a_gate_is_an_approval_with_a_draft_from_the_one_model_call():
    model = Model(
        {
            "leaves": True,
            "items": [{"kind": "approval", "words": "Say the word and I will push", "rule": 0}],
            "reply": "Yes, push it and open the PR.",
        }
    )
    found = run(GATE, model=model, jev_=jev(0.9, "approval"))
    assert len(model.calls) == 1
    assert kinds(found) == ["approval"]
    assert found.items[0]["quote"] == "Say the word and I will push"
    assert found.draft == "Yes, push it and open the PR."
    assert found.found == "regex+jev+model"
    assert found.rule is None
    assert found.reason


def test_the_model_reads_the_final_text_and_the_numbered_rules_that_are_on():
    model = Model({"leaves": False, "items": [], "reply": ""})
    run(OFFER, model=model, jev_=jev(0.8), rules=[DEFAULT_RULE, "A cleanup offer is an action."])
    system, user = model.calls[0]
    assert user == OFFER
    assert f"1. {DEFAULT_RULE}" in system
    assert "2. A cleanup offer is an action." in system


def test_a_promoted_offer_records_its_rule_and_gets_a_draft():
    model = Model(
        {
            "leaves": True,
            "items": [
                {"kind": "approval", "words": "Want me to push it and open a PR?", "rule": 1}
            ],
            "reply": "Yes, push it and open the PR.",
        }
    )
    found = run(LANDING_OFFER, model=model, jev_=jev(0.7, "offer"))
    assert kinds(found) == ["approval"]
    assert found.rule == DEFAULT_RULE
    assert found.items[0]["rule"] == DEFAULT_RULE
    assert found.draft == "Yes, push it and open the PR."


def test_a_plain_offer_gets_no_draft_even_when_the_model_writes_one():
    model = Model(
        {
            "leaves": True,
            "items": [{"kind": "offer", "words": "Do you want me to also add an XLSX export?"}],
            "reply": "Yes, add it.",
        }
    )
    found = run(OFFER, model=model, jev_=jev(0.6), rules=[])
    assert kinds(found) == ["offer"]
    assert found.draft is None
    assert '"rule"' not in model.calls[0][0]
    assert "Promotion rules" not in model.calls[0][0]


def test_the_regex_wins_when_the_model_says_no():
    model = Model({"leaves": False, "items": [], "reply": ""})
    found = run(GATE, model=model, jev_=jev(0.1))
    assert found is not None
    assert found.found == "regex"
    assert found.draft is None
    assert found.items[0]["quote"].startswith("I did not push")


def test_jev_alone_opens_the_gate_and_the_model_decides():
    model = Model({"leaves": False, "items": [], "reply": ""})
    assert run(QUIET, model=model, jev_=jev(0.4)) is None
    assert len(model.calls) == 1


def test_without_a_jev_key_the_model_reads_every_turn():
    model = Model({"leaves": True, "items": [{"kind": "action", "words": "restart the daemon"}]})
    found = run(QUIET, model=model, jev_=None)
    assert kinds(found) == ["action"]
    assert found.found == "model"


def test_with_the_model_off_jev_decides_with_its_kind_and_nothing_is_promoted():
    found = run(LANDING_OFFER, model=None, jev_=jev(0.7, "offer"))
    assert kinds(found) == ["offer"]
    assert (found.rule, found.draft) == (None, None)
    assert "jev" in found.found


def test_with_the_model_off_and_no_key_the_regex_alone_decides():
    assert kinds(run(GATE, model=None, jev_=None)) == ["decision"]
    assert kinds(run(OFFER, model=None, jev_=None)) == ["offer"]
    assert kinds(run(ACTION, model=None, jev_=None)) == ["action"]
    assert run(QUIET, model=None, jev_=None) is None


def test_a_failed_model_call_is_the_model_off():
    found = run(GATE, model=Model(fail=True), jev_=jev(0.9, "approval"))
    assert kinds(found) == ["approval"]
    assert (found.rule, found.draft) == (None, None)
    assert "model" not in found.found


def test_an_unreadable_reply_is_the_model_off():
    found = run(GATE, model=Model("I think the agent wants a push."), jev_=None)
    assert found.found == "regex"


@pytest.mark.parametrize("ended", ["error", "interrupted"])
def test_errors_and_interrupts_come_from_the_turn_end(ended):
    model = Model({"leaves": False, "items": []})
    found = run("Something broke", ended, model=model, jev_=jev(0.0))
    assert kinds(found) == [ended]
    assert found.found == "ended"
    assert model.calls == []


def test_a_turn_with_no_final_text_leaves_nothing():
    assert run(None, model=Model({"leaves": True}), jev_=jev(1.0)) is None
    assert run("   ", model=None, jev_=None) is None


def test_items_keep_the_most_blocking_first_and_unknown_kinds_drop():
    model = Model(
        {
            "leaves": True,
            "items": [
                {"kind": "offer", "words": "I can also add docs"},
                {"kind": "decision", "words": "Which region: eu or us?"},
                {"kind": "wish", "words": "?"},
            ],
            "reply": "eu.",
        }
    )
    found = run("Which region: eu or us? I can also add docs.", model=model, jev_=jev(0.9))
    assert kinds(found) == ["decision", "offer"]
    assert found.draft == "eu."


# The end of a turn that quotes another session's offer and asks nothing itself (#526).
QUOTED_BLOCK = (
    "I read the other session. It ended with this:\n\n"
    "> Edit #523 if you want something else: do you want me to split it in two?\n\n"
    "So #523 is filed and the other session waits on nothing from us. Nothing else is open."
)
QUOTED_INLINE = (
    "The other session filed #523 and closed with "
    '"Edit #523 if you want something else. Do you want me to split it in two?"\n\n'
    "I left #523 as it is."
)


@pytest.mark.parametrize("text", [QUOTED_BLOCK, QUOTED_INLINE])
def test_a_quoted_offer_alone_makes_no_item(text):
    assert run(text, model=None, jev_=None) is None


OWN_AND_QUOTED = (
    "The other session ended with this:\n\n"
    "> Edit #523 if you want something else: do you want me to split it in two?\n\n"
    "I left #523 as it is. Want me to add the missing test to #524?"
)


def test_an_own_offer_next_to_a_quoted_one_makes_one_item_with_the_own_words():
    found = run(OWN_AND_QUOTED, model=None, jev_=None)
    assert found.items == [
        {"kind": "offer", "quote": "I left #523 as it is. Want me to add the missing test to #524?"}
    ]


def test_an_own_question_that_quotes_a_name_still_counts():
    text = 'The export works now. Should I name the new flag "--all-sheets" or "--sheets"?'
    model = Model({"leaves": True, "items": [{"kind": "decision", "words": text.split(". ")[1]}]})
    assert kinds(run(text, model=None, jev_=None)) == ["decision"]
    assert kinds(run(text, model=model, jev_=None)) == ["decision"]


def test_the_model_is_told_to_skip_quoted_text_and_an_item_from_a_quote_drops():
    model = Model(
        {
            "leaves": True,
            "items": [
                {"kind": "offer", "words": "do you want me to split it in two?"},
                {"kind": "offer", "words": "Want me to add the missing test to #524?"},
            ],
        }
    )
    found = run(OWN_AND_QUOTED, model=model, jev_=None)
    assert found.items == [{"kind": "offer", "quote": "Want me to add the missing test to #524?"}]
    assert "quote block" in model.calls[0][0]


ROUND = (
    "Round 1 follows.\n\n"
    "❓ **Q1** - **Which agent schedules show in hage**: The research found two groups.\n\n"
    "➡️ Show (a) only. Put (b) in **Not yet specified**.\n\n"
    'Please answer Q1. A "yes" accepts my recommendation.'
)


def test_words_the_model_rewrote_become_the_agents_own_words_they_start_with():
    words = "Q1 Which agent schedules show in hage: show (a) only; (b) goes to Not yet specified"
    model = Model({"leaves": True, "items": [{"kind": "decision", "words": words}]})
    found = run(ROUND, model=model, jev_=jev(0.9))
    assert found.items[0]["quote"] == "**Q1** - **Which agent schedules show in hage**"


def test_words_with_no_run_in_the_text_stay_as_the_model_wrote_them():
    words = "Pick a storage engine for the index"
    model = Model({"leaves": True, "items": [{"kind": "decision", "words": words}]})
    assert run(ROUND, model=model, jev_=jev(0.9)).items[0]["quote"] == words
