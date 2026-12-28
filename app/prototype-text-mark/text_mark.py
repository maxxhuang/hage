"""PROTOTYPE (#1243), throwaway: text forms of the hage ring-and-H mark, shown on each terminal
surface that could carry one. Five variants x three sizes x seven surfaces.

Run:  python3 app/prototype-text-mark/text_mark.py            (interactive, in a terminal)
      python3 app/prototype-text-mark/text_mark.py --all      (print every variant and size)
      python3 app/prototype-text-mark/text_mark.py B M install (one variant, size, surface)
Keys: left/right variant, up/down size, s/S surface, c colour, t theme, q quit.
"""

from __future__ import annotations

import math
import os
import sys

ESC = "\x1b["
RESET = ESC + "0m"
AMBER = (0xF5, 0xA5, 0x24)
RING = (0x85, 0x85, 0x85)
INK = {"dark": (0xF4, 0xF1, 0xEA), "light": (0x14, 0x16, 0x1A)}


class Style:
    def __init__(self, color: bool, theme: str) -> None:
        self.color = color
        self.theme = theme

    def fg(self, rgb: tuple[int, int, int] | None, text: str, bold: bool = False) -> str:
        if not self.color:
            return text
        code = ("1;" if bold else "") + ("39" if rgb is None else "38;2;%d;%d;%d" % rgb)
        return f"{ESC}{code}m{text}{RESET}"

    def ring(self, text: str) -> str:
        return self.fg(RING, text)

    def ink(self, text: str) -> str:
        return self.fg(None, text, bold=True)

    def amber(self, text: str) -> str:
        return self.fg(AMBER, text, bold=True)

    def dim(self, text: str) -> str:
        return f"{ESC}2m{text}{RESET}" if self.color else text


# --- geometry of the mark (viewBox 0 0 64 64), from the map's Notes ---------------------------

NORMAL = {"ring": 2.5, "letter": 5.0, "dot": 4.4, "amber": 5.2}
FAVICON = {"ring": 3.6, "letter": 6.2, "dot": 5.0, "amber": 6.0}
STEMS = (21.5, 42.5)
TOP, BOTTOM = 10.42, 53.58


