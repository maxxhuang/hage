import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src/hage"
CHROME_APP = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
FLEET_JS = (SRC / "web/static/fleet.js").read_text()
LANES_JS = (SRC / "extensions/lanes/page.js").read_text()
LANES_CSS = (SRC / "extensions/lanes/page.css").read_text()

# A session node's face is fleet.js NODE_W scaled by 12.5 / 11; its card adds the --pad-x side padding on each side.
NODE_W = int(re.search(r"^const NODE_W = (\d+);", FLEET_JS, re.M)[1])
NODE_FACE = f"{NODE_W * 12.5 / 11:.2f}"
PAD_X = int(re.search(r"--pad-x:(\d+)px", LANES_CSS)[1])
NODE_CARD_PX = NODE_W * 12.5 / 11 + 2 * PAD_X


def find_chrome() -> str | None:
    if CHROME_APP.exists():
        return str(CHROME_APP)
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


CHROME = find_chrome()

NODE_CARD = (
    f'<div class="lcard"><svg class="view-node" width="{NODE_FACE}" height="110" '
    f'viewBox="0 0 {NODE_FACE} 110" data-plate-h="80"><rect width="{NODE_FACE}" height="110" rx="10"/></svg></div>'
)
TEXT_CARD = '<div class="lcard"><div class="nm">Ask about billing</div><div class="qt">said a short line</div></div>'
LANE_HEAD = '<div class="lhd"><div class="lttl"><h2><span class="ttl"><span>Lane</span><span class="cnt">2</span></span></h2></div></div>'

# The markup each layout draws in lanes/page.js (laneBox, columns, swimlanes, matrix).
SWIMLANES_MARKUP = f"""
<div class="ext-lanes"><section class="lanes swimlanes"><section class="lane">
 {LANE_HEAD}
 <div class="row">
  <div class="tgrp" data-group="node"><h3><span class="nm">With node</span><span class="cnt">1</span></h3>
   <div class="fam"><div class="lbranch">{NODE_CARD}</div></div></div>
  <div class="tgrp" data-group="bare"><h3><span class="nm">Only text</span><span class="cnt">2</span></h3>
   <div class="fam"><div class="lbranch">{TEXT_CARD}</div></div>
   <div class="fam"><div class="lbranch">{TEXT_CARD}</div></div></div>
 </div>
</section></section></div>
"""
# Four lanes, so that the 1fr columns come under the 420 px minimum and the minimum shows.
LANES = ["a", "b", "c", "d"]
COLUMNS_MARKUP = (
    '<div class="ext-lanes"><section class="lanes columns">'
    f'<section class="lane">{LANE_HEAD}'
    f'<div class="tgrp" data-group="node"><h3><span class="nm">With node</span><span class="cnt">1</span></h3>'
    f'<div class="fam"><div class="lbranch">{NODE_CARD}</div></div></div>'
    f'<div class="tgrp" data-group="bare"><h3><span class="nm">Only text</span><span class="cnt">1</span></h3>'
    f'<div class="fam"><div class="lbranch">{TEXT_CARD}</div></div></div></section>'
    + "".join(
        f'<section class="lane">{LANE_HEAD}<div class="tgrp" data-group="bare"><h3><span class="nm">Only text</span>'
        f'<span class="cnt">1</span></h3><div class="fam"><div class="lbranch">{TEXT_CARD}</div></div></div></section>'
        for _ in LANES[1:]
    )
    + "</section></div>"
)


def matrix_head(lane: str) -> str:
    return (
        f'<th class="mhead" data-lane="{lane}"><div class="lhd"><div class="lttl"><h2>'
        f'<span class="ttl"><span>Lane {lane.upper()}</span></span></h2></div></div></th>'
    )


MATRIX_MARKUP = (
    '<div class="ext-lanes"><div class="lanes matrix"><table>'
    '<thead><tr><th class="corner"></th>'
    + "".join(matrix_head(lane) for lane in LANES)
    + "</tr></thead>"
    '<tbody><tr class="mrow" data-group="node"><th class="tgrp rowh"><h3><span class="nm">With node</span></h3></th>'
    + "".join(
        f'<td class="cell" data-lane="{lane}">{NODE_CARD if lane == LANES[0] else ""}</td>'
        for lane in LANES
    )
    + '</tr><tr class="mrow" data-group="bare"><th class="tgrp rowh"><h3><span class="nm">Only text</span></h3></th>'
    + "".join(f'<td class="cell" data-lane="{lane}">{TEXT_CARD}</td>' for lane in LANES)
    + "</tr></tbody></table></div></div>"
)

SWIMLANES_SCRIPT = """
const width = (sel) => document.querySelector(sel).getBoundingClientRect().width;
document.getElementById('out').textContent = JSON.stringify({
  node: width('.tgrp[data-group="node"]'),
  bare: width('.tgrp[data-group="bare"]'),
  nodeCard: width('.tgrp[data-group="node"] .lcard'),
  bareCard: width('.tgrp[data-group="bare"] .lcard'),
  bareCards: [...document.querySelectorAll('.tgrp[data-group="bare"] .lcard')].map((el) => el.getBoundingClientRect().width),
});
"""
COLUMNS_SCRIPT = """
const rects = [...document.querySelectorAll('.columns > .lane')].map((el) => el.getBoundingClientRect());
const node = document.querySelector('.columns .tgrp[data-group="node"] .lcard').getBoundingClientRect();
document.getElementById('out').textContent = JSON.stringify({
  laneWidths: rects.map((r) => r.width),
  gaps: rects.slice(1).map((r, i) => r.left - rects[i].right),
  laneRight: rects[0].right,
  nodeCardRight: node.right,
});
"""
MATRIX_SCRIPT = (
    f"const LANES = {json.dumps(LANES)};"
    + """
const width = (el) => el.getBoundingClientRect().width;
const cells = (lane) => [...document.querySelectorAll(`.matrix td.cell[data-lane="${lane}"]`)].map(width);
document.getElementById('out').textContent = JSON.stringify({
  rowHead: width(document.querySelector('.matrix th.rowh')),
  heads: [...document.querySelectorAll('.matrix th.mhead')].map(width),
  cells: Object.fromEntries(LANES.map((lane) => [lane, cells(lane)])),
});
"""
)


