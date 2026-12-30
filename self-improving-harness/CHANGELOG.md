# Changelog

## 0.22.0 (2026-12-30)

- Remember catalog answers across projects on this computer, including prior answers. Offer a numbered selection of recently eligible Git repositories, current repository only, or explicit automatic application on future visits. Group verified linked worktrees and respect local overrides.
- Add `catalog disable ID --everywhere` to stop a project feature and its offers on this computer.

## 0.21.1 (2026-12-23)

- Deliver catalog offers to the model as well as the terminal. Allow a named decision after unrelated work, keep explicit activation consent, and honor permanent refusals even without a pending offer.
- Skip the work-profile interview when global instructions already declare a profile or externally managed coverage, or every target instruction file belongs to another manager. Keep developer vocabulary counts as diagnostics.

## 0.21.0 (2026-12-18)

- Opt into shared learning for a local Git checkout and its linked worktrees. Share evidence, proposals, trials and the weekly report independently for each pilot. Keep files, native grants and protections local to their checkout.

## 0.20.1 (2026-12-18)

- Encode and inspect mock API requests offline. Reject duplicate JSON keys and unsupported destinations.

## 0.20.0 (2026-12-18)

- Show one local weekly impact summary per enrolled project across both clients. Include trial group sizes, observed regressions, comparison costs and missing evidence.

## 0.19.0 (2026-12-18)

- Compare, review and restore personal advisory rules, text Skills and literal reminder hooks. Block stale, managed and protective files.

## 0.18.0 (2026-12-18)

- Validate learned artifacts on temporary copies, disposable Git worktrees, isolated browser profiles, explicit simulators and emulators or mock JSON responses.

## 0.17.0 (2026-12-18)

- Install a reviewed project Skill for Claude Code and Codex. Deduplicate CSV records through a local, isolated Python worker and a separate, create-only file adapter. Require an exact grant, check the result independently and preserve later edits during recovery.

## 0.16.0 (2026-12-18)

- Report project capabilities separately from access. Save revocable project and revision preferences. Existing approvals stay sandboxed.

## 0.15.0 (2026-12-18)

- Inventory existing rules, Skills and hook registrations. Compare instruction removal on independently referenced tasks and leave live files alone.
- Offer reviewed candidates from opt-in background replay. Tie adoption to the tested version, track live effects and restore earlier revisions.
- Replay whole tasks in isolated workers, repair on training examples and compare held-out results with frozen references or order-reversed judgment.
- Discover recurring causes with an offline model and draft original instructions and Python transformations. Keep a session holdout and checkpoint discovery separately from generation.
- Add per-piece outcome reports and separate opt-in storage of bounded local task examples with immutable references.

## 0.14.0 (2026-12-18)

- Offer a personal Skill at session start in opted-in projects. Compare matching conversations, retire inconclusive or worse revisions, and support explicit keep, removal, consolidation and rollback. Report conflicts and overlapping catalog choices for review.

- Generate a project Skill from recurring needs, compare its coverage against the current version on held-out observations, and require approval of the exact candidate.
- Add opt-in project diagnostics for repeated feedback, tool failures and format preferences in separate conversations.
- Separate consent and topic changes from rework. Use corrections and recurring symptoms in new review and investigation trials. Count repeated preferences by value, excluding legacy hashes that lost those distinctions.

## 0.13.0 (2026-12-16)

- Offer preventive protections during setup without treating shell commands as evidence of danger. Keep the user's choices, retry schedule and manual controls.
- Check agent support, existing settings, protections included with autonomy and coverage declared by installed hooks before suggesting a piece.
- Require repeated local evidence for workflow suggestions. Exclude historical command counts and reports pooled across projects.

## 0.12.0 (2026-12-15)

Renamed from harness-trials to self-improving-harness, after the maintainer's agenda the plugin grew out of. `harness-trials` was the pilot's working name (ROADMAP.md, Pilot decisions).

- Install it as `self-improving-harness@skills` and open its skill as `/self-improving-harness:review`. The welcome and every message that names the plugin use the new name.
- What a machine already holds keeps the old name, so nothing is lost: the data folder `~/.local/share/harness-trials`, the variables `HARNESS_TRIALS_HOME`, `HARNESS_TRIALS_SHARED` and `HARNESS_TRIALS_LANGUAGE`, the `# harness-trials v1` line of a measured hook in a settings file, and the `<!-- harness-trials:about-me -->` block.
- Coming from harness-trials: remove it, then install the new name. Claude Code: `/plugin uninstall harness-trials@skills`, then `/plugin install self-improving-harness@skills`; if the install does not find it, run `claude plugin marketplace update skills` first. Codex: `codex plugin remove harness-trials@skills`, then `codex plugin marketplace upgrade skills` and `codex plugin add self-improving-harness@skills`.