def _seg(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def classify(x: float, y: float, cut: dict) -> str:
    if math.hypot(x - STEMS[1], y - TOP) <= cut["amber"]:
        return "amber"
    dots = [(STEMS[0], TOP), (STEMS[0], BOTTOM), (STEMS[1], BOTTOM), (8, 32), (56, 32)]
    if any(math.hypot(x - a, y - b) <= cut["dot"] for a, b in dots):
        return "ink"
    half = cut["letter"] / 2
    lines = [(s, TOP, s, BOTTOM) for s in STEMS] + [(8, 32, 56, 32)]
    if any(_seg(x, y, *ln) <= half for ln in lines):
        return "ink"
    if abs(math.hypot(x - 32, y - 32) - 24) <= cut["ring"] / 2:
        return "ring"
    return ""


def raster(w: int, h: int, cut: dict) -> list[list[str]]:
    """Each pixel takes the class that covers most of it, if it covers 35% or more."""
    n = 5
    grid = []
    for j in range(h):
        row = []
        for i in range(w):
            counts: dict[str, int] = {}
            for sj in range(n):
                for si in range(n):
                    c = classify((i + (si + 0.5) / n) * 64 / w, (j + (sj + 0.5) / n) * 64 / h, cut)
                    counts[c] = counts.get(c, 0) + 1
            best = max(("amber", "ink", "ring"), key=lambda c: counts.get(c, 0))
            row.append(best if counts.get(best, 0) >= 0.35 * n * n else "")
        grid.append(row)
    return grid


# --- variants ---------------------------------------------------------------------------------


def inline(st: Style, size: str) -> list[str]:
    forms = {
        "S": [st.ring("(") + st.ink("H") + st.ring(")")],
        "M": [st.ring("(") + st.ink("H") + st.amber("°") + st.ring(")")],
        "L": [st.ink("o-") + st.ring("(") + st.ink("H") + st.ring(")") + st.ink("-o")],
    }
    return forms[size]


def ascii_art(st: Style, size: str) -> list[str]:
    r, i, a = st.ring, st.ink, st.amber
    if size == "S":
        return [
            " " + r(".") + i("o") + r("-") + a("*") + r("."),
            i("o-|-|-o"),
            " " + r("'") + i("o") + r("-") + i("o") + r("'"),
        ]
    if size == "M":
        return [
            "  " + r(".") + i("o") + r("---") + a("*") + r("."),
            " " + r("/") + " " + i("|") + "   " + i("|") + " " + r("\\"),
            i("o--+---+--o"),
            " " + r("\\") + " " + i("|") + "   " + i("|") + " " + r("/"),
            "  " + r("'") + i("o") + r("---") + i("o") + r("'"),
        ]
    return [
        "   " + r(".") + i("o") + r("-----") + a("*") + r("."),
        " " + r(".'") + " " + i("|") + "     " + i("|") + " " + r("'."),
        r("/") + "   " + i("|") + "     " + i("|") + "   " + r("\\"),
        i("o---+-----+---o"),
        r("\\") + "   " + i("|") + "     " + i("|") + "   " + r("/"),
        " " + r("'.") + " " + i("|") + "     " + i("|") + " " + r(".'"),
        "   " + r("'") + i("o") + r("-----") + i("o") + r("'"),
    ]


def box_art(st: Style, size: str) -> list[str]:
    r, i, a = st.ring, st.ink, st.amber
    if size == "S":
        return [
            r("╭") + i("●") + r("─") + a("●") + r("╮"),
            i("●╋━╋●"),
            r("╰") + i("●") + r("─") + i("●") + r("╯"),
        ]
    if size == "M":
        return [
            "  " + r("╭") + i("●") + r("───") + a("●") + r("╮"),
            " " + r("╱") + " " + i("┃") + "   " + i("┃") + " " + r("╲"),
            i("●━━╋━━━╋━━●"),
            " " + r("╲") + " " + i("┃") + "   " + i("┃") + " " + r("╱"),
            "  " + r("╰") + i("●") + r("───") + i("●") + r("╯"),
        ]
    return [
        "   " + r("╭") + i("●") + r("─────") + a("●") + r("╮"),
        " " + r("╭─╯") + i("┃") + "     " + i("┃") + r("╰─╮"),
        " " + r("│") + "  " + i("┃") + "     " + i("┃") + "  " + r("│"),
        i("●━━━╋━━━━━╋━━━●"),
        " " + r("│") + "  " + i("┃") + "     " + i("┃") + "  " + r("│"),
        " " + r("╰─╮") + i("┃") + "     " + i("┃") + r("╭─╯"),
        "   " + r("╰") + i("●") + r("─────") + i("●") + r("╯"),
    ]


def _rgb(st: Style, cls: str):
    return {"amber": AMBER, "ring": RING, "ink": INK[st.theme]}[cls]


def halfblock(st: Style, size: str) -> list[str]:
    px, cut = {"S": (12, FAVICON), "M": (16, FAVICON), "L": (24, FAVICON)}[size]
    grid = raster(px, px, cut)
    out = []
    for j in range(0, px, 2):
        line = ""
        for top, bot in zip(grid[j], grid[j + 1]):
            if not st.color:
                line += {(False, False): " ", (True, False): "▀", (False, True): "▄"}.get(
                    (bool(top), bool(bot)), "█"
                )
                continue
            if not top and not bot:
                line += " "
            elif top == bot:
                line += f"{ESC}38;2;%d;%d;%dm█{RESET}" % _rgb(st, top)
            elif not bot:
                line += f"{ESC}38;2;%d;%d;%dm▀{RESET}" % _rgb(st, top)
            elif not top:
                line += f"{ESC}38;2;%d;%d;%dm▄{RESET}" % _rgb(st, bot)
            else:
                f, b = _rgb(st, top), _rgb(st, bot)
                line += f"{ESC}38;2;%d;%d;%d;48;2;%d;%d;%dm▀{RESET}" % (*f, *b)
        out.append(line.rstrip())
    return out


def braille(st: Style, size: str) -> list[str]:
    px, cut = {"S": (16, FAVICON), "M": (24, FAVICON), "L": (32, NORMAL)}[size]
    w = h = px
    grid = raster(w, h, cut)
    bits = [(0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08), (1, 1, 0x10), (1, 2, 0x20),
            (0, 3, 0x40), (1, 3, 0x80)]
    out = []
    for cy in range(0, h, 4):
        line = ""
        for cx in range(0, w, 2):
            code, seen = 0, {}
            for dx, dy, bit in bits:
                y, x = cy + dy, cx + dx
                if y < h and x < w and grid[y][x]:
                    code |= bit
                    seen[grid[y][x]] = seen.get(grid[y][x], 0) + 1
            ch = chr(0x2800 + code) if code else " "
            if code and st.color:
                cls = "amber" if "amber" in seen else max(seen, key=seen.get)
                ch = st.fg(_rgb(st, cls) if cls != "ink" else None, ch, bold=cls == "ink")
            line += ch
        out.append(line.rstrip())
    return out


VARIANTS = {
    "A": ("Inline glyph", "one line, sits beside text; ASCII-safe except ° in size M", inline),
    "B": ("ASCII line art", "pure ASCII: safe in any terminal, log, email or README", ascii_art),
    "C": ("Unicode box art", "box-drawing + ● (East Asian ambiguous width: may go 2 cells wide)",
          box_art),
    "D": ("Half-block raster", "▀▄█ pixels from the real SVG geometry, favicon cut, truecolor",
          halfblock),
    "E": ("Braille raster", "⠿ dots from the real SVG geometry; one colour per cell", braille),
}
SIZES = ["S", "M", "L"]


# --- surfaces ---------------------------------------------------------------------------------

VERSION = "0.1.1"


def beside(mark: list[str], text: list[str], gap: int = 3) -> list[str]:
    """Text lines centred vertically beside the mark."""
    import re

    width = max((len(re.sub(r"\x1b\[[0-9;]*m", "", m)) for m in mark), default=0)
    top = max(0, (len(mark) - len(text)) // 2)
    rows = max(len(mark), top + len(text))
    out = []
    for n in range(rows):
        m = mark[n] if n < len(mark) else ""
        pad = width - len(re.sub(r"\x1b\[[0-9;]*m", "", m))
        t = text[n - top] if 0 <= n - top < len(text) else ""
        out.append((m + " " * (pad + gap) + t).rstrip())
    return out


def s_version(st, mark):
    return [
        "$ hage --version",
        *beside(mark, [st.ink("hage") + f" {VERSION} (release)"]),
        "",
        st.dim("# scripts: `hage --version | cut -d' ' -f2` reads field 2 today."),
        st.dim("# A mark here must be TTY-only, or it breaks that read."),
    ]


def s_help(st, mark):
    return [
        "$ hage",
        *beside(mark, [st.ink("hage") + " — Manage coding-agent sessions.",
                       st.dim("hage ls · hage web · hage doctor · hage --help")]),
    ]


def s_install(st, mark):
    return [
        "$ curl -fsSL https://…/install.sh | sh",
        st.dim("Installed 1 executable: hage"),
        "",
        *beside(mark, [st.ink("hage") + f" {VERSION} is installed.",
                       st.dim("Next: hage web, or hage --help")]),
        "",
        "✓ hage doctor: no problems",
    ]


def s_web(st, mark):
    return [
        "$ hage web",
        *beside(mark, [st.ink("hage web") + st.dim(" (stderr, TTY only)")]),
        "http://127.0.0.1:8765/" + st.dim("   ← stdout stays the bare URL"),
    ]


def s_doctor(st, mark):
    return [
        "$ hage doctor",
        *beside(mark, [st.ink("hage doctor") + f" · {VERSION} (release)"]),
        "✓ daemon running",
        "✓ claude 2.1.3 records readable",
        "✓ notifications allowed",
    ]


def s_daemon(st, mark):
    head = mark[0] if len(mark) == 1 else None
    ts = "2026-12-28 17:40:02,113 INFO hage.daemon:"
    if head is None:
        body = [f"{ts} " + ln for ln in mark] + [f"{ts} hage {VERSION} (release) daemon started"]
        note = "# multi-line art in a log: every grep/tail reader sees it. Noise."
    else:
        body = [f"{ts} {head} hage {VERSION} (release) daemon started, pid 4121"]
        note = "# one-line form only; the daemon has no screen."
    return ["$ tail ~/.hage/daemon.log", *body,
            f"{ts} listening on ~/.hage/daemon.sock", "", st.dim(note)]


def s_readme(st, mark):
    return [st.dim("README.md code block (no colour on GitHub):"), "```text",
            *beside(_mark_cache["plain"], [f"hage {VERSION}"]), "```",
            st.dim("# README already shows the image lockup (#1240).")]


SURFACES = [
    ("version", "hage --version", s_version),
    ("help", "bare hage / --help", s_help),
    ("install", "install.sh end", s_install),
    ("web", "hage web start", s_web),
    ("doctor", "hage doctor header", s_doctor),
    ("daemon", "daemon log", s_daemon),
    ("readme", "README code block", s_readme),
]
_mark_cache: dict[str, list[str]] = {}


def render(variant: str, size: str, surface: int, st: Style) -> list[str]:
    name, note, fn = VARIANTS[variant]
    mark = fn(st, size)
    _mark_cache["plain"] = fn(Style(False, st.theme), size)
    key, label, sfn = SURFACES[surface]
    return [*sfn(st, mark), ""]


def status(variant, size, surface, st) -> str:
    name, note, _ = VARIANTS[variant]
    return (f"PROTOTYPE #1243  variant {variant} ({name}) · size {size} · surface "
            f"{surface + 1}/{len(SURFACES)} {SURFACES[surface][1]} · colour "
            f"{'on' if st.color else 'off'} · theme {st.theme}\n  {note}\n"
            "  ←/→ variant  ↑/↓ size  s/S surface  c colour  t theme  q quit")


def show_all(st: Style) -> None:
    for v, (name, note, fn) in VARIANTS.items():
        print(f"== {v} {name}: {note}")
        for size in SIZES:
            print(f"-- size {size}")
            print("\n".join(fn(st, size)))
        print()


def show_sheet(st: Style) -> None:
    """Each variant on one row, sizes S M L side by side."""
    import re

    for v, (name, note, fn) in VARIANTS.items():
        print(f"{v} {name}")
        cols = [fn(st, size) for size in SIZES]
        widths = [max(len(re.sub(r"\x1b\[[0-9;]*m", "", ln)) for ln in c) + 4 for c in cols]
        for n in range(max(len(c) for c in cols)):
            row = ""
            for c, w in zip(cols, widths):
                ln = c[n] if n < len(c) else ""
                row += ln + " " * (w - len(re.sub(r"\x1b\[[0-9;]*m", "", ln)))
            print(row.rstrip())
        print()


def interactive(st: Style) -> None:
    import termios
    import tty

    keys = list(VARIANTS)
    v, s, sf = 0, 1, 2
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while True:
            sys.stdout.write(ESC + "2J" + ESC + "H")
            sys.stdout.write("\n".join(render(keys[v], SIZES[s], sf, st)) + "\n")
            sys.stdout.write(status(keys[v], SIZES[s], sf, st) + "\n")
            sys.stdout.flush()
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                seq = sys.stdin.read(2)
                v = (v + {"[C": 1, "[D": -1}.get(seq, 0)) % len(keys)
                s = max(0, min(2, s + {"[A": 1, "[B": -1}.get(seq, 0)))
            elif ch == "s":
                sf = (sf + 1) % len(SURFACES)
            elif ch == "S":
                sf = (sf - 1) % len(SURFACES)
            elif ch == "c":
                st.color = not st.color
            elif ch == "t":
                st.theme = "light" if st.theme == "dark" else "dark"
            elif ch in ("q", "\x04"):
                break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def main(argv: list[str]) -> None:
    st = Style(sys.stdout.isatty() and not os.environ.get("NO_COLOR"), "dark")
    if "--no-color" in argv:
        st.color, argv = False, [a for a in argv if a != "--no-color"]
    if "--color" in argv:
        st.color, argv = True, [a for a in argv if a != "--color"]
    if "--light" in argv:
        st.theme, argv = "light", [a for a in argv if a != "--light"]
    if argv[:1] == ["--sheet"]:
        show_sheet(st)
    elif argv[:1] == ["--all"]:
        show_all(st)
    elif argv:
        v = argv[0].upper()
        size = argv[1].upper() if len(argv) > 1 else "M"
        keys = [k for k, _, _ in SURFACES]
        surfaces = range(len(SURFACES)) if len(argv) < 3 else [keys.index(argv[2])]
        for sf in surfaces:
            print(f"### {SURFACES[sf][1]}")
            print("\n".join(render(v, size, sf, st)))
    elif sys.stdin.isatty() and sys.stdout.isatty():
        interactive(st)
    else:
        show_all(st)


if __name__ == "__main__":
    main(sys.argv[1:])
