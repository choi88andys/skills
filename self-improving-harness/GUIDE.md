# Self-Improving Harness without writing code

This page is for people who use Claude Code or Codex in a terminal but do not write code, for example to sort spreadsheets exported from accounting software or to draft documents. Everything after the install happens in your own words. A Korean version is in [GUIDE.ko.md](GUIDE.ko.md).

## What it does for you

Self-Improving Harness adds small helpers, called pieces, to Claude Code. Each piece changes one thing about how Claude works with you, for example:

- Claude starts each reply with the answer in one plain sentence, then the details.
- When a long conversation is shortened to make room, your decisions and exact words are saved first and given back after, so you need not repeat them.
- A recognized command that would delete work beyond recovery, or send your files off the computer, is stopped before it runs. A stopped delete points Claude to the Trash where the computer has one.

Nothing turns on without your yes. Some pieces are then tried on your own sessions and stay only if they help you.

The first time you start Claude Code or Codex, one message welcomes you. In a folder without Git these pieces come first, one at a time:

- **file-history**: before each message, files that changed in the folder are kept on this computer for 30 days, so you can ask Claude to put back a file it changed.
- **send-guard**: a chat message, mail, comment or invitation other people receive is sent only when your latest message says to send it.
- **dangerous-command**, during initial setup: a command that would delete work beyond recovery, or send files off the computer, is stopped.
- **spreadsheet-check**, after repeated spreadsheet edits: after Claude changes one, it checks for missing rows, lost leading zeros and text Excel would show broken.
- **reply-language**, when you write Korean, Japanese or Chinese: Claude replies and writes your documents in that language.

## Install