def measure(tmp_path: Path, markup: str, script: str) -> dict:
    css = (SRC / "web/static/style.css").read_text() + LANES_CSS
    page = tmp_path / "lanes.html"
    page.write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head>'
        f'<body style="margin:0;padding:24px">{markup}<pre id="out"></pre><script>{script}</script></body></html>'
    )
    dump = tmp_path / "dump.html"
    with dump.open("w") as out:
        run = subprocess.run(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                "--use-mock-keychain",
                "--no-first-run",
                f"--user-data-dir={tmp_path / 'profile'}",
                "--hide-scrollbars",
                "--virtual-time-budget=3000",
                "--window-size=1440,900",
                "--dump-dom",
                page.as_uri(),
            ],
            stdout=out,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
            check=False,
        )
    found = re.search(r'<pre id="out">(.*?)</pre>', dump.read_text(), re.S)
    if found is None:
        pytest.fail(
            f"Chrome printed no measurements (exit {run.returncode}); stderr tail:\n{run.stderr[-2000:]}"
        )
    return json.loads(found.group(1))


def test_the_swimlanes_node_width_in_css_is_the_one_fleet_js_sets():
    assert f"min-width:calc({NODE_W}px * var(--node-sc) + 2 * var(--pad-x))" in LANES_CSS


# Only the value of a `class:` key counts, so a name in a text, a data key or a classList does not pass.
def class_names_written(js: str) -> set[str]:
    names = set()
    for line in js.splitlines():
        for key in re.finditer(r"\bclass:", line):
            value = re.split(r",\s*[\w$]+:", line[key.end() :], maxsplit=1)[0]
            for quoted, template in re.findall(r'"([^"]*)"|`([^`]*)`', value):
                names.update(re.sub(r"\$\{[^}]*\}", " ", quoted or template).split())
    return names


def test_the_lanes_markup_classes_are_the_ones_page_js_writes():
    classes = [
        "lanes",
        "swimlanes",
        "columns",
        "matrix",
        "lane",
        "lhd",
        "lttl",
        "row",
        "tgrp",
        "fam",
        "lbranch",
        "lcard",
        "nm",
        "qt",
        "mhead",
        "rowh",
        "mrow",
        "cell",
        "corner",
    ]
    written = class_names_written(LANES_JS)
    assert [c for c in classes if c not in written] == []


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium for layout")
def test_swimlanes_group_of_node_less_cards_keeps_a_node_card_width(tmp_path):
    m = measure(tmp_path, SWIMLANES_MARKUP, SWIMLANES_SCRIPT)
    assert abs(m["bare"] - m["node"]) <= 2, (
        f"a Swimlanes group of only node-less cards is {m['bare']:.1f} px wide, "
        f"a group with a node card is {m['node']:.1f} px (cards {m['bareCard']:.1f} and {m['nodeCard']:.1f} px)"
    )
    assert abs(m["nodeCard"] - NODE_CARD_PX) <= 2, (
        f"a node card is {m['nodeCard']:.1f} px wide at 1440x900, expected {NODE_CARD_PX:.1f} px"
    )
    assert len(m["bareCards"]) == 2
    for width in m["bareCards"]:
        assert abs(width - m["nodeCard"]) <= 2, (
            f"a node-less card is {width:.1f} px wide, a node card is {m['nodeCard']:.1f} px"
        )


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium for layout")
def test_columns_lanes_keep_their_minimum_width_and_gap(tmp_path):
    m = measure(tmp_path, COLUMNS_MARKUP, COLUMNS_SCRIPT)
    assert len(m["laneWidths"]) == len(LANES)
    for width in m["laneWidths"]:
        assert width >= 419, f"a Columns lane is {width:.1f} px wide, expected at least 420 px"
    for gap in m["gaps"]:
        assert abs(gap - 14) <= 1, f"Columns lanes are {gap:.1f} px apart, expected the 14 px gap"
    assert m["nodeCardRight"] <= m["laneRight"] + 0.5, (
        "a node card in a Columns lane overflows the lane"
    )


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium for layout")
def test_matrix_row_heads_and_lane_columns_keep_their_widths(tmp_path):
    m = measure(tmp_path, MATRIX_MARKUP, MATRIX_SCRIPT)
    assert abs(m["rowHead"] - 230) <= 1, (
        f"a Matrix row head is {m['rowHead']:.1f} px wide, expected 230 px"
    )
    for width in m["heads"]:
        assert width >= 399, f"a Matrix lane head is {width:.1f} px wide, expected at least 400 px"
    assert len(m["heads"]) == len(LANES)
    for index, lane in enumerate(LANES):
        assert len(m["cells"][lane]) == 2
        for width in m["cells"][lane]:
            assert abs(width - m["heads"][index]) <= 1, (
                f"a Matrix cell in lane {lane} is {width:.1f} px, its lane head {m['heads'][index]:.1f} px"
            )