## 0.11.1 (2026-12-15)

Two fixes, found by installing 0.11.0 into an empty home the way GUIDE.ko.md tells a new user to.

- The first start after an install. Claude Code starts the three SessionStart hooks together, and each found the new registry's schema stale and switched the file to WAL at the same moment. SQLite refuses that switch with "database is locked" without waiting, so a hook that lost the race did nothing: the welcome, the first offer or the first measurement could go missing. On 0.11.0, 11 of 24 such hooks failed over 8 fresh installs. A hook that loses now waits for the winner and then finds the schema current; the same holds after any schema change.
- After a yes, Claude confirmed the piece by its id ("dangerous-command") to a person who had read its Korean name ('위험한 명령 막기'). Claude is now told the name the offer used.

## 0.11.0 (2026-12-14)

Two pieces and tips, from the maintainer's answers on the basic-pieces review: the dropped "full permission mode check" became a setting, filling only from supplied sources (E2) came in, and so did the tips list.

- `autonomy`: asked once for the computer, and offered once Claude waited for permission five or more times in seven days. These are the permission prompts left waiting six seconds or more, which the plugin already records. People approve 93% of permission prompts (Anthropic), and someone who cannot read a command approves it unread. When turned on:
  - The user's Claude Code settings get `permissions.defaultMode: "bypassPermissions"`, since project settings cannot start bypass mode. They also get `skipDangerousModePermissionPrompt: true`: the person's yes to the offer, which says the same in their language, stands in for Claude Code's first-start warning.
  - On macOS and Linux, Codex's `config.toml` gets `approval_policy = "never"` and `sandbox_mode = "danger-full-access"` at the top. Codex on Windows keeps its sandbox, because the plugin does not run there.
  - A linked or Git-kept file, an unreadable one, or a Codex permissions profile is left alone, and Claude names it.
  - While it is on, `dangerous-command` and `send-guard` work in every folder. `file-history` works in every folder without Git, the Desktop and Downloads included, where office files often sit; the home folder, a drive's top and a folder over its copy budget keep each file an edit tool changes. Its first copy of a folder starts in the background at a session start.
  - Turning it off puts back the replaced values, unless the person changed them since.
- `fill-gaps`: a request to write a document from named files gets an instruction:
  - take every fact from those files;
  - where a number, date, name, owner or decision is missing, write [확인 필요] and list the gaps at the end of the reply;
  - mark a judgment the files support as an inference, with its source.
  - Source: platform.claude.com, reduce hallucinations ("External knowledge restriction").
  - The instruction cuts made-up content without ruling it out, so the offer asks the person to check a document before sending it. A first reader trusted every unmarked line when the copy said it never fills a gap.
- Tips with `plain-words`: a prompt that shows the moment a feature helps gets one line, each once per conversation:
  - Esc and /rewind;
  - plan mode, or with permission prompts off, asking for the plan only;
  - @ to pick a file;
  - pasting a screen capture (Alt+V on Windows);
  - `claude --continue` and /rename, or /resume in Codex;
  - /btw, /powerup and /tui fullscreen;
  - a free Mac terminal that marks which conversation waits;
  - Codex's memories.
  - Sources: code.claude.com/docs and developers.openai.com/codex.
- Korean offers, after four first-reader tests of the new ones:
  - the reply that stops an offer is '다시 묻지 마세요', polite like '네'. It is asked for as "이 제안을 다시 받지 않으려면", so it cannot be read as turning a piece on;
  - an offer for a folder names the folder;
  - a folder made for one job is called '작업 폴더', the word people use, instead of '일 폴더'.
  - The old reply still works.

## 0.10.1 (2026-12-14)

Claude Code on Windows routes shell commands through its PowerShell tool wherever that tool is on (a claude.ai or Console account, Git Bash installed or not), and a hook that matches only Bash never fires there (code.claude.com/docs/en/hooks, PowerShell tool input). The plugin's hooks matched only Bash, so no piece that reads commands saw a command on such a computer.

