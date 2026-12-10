# Instructions for agents

Native apps (iOS, Android, desktop) are being built alongside normal feature
work, on separate branches. Before changing anything in this repository, on
any branch, read [docs/NATIVE_APPS_PLAN.md](docs/NATIVE_APPS_PLAN.md) and
follow its rules, in particular:

- Section 5: which branch holds which work, and committing before a branch switch.
- Section 6: rules for every agent (no staging, additive migrations only).
- Section 7: rules for feature work on `development`.

Run `git branch --show-current` at the start of every session and confirm it
matches the task.

Never run two agents at once in this checkout; agents never commit, stash or
switch branches (the user does).
