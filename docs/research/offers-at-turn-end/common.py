"""Shared helpers for the #404 scripts. Reads keys at run time only; never writes them."""
import json
import os
import re

WINDOW = 8000  # #255: read the final text from the end, up to 8000 characters


def tail(text, n=WINDOW):
    return text if len(text) <= n else "…" + text[-n:]


def jev_key():
    for k in ("JEV_API_KEY", "TYPESAFE_API_KEY"):
        if os.environ.get(k):
            return os.environ[k]
    rc = os.path.expanduser("~/.zshrc")
    for line in open(rc, errors="replace"):
        m = re.match(r"\s*export\s+(JEV_API_KEY|TYPESAFE_API_KEY)=['\"]?([^'\"\s]+)", line)
        if m:
            return m.group(2)
    return None


def load_turns(path):
    return [json.loads(l) for l in open(path)]


def load_labels(path):
    out = {}
    for line in open(path):
        if line.startswith("#") or not line.strip():
            continue
        f = line.rstrip("\n").split("\t") + ["", "", "", ""]
        out[int(f[0])] = dict(main=f[1], offers=f[2] if f[2] else "-", lgate=f[3] == "Y", note=f[4])
    return out


def jsonl(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path) if l.strip()]
