---
name: review
description: Inspect local Claude Code hook trials, diagnose re-asks or hand-backs, respond to a pending harness trial proposal, or keep, remove or restore a measured hook.
---

Resolve `scripts/app.py` relative to this installed skill's parent directory. Use Python 3.9+ with `-B`. Run `status` for conclusions, `diagnose` for a date range, or `card` for a shareable preview. A null permission count means that the window lacks coverage. State both group sizes and describe “no effect” as no clear difference within the trial window. A user's target is for display.

On a reply to a trial proposal, use `pending` to identify its settings file, event, metric and exact command. On a refusal, run `decline PIECE`. Before enrollment, inspect the named hook locally to establish that it only supplies optional advice. Any protection, approval, verification, or mixed-purpose command belongs in observation only. If effects cannot be established, leave it in place. To look at other existing hooks, use `inventory --settings FILE`.

For an eligible command, consent covers a specific settings file and hook, skipping approximately one session in five, the chosen outcome, and automatic retirement if the result is worse or inconclusive after four weeks. Ask in one line unless that proposal already received a yes. Use `enroll PIECE --settings FILE --event EVENT --command COMMAND --metric METRIC --consent-advisory` with the original command as one literal argument. The optional `--goal` is a display target. When the settings file is a symlink or tracked by git, `enroll` edits nothing and prints `managed`, the wrapped `command` and a `patch`: make that change through the managing repository the way it takes any change, for example a reviewed pull request, never by editing its checkout in place. The trial starts on each machine at its next session after the change is live there. `restore` prints the reverse change the same way. Safety observation reads block records with `observe-safety PIECE --command COMMAND --ledger FILE --rule RULE`.

Honor an explicit preference with `choose PIECE keep` or `choose PIECE remove`. Use `restore PIECE` to put the original command back into its settings file. Share only the numeric card the user has reviewed, through a destination they explicitly authorize. Keep transcripts and settings on the machine.
