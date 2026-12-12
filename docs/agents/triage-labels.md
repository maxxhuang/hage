# Triage Labels

The skills speak in terms of five canonical triage roles. This file maps those roles to the actual label strings used in this repo's issue tracker.

| Label in mattpocock/skills | Label in our tracker | Meaning                                  |
| -------------------------- | -------------------- | ---------------------------------------- |
| `needs-triage`             | `needs-triage`       | Maintainer needs to evaluate this issue  |
| `needs-info`               | `needs-info`         | Waiting on reporter for more information |
| `ready-for-agent`          | `ready-for-agent`    | Fully specified, ready for an AFK agent  |
| `ready-for-human`          | `ready-for-human`    | Requires human implementation            |
| `wontfix`                  | `wontfix`            | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

## Judge every issue against SCOPE.md

Before you apply a label, judge the issue against [`SCOPE.md`](../../SCOPE.md).

- An issue that fails the bar, or that matches a file in [`.out-of-scope/`](../../.out-of-scope/),
  gets `wontfix`. Close it as "not planned" with a link to that file.
- An issue that the bar cannot judge gets one round of questions and `needs-info`. With no reply
  in 14 days, close it.
- When you reject a new idea that other people may file again, add a file to `.out-of-scope/` and
  link it in `SCOPE.md`.
