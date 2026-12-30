# Self-Improving Harness

Find out whether an optional Claude Code hook helps on your machine. Each trial compares sessions that receive the hook with a random group that skips it. The plugin also counts requests for another explanation, simple hand-backs, and observed permission notifications.

**Not a developer?** Start with [Self-Improving Harness without writing code](GUIDE.md) ([한국어](GUIDE.ko.md)): how to install it in a terminal, what to say to Claude or Codex, and what each result means, in plain words.

## Install

Open Claude Code in a project on macOS, Linux or Windows with Python 3.9 or later. On Windows install Git for Windows too: Claude Code runs this plugin's hooks in Git Bash, and `scripts/run.sh` starts the plugin with `py -3` or `python` there, because `python3` is often the Microsoft Store shortcut. Claude's own commands there mostly go through Claude Code's PowerShell tool, and the pieces read them as they read Bash commands. Run these two commands in the Claude Code prompt:

```text
/plugin marketplace add choi88andys/skills
/plugin install self-improving-harness@skills
```

Restart Claude Code, then enter `/self-improving-harness:review` and ask “Which pieces would help in this project?” You can inspect every entry and turn one on or off by name. Installation starts local measurement. Each catalog piece waits for your consent. Git, Bash and Perl are required for the repository and shell protections. To leave the pilot, restore any existing hooks you enrolled, then use `/plugin uninstall self-improving-harness@skills`.

## What you can try

- In a folder without Git, keep earlier versions of its files and undo Claude's last turns (`file-history`), send a message other people receive only when asked (`send-guard`), check what a change did to an Excel or CSV file (`spreadsheet-check`), and answer in the language the user writes (`reply-language`, not offered where Claude Code's language setting or the instruction files already name the reply language).
- Protect work before a risky command or push, keep protected branches and their primary checkout intact, or require a successful test result after changes.
- Receive a notice when loaded instructions change, save decisions through compaction, try answer-first replies, review a commit or investigate a bug.
- Keep a long command Claude types out session after session as a script file in the project (`repeated-commands`): once the same command shape ran in three sessions of the project within 30 days, a session that runs it again tells Claude to save it as a script and run that. Only a hash of each command's shape is kept.
- Hand work over the way Anthropic's and OpenAI's guides advise: tell Claude once what you do and which programs and units you use (`about-me`, asked once per computer when no global work profile is supplied; its note sits between markers in the user-level instruction file of each agent here), have it say in one line what it understood before starting a short request (`restate-goal`), change and check two or three files or rows before the rest (`samples-first`), and answer multiple-choice questions into a BRIEF.md before a plan or PRD (`brief-first`). The latter three are offered on what was counted here: corrections, bulk changes or plans asked for without a file. Only counts are kept. Developer vocabulary remains visible as a diagnostic in `catalog list`.
- Keep good habits for starting and carrying on a conversation: start in a folder made for the job (`work-folder`), move to a new conversation after two failed corrections or for unrelated work (`fresh-start`, until you do it yourself), get a desktop notification when Claude asks for permission or finishes (`wait-alerts`), keep month-end steps as a routine file (`routines`), and write a repeated instruction into the folder's instruction file once (`standing-rules`). Each is offered on what was counted here, and only counts and hashes are kept.
- Check results and protect work files: a reply that names what it changed (`change-receipt`), a source and a date for tax and law answers (`cite-law`), numbers from scans checked against their printed totals (`scan-totals`), no writes to a file open in Excel or Word (`excel-open`), originals kept and results in new dated files, tracked changes in someone else's Word document (`keep-originals`), totals over a whole file read only in part (`whole-file`), cell colors turned into a column (`color-meaning`), money rounded by the user's rule with Decimal (`money-rounding`), a note to install pdftoppm for long PDFs (`pdf-tools`), the reader stated before a draft (`reader-first`), and a fresh read before sending (`fresh-eyes`). `spreadsheet-check` also names dropped sheets, comments, drawings and formats.
- Work without permission prompts, with the plugin's checks in their place (`autonomy`, asked once per computer): Claude Code starts in bypass permissions mode from the user settings, and Codex on macOS and Linux with full access; `dangerous-command` and `send-guard` then work in every folder, and `file-history` in every folder without Git (in the home folder, at a drive's top and in a folder over its copy budget, it keeps each file Claude edits); turning it off puts back the replaced settings. Keep a draft from given files to those files, with a missing fact left as [확인 필요] (`fill-gaps`), and get a one-line tip, once per conversation, when a Claude Code or Codex feature would help (with `plain-words`).
- Catch a reply that says CI or tests passed, or promises later work, when nothing in the turn backs it. It records only, until you turn blocking on after reading what it recorded.
- Check project instructions for stale paths, duplicate rules, formatting and other mechanically detectable problems. Inspect the file and line for each match before deciding what to edit. With `rule-references` on, a path or relative link in the instructions that the current change broke stops the end of the turn; one already broken on the default branch does not.

