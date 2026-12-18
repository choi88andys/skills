# Roadmap

## Measure existing pieces

Begin with local diagnostics, an opt-in trial for an existing advisory hook, a fixed assignment per session, and a human-visible verdict. Apply the same trial to a newly generated piece once the user accepts it. Keep protective pieces enabled throughout and audit blocks and reviewed false positives. A user's stated goal is a display target. Their keep-or-remove choice takes precedence for style.

Measure silently each active day. Decide as soon as the evidence supports a difference and record no effect after four weeks without a clear result. Roughly one in five sessions holds the piece out. Deliver one line for a proposal or verdict and let people inspect saved conclusions later. Keep session-start notes out of model context. Keep all conversations local. A user can inspect the numbers-only card and choose whether and where to share it.

## Generate new pieces

The opt-in personal Skill pilot in [README.md](README.md#personal-skill-pilot) covers locally composed advice. Its replay measures agreement with normalized historical choices. The [full task pilot](README.md#local-task-history) has its own consent. It supports local model analysis, isolated Python transformations, paired task replay, review and reversible trials. A comparison covers the supplied text artifact and reference, with model judgments labeled separately. Broader interactive tasks that need remote services or device state remain outside this offline worker.

The [native CSV Skill](README.md#native-csv-skill) is a project-specific adapter outside the shared catalog. Keep generated programs in the isolated worker. Use [task fixtures](README.md#task-fixtures), [reversible advice changes](README.md#review-personal-advice) and [weekly impact](README.md#weekly-impact) to evaluate candidate improvements. Treat simulated and live results separately.

## Catalog and later candidates

The catalog provides starting choices. Port candidates independently after checking for personal paths, private infrastructure and organization-specific assumptions.

- Safety: dangerous-command protection, secret-leak protection and optional protected-branch writes.
- Concurrent work: a worktree per session, main checkout protection and cleanup after merge.
- Verification: checking test outcomes before completion and checking unsupported capability claims.
- Context: compaction checkpoints, per-prompt retrieval and instruction-change notices.
- Friction: permission audits and a preference for taking reversible defaults. The defaults piece depends on both command and secret protection and must be evaluated against user reversals. It ships with a send guard: a message other people will read, such as chat, mail or a tracker comment, stays a draft until the user's latest message asks to send it. The two hold one boundary, where the agent stops and where it keeps going, and an instruction alone does not hold it.
- Communication: an experimental answer-shape preference with a user override.
- Skills: commit review, code review, investigation and session handoff.

Exclude company workflows, private messaging and tracker rules, account routing, cross-session coordination services, device control, host-specific operations and the model-context session-start digest.

## Pilot decisions

The pilot used the working name `harness-trials` from release channel 0.1.0 to 0.11.1. From 0.12.0 the plugin is `self-improving-harness`, after the maintainer's agenda of the same name. Participants start with local measurement and the bundled catalog. The colleague roster remains open. Participants may send a numbers-only card to the maintainer themselves. Revisit any shared reporting service after the pilot. Enable automatic generation of executable pieces for colleagues only after the maintainer's pilot demonstrates the full loop.

The pilot entries and their checks live in `scripts/catalog.py` and `scripts/basic_rules.py`. Later candidates are worktrees per session, post-merge cleanup, per-prompt retrieval, permission audits, reversible defaults (their send guard shipped in 0.5.0), broader code review and session handoff. Keep additional basic rules for later waves as their signals become measurable. Further basic rules wait for the maintainer's selection: the pilot's candidate list is reviewed rule by rule before any of them ships.

Since 0.11.0 `autonomy` lets Claude Code and Codex work without permission prompts, with the plugin's checks working in every folder in their place, `fill-gaps` keeps a draft to the files it was given, and `plain-words` hands over one-line tips at the moment a feature helps. 0.10.1 made every piece that reads commands read Claude Code's PowerShell tool on Windows, 0.11.1 made the first start after an install open the new registry from every startup hook, and 0.12.0 renamed the plugin to `self-improving-harness`.

Since 0.10.0 eleven pieces cover checking results, office files and documents for other people, and spreadsheet-check names what a rewritten workbook dropped. Where two candidates acted at the same moment on the same thing they became one piece (keep-originals keeps received spreadsheets and asks for tracked changes in someone else's Word document); pieces that act at different moments stay apart, and at a turn end only one piece sends Claude back. Filling only from supplied sources and marking gaps as needing a check came in 0.11.0 as `fill-gaps`, which also labels an inference, as the maintainer's own harness does.

Since 0.9.0 five pieces cover habits for starting and carrying on a conversation: `work-folder`, `fresh-start` (which retires once the person starts new conversations themselves), `wait-alerts`, `routines` and `standing-rules`. Windows notifications run through Windows PowerShell's toast API and wait for a first check on a Windows PC. A store of lessons shared across folders, like a per-prompt retrieval, stays out until the same instruction is seen across folders; Claude Code's auto memory covers one folder.

Since 0.8.0 four pieces cover how work is handed over, from the maintainer's review of sourced basic pieces: `about-me`, `restate-goal`, `samples-first` and `brief-first`. about-me is offered to everyone once, whatever the folder's Git or instruction files say, because a setup tells little about who reads the replies; the developer terms in Claude's replies are shown as its evidence and never decide the offer. The tips at the end of that candidate list came in 0.11.0 with `plain-words`.

Since 0.7.0 `repeated-commands` keeps a long command Claude types out session after session as a script. Its offer and its effect read the same records: commands typed out in three or more sessions of a project within 30 days, and hinted commands that a later session typed out again.

Since 0.6.0 every offer states what it rests on and takes yes, later or never, with Chrome's growing cooldown for later; the offers come one at a time, the bundled first offer is gone, and the maintainer chose to leave privacy pieces such as masking resident registration numbers out of this plugin. A detector that only knows a fact about the folder (Git or not) could become one that counts a need, although ordinary commands alone proved insufficient for dangerous-command and were removed from offers in 0.13.0; more basic pieces for people who do not write code wait for the maintainer's selection from a sourced candidate list.

Since 0.5.0 people who do not write code get pieces of their own, chosen for two kinds of work in a folder without Git: spreadsheets exported from accounting software, and documents. file-history, send-guard, spreadsheet-check, reply-language and plain-words ship with a first-run welcome, Korean words and Windows support for Claude Code. Two waits remain. Codex on Windows runs hooks in PowerShell with an empty `PATH` (openai/codex#66000, open as of 2026-12-12); support it once that is fixed. Cowork reads plugins from the account and runs tasks in the cloud, and plugin hooks are reported not to run in cloud sessions (anthropics/claude-code#107077, open as of 2026-12-12); support it once they do. A per-prompt clock waits for the maintainer's own turn-clock trial: Claude Code already gives the date.

Since 0.4.0 two pieces cover Claude Code subagents: a task gets the sentence that makes a subagent return a question instead of choosing, and a subagent cannot commit, push or write to GitHub. Codex is left out until its hooks can read a subagent's task and name the subagent behind a command.

Since 0.3.0 `unbacked-claims` checks unsupported claims at the end of a turn. Two parts come next. Propose a repository's own entries from the user's transcripts: a denied capability that a later command contradicted, with that command as the probe. Give a promise a local home for users without a tracker: each follow-up names when it comes back (a date, a topic or a ticket) and shows only then, in its own project, so nothing piles into a list shown at every start; a follow-up that cannot name its trigger is dropped.

Since 0.2.0 both Claude Code and Codex run the chosen pieces and count sessions. Trials of the user's own hooks remain Claude Code only, because they wrap entries of Claude's settings file.

## Catalog delivery

Consent belongs to a single entry and project on this machine. The nearest Git root defines a project, or the working directory outside Git. The dispatcher reads local choices. Bundled instructions add context only when their trigger matches an enabled entry. The catalog itself adds no per-entry startup instructions.

Show one human-visible offer at a session start, after any outstanding verdict. The rolling weekly limit lives in `scripts/catalog.py`. A reply applies only to the first user prompt in the proposing session. The review skill also supports browsing and explicit choices. Protective entries record blocks and human-reviewed mistakes, computed checks report their observations, and advisory entries share the existing session assignment and deadline. Allow one active catalog trial per project. Keep its cohorts local. A direct keep or disable decision takes precedence.
