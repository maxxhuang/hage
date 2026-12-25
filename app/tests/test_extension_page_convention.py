"""Seam 4: a built-in page half reaches the page only through its `hage` object.

No sandbox stops it (full trust), so this test does: it fails on a global name from `static/`
and on `window.` or `globalThis.` in any built-in page half. Local extensions are not checked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from hage import extension_host

STATIC = Path(__file__).parent.parent / "src" / "hage" / "web" / "static"
TOP = re.compile(r"^(?:async\s+)?(?:function|class)\s+(\w+)|^(?:const|let|var)\s+(\w+)", re.M)
WORD = re.compile(r"(?<![\w.$])([A-Za-z_$][\w$]*)\b(?!\s*:(?!:))")
DECLARED = [
    re.compile(r"\b(?:const|let|var|function|class)\s+(\w+)"),
    re.compile(r"\b(?:const|let|var)\s*[{\[]([^=]*)[}\]]\s*="),
    re.compile(r"\bfunction\s*\w*\s*\(([^)]*)\)"),
    re.compile(r"\(([^()]*)\)\s*=>"),
    re.compile(r"\b(\w+)\s*=>"),
    re.compile(r"\bimport\s+(?:\{([^}]*)\}|(\w+))"),
    re.compile(r"\bcatch\s*\((\w+)\)"),
]
BROWSER = {
    "document",
    "console",
    "Math",
    "JSON",
    "Object",
    "Array",
    "String",
    "Number",
    "Boolean",
    "Promise",
    "Map",
    "Set",
    "Date",
    "Error",
    "Symbol",
    "fetch",
    "setTimeout",
    "clearTimeout",
    "requestAnimationFrame",
    "CSS",
    "Intl",
    "undefined",
    "Infinity",
    "NaN",
}


def page_globals() -> set[str]:
    names: set[str] = set()
    for script in STATIC.glob("*.js"):
        for m in TOP.finditer(script.read_text()):
            names.add(m.group(1) or m.group(2))
    return names - BROWSER


# One pass, left to right, so a quote in a comment or a `//` in a string does not start another.
# A `/` starts a regex literal only where a value can start (after these marks or `return`).
NOT_CODE = re.compile(
    r"(?P<comment>/\*.*?\*/|//[^\n]*)"
    r"|(?P<string>(['\"`])(?:\\.|(?!\3).)*\3)"
    r"|(?P<before>[(,=:\[!&|?{};]|\breturn)(?P<space>\s*)"
    r"/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*",
    re.S,
)


def strip(code: str) -> str:
    def blank(m: re.Match) -> str:
        if m.group("comment"):
            return " "
        if m.group("string"):
            return '""'
        return m.group("before") + m.group("space") + '""'

    return NOT_CODE.sub(blank, code)


def reaches_the_page(folder: Path, globals_: set[str]) -> list[str]:
    """Each use of the page outside the `hage` object, as "<file>: <name>"."""
    found = []
    for file in sorted(folder.rglob("*.js")):
        code = strip(file.read_text())
        declared = {
            w
            for rx in DECLARED
            for m in rx.finditer(code)
            for g in m.groups()
            if g
            for w in re.findall(r"[A-Za-z_$][\w$]*", g)
        }
        rel = file.relative_to(folder)
        for bad in re.findall(r"\b(window|globalThis)\.", code):
            found.append(f"{rel}: {bad}.")
        for name in sorted({m.group(1) for m in WORD.finditer(code)} & globals_ - declared):
            found.append(f"{rel}: {name}")
    return found


def page_halves(root: Path) -> list[Path]:
    out = []
    for manifest in sorted(root.glob("*/extension.json")):
        if json.loads(manifest.read_text()).get("page"):
            out.append(manifest.parent)
    return out


def test_built_in_page_halves_use_only_their_hage_object():
    globals_ = page_globals()
    assert {"render", "fleet", "rpc", "lineagePlate", "ExtHost"} <= globals_
    found = {
        str(f.name): reaches_the_page(f, globals_) for f in page_halves(extension_host.BUILTINS)
    }
    assert {k: v for k, v in found.items() if v} == {}


CORE_LAYOUT = re.compile(
    r"documentElement\.dataset|getComputedStyle\(\s*document\.documentElement|--side(?![\w-])"
    r"|--xside-w|--panes-|dataset\.layout|data-layout"
)


def test_built_in_page_halves_read_no_core_layout_state():
    found = {}
    for half in page_halves(extension_host.BUILTINS):
        for file in sorted(half.rglob("*.js")):
            hits = sorted(set(CORE_LAYOUT.findall(file.read_text())))
            if hits:
                found[f"{half.name}/{file.name}"] = hits
    assert found == {}, "core owns the page's layout: ask the host (ctx) for the room, not the CSS"


def test_the_check_finds_a_page_global_and_the_window(tmp_path: Path):
    half = tmp_path / "bad"
    half.mkdir()
    (half / "page.js").write_text(
        "// render() in a comment is fine\n"
        "export default function register(hage) {\n"
        "  hage.view({key: 'v', title: 'render', mount: (el, ctx) => {\n"
        "    const rows = fleet.list.sessions;\n"
        "    window.x = rows;\n"
        "    render();\n"
        "  }});\n"
        "}\n"
    )
    assert reaches_the_page(half, page_globals()) == [
        "page.js: window.",
        "page.js: fleet",
        "page.js: render",
    ]


def test_names_the_half_declares_itself_are_its_own(tmp_path: Path):
    half = tmp_path / "good"
    half.mkdir()
    (half / "page.js").write_text(
        "import {rows as table} from './table.js';\n"
        "const settings = {};\n"
        "function plate(x) { return x; }\n"
        "export default function register(hage) {\n"
        "  hage.view({key: 'v', title: 'T', mount: (el, {html: h, svg: s}) => {\n"
        "    const {ui, fleet} = {ui: 1, fleet: 2};\n"
        "    el.append(h('p', {text: String(plate(ui) + fleet + table)}));\n"
        "    return {update: (ctx) => ctx.sessions().map((x) => x.render), dispose() {}};\n"
        "  }});\n"
        "  hage.settings.get('depth');\n"
        "}\n"
    )
    assert reaches_the_page(half, page_globals()) == []


def test_a_regex_literal_is_not_read_as_words(tmp_path: Path):
    half = tmp_path / "regex"
    half.mkdir()
    (half / "page.js").write_text(
        "const flat = (t) => t.replace(/\\s+render/g, ' ').split(/[\\s,]/);\n"
        "const half = (n) => n / 2 / fleet;\n"
    )
    assert reaches_the_page(half, page_globals() | {"s"}) == ["page.js: fleet"]


def test_built_in_page_styles_do_not_scope_to_one_view():
    # The session node is drawn in the Constellation, the Lanes and the Ledger, so a rule scoped to
    # `.starfield` (the Constellation's SVG) leaves the node's text black in the other views.
    scoped = {
        str(f.relative_to(extension_host.BUILTINS)): n
        for f in sorted(extension_host.BUILTINS.glob("*/page.css"))
        if (n := f.read_text().count(".starfield"))
    }
    assert scoped == {}