- The `PreToolUse` and `PostToolUseFailure` hooks match the PowerShell tool too. Every piece that reads commands reads PowerShell commands: `dangerous-command`, `secret-before-push`, `main-checkout`, `subagent-readonly`, `excel-open`, `keep-originals`, `money-rounding`, `spreadsheet-check`, `repeated-commands`, `unbacked-claims`, `test-outcomes` and `compaction-checkpoint`.
- A PowerShell command is read by a lexer of its own, which needs no Bash. A backslash is a path separator, the backtick escapes, typographic quotes are quotes, comments and here-strings drop out, and `$( )` inside a double-quoted string stays. Read as Bash, `"C:\temp\"` would swallow a delete that follows it into the string.
- `dangerous-command` stops these PowerShell commands:
  - `Remove-Item` and its aliases (`ri`, `rm`, `del`, `erase`, `rd`, `rmdir`), and cmd's delete built-ins. A name qualified by its module, called as a string with `&`, split by a backtick or written with a typographic dash counts too;
  - `Clear-Content` and disk wipes;
  - a download run with `Invoke-Expression` or a script block, piped or in a later statement, and an encoded command;
  - an upload with `-InFile` or `-Form`, a body held in a variable, piped input, `Send-MailMessage`, `Start-BitsTransfer`, WebClient's `Upload` methods or `SmtpClient`;
  - a command nested too deep to read, which fails closed.
- On Windows the way out the delete stop names is the Recycle Bin, through `Microsoft.VisualBasic.FileIO.FileSystem`. A Bash command that hands text to PowerShell or cmd is judged on that text.
- `excel-open` and `keep-originals` also read the paths given to `Export-Csv`, `Export-Excel`, `Out-File`, `Set-Content` and `Add-Content`.
- Not yet run on a Windows PC. The tests feed PowerShell tool events in the documented input shape.

## 0.10.0 (2026-12-14)

Eleven pieces for checking results, office files and documents for other people, from the maintainer's review of sourced basic pieces (sections C to E). None is a trial; each is offered on what was counted in the project.