You need Python 3.9 or later. On a Mac, type `python3 --version` in Terminal to check. On Windows, install Python from python.org with "Add python.exe to PATH" ticked, and install [Git for Windows](https://git-scm.com/downloads/win) with its default choices: Claude Code then runs this plugin's hooks in Git Bash, where `python3` is often a Microsoft Store shortcut that does nothing, so the plugin finds `py` or `python` itself.

In Claude Code, type these two lines, one at a time:

```text
/plugin marketplace add choi88andys/skills
/plugin install self-improving-harness@skills
```

In a terminal, for Codex:

```text
codex plugin marketplace add choi88andys/skills
codex plugin add self-improving-harness@skills
```

Then close Claude Code or Codex and open it again in the folder you work in. Start in a folder that holds only the files for the task, not your whole home folder. Codex asks whether to trust the plugin's hooks; they run only after you allow them. Codex on Windows is not supported yet: its hooks run in PowerShell with known open problems.

## Talk to it in your own words

Ask Claude, in any language:

- "What can self-improving-harness do for me?"
- "Which pieces would help in this project?"
- "Turn on answer-first." or "Turn off answer-first."
- "What did my trials find?"
- "Put back the files you just changed." (with file-history on). If one of them is open in Excel, nothing changes until you close it. Asking again does not bring the changes back; say "one more step back" to go further.

Claude runs the commands for you. If an answer has words you do not know, ask "Say that without technical terms."

## When Claude offers a piece

Now and then, at the start of a session, a message asks whether to turn one piece on. It says what would change for you, then what the offer rests on: what the plugin saw in this folder (for example "You asked to fix something broken 3 times"), and why the piece helps where a source says so. It is in Korean if you write Korean. At most two offers come in a week. Your first message answers it:

- `yes` (`네`, `예` and `응` work too) turns it on in this project.
- `later` (`나중에`), or a plain `no`, asks again after 2 hours, then after a day, a week, and every 4 weeks after that. These waits are the cooldown Chrome uses for a sign-in prompt you close ([Chrome docs](https://developer.chrome.com/docs/identity/fedcm/customization)).
- `never` (`다시 묻지 마`) stops offering it. You can still ask for it by name.

You can do other work first, then answer a bundled offer by name in the same conversation, for example “about-me never.” An unanswered offer expires after 2 hours. Personal Skill trials still need the immediate answer to their exact proposal.

Setup can suggest a protection before anything goes wrong. An ordinary command does not count as a sign of danger. Workflow suggestions normally need repeated activity in this folder. The plugin skips unsupported pieces and checks for existing settings and protections declared by your hooks. You can still ask for a piece by name.

A choice belongs to one project folder on this computer, except about-me, work-folder, wait-alerts and autonomy, which are asked once for the computer.

## Try a personal Skill

Ask “Find recurring problems in this folder and suggest a personal Skill.” If you agree, this computer stores local task labels, conversation IDs, timestamps, normalized preferences and feedback types. The pilot keeps no copies of your messages or files. A repeated preference, such as the same date format on reports, can prompt an offer at the next session start. Say yes to try it in that folder. A specific instruction for today's report takes priority.

The plugin skips the Skill in about one in five matching conversations to compare rework and tool failures. It turns the Skill off if results worsen or remain inconclusive after four weeks. Ask to keep a version, check for overlaps, restore an earlier version, or turn one Skill off. Stopping the pilot removes all personal Skills and their evidence in that project.

## Learn from actual task examples

Ask to analyze repeated problems using selected examples. This needs separate consent. Choose between importing approved examples and recording future project requests, replies, feedback and tool names. Include only named text files and avoid sensitive data. Background discovery and replay are optional. The worker needs a local model and runtime. Executable tasks also need Docker and a preinstalled Python image.

Reply with “Expected output: ...” to provide a reference. Otherwise the model compares the answers twice with their order reversed. Ask to review the new Skill, its code and its comparisons before accepting. For future recording, matching approved results return to the active agent's conversation. Ask to stop full task learning to clear the examples, generated versions and replay evidence.

Ask to audit the existing harness for overlaps or to measure what happens without a rule. The audit leaves the files in place. Include user settings only if you want them checked too.

Ask which tools are visible in this project. Start with isolated results, ask for approval on every use or choose automatic use within a separately approved scope. You can choose a different mode for one version or revoke access. Background analysis cannot grant write access.

For CSV cleanup, ask to try the approved deduplication Skill on a copy. Choose a source and a new result file. Confirm the two project Skill files, restart both clients and review the first result before saving. Automatic mode lets later requests create the same named output when absent, even if the input changed. The header, order and leading zeros are preserved in the file. Ask to revoke access, undo the last unchanged output, then remove the Skill. An edited file stays in place. This requires a POSIX host and local Docker.

Ask to test a learned version on one example with a known answer. Choose the environment before the run. A simulated request, response or a device data check cannot establish that a live service or app works.

Ask to shorten a personal reminder, consolidate repeated advice or retire a local Skill. Confirm that you own it and review the exact change and test results. You can restore the original unless the file has since changed.

After a week of local task learning, a session can show a summary of the past seven days. Ask for the weekly report for group sizes, rework, changes and model costs. A small or incomplete sample cannot tell you how much time you saved.

If you use Git worktrees, you can ask to share learning across this checkout and its current and future linked worktrees. Choose separately for pattern labels and actual examples. The choice stays on this computer. A separate clone stays independent. Sharing does not grant file writes.

## Pieces that help without code

- **about-me**: asked once for the computer when the instructions every conversation reads do not already contain a work profile and the plugin can save to at least one instruction file. Claude asks a few short questions about your work (your role, whether you write code, the programs and units you use, what you can check yourself) and saves the answers in that instruction file. Change them any time by asking.
- **plain-words**: Claude explains without commands or technical terms, and mentions a feature when it would help you: a one-line tip, such as Esc to stop Claude or `claude --continue` to reopen a conversation, each once per conversation. It is offered after repeated requests for another explanation, or right after you tell about-me that you do not write code. It is tried before it stays.
- **restate-goal**: with a short request, Claude first says in one line what it understood (the goal, what done looks like, what must not change), then starts without waiting.
- **samples-first**: when many files or rows change the same way, Claude changes two or three first, checks and shows them, then goes on unless something looks wrong. Ask it to wait after the samples if you want to look first.
- **work-folder**: asked once for the computer. When a conversation starts in your home folder, on the Desktop or in Downloads, you get one line, at most once a day, suggesting a folder for the job. Started there, Claude stops asking whether to trust the folder.
- **fresh-start**: when a correction keeps missing, Claude first asks for one wrong item and the value you expect, then writes a better request and suggests a new conversation. In a long conversation it suggests one for unrelated work. The old conversation stays and `/resume` opens it. Once you start new conversations yourself three times, it stops.
- **wait-alerts**: asked once for the computer. A notification on your screen when Claude asks for permission or finishes, so you can work in another program meanwhile. On Windows it has not yet been tried on a real PC.
- **autonomy**: asked once for the computer. Claude stops asking for permission at each step: Claude Code starts in bypass permissions mode, set in your user settings, and on a Mac or Linux Codex gets full access with no approval requests. It still stops before deleting work for good, or sending something you did not ask it to send, in every folder. The earlier version of a changed file is kept for 30 days; a folder with very many files keeps only the files Claude edits itself, so work in a folder made for the job. It applies from the next start, and turning it off puts your earlier settings back. Codex on Windows keeps asking, because this plugin does not run in it there.
- **routines**: say "save this as a routine" and Claude writes the job's steps to `routines/NAME.md`, with the inputs that change (such as the month) on top. Next time, call it by name.
- **standing-rules**: when you give the same instruction in three conversations, Claude suggests writing it once into the folder's instruction file. Only rules that give a wrong result when missed, such as units or rounding.
- **change-receipt**: after changing files, Claude says which files, where in them, and what they were before and after. A reply that does not say is sent back once.
- **cite-law**: with a question about tax law, deductions or deadlines, Claude gives a source and a date for each rule, or says it has not checked it.
- **scan-totals**: numbers read from a scan or a photo are checked against the total printed on it, with a list of values for you to check.
- **excel-open**: Claude does not write to a file you have open in Excel or Word; it asks you to close it first.
- **keep-originals**: a spreadsheet that was in the folder before the conversation stays as it was, and the result goes into a new file with the date; say so to change the original itself. Someone else's Word document gets tracked changes.
- **whole-file**: when a file was too big to read at once, Claude computes over the whole file, not the part it saw.
- **color-meaning**: when you point to colored cells, Claude finds them in the file and suggests a column that keeps what the color means.
- **money-rounding**: amounts are computed with your rounding rule and Decimal, so totals match your accounting program to the won.
- **pdf-tools**: when a folder has a PDF over 10 pages and the program to read it in parts is missing, you are told what to install.
- **reader-first**: before drafting a document, Claude says who it is for, what it is for and how long it will be.
- **fill-gaps**: when Claude writes a document from files you gave it, Claude is told not to make up a number, date or name the files do not have: it writes [확인 필요] there and lists those places at the end of its reply. A judgment the files support is marked as an inference. A fact Claude knows on its own, such as a tax rate, counts as missing unless the files state it, and a value computed from the files' numbers comes with how it was computed. This cuts made-up content without ruling it out, so check the unmarked parts too before you send it.
- **fresh-eyes**: before you send something, a fresh reader looks it over and points out only what is unclear or could be misread.
- **brief-first**: when you ask for a plan or PRD without a reference file, Claude first asks a few multiple-choice questions, writes the answers into BRIEF.md, and drafts from that file in a new conversation.
- **answer-first**: Claude leads with the answer in one plain sentence.
- **compaction-checkpoint**: your decisions survive when a long conversation is shortened.
- **instruction-change**: Claude is told when its instruction files changed, so it does not keep following old rules.
- **investigation**: when something is broken, Claude confirms the cause before changing anything, then checks that the problem is gone.
- **dangerous-command**: a recognized command that would destroy work, or send your files away, is stopped.
- **repeated-commands**: when Claude types out the same long command in a third conversation, it saves the command as a script file in the folder and runs that from then on. In Claude Code you approve that one script once instead of each long command.
- **unbacked-claims**: notes a reply that says tests passed, or promises later work, when nothing Claude did backs it.

Other pieces protect code projects that use Git, such as keeping passwords out of shared code. Claude can explain them if you work with Git.

## How a trial decides

Some pieces are tried before they stay. In about four of five sessions Claude uses the piece, and in the rest it does not. Claude then compares how often you had to ask again, or had work handed back to you, with and without it.

- **Helped**: it stays on.
- **No clear difference** after four weeks: it is turned off.
- **Made things worse**: it is turned off.

A clear result can come sooner. You can keep or remove any piece at any time: just say so. Protective pieces are not tried this way; they stay on while you keep them.

## What stays on your computer

This plugin never sends your conversations anywhere. It reads them on this computer and keeps what it needs there, mostly counts such as how often you asked again; the checkpoint piece also keeps a short note from the session, and file-history keeps copies of your folder's files for 30 days in the plugin's own folder on this computer. It can show a card of numbers. Sharing that card, and with whom, is your choice.

## Stop or remove

- To stop one piece, say "Turn off" and its name.
- To remove the plugin, type `/plugin uninstall self-improving-harness@skills` in Claude Code, or `codex plugin remove self-improving-harness@skills` in a terminal for Codex. If you ever let it try one of your own hooks, first ask Claude to put that hook back.

## Words you may see

- **Piece**: one helper you can turn on or off.
- **Trial**: a comparison of sessions with and without a piece.
- **Session**: one Claude Code conversation, from opening it to closing it.
- **Hook**: a small program Claude Code runs at a set moment, such as before a command.
- **Git, commit, push**: the tools programmers use to keep the history of their files and share it.

For every detail, see the [README](README.md).
