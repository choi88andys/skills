# Harness Trials without writing code

This page is for people who use Claude Code but do not write code. You do not need a terminal: everything below happens in the Claude Code window, in your own words.

## What it does for you

Harness Trials adds small helpers, called pieces, to Claude Code. Each piece changes one thing about how Claude works with you, for example:

- Claude starts each reply with the answer in one plain sentence, then the details.
- When a long conversation is shortened to make room, your decisions and exact words are saved first and given back after, so you need not repeat them.
- A recognized command that would delete work beyond recovery, or send your files off the computer, is stopped before it runs.

Nothing turns on without your yes. Some pieces are then tried on your own sessions and stay only if they help you.

## Install

You need a Mac or a Linux computer with Python 3.9 or later. If you are not sure, ask Claude: "Do I have Python 3.9 or later?"

In Claude Code, type these two lines, one at a time:

```text
/plugin marketplace add choi88andys/skills
/plugin install harness-trials@skills
```

Then close Claude Code and open it again.

## Talk to it in your own words

Ask Claude, in any language:

- "What can harness-trials do for me?"
- "Which pieces would help in this project?"
- "Turn on answer-first." or "Turn off answer-first."
- "What did my trials find?"

Claude runs the commands for you. If an answer has words you do not know, ask "Say that without technical terms."

## When Claude offers a piece

Now and then, at the start of a session, one line asks whether to turn a piece on. It says what would change for you. At most two offers come in a week.

- Reply `yes` (`네`, `예` and `응` work too) to turn it on in this project.
- Any other reply leaves it off. It is not offered again, but you can still ask for it by name.

A choice belongs to one project folder on this computer.

## Pieces that help without code

- **answer-first**: Claude leads with the answer in one plain sentence.
- **compaction-checkpoint**: your decisions survive when a long conversation is shortened.
- **instruction-change**: Claude is told when its instruction files changed, so it does not keep following old rules.
- **investigation**: when something is broken, Claude confirms the cause before changing anything, then checks that the problem is gone.
- **dangerous-command**: a recognized command that would destroy work, or send your files away, is stopped.
- **unbacked-claims**: notes a reply that says tests passed, or promises later work, when nothing Claude did backs it.

Other pieces protect code projects that use Git, such as keeping passwords out of shared code. Claude can explain them if you work with Git.

## How a trial decides

Some pieces are tried before they stay. In about four of five sessions Claude uses the piece, and in the rest it does not. Claude then compares how often you had to ask again, or had work handed back to you, with and without it.

- **Helped**: it stays on.
- **No clear difference** after four weeks: it is turned off.
- **Made things worse**: it is turned off.

A clear result can come sooner. You can keep or remove any piece at any time: just say so. Protective pieces are not tried this way; they stay on while you keep them.

## What stays on your computer

This plugin never sends your conversations anywhere. It reads them on this computer and keeps what it needs there, mostly counts such as how often you asked again; the checkpoint piece also keeps a short note from the session. It can show a card of numbers. Sharing that card, and with whom, is your choice.

## Stop or remove

- To stop one piece, say "Turn off" and its name.
- To remove the plugin, type `/plugin uninstall harness-trials@skills`. If you ever let it try one of your own hooks, first ask Claude to put that hook back.

## Words you may see

- **Piece**: one helper you can turn on or off.
- **Trial**: a comparison of sessions with and without a piece.
- **Session**: one Claude Code conversation, from opening it to closing it.
- **Hook**: a small program Claude Code runs at a set moment, such as before a command.
- **Git, commit, push**: the tools programmers use to keep the history of their files and share it.

For every detail, see the [README](README.md).
