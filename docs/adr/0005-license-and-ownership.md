---
status: accepted
---

# hage is MIT, and Max Huang holds the copyright

Max Huang wrote hage at home and holds its copyright. The license is MIT, and its line is
`Copyright (c) 2026 Max Huang`. The year is the year of the first commit (2026-09-04). Decided in
[Grilling: the copyright holder for the MIT license](https://github.com/maxxhuang/hage/issues/452).

## Considered options

- **The employer holds the copyright, after a release review.** Rejected: hage was written at home,
  so no employer review is needed.
- **`2026-present Max Huang and the hage contributors`** (nanobot's form). Rejected: under MIT, each
  contributor keeps the copyright of their own code, so the extra words have no legal effect.
  ruff and mattpocock/skills name one person.
- **The handle `maxxhuang`.** Rejected: a legal name is clearer as a copyright holder.

## Consequences

- The holder's name may appear in three tracked files: `LICENSE`, `app/pyproject.toml` `authors`
  and this ADR. Cross-cutting concern 21 lists this exception.
- The commits still carry the work email address until the history pass of the map
  [Go public](https://github.com/maxxhuang/hage/issues/451). The email does not change the holder.
