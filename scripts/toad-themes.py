"""Write app/src/hage/toad_themes.json: each Toad theme's colours, as Toad paints them.

Run it with Toad's own Python, for the Toad version in `hage.toad.PACKAGE` (`just toad-themes`):

    uvx --from batrachian-toad@0.6.20 python scripts/toad-themes.py

A key `k` is the CSS variable `--toad-k` in hage web. Each value takes the Textual variable and
the alpha of the Toad or Textual CSS rule named beside it, over the screen background. The
Markdown colours are read from Toad's own Markdown widget, drawn headless in each theme; so are
the colours of each syntax token class in a fence (`tok-<class>`, a Pygments short class) and
the classes' text styles (`tokens`).

Rerun it when `hage.toad.PACKAGE` moves to a new Toad, and commit the new JSON.
"""

import asyncio
import json
import sys
from pathlib import Path

from textual.app import App, ComposeResult
from pygments.token import STANDARD_TYPES
from textual.color import Color
from textual.content import Content, Span
from textual.highlight import HighlightTheme
from toad.conversation_markdown import ConversationCodeFence, ConversationMarkdown
from toad.settings_schema import SCHEMA

OUT = Path(__file__).resolve().parent.parent / "app/src/hage/toad_themes.json"


def colours(variables: dict[str, str]) -> dict[str, str]:
    bg = Color.parse(variables["background"])

    def over(name: str, alpha: float = 1.0, base: Color = bg) -> Color:
        return base + Color.parse(variables[name]).multiply_alpha(alpha)

    # toad/screens/main.tcss UserInput: `background: $secondary 15%`; #prompt: `$text-secondary`.
    prompt_bg = over("secondary", 0.15)
    found = {
        "bg": bg,
        "fg": over("foreground"),
        "prompt-bg": prompt_bg,
        "prompt-mark": over("text-secondary", base=prompt_bg),
        # main.tcss #cursor-container: `color: $foreground 7%` (the ▌ bar left of the reply).
        "bar": over("foreground", 0.07),
        # Textual's default scrollbar track under Conversation's Window.
        "scroll": over("scrollbar-background"),
    }
    return {key: colour.hex.lower() for key, colour in found.items()}


# One sample of each part; a key's colour is that of the text after its marker.
SAMPLE = """\
# H1

## H2

### H3

#### H4

##### H5

###### H6

P `CODE` [LINK](https://example.com)

- ITEM

> QUOTE

```
FENCE
```

```text
TOKENS
```

---
"""
# The word of each part, its key and its text style, which hage web's CSS sets for every theme
# (Textual's defaults: B bold, U underline).
WORDS = {"H1": ("h1", "B"), "H2": ("h2", "U"), "H3": ("h3", "B"), "H4": ("h4", "BU"),
         "H5": ("h5", "B"), "H6": ("h6", "B"), "LINK": ("link", "U")}  # fmt: skip
# The other parts: the keys their foreground (0) and background (1) give. "─" stands for a rule.
PARTS = {"CODE": {"code-fg": 0, "code-bg": 1}, "•": {"bullet": 0}, "▌": {"quote-bar": 0},
         "QUOTE": {"quote-bg": 1}, "FENCE": {"fence-fg": 0, "fence-bg": 1}, "─": {"rule": 0}}  # fmt: skip
KEYS = {"h1", "h2", "h3", "h4", "h5", "h6", "link", "code-fg", "code-bg", "bullet", "quote-bar",
        "quote-bg", "fence-fg", "fence-bg", "rule"}  # fmt: skip

# Textual's highlight() styles a token by the first type with a style: its own, then its
# parents'. Each such type's class gets one word in the TOKENS fence.
TOKEN_STYLES = {STANDARD_TYPES[t]: style for t, style in HighlightTheme.STYLES.items() if style}
TOKEN_WORDS = {f"Z{cls.upper()}Z": cls for cls in TOKEN_STYLES}
# The classes with a background of their own ("... on $error-muted").
TOKEN_BACKS = {cls for cls, style in TOKEN_STYLES.items() if " on " in f" {style} "}


def token_sample() -> Content:
    """The TOKENS fence's text as Textual's highlight() styles it, one word per class and line."""
    text, spans = "", []
    for word, cls in TOKEN_WORDS.items():
        spans.append(Span(len(text), len(text) + len(word), TOKEN_STYLES[cls]))
        text += word + "\n"
    return Content(text.rstrip(), spans=spans).stylize_before("$text")


class Sample(App):
    def compose(self) -> ComposeResult:
        yield ConversationMarkdown(SAMPLE)


def hexes(style) -> tuple[str | None, str | None]:
    def one(c):
        return c.triplet.hex.lower() if c is not None and c.triplet is not None else None

    return one(style.color), one(style.bgcolor)


async def markdown_colours(theme: str) -> tuple[dict[str, str], dict[str, str]]:
    """Each Markdown part's colours, from the cells Toad's Markdown widget draws, and the text
    style of each token class (b bold, i italic, u underline)."""
    app = Sample()
    found: dict[str, str] = {}
    styles: dict[str, str] = {}
    async with app.run_test(size=(60, 120)) as pilot:
        app.theme = theme
        await pilot.pause(0.3)
        tokens = next(f for f in app.query(ConversationCodeFence) if f.code == "TOKENS")
        tokens._highlighted_code = token_sample()
        tokens.set_content(tokens._highlighted_code)
        await pilot.pause(0.3)
        for strip in app.screen._compositor.render_strips():
            for seg in (s for s in strip if s.style is not None):
                text, colour, style = seg.text.strip(), hexes(seg.style), seg.style
                if text in WORDS:
                    key, want = WORDS[text]
                    flags = "B" * bool(style.bold) + "U" * bool(style.underline)
                    assert flags == want, (theme, text, flags)
                    found[key] = colour[0]
                if text and set(text) == {"─"}:
                    text = "─"
                for key, which in PARTS.get(text, {}).items():
                    found[key] = colour[which]
                if text in TOKEN_WORDS:
                    cls = TOKEN_WORDS[text]
                    found[f"tok-{cls}"] = colour[0]
                    if cls in TOKEN_BACKS:
                        found[f"tok-{cls}-bg"] = colour[1]
                    styles[cls] = "".join(
                        f for f, on in zip("biu", (style.bold, style.italic, style.underline)) if on
                    )
    keys = KEYS | {f"tok-{c}" for c in TOKEN_STYLES} | {f"tok-{c}-bg" for c in TOKEN_BACKS}
    assert found.keys() == keys and all(found.values()), (theme, keys ^ found.keys())
    return found, styles


def main() -> None:
    field = next(f for f in SCHEMA[0]["fields"] if f["key"] == "theme")
    app = App()
    themes, tokens = {}, {}
    for name in field["choices"]:
        app.theme = name
        markdown, styles = asyncio.run(markdown_colours(name))
        assert tokens in ({}, styles), (name, styles)
        themes[name], tokens = colours(app.get_css_variables()) | markdown, styles
    table = {"default": field["default"], "tokens": tokens, "themes": themes}
    OUT.write_text(json.dumps(table, indent=2) + "\n")
    print(f"wrote {len(themes)} themes to {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
