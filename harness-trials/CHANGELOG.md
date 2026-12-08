# Changelog

## 1.0.0 (unreleased)

- Add local Claude Code diagnostics, advisory hook trials, safety observation, daily verdicts and a user-controlled report card.
- Make local results available through the review skill in both marketplaces.
- Leave a symlinked or git-tracked settings file untouched: enrollment prints the change for its repository, and each machine starts the trial once that change is live there.
- Name the runner through `$HOME` in the wrapper, so a committed wrapper works on every machine and falls back to the original command where the plugin is absent.
- Pool one user's machines through an optional `HARNESS_TRIALS_SHARED` folder of counts.
