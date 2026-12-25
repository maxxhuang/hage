import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src/hage"
CHROME_APP = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# A session node's face is NODE_W (fleet.js) scaled by 12.5 / 11.
NODE_W = f"{304 * 12.5 / 11:.2f}"
NODE_CARD_PX = 371.45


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
    f'<div class="lcard"><svg class="view-node" width="{NODE_W}" height="110" '
    f'viewBox="0 0 {NODE_W} 110" data-plate-h="80"><rect width="{NODE_W}" height="110" rx="10"/></svg></div>'
)
TEXT_CARD = '<div class="lcard"><div class="nm">Ask about billing</div><div class="qt">said a short line</div></div>'

# A Swimlanes lane as the Lanes page draws it (page.js laneBox and swimlanes): a row of groups.
MARKUP = f"""
<div class="ext-lanes"><section class="lanes swimlanes"><section class="lane">
 <div class="lhd"><div class="lttl"><h2><span class="ttl"><span>Lane</span><span class="cnt">2</span></span></h2></div></div>
 <div class="row">
  <div class="tgrp" data-group="node"><h3><span class="nm">With node</span><span class="cnt">1</span></h3>
   <div class="fam"><div class="lbranch">{NODE_CARD}</div></div></div>
  <div class="tgrp" data-group="bare"><h3><span class="nm">Only text</span><span class="cnt">2</span></h3>
   <div class="fam"><div class="lbranch">{TEXT_CARD}</div></div>
   <div class="fam"><div class="lbranch">{TEXT_CARD}</div></div></div>
 </div>
</section></section></div>
"""

MEASURE = """
const width = (sel) => document.querySelector(sel).getBoundingClientRect().width;
document.getElementById('out').textContent = JSON.stringify({
  node: width('.tgrp[data-group="node"]'),
  bare: width('.tgrp[data-group="bare"]'),
  nodeCard: width('.tgrp[data-group="node"] .lcard'),
  bareCard: width('.tgrp[data-group="bare"] .lcard'),
  bareCards: [...document.querySelectorAll('.tgrp[data-group="bare"] .lcard')].map((el) => el.getBoundingClientRect().width),
});
"""


def measure(tmp_path: Path) -> dict:
    css = (SRC / "web/static/style.css").read_text() + (
        SRC / "extensions/lanes/page.css"
    ).read_text()
    page = tmp_path / "lanes.html"
    page.write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head>'
        f'<body style="margin:0;padding:24px">{MARKUP}<pre id="out"></pre><script>{MEASURE}</script></body></html>'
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


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium for layout")
def test_swimlanes_group_of_node_less_cards_keeps_a_node_card_width(tmp_path):
    m = measure(tmp_path)
    assert abs(m["bare"] - m["node"]) <= 2, (
        f"a Swimlanes group of only node-less cards is {m['bare']:.1f} px wide, "
        f"a group with a node card is {m['node']:.1f} px (cards {m['bareCard']:.1f} and {m['nodeCard']:.1f} px)"
    )
    assert abs(m["nodeCard"] - NODE_CARD_PX) <= 2, (
        f"a node card is {m['nodeCard']:.1f} px wide at 1440x900, expected {NODE_CARD_PX} px"
    )
    assert len(m["bareCards"]) == 2
    for width in m["bareCards"]:
        assert abs(width - m["nodeCard"]) <= 2, (
            f"a node-less card is {width:.1f} px wide, a node card is {m['nodeCard']:.1f} px"
        )
