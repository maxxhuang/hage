# Inferred goals

hage infers a session's Subject (what the whole transcript is about) and its Activity (what the
recent turns do). It does not infer a goal or an intent. A request to guess what a session
"wants" or "should do next" is out of scope.

## Why this is out of scope

A goal is the one inference that nothing on disk shows. A stale Subject is still true of the past.
A wrong goal is a false claim about the future. See
[ADR 0001](../docs/adr/0001-inferred-prose-has-two-axes.md).

## Prior requests

- #281: inferred prose as a built-in extension