- `change-receipt`: a turn whose edit tools changed files and whose reply names none of them, or gives no number, is sent back once to say where each changed, before and after, and how many places. Source: code.claude.com/docs/en/champion-kit.
- `cite-law`: a request about tax or law gets an instruction to give a source and a date for each rule, or to say it is unverified. Source: platform.claude.com, reduce hallucinations.
- `scan-totals`: after Claude reads a PDF or an image, once a turn, it is told to compare the numbers it takes with the printed total and list values to check. Source: platform.claude.com, vision.
- `excel-open`: a write to an office file (an edit tool's file, or a path a command passes to `to_excel`, `to_csv` or `save`; reading is never stopped) stops while a lock file beside it (`~$name`, Word's `~$` + name without its first two letters, LibreOffice's `.~lock.name#`) shows that another program has it open.
- `keep-originals`: a write over a spreadsheet older than the conversation stops, with a suggested `NAME_수정_YYYYMMDD` file, unless the latest message asks to change the file in place; a file Claude wrote during the conversation passes. Before the first change to a Word document older than the conversation, Claude is stopped once with its author and last editor and asked for tracked changes or a separate list. Commands are judged by the paths they pass to `to_excel`, `to_csv` or `save`; a path in a variable is not seen.
- `whole-file`: a read cut short with a `PARTIAL view` notice brings an instruction to compute over the whole file and say how many rows it read. Source: code.claude.com/docs/en/tools-reference.
- `color-meaning`: a spreadsheet request about cell colors gets an instruction to read the fills with openpyxl, count the rows and suggest a column for what the color means.
- `money-rounding`: a command that writes a spreadsheet with `round(` or `float(` stops once a conversation and asks for Decimal with the user's rounding rule from their instruction file, asking once if none is written. Source: docs.python.org, decimal.
- `pdf-tools`: once a day, the daily look at a folder (20 PDFs at most, each read at its start and end) finds a PDF over 10 pages while `pdftoppm` is missing, and the session start says to ask Claude to install it. Source: code.claude.com/docs/en/tools-reference.
- `reader-first`: a request to draft a document gets an instruction to state the reader, the purpose and the length first and to follow a similar document in the folder; it steps aside when brief-first covers the request.
- `fresh-eyes`: a request to check before sending, or a send held by send-guard, brings an instruction to have a read-only helper read it as its reader and report only what is unclear or misleading.
- `spreadsheet-check` also names a workbook's dropped sheets, cell comments, charts, shapes or images, and formatting.
- The send-guard count fresh-eyes rests on is written after the denial's short wait, so a busy registry never delays a protection.

Update an installed copy: `claude plugin marketplace update skills`, then `claude plugin update harness-trials@skills`.

## 0.9.0 (2026-12-14)

Five pieces for habits of starting and carrying on a conversation, from the maintainer's review of sourced basic pieces (section B).

- `work-folder`, asked once for the computer: a session that starts in the home folder, the Desktop, Downloads or the top of a drive gets one line, at most once a day, suggesting a folder for the job. Someone who starts in work folders never sees it. Source: Claude Code keeps the trust answer for the current session only in the home folder (code.claude.com/docs/en/security).
- `fresh-start`: after two corrections in a row Claude asks for one concrete wrong item; after a third it writes a better request and suggests a new conversation; past 20 messages it suggests one for unrelated work, judging relatedness itself. It always says the old conversation is kept and `/resume` opens it. It stops once the person has started three new conversations themselves (`/clear`). Offered on conversations with two corrections in a row or past 20 messages. Source: code.claude.com/docs/en/best-practices.
- `wait-alerts`, asked once for the computer: a desktop notification when Claude Code asks for permission (its `permission_prompt` notice, after about six seconds without typing) and at each turn end, silent while background work runs; the moments of the maintainer's own setup. macOS uses osascript, Windows a toast through Windows PowerShell (not yet run on a Windows PC), Linux notify-send. For Codex the turn end comes from the plugin, and approval requests from Codex's own `[tui] notifications`, written into config.toml when the piece is turned on unless already set or kept by another tool. Offered on answers given more than 3 minutes after Claude finished. Why: Claude Code shows desktop notifications by itself only in Ghostty, Kitty and iTerm2 (code.claude.com/docs/en/terminal-config).
- `routines`: "save this as a routine" writes the conversation's steps to `routines/NAME.md` with the changing inputs on top; calling a routine by name runs it and asks for missing inputs. Offered once multi-step requests naming a month or a period came up in three conversations. Source: Anthropic's finance team ran data work from plain text step files, with Claude asking for inputs such as dates ("How Anthropic teams use Claude Code", Data Infrastructure).
- `standing-rules`: an instruction given in three conversations of a folder (units, rounding, formats, or "from now on ...") brings a suggestion to write one line into the folder's instruction file, only for a rule that gives a wrong result when missed once. Only a hash of each instruction's shape is kept. Source: code.claude.com/docs/en/memory.
- None of the five is a trial; `catalog list` shows how often each reached Claude.

Update an installed copy: `claude plugin marketplace update skills`, then `claude plugin update harness-trials@skills`.

## 0.8.0 (2026-12-14)

- New piece `about-me`, asked once for the computer rather than per folder. Once on, Claude reads what the user-level instruction files already say about the person, asks only for what is missing (their role, whether they write code, the programs they use, the units and formats they work in, what they can check themselves) and saves the answers with `catalog about-me`, between markers, in `CLAUDE.md` in Claude Code's config folder and `AGENTS.md` in Codex's home, whichever this computer has. A file that is a link or sits inside a Git work tree is left alone, and Claude shows the block to paste there. It is offered whether or not the folder has Git or instruction files: Anthropic's product designers worked in code repositories that engineers had set up, and told Claude themselves that they had little coding experience ("How Anthropic teams use Claude Code", p.18). The offer shows how often Claude's replies in the folder used developer terms from a fixed list, counted at the end of each turn; only the counts are kept, and they never decide whether the piece is offered. `later` and `never` hold for every folder.
- `plain-words` is also offered in a folder with Git once the person tells about-me that they do not write code, right away in the same conversation.
- New piece `restate-goal`: with a short request, Claude says in one line what it understood (the goal, what finished looks like, what must stay unchanged) and starts without waiting. Offered on corrections such as "아니 그게 아니라" and on short edit requests that name a file. Source: code.claude.com/docs/en/best-practices.
- New piece `samples-first`: when a request changes many files or rows the same way, Claude changes two or three first and checks each (only the intended part changed; row counts and the totals of untouched columns stayed; the file still reads back), shows them, and goes on without waiting unless a check fails. At the start it says the person can ask it to wait after the samples. Offered on such requests and on a turn that changed more than 10 files. Source: code.claude.com/docs/en/best-practices.
- New piece `brief-first`: a plan or PRD asked for without a reference file gets multiple-choice questions first, a BRIEF.md with the answers, and the draft in a new conversation. Source: learn.chatgpt.com/guides/best-practices.
- None of the four runs as a trial; `catalog list` shows how often each instruction reached Claude, and for about-me whether the note is saved.
- Tests no longer read the computer's own Claude Code and Codex folders.

Update an installed copy: `claude plugin marketplace update skills`, then `claude plugin update harness-trials@skills`.

## 0.7.0 (2026-12-14)

- New piece `repeated-commands`. A long command (200 characters or more, with a pipe, a chain, a loop, a heredoc or inline code) is kept per session as a hash of its shape, with paths and numbers taken out (quoted text stays, so two commit messages are two commands); its text is never kept. Once a shape ran in three or more sessions of a project within 30 days, the piece is offered there with that count. Once on, each session that runs such a command again tells Claude to save it as a script file in the project, with the changing parts as arguments, and run that from then on. Why: Claude Code runs a command joined with pipes, `&&` or `;` without asking only when every part of it is allowed, while one script approved once stays approved for the project (code.claude.com/docs/en/permissions), and a script runs the same work the same way each time. `catalog list` shows the repeats of the last 30 days and the hints given, with `returned` counting a later session that typed a hinted command out again.

Update an installed copy: `claude plugin marketplace update skills`, then `claude plugin update harness-trials@skills`.

## 0.6.1 (2026-12-14)

- dangerous-command still stops every `rm` and `find -delete`, and now says the way out: move the files to the Trash (`trash` on macOS, `gio trash` on desktop Linux, named only where the computer has it), and for a temporary folder, create a new one with a unique name instead of clearing an old one. A command that is destructive in another way keeps the general message. Without a way out, a stopped delete came back to the person as a request to run it by hand.

Update an installed copy: `claude plugin marketplace update skills`, then `claude plugin update harness-trials@skills`.

## 0.6.0 (2026-12-13)

- An offer states what it rests on: what the plugin counted in this project (commands Claude ran, requests to fix something, commits asked for, work handed to a helper, conversations shortened, Excel or CSV work, requests for another explanation, instruction-file findings) or a fact about the folder, then a source or a measurement where one says why the piece helps (file-history, send-guard, spreadsheet-check, Korean for reply-language, subagent-questions). A piece with a counted signal is offered before one offered for a fact about the folder.
- Every offer, and every proposal to test one of your own hooks, takes three answers. `yes` turns it on; `never` stops offering it; `later`, a bare `no`, or a first prompt about something else offers it again after 2 hours, then a day, a week, and every 4 weeks after: Chrome's cooldown for a FedCM or One Tap sign-in prompt the person closed (developer.chrome.com/docs/identity/fedcm/customization; Chromium `components/permissions/permission_decision_auto_blocker.cc`). An offer no session answered within 2 hours counts as `later`. Before 0.6.0 any reply but yes declined an offer for good; such an offer now counts as one `later`, so it can come back. `catalog list` shows the answers so far (`offer`).
- Offers come one at a time, at most two in a week: the first offer in a folder without Git no longer bundles the basics.
- dangerous-command is offered once Claude runs a command in the project, not as soon as the plugin is installed.
- reply-language is not offered where Claude Code's language setting, or an instruction file the session loads (with the files it imports), already names the reply language.
- Remove personal-id, which kept resident registration and card numbers out of the conversation: the maintainer keeps privacy pieces out of this plugin. Its choices and offers are deleted, Read and Grep calls no longer pass through the plugin's hook, and the Korean guide drops its privacy section.

## 0.5.1 (2026-12-13)

- Windows: installed with Git for Windows' default settings, 0.5.0 blocked every prompt and tool call. That default checks text out with CRLF line endings, `sh` could not parse `scripts/run.sh` then and exited with code 2, and Claude Code reads exit code 2 from a hook as a block. The repository's `.gitattributes` now checks every text file out with LF whatever `core.autocrlf` says (the cause in anthropics/claude-code#81743), and a test checks out the launcher the way Git for Windows does and parses it. Someone who installed 0.5.0 on Windows updates it from a terminal, since Claude Code refuses every prompt: `claude plugin marketplace update skills`, then `claude plugin update harness-trials@skills`, then restart Claude Code.

## 0.5.0 (2026-12-12)

Pieces for people who work on files in a folder without Git, such as spreadsheets exported from accounting software or documents, in Claude Code or Codex in a terminal.

- `file-history`: before each prompt, copy the folder's files that changed since their last copy, and copy a file before an edit tool changes it. `history undo` puts every file back as it was before the last prompt (`--steps N` goes further) and leaves files created since then in place; `history restore VERSION` puts one back; each restore keeps the current content first. Copies stay in the plugin's folder on this computer for 30 days, at most 2 GB per folder. The home folder, a drive root, or a folder past 20,000 files or 3 seconds of scanning keeps only the files edit tools change. Why: Claude Code's rewind does not restore a file that only Bash commands changed, and Codex has no undo.
- `send-guard`: a connector tool that sends, posts, replies, comments, invites or shares is denied unless the latest prompt asks for a send, or says yes right after Claude asked whether to send; Claude shows the draft instead. People approve 93% of permission prompts (Anthropic, Claude Code auto mode), so a dialog does not hold this boundary.
- `personal-id`: opening or printing a file that holds Korean resident registration numbers or card numbers is denied, with the way to work on it through a script that prints only counts, totals or masked values; tool output that showed such numbers tells Claude to mask them from then on. A resident number needs a valid date, and as 13 bare digits a valid check digit; a card number needs four groups and a valid Luhn digit. Numbers in images and scanned PDFs are not seen.
- `spreadsheet-check`: after a tool changes an xlsx, xlsm, csv or tsv file, Claude gets its rows and amount totals before and after (before from file-history's copy), and is told of lost leading zeros, ID columns stored as numbers, changed columns, broken Korean text, a UTF-8 CSV without a byte order mark (Excel misreads it) and formulas replaced by values. Read with the standard library only.
- `reply-language`: with each prompt written in Korean, Japanese or Chinese, Claude is told to reply and write documents in that language.
- `plain-words`: a trial, judged by re-asks, of telling Claude that the user does not write code, with a one-sentence mention of undo, `/clear` or `/new`, and the instruction file when one would help.
- The first session start on a computer shows a short welcome. In a folder without Git, file-history, send-guard, dangerous-command and personal-id are offered together as one offer, with spreadsheet-check when the folder holds spreadsheets and reply-language for a person who writes another language than English. A yes turns them all on and starts file-history's first copy in the background.
- Offers, confirmations, the welcome and verdict notices are in Korean for a person who writes Korean or whose system language is Korean. A yes may be `네`, `응`, `ㅇㅇ` or `켜 주세요`.
- Codex shows the welcome and offers as a warning line at a session start and takes the answer in its prompt hook. Its PreToolUse hook now covers connector tools.
- Windows: Claude Code runs every hook through `scripts/run.sh`, which uses `py -3` or `python` when `python3` is the Microsoft Store shortcut, remembers the choice, and asks for Python 3.9 once at a session start when none works. Hooks read and write UTF-8, file locks use `msvcrt`, and every hook sets `onFailure: continue`, so a missing Python never blocks a tool call. Codex on Windows is not supported yet.
- `unbacked-claims` is offered only in Git projects.
- Before release, an independent review reproduced ten defects in this work; each has a test that fails without its fix. The registry now opens without writing and in WAL mode, and file-history writes it only in short transactions, so a protection decides while a large folder is being copied (a locked open had ended the hook with no decision, which let the call through). A subfolder of a folder without Git, and a file edited there, keep that folder's choices. personal-id reads quoted patterns, globs, `<` input, recursive grep and rg, the Grep tool's content mode, UTF-16 text and Flate-compressed PDF streams, and a damaged workbook no longer ends a hook. send-guard knows calendar, tweet and status tools and a retracted ask, and the send approval is reset first at each prompt. An undo is all or nothing, an undo asked again never redoes, a copy beside a turn dates each file when it read it, a restore keeps the file mode, a slow scan or a folder over budget is copied edit by edit for a day before trying again, the spreadsheet check compares only with the copy of the current prompt, and "네?" is not a yes.
- A second review of those fixes reproduced twelve more defects, each now with a test. An undo now steps through the asking session's own prompts, puts back only files changed after its point, keeps every file it overwrites first (whatever its size) and rolls back a write that fails midway; a copy left unfinished is not a point, and a file unreadable at that point is left and named. A yes in the home folder no longer claims the folders below it, and a renamed working folder keeps its choices. The command check follows separate lines, `cd`, loops, `xargs`, `timeout` and braces, skips here-document bodies, survives very long arguments, and no longer denies output written to a file, counts, `grep -rl` or `sed -i`. send-guard knows cancelled events and created or edited messages. `history changes` lists the latest turns and their files.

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
