"""Acting rules (#501, decided in #262, ADR 0006): what a match of a loose end or a Question ask
gives. Deny wins; every item must match the same act rule; an ask needs exact option labels.
No real model: fakes answer."""

from __future__ import annotations

import json

import pytest

from hage.extension_api import ModelUnavailable
from hage.extensions.assistant.acting import (
    ActingRule,
    ask_questions,
    checked,
    in_scope,
    match_ask,
    match_items,
)
from hage.extensions.assistant.detect import Checks, detect

PUSH = {
    "id": "r_push",
    "kind": "approval",
    "scope": "all",
    "condition": "push to a branch",
    "answer": "Yes, push it.",
    "act": "act",
    "on": True,
}
MAIN = {
    "id": "r_main",
    "kind": "approval",
    "scope": "all",
    "condition": "push to main",
    "answer": "-",
    "act": "never",
    "on": True,
}
PICK = {
    "id": "r_pick",
    "kind": "decision",
    "scope": "all",
    "condition": "which test runner",
    "answer": "Use pytest.",
    "act": "act",
    "on": True,
}
PR = {
    "id": "r_pr",
    "kind": "offer",
    "scope": "all",
    "condition": "open a PR",
    "answer": "Yes, open the PR.",
    "act": "act",
    "on": True,
}

APPROVAL = {"kind": "approval", "quote": "Say the word and I will push."}
DECISION = {"kind": "decision", "quote": "pytest or unittest?"}
PROMOTED = {"kind": "approval", "quote": "Want me to open a PR?", "rule": "landing offers"}
ACTION = {"kind": "action", "quote": "Restart the daemon."}


def test_every_item_matched_by_the_same_act_rule_acts_with_its_answer():
    got = match_items([APPROVAL, ACTION], [PUSH], [[1], []])
    assert got == {"state": "act", "rule": "r_push", "answer": "Yes, push it."}


def test_a_never_rule_wins_and_names_both_rules():
    got = match_items([APPROVAL], [PUSH, MAIN], [[1, 2]])
    assert got == {"state": "blocked", "why": "deny", "rule": "r_push", "never": ["r_main"]}


def test_a_rule_that_matches_part_of_the_items_does_not_act():
    got = match_items([APPROVAL, DECISION], [PUSH, PICK], [[1], [2]])
    assert got == {"state": "partial", "rules": ["r_push", "r_pick"]}


def test_a_late_turn_is_blocked():
    assert match_items([APPROVAL], [PUSH], [[1]], late=True) == {
        "state": "blocked",
        "why": "late",
        "rule": "r_push",
    }


def test_a_rule_matches_only_items_of_its_kind():
    assert match_items([APPROVAL], [PICK], [[1]]) is None
    assert match_items([APPROVAL], [PR], [[1]]) is None
    assert match_items([PROMOTED], [PR], [[1]])["state"] == "act"
    assert match_items([ACTION], [PUSH], [[1]]) is None


def test_scope_is_all_a_task_or_a_session():
    rule = {**PUSH, "scope": "task:k_1"}
    assert in_scope(rule, "s_1", "k_1")
    assert not in_scope(rule, "s_1", None)
    assert in_scope({**PUSH, "scope": "session:s_1"}, "s_1", None)
    assert not in_scope({**PUSH, "scope": "session:s_2"}, "s_1", "k_1")


def test_a_rule_needs_a_known_scope_a_condition_and_an_answer():
    with pytest.raises(ValueError):
        checked(ActingRule(kind="approval", scope="team:x", condition="c", answer="a"))
    with pytest.raises(ValueError):
        checked(ActingRule(kind="approval", condition=" ", answer="a"))
    rule = checked(ActingRule(kind="approval", condition=" push ", answer=" Yes. "))
    assert (rule["condition"], rule["answer"], rule["scope"], rule["id"][:2]) == (
        "push",
        "Yes.",
        "all",
        "r_",
    )


# -- inside the detection call --------------------------------------------------------------

