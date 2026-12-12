"""The recent text's fences take Toad's syntax colours (#604): hage picks each fence's lexer as
Toad does and gives token classes, which the page colours from the Toad theme in use."""

from __future__ import annotations

from hage.toad import THEMES
from hage.web.fences import fences


def test_a_labelled_fence_gets_the_token_classes_of_its_language():
    # As Textual 8.2.7's highlight() in Toad 0.6.20 styles it: def and return as keywords, f as a
    # function (underlined), 1 as a number.
    text = "Look:\n\n```python\ndef f():\n    return 1\n```\n"
    assert fences(text) == [
        {
            "code": "def f():\n    return 1",
            "spans": [[0, 3, "k", ""], [4, 5, "nf", "u"], [13, 19, "k", ""], [20, 21, "m", ""]],
        }
    ]


def test_an_unlabelled_fence_takes_the_language_toad_guesses():
    text = "```\n#!/bin/bash\necho hi\n```"
    assert fences(text) == [
        {"code": "#!/bin/bash\necho hi", "spans": [[0, 12, "c", ""], [12, 16, "nb", ""]]}
    ]


def test_a_fence_toad_cannot_place_is_plain_text():
    text = "```\nplain words\n```\n\n```nosuchlang\nx = 1\n```"
    assert fences(text) == [
        {"code": "plain words", "spans": []},
        {"code": "x = 1", "spans": []},
    ]


def test_a_fence_in_a_list_and_one_left_open_by_the_cut_are_found():
    text = "- step\n\n  ~~~python\n  pass\n  ~~~\n\n```python\nopen = 1"
    assert [f["code"] for f in fences(text)] == ["pass", "open = 1"]


def test_every_class_a_fence_can_get_has_a_colour_in_each_theme():
    for name, colours in THEMES["themes"].items():
        missing = {cls for cls in THEMES["tokens"] if f"tok-{cls}" not in colours}
        assert not missing, (name, missing)
