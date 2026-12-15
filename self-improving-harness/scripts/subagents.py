"""Two pieces for Claude Code subagents.

A subagent is a separate model run inside one session. It cannot ask the user anything, and the
main session sees only its final report, so two things go wrong quietly:

- subagent-questions: on a judgment call that belongs to the user, a subagent picks an answer and
  reports it like a finding. Given one sentence in its task, it stops and returns the question
  instead. Tested 2026-12-10 on a spec with two conflicting values: without the sentence two of
  three subagents led with a guessed value; with it all three returned the question. The piece
  appends that sentence to a task that lacks it (PreToolUse updatedInput, no permission decision,
  so the call goes through the normal permission check) and tells the main session what such a
  reply means.
- subagent-readonly: a subagent commits, pushes or posts, and nobody reads it before it persists.
  Claude Code runs hooks inside a subagent and names it in the hook input (agent_id), so a call
  that carries agent_id and would write git history or GitHub is denied. Reads pass, and so does
  text that only names those commands: matching runs on the executable surface, and on the raw
  command where it hands a string to another shell.

Codex hooks cannot read a subagent's task and do not name the subagent behind a command, so these
pieces run in Claude Code only.
"""
import re
import subprocess

from protection import SHELL_TOOLS, command_surface

TOKEN = "BLOCKED-NEEDS-HUMAN"
SENTENCE = "If you hit a judgment call that requires the human, STOP and return BLOCKED-NEEDS-HUMAN with the question."
NOTE = ("self-improving-harness appended one sentence to this subagent's task. A reply that starts with BLOCKED-NEEDS-HUMAN "
        "carries a question for the user: ask them in plain words, and never answer it yourself.")


def escape_sentence(event):
    """The hook output that appends the stop sentence to an Agent task lacking it, else None."""
    tool_input = event.get("tool_input") or {}
    prompt = tool_input.get("prompt")
    if event.get("tool_name") != "Agent" or not isinstance(prompt, str) or not prompt.strip() or TOKEN in prompt:
        return None
    # updatedInput replaces the whole input, so every other field rides along unchanged.
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "updatedInput": dict(tool_input, prompt=prompt + "\n\n" + SENTENCE),
                                   "additionalContext": NOTE}}


# A command that hands a string to another shell; there the quoted text is what runs.
REENTRY = re.compile(r"(?:^|[;&|])[ \t]*(?:eval\b|ssh[ \t])|\|[ \t]*(?:bash|sh|zsh|dash)\b|"
                     r"(?:^|[^\w./-])(?:bash|sh|zsh|dash)[ \t]+(?:-[a-z]*c\b|<<)", re.M)
# A wrapper may carry options, numbers and assignments of its own (timeout 60, xargs -I{},
# env -i PATH=...), and the binary may be named by path (/usr/bin/git).
WRAP = r"(?:command|env|exec|nohup|time|timeout|sudo|xargs|nice|caffeinate|stdbuf)"
WTOK = r"(?:-\S*|\d\S*|[A-Za-z_]\w*=\S*)"
GITOPT = r"git(?:[ \t]+(?:-[Cc][ \t]+\S+|--[a-z-]+(?:=\S+)?))*[ \t]+"
WRITES = (
    ("a git history write (commit, push, merge, rebase, tag)",
     GITOPT + r"(?:commit|push|merge|rebase|cherry-pick|revert|am)(?:[ \t]|$)"),
    ("a git history write (commit, push, merge, rebase, tag)",
     GITOPT + r"tag[ \t]+(?:-[asdfmuF]|--(?:annotate|sign|delete|force|message|file)|[^-\s])"),
    ("a GitHub write (pull request, issue, release or repository)",
     r"gh[ \t]+(?:pr[ \t]+(?:create|merge|edit|close|reopen|comment|review|ready)|"
     r"issue[ \t]+(?:create|edit|close|reopen|comment|delete|transfer|lock)|"
     r"release[ \t]+(?:create|edit|delete|upload)|repo[ \t]+(?:create|delete|edit|rename))(?:[ \t]|$)"),
)
API = r"gh[ \t]+api[ \t][^|;&\n]*"
API_METHOD = API + r"(?:-X|--method)[ \t=]*(?:POST|PATCH|PUT|DELETE)"
API_FIELD = API + r"[ \t](?:-f|-F|--field|--raw-field|--input)[ \t=]"
API_GET = API + r"(?:-X|--method)[ \t=]*GET"
API_GRAPHQL = r"gh[ \t]+api[ \t]+graphql"
MUTATION = re.compile(r"(?:^|[^A-Za-z_])mutation(?:[^A-Za-z_]|$)")


def position(reentry):
    """Where a command starts: a line start or after | ; & ( $(, behind assignments, wrappers and a
    directory. In a re-entry the payload also starts right after its opening quote."""
    start = r"(?:^|[|;&(]|\$\(" + (r"|['\"]" if reentry else "") + r")"
    return (start + r"[ \t]*(?:(?:[A-Za-z_]\w*=\S*|" + WRAP + r"(?:[ \t]+" + WTOK + r")*)[ \t]+)*(?:\S*/)?")


def persist_check(event):
    """The denial for a subagent's shell command that writes git history or GitHub, else None."""
    if not event.get("agent_id") or event.get("tool_name") not in SHELL_TOOLS:
        return None
    raw = (event.get("tool_input") or {}).get("command") or ""
    if not raw.strip():
        return None
    try:
        surface = command_surface(raw, event.get("tool_name"))
    except (OSError, RecursionError, subprocess.SubprocessError):
        surface = raw   # unreadable: match the raw text, which can only deny more
    reentry = bool(REENTRY.search(surface))
    text = raw if reentry else surface
    pos = position(reentry)

    def found(pattern):
        return re.search(pos + pattern, text, re.M)

    label = next((name for name, pattern in WRITES if found(pattern)), None)
    if not label and found(API_GRAPHQL):
        label = "a GitHub GraphQL mutation" if MUTATION.search(raw) else None
    elif not label and (found(API_METHOD) or (found(API_FIELD) and not found(API_GET))):
        label = "a GitHub API write"
    if not label:
        return None
    return ("A subagent ran " + label + ". Commits, pushes and pull request or issue writes stay in the main "
            "session, which reads the subagent's report before anything persists. Put the change, the diff or "
            "the text to post in the report and stop.")
