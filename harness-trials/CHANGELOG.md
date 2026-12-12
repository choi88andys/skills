# Changelog

## 0.4.1 (2026-12-12)

- Add `GUIDE.md` for people who use Claude Code but do not write code: installing from the Claude Code window, what to say, the pieces that help without code, how a trial decides, what stays on the computer and how to remove it. The README links it at the top.
- A session-start offer now says what changes for the person, from each piece's new `plain` line, instead of how the piece works. `catalog list` carries the same line.
- A verdict notice says what the trial found and what happened to the piece, for example "it helped, so it stays on" or "no clear difference after the trial, so it is now off".
- The review skill answers people who do not write code in everyday words: what changes for them, no command names, paths or statistics unless asked, the commands run for them, and pieces that need no Git project first.

## 0.4.0 (2026-12-10)

- Add `subagent-questions`: a subagent task that lacks it gets one sentence telling the subagent to stop and return the question when a judgment call needs you, instead of choosing for you, and the main session is told what such a reply means. The task is changed in place, so the call is never refused. On a spec with two conflicting values, two of three subagents led with a guessed value without the sentence; with it, all three returned the question.
- Add `subagent-readonly`: a subagent's commit, push, merge, rebase, tag, or pull request, issue, release or repository write is refused, so what persists goes through the main session after it reads the report. Reads pass, and so does text that only names those commands.
- Both are offered once a project's sessions use a subagent, and run in Claude Code only.

## 0.3.0 (2026-12-10)

- Add `unbacked-claims`: at the end of a turn, a reply that says CI or tests passed, or promises later work, with nothing in the turn behind it (a CI query, a test run, an issue or a scheduled task) is recorded. A project starts in observe mode, which never blocks; `catalog enforce unbacked-claims --consent` sends such a turn back with the reason, at most twice, and `catalog observe` returns to recording. The test claim only ever records. A repository adds its own claims, such as a denied capability and the probe that settles it, in `.claude/capabilities.json`. Claude Code and Codex both run it.
- `catalog list` shows the piece's mode and what it recorded, and `review-block` accepts its blocks.

## 0.2.2 (2026-12-09)

- Keep the review skill under the default `skills/review/` folder and drop the explicit skills path for Claude Code. A plugin loaded through a symlinked local marketplace refused that path ("Path escapes plugin directory") and loaded no skill.
- Leave headless runs out of trials and counts: a session started by `claude -p` or the SDK joins no trial group, a Codex exec run is not measured, earlier samples of such runs are removed, and the runner beside the trial database is refreshed at session start.

## 0.2.1 (2026-12-09)

- Record the daily snapshot on a machine that uses only Codex. 0.2.0 skipped it when no Claude transcript folder existed.

## 0.2.0 (2026-12-09)

- Support Codex: the pieces chosen for a project run in Codex through the Codex manifest's hooks, an edit there is judged per file of its patch, a protection that would ask blocks instead (a Codex hook cannot ask), and test-outcome protection stays in Claude Code because Codex hooks carry no exit code.
- Count Codex sessions in the diagnostic report beside Claude's, split under `by_agent`; a child rollout is not a session of its own.
- Measure and offer only for the agents this machine uses (`environment`).
- Replace `quoted-rule-paths` and `live-rule-paths` with `rule-references`: a backtick path or a relative markdown link that points at nothing is counted, and a reference the current change broke stops the end of the turn, at most three times. Saved choices and offers move to the new entry.
- Offer the terminal formatting rules on Korean, Japanese and Chinese locales or after a complaint about broken characters; they stay available by name everywhere.
- Reword `commented-code`: delete obsolete code instead of commenting it out, and remove commented-out code on lines you change.

## 0.1.0 (2026-12-09)

- Offer the pilot catalog by project with explicit consent, a weekly offer cap, local block review and single-session assignments.
- Include credential, destructive-command, protected-write, primary-checkout and test-outcome protection. Add instruction-change notices, compaction checkpoints, answer-first replies, commit review and root-cause investigation.
- Check machine-read instructions and staged source with the basic rule catalog. Compare supplied originals and English alternatives locally under a named reference tokenizer.

- Add local Claude Code diagnostics, advisory hook trials, safety observation, daily verdicts and a user-controlled report card.
- Make local results available through the review skill in both marketplaces.
- Leave a symlinked or git-tracked settings file untouched: enrollment prints the change for its repository, and each machine starts the trial once that change is live there.
- Name the runner through `$HOME` in the wrapper, so a committed wrapper works on every machine and falls back to the original command where the plugin is absent.
- Pool one user's machines through an optional `HARNESS_TRIALS_SHARED` folder of counts.
