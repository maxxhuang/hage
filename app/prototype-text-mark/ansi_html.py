"""PROTOTYPE (#1243): render text_mark.py's ANSI output to HTML, to screenshot it."""
import html, re, sys
bg, fg = ("#101318", "#f4f1ea") if sys.argv[1] == "dark" else ("#fbf9f4", "#14161a")
out, style = [], {}
for tok in re.split(r"(\x1b\[[0-9;]*m)", sys.stdin.read()):
    m = re.fullmatch(r"\x1b\[([0-9;]*)m", tok)
    if m:
        p = [int(x) for x in m.group(1).split(";") if x] or [0]
        i = 0
        while i < len(p):
            c = p[i]
            if c == 0: style = {}
            elif c == 1: style["font-weight"] = "bold"
            elif c == 2: style["opacity"] = ".55"
            elif c == 39: style.pop("color", None)
            elif c in (38, 48) and p[i + 1] == 2:
                style["color" if c == 38 else "background"] = "rgb(%d,%d,%d)" % tuple(p[i + 2:i + 5]); i += 4
            i += 1
        continue
    if tok:
        css = ";".join(f"{k}:{v}" for k, v in style.items())
        out.append(f'<span style="{css}">{html.escape(tok)}</span>' if css else html.escape(tok))
print(f'<html><body style="margin:0;background:{bg};color:{fg}"><pre style="font:15px/1.2 Menlo,monospace;padding:16px;margin:0">{"".join(out)}</pre></body></html>')
