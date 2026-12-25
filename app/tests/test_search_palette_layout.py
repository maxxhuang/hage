import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from waits import until_sync

SRC = Path(__file__).resolve().parents[1] / "src/hage"
CHROME_APP = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
MEASURED = re.compile(r'<pre id="out">(.*?)</pre>', re.S)
# A bound for a hung Chrome only; the wait ends as soon as the measurements are dumped.
CHROME_WAIT = 300


def find_chrome() -> str | None:
    if CHROME_APP.exists():
        return str(CHROME_APP)
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


CHROME = find_chrome()

PAL_OPT = '<button class="pal-opt" type="button"><span class="pal-cb"></span>{}</button>'

# The filters row as the Palette draws it (view.js filtersBody), with the same classes.
MARKUP = f"""
<div class="xlayer-box"><div class="ext-search"><div class="pal"><div class="pal-box">
 <div class="pal-top">
  <div class="pal-field"><span class="pal-glass"></span><input class="pal-q" value="billing"></div>
  <div class="pal-inline-row"><div class="pal-inline">
   <div class="pal-g state"><div class="pal-gl">State <span class="s">none ticked: all of them</span></div>
    {PAL_OPT.format("Live")}{PAL_OPT.format("Exited")}{PAL_OPT.format("Archived")}{PAL_OPT.format("Forgotten")}{PAL_OPT.format("On disk")}</div>
   <div class="pal-g since"><div class="pal-gl">Last activity</div>
    <div class="pal-seg wide"><button>Any</button><button>Today</button><button>7 d</button><button>30 d</button><button>90 d</button></div>
    <label class="pal-days">or the last <input type="number" placeholder="N"> days</label></div>
   <div class="pal-g task"><div class="pal-gl">Task <span class="s">none ticked: any task</span></div>
    <div class="pal-tasks">{PAL_OPT.format("billing-cleanup")}{PAL_OPT.format("ledger-rounding-fix")}{PAL_OPT.format("search-index-backfill")}{PAL_OPT.format("retire-the-legacy-importer")}</div>
    <button class="pal-more">Show all 9</button></div>
   <div class="pal-g scope"><div class="pal-gl">Scope</div>
    <button class="pal-opt" type="button" role="switch"><span>Only this session</span><span class="pal-spacer"></span><span class="pal-sw"></span></button></div>
   <div class="pal-pf"><span>Or type <code>state:archived</code></span><span class="pal-spacer"></span><button class="act plain" type="button">Reset</button></div>
  </div></div>
 </div>
 <div class="pal-body"><div class="pal-list"></div><div class="pal-insp"></div></div>
</div></div></div></div>
"""

# The Palette sits 24 px in from the window's left edge, as in hage web.
BODY_STYLE = "margin:0;padding:0 24px"

MEASURE = """
const rect = (el) => { const b = el.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom}; };
const shown = (el) => { const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
const box = rect(document.querySelector('.pal-box'));
const row = [...document.querySelectorAll('.pal-inline *')].filter(shown);
const group = (el) => el.closest('.pal-g, .pal-pf');
const clashes = [];
row.forEach((a, i) => row.slice(i + 1).forEach((b) => {
  if (a.contains(b) || b.contains(a) || group(a) === group(b)) return;
  const ra = rect(a), rb = rect(b);
  if (Math.min(ra.r, rb.r) - Math.max(ra.l, rb.l) > 0.5 && Math.min(ra.b, rb.b) - Math.max(ra.t, rb.t) > 0.5) {
    clashes.push([a.className || a.tagName, b.className || b.tagName]);
  }
}));
const outside = [...document.querySelectorAll('.pal-box *')].filter((el) => {
  const b = rect(el);
  return shown(el) && (b.r > box.r + 0.5 || b.l < box.l - 0.5);
}).map((el) => el.className || el.tagName);
document.getElementById('out').textContent = JSON.stringify({vw: innerWidth, box, clashes, outside});
"""


def measure(tmp_path: Path, width: int, box_width: int | None = None) -> dict:
    markup = MARKUP
    if box_width is not None:
        markup = markup.replace(
            '<div class="pal-box">', f'<div class="pal-box" style="width:{box_width}px">'
        )
    css = (SRC / "web/static/style.css").read_text() + (
        SRC / "extensions/search/page.css"
    ).read_text()
    css += ".ext-search .pal-box{animation:none}"
    page = tmp_path / "palette.html"
    page.write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head>'
        f'<body style="{BODY_STYLE}">{markup}<pre id="out"></pre><script>{MEASURE}</script></body></html>'
    )
    dump, log = tmp_path / "dump.html", tmp_path / "chrome.log"
    with dump.open("w") as out, log.open("w") as err:
        chrome = subprocess.Popen(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                "--use-mock-keychain",
                "--no-first-run",
                f"--user-data-dir={tmp_path / 'profile'}",
                "--hide-scrollbars",
                "--virtual-time-budget=3000",
                f"--window-size={width},900",
                "--dump-dom",
                page.as_uri(),
            ],
            stdout=out,
            stderr=err,
        )
        try:
            until_sync(
                lambda: (
                    MEASURED.search(dump.read_text(errors="replace")) or chrome.poll() is not None
                ),
                seconds=CHROME_WAIT,
                what="Chrome's measurements",
            )
        finally:
            chrome.kill()
            chrome.wait()
    found = MEASURED.search(dump.read_text(errors="replace"))
    if found is None:
        pytest.fail(
            f"Chrome printed no measurements (exit {chrome.returncode}); stderr tail:\n{log.read_text()[-2000:]}"
        )
    return json.loads(found.group(1))


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium for layout")
@pytest.mark.parametrize(
    ("window", "box_width"),
    [(640, None), (640, 640), (1440, None)],
    ids=["640-default", "640-box-640", "1440-default"],
)
def test_palette_filters_row_fits_the_window(tmp_path, window, box_width):
    m = measure(tmp_path, window, box_width)
    assert m["box"]["l"] >= 0 and m["box"]["r"] <= m["vw"], "the Palette runs past the window"
    assert m["outside"] == [], "a control runs past the Palette's edge"
    assert m["clashes"] == [], "two groups of the filters row overlap"
