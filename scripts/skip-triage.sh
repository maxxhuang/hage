#!/bin/sh
# Exit 0 when the issue is part of a map (a label wayfinder:* or effort:*): it needs no triage.
# Reads the label names, one for each line, on standard input.
grep -qE '^(wayfinder|effort):' && exit 0
exit 1