GATE = "The migration is ready and the tests pass.\n\nI did not push. Say the word and I will push."


def model(reply):
    calls = []

    def complete(system, user):
        calls.append(system)
        if reply is None:
            raise ModelUnavailable("no login")
        return json.dumps(reply)

    complete.calls = calls
    return complete


def test_detection_reads_the_acting_rules_and_gives_the_match():
    fake = model(
        {
            "leaves": True,
            "items": [{"kind": "approval", "words": "Say the word and I will push.", "act": [1]}],
            "reply": "Yes.",
        }
    )
    found = detect(GATE, "completed", [], Checks(jev=None, model=fake), acting=[PUSH])
    assert "push to a branch" in fake.calls[0]
    assert found.acting == {"state": "act", "rule": "r_push", "answer": "Yes, push it."}
    assert "act" not in found.items[0]


def test_detection_with_no_acting_rule_has_no_act_field():
    fake = model({"leaves": True, "items": [{"kind": "approval", "words": "push?"}], "reply": ""})
    found = detect(GATE, "completed", [], Checks(jev=None, model=fake))
    assert '"act"' not in fake.calls[0]
    assert found.acting is None


def test_a_failed_model_call_blocks_acting():
    found = detect(GATE, "completed", [], Checks(jev=None, model=model(None)), acting=[PUSH])
    assert found.acting == {"state": "blocked", "why": "model"}


def test_a_late_turn_end_is_blocked_by_detection():
    fake = model({"leaves": True, "items": [{"kind": "approval", "words": "push", "act": [1]}]})
    found = detect(GATE, "completed", [], Checks(jev=None, model=fake), acting=[PUSH], late=True)
    assert found.acting["why"] == "late"


# -- Question asks ---------------------------------------------------------------------------

COLOUR, SIZES = "Which colour?", "Which sizes?"
QUESTION_ASK = {
    "options": [
        {
            "optionId": "answer",
            "kind": "answer",
            "questions": [
                {"question": COLOUR, "choices": ["Blue", "Red"]},
                {"question": SIZES, "choices": ["S", "M", "L"], "multiSelect": True},
            ],
        },
        {"optionId": "decline", "kind": "reject_once"},
    ]
}
PERMISSION_ASK = {"options": [{"optionId": "allow_once", "kind": "allow_once"}]}
BLUE = {**PICK, "id": "r_blue", "answer": "Blue, sizes S and L"}


def test_only_a_question_ask_has_questions():
    assert [q["question"] for q in ask_questions(QUESTION_ASK)] == [COLOUR, SIZES]
    assert ask_questions(PERMISSION_ASK) is None


def test_an_ask_matched_with_exact_labels_acts_with_the_answers():
    questions = ask_questions(QUESTION_ASK)
    got = match_ask(
        questions, [BLUE], [{"rule": 1, "answers": {COLOUR: "Blue", SIZES: ["S", "L"]}}]
    )
    assert got == {"state": "act", "rule": "r_blue", "answers": {COLOUR: "Blue", SIZES: ["S", "L"]}}


def test_no_exact_label_no_act():
    questions = ask_questions(QUESTION_ASK)
    got = match_ask(questions, [BLUE], [{"rule": 1, "answers": {COLOUR: "blue", SIZES: ["S"]}}])
    assert got == {"state": "blocked", "why": "label", "rule": "r_blue"}


def test_a_never_rule_wins_on_an_ask():
    never = {**BLUE, "id": "r_no", "act": "never"}
    answers = {COLOUR: "Blue", SIZES: ["S"]}
    got = match_ask(
        ask_questions(QUESTION_ASK),
        [BLUE, never],
        [{"rule": 1, "answers": answers}, {"rule": 2, "answers": answers}],
    )
    assert got == {"state": "blocked", "why": "deny", "rule": "r_blue", "never": ["r_no"]}


def test_an_offer_rule_never_answers_an_ask():
    got = match_ask(ask_questions(QUESTION_ASK), [PR], [{"rule": 1, "answers": {}}])
    assert got is None