Pieces are offered one at a time at a session start, at most two in a week, each with what it rests on: what the plugin counted here, such as requests to fix something or spreadsheet edits, then a source or a measurement where one says why the piece helps. A piece counted here comes before one offered for a fact about the folder. An immediate `yes` turns a bundled piece on, `never` stops offering it, and `later` or a bare `no` offers it again after 2 hours, a day, a week, then every 4 weeks. A different work request leaves the offer answerable by name in the same session. A later bare yes cannot enable the piece. A named refusal may be followed by another work request. The same retry schedule applies to unanswered offers that expire after 2 hours. That is Chrome's cooldown for a sign-in prompt the person closed ([Chrome docs](https://developer.chrome.com/docs/identity/fedcm/customization), `permission_decision_auto_blocker.cc` in Chromium). Personal Skill and own-hook trial proposals still take an immediate answer to the exact proposal.

The computer remembers your answer across projects, including earlier decisions. A yes stops repeat offers and enables only the current repository. Later waits across projects. Never stops the question everywhere. These choices stay in the local registry. The plugin draws recommendations from local activity and sends the displayed folder names and reasons to the current agent.

For eligible Git advice, the menu numbers the current repository first, then up to five other repositories with matching activity in the past 30 days. Verified linked worktrees count once. The agent checks the same conditions again when you answer.

- Reply **here only** or **yes** for just this repository, including its linked worktrees.
- Reply **recommended** for the displayed list or **select 1,3** for specific numbers. The numbers refer to the list you saw.
- Reply **auto apply** for the displayed list plus other eligible Git repositories on this computer when you next visit them with recent evidence. Each enrolled repository has its own trial. Explicit local choices take precedence. A project running another trial waits for that trial to finish.

These scope replies require an immediate answer. Permission settings, file history and test commands keep their own consent. Use `catalog disable ID --project DIR` to opt one folder out. Use `catalog disable ID --everywhere` to disable a project feature on this computer, cancel future activation and stop its offers. Manual enablement remains available. The catalog lists future activation as `auto` and a choice shared from a linked checkout as `inherited`.


A nonempty global work-profile section (such as `## About me` or `## Work context`) also suppresses the `about-me` offer. The interview is also skipped when every global instruction file is managed separately and the plugin cannot save to any of them. For instructions that already supply the work context, put `<!-- self-improving-harness:about-me provided -->` on its own line in the global instruction file or an imported Claude Code instruction file. To stop any bundled offer explicitly, ask for it by name or run `catalog never ID --project DIR`.

Protective checks cover recognized Claude tool calls and Git objects within the local scan budget. An opaque command or oversized transfer may require separate inspection. The audit shows which decisions you have reviewed. Advisory trials compare session outcomes such as requests for clarification. One catalog trial can run at a time in a project. Computed checks can run together.

## How automatic offers are selected

The agent must support the piece. The initial setup window starts at the first offer in a folder. During that window a missing protection can be suggested before any incident. A postponed offer keeps its retry schedule. Ordinary shell calls never establish a need. For workflow suggestions the default is repeated evidence in the same project. The thresholds and exceptions for direct findings, explicit preferences and detectors that already require repetition live in `scripts/catalog.py` (`SETUP_WINDOW`, `REPEATED_NEED`, `DIRECT`, `eligible`). Manual choices and enforcement are independent.

