#!/usr/bin/env python3
"""Cut the #404 sample with the #252 sampler, and keep each turn's transcript path and turn index.

    python3 -I sample404.py SAMPLER.py OUT.jsonl --claude 160 --agy 60 --per-file 3
"""
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location("tes", sys.argv[1])
tes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tes)


def keep_path(fn):
    def wrapped(recs, path, n, last):
        t = fn(recs, path, n, last)
        t.update(path=path, turn=n)
        return t
    return wrapped


tes.claude_turn = keep_path(tes.claude_turn)
tes.agy_turn = keep_path(tes.agy_turn)
sys.argv = [sys.argv[0]] + sys.argv[2:] + ["--omp", "0"]
tes.main()
