"""The recent text and the Toad page's edges take the colours of the Toad theme in use (#603)."""

from __future__ import annotations

import json

from hage import toad

# Dracula as Toad 0.6.20 paints it, measured from its grid in hage web.
DRACULA = {
    "bg": "#282a36",
    "fg": "#f8f8f2",
    "prompt-bg": "#303446",
    "prompt-mark": "#97a1c2",
    "bar": "#363843",
    "scroll": "#181a25",
    # Its Markdown, from Toad's grid: headings h1 to h6, inline code, a list bullet, a quote's
    # bar and background, a fence, a rule and a link.
    "h1": "#bd93f9",
    "h2": "#bd93f9",
    "h3": "#bd93f9",
    "h4": "#f8f8f2",
    "h5": "#f8f8f2",
    "h6": "#a4a5a6",
    "code-fg": "#f5c898",
    "code-bg": "#383539",
    "bullet": "#d3b7fb",
    "quote-bar": "#7d7098",
    "quote-bg": "#282a36",
    "fence-fg": "#ffffff",
    "fence-bg": "#242530",
    "rule": "#6272a4",
    "link": "#e3e3e4",
}


def set_theme(paths, theme):
    config = toad.config_file(paths)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"ui": {"theme": theme}}))


def measured(colours):
    return {key: colours[key] for key in DRACULA}


def test_with_no_theme_set_the_colours_are_toads_default_dracula(paths):
    assert measured(toad.theme_colours(paths)) == DRACULA


def test_the_colours_are_those_of_the_theme_set_in_hages_toad_config(paths):
    set_theme(paths, "nord")
    nord = toad.theme_colours(paths)
    # Nord's Polar Night 0 and Snow Storm 4.
    assert (nord["bg"], nord["fg"]) == ("#2e3440", "#d8dee9")
    assert nord.keys() == toad.THEMES["themes"]["dracula"].keys()


def test_an_unknown_theme_or_a_bad_config_gives_dracula(paths):
    set_theme(paths, "no-such-theme")
    assert measured(toad.theme_colours(paths)) == DRACULA
    toad.config_file(paths).write_text("{not json")
    assert measured(toad.theme_colours(paths)) == DRACULA


def test_every_theme_toads_settings_offer_has_colours():
    offered = {
        "atom-one-dark", "atom-one-light", "catppuccin-latte", "catppuccin-mocha", "dracula",
        "flexoki", "gruvbox", "monokai", "nord", "solarized-light", "solarized-dark",
        "textual-dark", "textual-light", "tokyo-night", "rose-pine", "rose-pine-moon",
        "rose-pine-dawn",
    }  # fmt: skip
    assert set(toad.THEMES["themes"]) == offered


def test_the_toad_page_edges_take_the_grid_colour_of_the_theme(paths):
    from hage.web.conversation import rewrite_index
    from hage.web.views import Served, View

    set_theme(paths, "nord")
    page = b'<head><script src="http://127.0.0.1:9/static/js/textual.js"></script></head>'
    view = View(key="k", served=Served(session_id="s_1", port=9, process=None))
    html = rewrite_index(page, view, "127.0.0.1:8765", toad.theme_colours(paths)).decode()
    edges = html[html.index("<style>") : html.index("</style>")]
    assert "body{background:#2e3440 !important}" in edges
    assert ".xterm .xterm-viewport{background-color:#2e3440 !important" in edges
    assert html.index("</style>") < html.index("textual.js")