An external harness can declare overlap without the plugin executing or guessing the behavior of its hooks. Put `self-improving-harness.json` beside the script registered in the agent's user-level PreToolUse configuration. For example, for a Bash matcher calling `bash /opt/tools/protect.sh` use this file.

```json
{
  "protect.sh": [
    {"matcher": "Bash", "pieces": ["dangerous-command"]}
  ]
}
```

The file maps script names to lists of rules. The tool matcher and argument list (`args`, empty by default) must match exactly. For a dispatcher, `target` names a sibling script that must exist and be one of the arguments. Optional `requires` values are `protected-default` (the project's `.claude/policy.json` protects its default branch) and `primary-worktree` (also requires a worktree). Unknown conditions, missing files and ambiguous local policy overrides leave the offer available. This declaration suppresses a suggestion only. It does not certify equivalent protection, enable a piece or turn one off.

## Start a pilot

Requires Python 3.9+ and a Unix-like host. From the marketplace checkout, launch:

```sh
claude --plugin-dir "$PWD/self-improving-harness"
```

Measurement starts with the session. The first time the plugin recognizes a time, clarity, or hand-back hint, it can offer a trial. Reply to the proposal in chat. For other hooks or to view the latest results, ask Claude to review your hook trials, or use `/self-improving-harness:review`.

## Codex

Install the plugin from the same marketplace in Codex to run the pieces you chose for a project there too, and to count Codex sessions in the diagnostic report (`by_agent` splits Claude and Codex). Choices are stored per project on this machine, so a piece enabled in either agent applies to both. The plugin measures and offers only for the agents this machine uses; `scripts/app.py environment` shows what it found. Codex differs in five ways:

- A Codex hook cannot ask you, and an ask there would let the call run, so a protection that would ask blocks instead and tells you how to decide.
- The test-outcome protection needs a command's exit code, which Codex does not report to hooks, so it runs in Claude Code only.
- Codex shows the welcome and offers as a warning line at a session start. Catalog offers also reach the model as SessionStart context, so it can answer questions about the offer. Use the review skill in either agent to inspect or change choices.
- Codex on Windows runs hooks in PowerShell, and its open issues include hooks started with an empty `PATH` (openai/codex#66000), so this plugin supports Codex on macOS and Linux only.
- The subagent pieces (`subagent-questions`, `subagent-readonly`) run in Claude Code only: a Codex hook can neither read a subagent's task nor tell which subagent ran a command.

Codex runs plugin hooks only after you trust them. Untrusted hooks are skipped without a warning, so confirm the trust prompt when Codex shows it.

Use the review skill to enroll an existing synchronous Bash command hook that only supplies optional advice. The settings edit requires consent and targets one exact command at one event. A safety hook stays on in every session. To count its blocks, point the safety observer at its local JSONL log and rule name. It counts records with `verdict: "block"` and counts known wrong blocks among those explicitly labeled with a boolean `wrong_block`. Unreviewed blocks stay visible in the difference between total and reviewed.

## What a verdict means

New commit-review trials count user corrections and investigation trials count reports of a recurring symptom. These are session-level proxies for rework. Existing trials retain their selected metric. A short approval after a recognizable request to send, delete or deploy is excluded from hand-backs. An explicit change of topic can exclude a request for a simpler explanation. Both filters are heuristic.

A session stays in one group for the duration of a trial. Its first measured close counts once if the assistant responded after assignment, including when the user needed no follow-up. The outcome is whether an eligible, completed session had at least one selected event after enrollment. The events available for a custom hook are a re-ask, a hand-back, or a turn with a direct Bash clock query. The diagnostic report also gives turn-level counts. A re-ask and a hand-back use different denominators. The detectors recognize English and Korean patterns and can miss other phrasing.

The background job reads a closed session's transcript locally. It compares the two groups at most once per elapsed trial day. The two-sided Hoeffding bound splits the error budget across the possible looks; its constants and deadline live in `scripts/runner.py` and `scripts/trials.py`. A clear difference can end a trial early. At four weeks the next evaluation records “no effect” if the difference is still unclear. Small samples and missing session-end events reduce the chance of detecting an effect. The result includes measured sessions per group and the total assigned.

A favorable verdict leaves the hook enabled. An unfavorable or inconclusive verdict retires it by skipping the enrolled command. The settings retain the original command for recovery. An explicit keep or remove choice overrides the measurement. Use `restore` before removing the plugin to undo a settings edit. A missing runner or unavailable registry falls back to the original command.

## Settings that a repository manages

A settings file that is a symlink, or that git tracks, belongs to a dotfiles repository or a team, so the plugin never edits it in place. `enroll` registers the trial as pending and prints the change instead: the wrapped command and a one-line patch to make through that repository's normal review. Each machine starts the trial at its next session once the change is live there, including machines that never ran `enroll`. `restore` likewise prints the reverse change; the trial ends at once, and its runner runs the original command until the change lands.

The wrapper finds each machine's runner through `$HOME` and the data directory variables, never an absolute path. On a machine without the plugin, or without Python, it runs the original command unchanged.

## Several machines of one user

Set `HARNESS_TRIALS_SHARED` to a folder the user already syncs between their own machines, such as a directory in their dotfiles repository. Each machine writes its arm counts there under its host name, with no command text, path or transcript, and every verdict pools the counts of all of them, which shortens a trial. Syncing the folder is the user's own job; the plugin never commits or uploads it. Without the variable each machine judges alone.

## Review the existing harness

Use `python3 -B scripts/app.py learn audit --project DIR` for a read-only inventory of instructions, rules, Skills and hook registrations. Add `--include-user` to include user-level files and installed plugin caches. A repeated registration can belong to a different agent or plugin version. Check scope before consolidating. Generated instructions stay separate from the source. The result includes locations, sizes, fingerprints and any scan limits reached. It omits hook commands and instruction text.

After enrolling referenced examples, add `--measure` to compare the largest eligible units or use `learn ablate --item ID --project DIR` for a specific rule or Skill. Each comparison replays the tasks through a local model with and without that unit. A token gain with no missed reference earns a removal recommendation for human review. This estimate applies only to the sampled tasks and this local model. Hook commands are never run by the audit. Use the advisory hook trial for live evidence and the safety audit for protection mistakes.

## Learning across Git worktrees

Add `--worktrees` to `improve start --project DIR --consent` for labels or `learn start --project DIR --consent` for full tasks. Use the primary checkout as DIR. Each pilot requires a separate choice. Include the agreed capture options again when expanding an existing enrollment. Without an explicit expansion existing enrollments stay local. These settings live in the local registry and do not change Git config or tracked files.

Sharing covers current and future linked worktrees registered with that checkout on this machine. The plugin checks the primary Git directory's identity and both directions of the link. Another clone, a submodule or a worktree with its own enrollment stays independent. Existing histories are not merged. Stopping an independent worktree enrollment keeps it off for the lifetime of the current shared enrollment. Use the corresponding inspect command in a worktree to see the primary and current paths. Change or stop a shared enrollment at its primary checkout. Stopping clears that pilot's shared history and ends sharing.

Shared worktrees use the same capture preferences, approved learning trials, proposals, background analysis and weekly summary. Named inputs and outputs always come from the active worktree. A task started in one checkout cannot take its answer from another. Protection settings, audits, advisory file edits, execution policies, native installations and write permissions remain checkout-specific. Review operations on physical files in their own checkout.

## Local task history

Run `python3 -B scripts/app.py learn scores --project DIR` for per-piece criteria, events, reviewed blocks, check trends, trial arms and independent task outcomes where available. Missing judgments stay unknown. Several pieces can contribute to one answer.

The personal Skill pilot below collects labels. A separate `learn start --project DIR --consent` enables local imports. Add `--capture` only with consent to save future requests, final replies, follow-up text and tool names. Optional repeated `--input NAME` and a single `--output NAME` read named text files in the project at prompt and completion. A recognized credential or oversized example is skipped. The filter cannot identify all secrets. Use only approved nonsensitive projects. Inspect counts with `learn inspect --project DIR` and clear the local task history with `learn stop --project DIR --consent`.

Use `learn import --file FILE --project DIR --consent` with a JSON array of examples. Each contains a session label in `session`, a `request` and the actual `result`, with optional `inputs` (filename to text), `feedback` and `expected` text. A user can supply a missing independent reference once via `learn reference --case ID --file FILE --project DIR --consent` or by replying `Expected output: ...` or `정답: ...`. The retention and size limits live in `scripts/learning.py`.

Use `learn design --project DIR` to analyze enrolled work with a local model. One task family is proposed per run. The author sees excerpts from earlier sessions, including feedback outside the catalog vocabulary. It must cite multiple observed cases and supply literal triggers from their requests. Other sessions remain sealed for replay. The draft can contain original instructions and a Python function. Design alone never runs or installs the function.

The default backend uses Swift and Apple Foundation Models when available. For an offline alternative set `HARNESS_LOCAL_GGUF` to an absolute path to a trusted local GGUF file and install `llama-cpp-python` in the selected interpreter. No remote fallback is configured. See `scripts/local_model.py` for per-run and rolling project limits. A failed model call consumes its reservation. A completed diagnosis survives author timeouts.

## Replay real tasks

Run `learn replay --project DIR` after enrolling local examples. A fresh local inference session answers each selected request with its original file inputs. The comparison arm gets the proposed instructions or executes the generated transformation. Timings include worker startup. The scorecard measures task execution, including inference tokens and local API charges. Authoring, training repairs and evaluation are separate work. This compares local backends, without reenacting network activity, production changes or the original agent's tool calls.

Python transformations require Docker and a trusted, already installed `python:3.12-slim` image. Each run uses the pinned image ID and a fresh unprivileged container, with no project mounts or external network, a read-only root and resource limits. Inputs arrive via stdin. The host retains the reference and only accepts a bounded text result. A missing runtime stops execution. An instruction-only Skill needs no Docker.

An independent reference takes priority. Otherwise the judge gets both artifacts in two orders in separate local sessions and must agree. This second method is a model estimate. The training partition alone can supply repair feedback. A held-out task, successful candidate results and a correctness or token gain are required. See `scripts/replay.py` for the selection and promotion tests. Completed comparisons are cached for retries on identical evidence.

## Use a learned Skill

Add `--auto` to the agreed `learn start` command for background discovery and replay at an active session start. The daily attempt is independent of the label pilot. Check `learn inspect --project DIR` for its last status. The next session can invite review of a successful comparison. Approval always names the exact candidate. Use `learn preview --project DIR` to see the code and report, then `learn approve --candidate TOKEN --project DIR --consent` only after review. A changed reference or a newer matching task invalidates the proposal. A replacement compares against the currently approved implementation with the same triggers.

With capture enabled, matching requests trigger the approved version on the agreed inputs. Only a bounded output reaches the agent, as untrusted data. Without capture, invoke it on demand with `learn apply --file FILE --project DIR` and a JSON object containing `request` and optional `inputs`. Direct runs do not enroll a session. Matching live sessions follow the same holdout and retirement rules as the personal pilot. Use `learn keep`, `learn remove` or `learn rollback` with `--project DIR --revision NUMBER --consent`. Stopping full-task learning also clears these versions, their reports, drafts and stored examples. The two opt-ins and their histories are separate.

## Execution preferences

Use `learn capabilities --project DIR` to check command availability and count visible Skills and hook registrations. Add `--include-user` to scan user settings. An agent can report exposed tool categories with repeated `--exposed`. Historical use, files on disk and executable names cannot establish current access. No connected accounts or devices are queried.

`learn policy --project DIR` shows the default. In an enrolled project add `--mode sandbox|manual|automatic --consent` to change it. Add `--revision NUMBER` for a learned version override, or use `--mode inherit` to return to the default. Existing approvals start in sandbox. Manual requires consent per operation, automatic requires a separate resource grant. Preferences alone never authorize writes. `learn revoke --project DIR --consent` resets the project and all overrides to sandbox. Add a revision to revoke only that version. Changing a setting invalidates prior approvals for that scope. `learn start --auto` only schedules analysis and replay.

## Native CSV Skill

The first adapter supports stable CSV deduplication on POSIX filesystems with hard links. It needs a locally approved executable revision, a local Docker daemon and the pinned image. Start in a disposable project with nonsensitive data. Use the installed plugin's trusted `python3 -X utf8 -B scripts/app.py` before each command below, and add `--project DIR` to each. In a Git checkout DIR resolves to its repository root.

1. Replay examples with a header and repeated rows, review the candidate and approve that version as described above. Use `learn inspect` to find its revision. Set `learn policy --revision N --mode manual --consent` for the first run.
2. Use `learn native-plan --revision N --input source.csv --output reports/clean.csv`. Choose one root file and a different new CSV in the root or an existing direct subdirectory. Use simple names with letters, digits, underscores, hyphens or spaces. Review the project, paths, permissions, mode and both proposed Skill files. Repeat with `native-install` in place of `native-plan`, adding `--candidate TOKEN --consent` only after confirmation. This authorizes reading that named input on invocation. In automatic mode it also permits future invocations on changing contents at that path to create the named output whenever absent.
3. Start new Claude Code and Codex sessions. Look for the returned name in the project Skills. The fixed instructions in `.claude/skills` and `.agents/skills` delegate to this plugin. They contain no generated Python, example text or absolute paths. Both files must remain intact. Use `learn native-list` for names and local recovery records, including inactive installations.
4. Invoke the Skill or use `learn csv-preview --revision N --item NAME`. Inspect the target and exact CSV. Use `learn csv-run --revision N --item NAME --candidate TOKEN --consent` after confirming that preview. Automatic mode also supports `csv-run` without the last two flags on explicit invocation. No timer or prompt hook writes files. Switching modes, changing the adapter or replacing the approved revision requires a fresh installation. Use `learn revoke` with the scope and consent described above to block further use.
5. To undo the last creation, run `learn csv-undo --revision N --consent` **before** uninstalling. Use `learn native-remove --revision N --consent` to remove unchanged Skill files and forget the installation and recovery receipts. Empty directories can remain. Uninstall preserves CSV files. Starting fresh sessions refreshes discovery. Stopping learning invalidates access but keeps local installation metadata and receipts for explicit cleanup. Remove installations before uninstalling the plugin.

Only bounded, regular UTF-8 comma-separated files are supported. The adapter sends one input to the isolated worker and checks the header, every field and original order against independent exact-row deduplication. It rejects uneven widths and cells starting with a formula marker (including signed numbers). Existing destinations, links and files changed since creation are protected. The agent's shell still needs permission to run the plugin. This workflow grants no authority for other project edits or external actions.

For repeatable verification, run `HARNESS_DOCKER_TEST=1 HARNESS_CLIENT_TEST=1 python3 -B -m unittest discover -s tests -p test_native.py -v` with both CLIs installed. The client check initializes Claude Code and renders Codex prompt input with disposable homes. It checks discovery on fresh starts before and after uninstall. The Docker check uses synthetic model responses, real replay, a real CLI write and undo. Neither measures agent compliance or time saved.

## Task fixtures

Run `learn validate --project DIR --revision N --case ID --adapter KIND --consent` for an approved matching Skill and a single-input case with an independent reference. This invokes the existing isolated task worker. Use nonsensitive test data only. No credentials, remote destinations or project commands are needed. Outcomes include the environment, result and elapsed time. Missing dependencies or a failed worker cannot pass.

- `document` checks an exact UTF-8 result on a temporary copy and verifies the original.
- `code` stages the original in a temporary Git orphan worktree and checks the changed Python file with Git and Docker compilation. It never runs the candidate or the repository build.
- `browser` renders escaped text into a fixed offline page in a fresh headless Chrome profile with a mock keychain and checks its DOM.
- `api` compares a mock JSON response with status and body, or reads back an in-memory request with method (POST, PUT or PATCH), relative path and JSON body. URLs, credentials and extra headers are outside the request format. No service is contacted.
- `ios` checks an escaped XML round trip on a booted simulator with `--device UUID`. `android` checks the payload digest on a running local emulator with `--device emulator-PORT`. Neither touches an app screen. These checks do not establish real device or production behavior.

For the integration tests set HARNESS_BROWSER_TEST and HARNESS_DOCKER_TEST to 1. HARNESS_SIM_TEST and HARNESS_EMU_TEST select already running virtual devices by ID.

## Review personal advice

Use `learn audit --project DIR` to pick an item. The following commands also need `--project DIR`. Confirm personal ownership, local history storage and the comparison before `learn revise --item ID --change edit|merge|retire --owned --consent`. An edit uses a local model or a single plain replacement sentence supplied via `--file FILE`. Merge removes matching repetitions inside the same component. Retirement removes a rule line, a text Skill or the standalone reminder. Separate client registrations remain separate.

The writer accepts untracked, user-owned, ordinary POSIX files in .claude/rules, text-only SKILL.md files in project agent skills directories, and standalone .claude/settings.local.json files containing only literal single-quoted echo reminders on SessionStart or UserPromptSubmit. No hook command runs. Mixed settings, protected checks, generated files, plugins, third-party content, links and repository-managed files are outside this workflow. Never assert ownership of a vendor or team file.

The local model compares advice on independently referenced examples from separate sessions. Review the version, provenance, diff, misses and token delta. A token gain or a corrected example with all new outputs correct is required. Use `learn accept-change --version N --candidate TOKEN --consent` only after review. Use `learn changes` for history and `learn restore-change --version N --consent` for recovery. A later edit or ownership change blocks replacement. The local registry retains the original and applied content for recovery, including applied versions after learning stops. Restore before stopping to remove this history.

## Weekly impact

Run `learn weekly --project DIR` for a rolling seven-day report and the last automatically shown snapshot. The first eligible session start after seven days of full-task enrollment shows a local summary. Both clients share one delivery record per project on this computer. A quiet week needs no scheduled process. The next eligible session reports the latest seven days. Stopping task learning clears this report and its delivery record.

Routines count distinct drafted task families. Proposals count eligible replay and advice comparisons. Applications include learned versions and accepted component changes. Merges and retirements can be subsets of those actions. The live sample counts a session per revision when its feedback window closes. The signal combines rework and tool errors. Compare the two denominators per revision before interpreting pooled rates. A worse live verdict uses the existing trial judge. An individual paired regression is a previously correct case that failed after a change.

Model usage includes discovery, writing, repair and revision calls. Missing measurements are counted separately. Execution comparisons and fixture durations overlap model usage and should not be added to it. Direct native calls and time spent by the person are outside these estimates. No model call is needed for the report.

## Personal Skill pilot

Start in one project with `python3 -B scripts/app.py improve start --project DIR --consent`. Inspect with `improve inspect --project DIR`. Stop and clear the project's pilot observations with `improve stop --project DIR --consent`. These commands run from the plugin directory.

The pilot groups evidence from separate sessions by project and task. A report distinguishes corrections, re-explanation requests, recurring symptoms and reported tool failures. An existing catalog entry is a possible remedy, subject to its normal eligibility and consent. A stated formatting preference alone does not establish failure. Recognized VAT, decimal and date choices are grouped by value and conflicts are flagged. See `scripts/patterns.py` for the supported tasks, review window and repetition threshold.

The local registry keeps task labels, session IDs, timestamps, normalized choices and event types. The pilot never saves prompt text, command text or file contents. Old observations stop counting when the window ends and are pruned on the project's next work prompt. These records stay out of shared trial counts and the report card.

Use `improve preview --project DIR` to inspect a proposed Skill. The generator composes task-specific Markdown from a closed vocabulary of instructional steps and display preferences. It holds back the latest conversation per signal, then checks the existing and proposed defaults against those masked task labels. It also checks that unrelated requests and explicit overrides receive no instruction. Conflicting or stale candidates cannot be activated. The evidence reports matching labels, conflicts, unexpected deliveries, instruction length and local replay time. It measures coverage only. No model call or past command runs, so output quality, billed tokens and end-to-end speed remain unknown.

After reviewing the exact text, use `improve activate --candidate ID --project DIR --consent`. Each revision lives in the private SQLite registry. The plugin supplies the reviewed Markdown to Claude Code and Codex on matching prompts. It cannot install executable hooks, modify the evaluator or change project files. An explicit override in a request suppresses the Skill. Use `improve inspect --project DIR` to see revision IDs and `improve remove --revision NUMBER --project DIR --consent` to turn one off. Stopping observation clears the project's personal Skills too.

A session-start offer follows the catalog's weekly limit and retry schedule. The first reply in that session can accept that exact proposal. New evidence can produce a replacement that combines steps into a single revision per task. Previous versions remain available. Inspection flags conflicting preferences and possible overlap with enabled catalog pieces for review. No catalog protection is changed.

For each revision, about a fifth of eligible sessions receive no personal Skill. The first matching turn needs a Stop event. Within the next day the first follow-up can show a correction, recurring symptom, re-explanation request or another instruction about the same formatting field. A reported tool failure during the turn counts too. Only sessions with a full feedback window enter the comparison. These signals can miss mistakes or include unrelated work. See `scripts/skill_trials.py` and `scripts/trials.py` for the daily decision. A worse or inconclusive revision stops automatically. The next session in that project reports the decision. Version history and trial assignments remain local until the pilot is stopped.

Use `improve keep --revision NUMBER --project DIR --consent` to keep an active version without further holdouts. Use `improve rollback --revision NUMBER --project DIR --consent` to start a fresh trial with a previously approved version. Both commands act only on personal Skills.

## Local interface

Run from this plugin's directory:

```sh
python3 -B scripts/app.py diagnose --since 2026-01-01 --until 2026-01-08
python3 -B scripts/app.py inventory --settings ~/.claude/settings.json
python3 -B scripts/app.py status
python3 -B scripts/app.py card
```

Dates without offsets use local time. The end is exclusive. Pass a pair of explicit offsets to `--exclude START END` for a known noisy interval. `--projects` selects a transcript directory. `--permission-ledger` accepts historical notification JSONL with an ISO `ts`; a legacy “Session paused” notification is excluded. Without that ledger, the plugin counts its own permission events from installation onward and returns null for a window that predates observation.

On days when Claude runs, the first background job collects completed trial sessions, checks elapsed trial days and saves yesterday's aggregate. A later session displays a one-line notice for new conclusions. For unattended evaluation, schedule `python3 -B /absolute/path/to/scripts/app.py daily` in a user scheduler after opting in. When Claude and the scheduler are both idle, the next run evaluates the elapsed deadline.

State lives under `$XDG_DATA_HOME/harness-trials` (default `~/.local/share/harness-trials`; the folder keeps the plugin's name before 0.12.0, so existing data carries over), or `$HARNESS_TRIALS_HOME` for an isolated pilot. The registry stores local commands, settings locations, session assignments, temporary pointers to closed transcripts and aggregate outcomes. An enabled compaction checkpoint also keeps a bounded local excerpt from that session. The instruction-change check retains local paths and content digests. The report card previews counts under fixed metric labels. Sharing with anyone else is manual; only the optional shared folder above receives counts automatically, and only the user's own machines read it.

See [the roadmap](ROADMAP.md) for catalog candidates and the automatic piece-generation pilot.

## Basic rules and language comparison

Use the review skill to inspect the catalog or ask it to check your project. Computed checks inspect agent instructions, skills and staged source. Each match has a file and line. Enabling a check saves its starting count. Its next check reports the difference. Inspect a match before changing a file.

The language check considers instruction prose in any script, including Latin-only text. It distinguishes potential non-English prose from unclassified prose. For finer Latin-script identification, install the optional Python package `langid` in the interpreter running the check. Keep localized output and examples in their intended language.

To measure an original and a human-reviewed English alternative, run the review command with a Python interpreter that has `tiktoken` installed. The first run fetches the public reference vocabulary. The input texts are tokenized locally. The reference count can increase or decrease and depends on the encoding. To prepare these optional tools in a virtual environment:

```sh
python3 -m venv ~/.local/share/harness-trials/language-env
~/.local/share/harness-trials/language-env/bin/python -m pip install langid tiktoken
```

From the plugin directory, use that interpreter for `scripts/app.py catalog check machine-english` or `scripts/app.py catalog compare --before ORIGINAL --after ENGLISH --language fr`. Supply the original language for each comparison. Short text, code-like prose and mixed-language lines may need human inspection.
