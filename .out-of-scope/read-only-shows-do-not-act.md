# Features that show a fact must not also act on it

Some hage features are read-only on purpose. They show a fact and do not act on it:

- **Background jobs.** hage shows the commands that a session runs in the background. It does not
  stop them. No agent gives hage a route into its job table.
- **Skill uses.** hage shows the skills that a session used. It does not start a skill, and it
  does not look for skills that other sessions used.
- **Artifacts.** hage derives artifacts from a session. A person cannot pin an artifact as a note,
  because artifacts are derived and notes are written.

A request to add the action to one of these features is out of scope.

## Why this is out of scope

A read-only feature has no write path that can corrupt a session. The agent keeps its own tools
for the action. hage is the place to look, not a second control.

## Prior requests

- #369: Background jobs
- #443: Skill uses
- #327, #344: Artifacts
