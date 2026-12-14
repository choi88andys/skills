"""unbacked-claims: a turn may not end on a claim that nothing in the turn backs.

Ported from the author's own harness, where the same check has judged every turn end since
2026-07-31. Its record there through 2026-12-10 set the defaults in claims.default.json:
  assert-ci-green      851 claims backed by a CI query; 113 turns sent back, 61 of which then
                       queried CI.
  assert-tests-passed  857 backed; 181 sent back, then switched to recording only, because a test
                       run these patterns cannot see sends a correct report back too.
  defer-unhomed        73 promises sent back; 7 then got a home and 9 an override, the rest were
                       dropped from the reply.

An entry names a claim and what would back it:
  assertion  the reply reports a step as done or verified, or promises later work; evidence is a
             command or tool call in the same turn.
  denial     the reply says a capability is unavailable, about a subject the turn acted on;
             evidence is the probe that settles it.

The built-in entries are generic. A repository adds its own in .claude/capabilities.json, a JSON
list of objects with the same fields; an entry there replaces a built-in of the same name. A
denial entry needs denial_re, subject_re, action_re and probe, which only that repository knows
(the host whose sudo was doubted, and the command that checks it).

A repository's file is trusted as its CLAUDE.md is: its probe reaches the model as an instruction,
and the agent's permission rules still decide whether that command runs.

A project starts in observe mode: the check records what it would have sent back and never
blocks. `catalog enforce` turns blocking on once the user has seen those records, and a blocked
turn is sent back at most twice. An entry with "enforce": false only ever records. A reply can
end with <!--capability-override: reason--> when the evidence is something this check cannot see.

The turn is read from Claude Code's transcript or a Codex rollout, from the last user message. A
command counts as evidence only when it acts: a reader (grep, cat, sed, jq and the like) or a
heredoc body that merely names a test runner does not.
"""
import json
import os
import re
import time
from pathlib import Path

import workflows
from metrics import _codex_command, _codex_text
from protection import SHELL_TOOLS

DEFAULTS = Path(__file__).with_name("claims.default.json")
REPOSITORY = Path(".claude") / "capabilities.json"
MAX_BOUNCES = 2
OPEN_FOR = 15 * 60  # a block left unanswered this long is not audited on the next stop
READY_WAIT = 2.0    # the transcript can lag the Stop event by the final message
OVERRIDE = re.compile(r"<!--capability-override:\s*([^>]*?)\s*-->")
READERS = frozenset((
    "grep egrep fgrep rg ag ack jq yq awk sed cat bat head tail less more echo printf wc sort "
    "uniq cut tr comm diff strings column nl rev od xxd ls find fd stat file basename dirname "
    "readlink realpath du").split())
HEREDOC = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SEPARATORS = re.compile(r"&&|[;|`()\n]")
PATTERNS = ("claim_re", "exclude_re", "subject_re", "denial_re", "action_re", "evidence_re",
            "evidence_tools_re")


def _compile(entry):
    """A usable entry with compiled patterns, or None. Patterns are POSIX-style and match the
    lowered reply, so `.` crosses lines as it does in the shell original."""
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"]:
        return None
    mode = entry.get("mode") or "denial"
    try:
        rule = {key: re.compile(entry[key], re.DOTALL) for key in PATTERNS
                if isinstance(entry.get(key), str) and entry[key]}
    except re.error:
        return None
    if "evidence_re" not in rule and "evidence_tools_re" not in rule:
        return None
    if mode == "assertion" and "claim_re" not in rule:
        return None
    if mode == "denial" and not {"denial_re", "subject_re", "action_re"} <= set(rule):
        return None
    if mode not in ("assertion", "denial"):
        return None
    rule.update(name=entry["name"], mode=mode, enforce=entry.get("enforce") is not False,
                message=str(entry.get("message") or ""), probe=str(entry.get("probe") or ""))
    return rule


def _read(path):
    try:
        items = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return items if isinstance(items, list) else []


def entries(scope):
    """The built-in entries, with the repository's file merged over them by name."""
    merged = {}
    for item in (*_read(DEFAULTS), *_read(Path(scope) / REPOSITORY)):
        rule = _compile(item)
        if rule:
            merged[rule["name"]] = rule
    return list(merged.values())


def _backward(path, block=1 << 16):
    """Complete lines of a file, last first; an active writer's partial line is skipped later."""
    with open(path, "rb") as stream:
        stream.seek(0, os.SEEK_END)
        position, tail = stream.tell(), b""
        while position > 0:
            step = min(block, position)
            position -= step
            stream.seek(position)
            lines = (stream.read(step) + tail).split(b"\n")
            tail = lines[0]
            for line in reversed(lines[1:]):
                if line.strip():
                    yield line
        if tail.strip():
            yield tail


def _rows(path):
    for raw in _backward(path):
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _prompt(row):
    """A message the user typed (string content): not a tool result, and not text Claude Code
    put into the turn itself (isMeta: a skill's body, a hook's feedback). A skill loaded midway
    through a turn must not restart it, or the commands run before it would vanish as evidence."""
    message = row.get("message") if row.get("type") == "user" and not row.get("isMeta") else None
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, str) else None


def _content(row):
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []


def _claude_last_is_text(path):
    for row in _rows(path):
        if row.get("type") == "assistant":
            return any(c.get("type") == "text" for c in _content(row))
    return False


def claude_turn(path, last_message="", wait=None):
    """(anchor, text, commands, tools) of the turn that just ended in a Claude transcript.
    Evidence counts from the last prompt that is not a background-task notification, so a
    notification arriving mid-turn does not hide the commands run before it."""
    deadline = time.time() + (READY_WAIT if wait is None else wait)
    while not _claude_last_is_text(path) and time.time() < deadline:
        time.sleep(0.1)
    rows = []
    for row in _rows(path):
        rows.append(row)
        prompt = _prompt(row)
        if prompt is not None and not prompt.startswith("<task-notification>"):
            break
    rows.reverse()
    starts = [i for i, row in enumerate(rows) if _prompt(row) is not None]
    start = starts[-1] if starts else -1
    text = [c.get("text") or "" for row in rows[start + 1:] if row.get("type") == "assistant"
            for c in _content(row) if c.get("type") == "text"]
    if not any(t.strip() for t in text) and last_message:
        text = [last_message]
    uses = [c for row in rows if row.get("type") == "assistant" for c in _content(row)
            if c.get("type") == "tool_use"]
    commands = [str((c.get("input") or {}).get("command") or "") for c in uses if c.get("name") in SHELL_TOOLS]
    anchor = (rows[start].get("uuid") or rows[start].get("timestamp") or "") if start >= 0 else ""
    return str(anchor), "\n".join(text), commands, [str(c.get("name") or "") for c in uses]


def is_rollout(path):
    """A Codex rollout starts with session_meta and carries event_msg rows; a Claude transcript
    has neither."""
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for _, line in zip(range(5), stream):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("type") in ("session_meta", "event_msg", "response_item"):
                    return True
    except OSError:
        return False
    return False


def codex_turn(path, last_message=""):
    """(anchor, text, commands, tools) of the turn that just ended in a Codex rollout. The rollout
    can lag the hook, so a turn whose last item is not a message takes the payload's
    last_assistant_message as its final text."""
    items = []
    for row in _rows(path):
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if row.get("type") != "event_msg" or payload.get("type") != "item_completed":
            continue
        item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
        items.append((row.get("timestamp") or "", item))
        if item.get("type") == "UserMessage":
            break
    items.reverse()
    anchor = items[0][0] if items and items[0][1].get("type") == "UserMessage" else ""
    text = [_codex_text(item.get("content")) for _, item in items if item.get("type") == "AgentMessage"]
    if last_message and (not items or items[-1][1].get("type") != "AgentMessage"):
        text.append(last_message)
    commands = [_codex_command(item) for _, item in items if item.get("type") == "CommandExecution"]
    tools = ["Write" for _, item in items if item.get("type") == "FileChange"]
    return str(anchor), "\n".join(text), commands, tools


def actionable(commands):
    """The command segments that act. Heredoc bodies go first: a note written to a file that
    names `gh pr checks` checked nothing. Then each segment between &&, ;, |, a backtick or a
    parenthesis is dropped when its program, after any VAR=value prefixes, only reads."""
    kept, tag = [], None
    for command in commands:
        for line in command.splitlines():
            if tag:
                if line.strip() == tag:
                    tag = None
                continue
            found = HEREDOC.search(line)
            if found:
                tag = found.group(1)
            kept.append(line)
    acting = []
    for segment in SEPARATORS.split("\n".join(kept)):
        words = segment.split()
        while words and ASSIGNMENT.match(words[0]):
            words.pop(0)
        if not words:
            continue
        program = words[0].rsplit("/", 1)[-1].strip("'\"")
        if program not in READERS:
            acting.append(segment.strip())
    return "\n".join(acting)


def _backed(rule, acts, tools):
    return bool(("evidence_re" in rule and rule["evidence_re"].search(acts)) or
                ("evidence_tools_re" in rule and rule["evidence_tools_re"].search(tools)))


def _claimed(rule, text):
    if rule["mode"] == "assertion":
        return (rule["claim_re"].search(text) and
                ("subject_re" not in rule or rule["subject_re"].search(text)) and
                not ("exclude_re" in rule and rule["exclude_re"].search(text)))
    return rule["denial_re"].search(text) and rule["subject_re"].search(text)


def _reason(rule):
    if rule["mode"] == "denial":
        return ("This turn says a capability is unavailable, but the probe that settles it did not run.\n"
                f"{rule['message']}\nRun it, then finish the reply again with what it returned:\n"
                f"    {rule['probe']}\nIf the probe cannot run here, say why and end the reply with "
                "<!--capability-override: one-line reason-->.")
    return ("This turn ends on a claim that nothing in the turn backs.\n"
            f"{rule['message']}\nBack it and finish the reply again with what came back, or drop "
            "the claim and say plainly what was not checked. If something this check cannot see "
            "backs it (a tool result, an earlier turn), say so and end the reply with "
            "<!--capability-override: one-line reason-->.")


def at_stop(db, scope, sid, event, blocking):
    """Judge one Stop. Returns (events to record, a block reason or None). In observe mode, or for
    an entry with "enforce": false, an unbacked claim is recorded as `observed` and never blocks.
    The stop that follows a block (stop_hook_active) only records whether the turn then backed
    the claim (resolved), overrode it, or ended without either (unresolved)."""
    path = event.get("transcript_path")
    if not path or not Path(path).is_file():
        return [], None
    rules = {rule["name"]: rule for rule in entries(scope)}
    if not rules:
        return [], None
    opened = workflows.get(db, scope, sid, "claims-open") or {}
    continuation = bool(event.get("stop_hook_active"))
    if continuation and not opened:
        return [], None
    last = event.get("last_assistant_message") or ""
    anchor, text, commands, tools = (codex_turn(path, last) if is_rollout(path)
                                     else claude_turn(path, last))
    if not text.strip():
        return [], None
    lowered, acts, used = text.lower(), actionable(commands).lower(), "\n".join(tools)
    override = OVERRIDE.search(text)
    events = []
    if continuation:
        now = time.time()
        for name, since in sorted(opened.items()):
            rule = rules.get(name)
            if rule and now - since <= OPEN_FOR:
                verdict = "override" if override else "resolved" if _backed(rule, acts, used) else "unresolved"
                events.append(f"{verdict}:{name}")
        workflows.put(db, scope, sid, "claims-open", {})
        return events, None
    for name, rule in rules.items():
        if not _claimed(rule, lowered):
            continue
        if override:
            events.append(f"override:{name}")
        elif rule["mode"] == "denial" and not rule["action_re"].search(acts):
            events.append(f"talk-only:{name}")  # a post-mortem quoting the denial acted on nothing
        elif _backed(rule, acts, used):
            events.append(f"backed:{name}")
        elif not blocking or not rule["enforce"]:
            events.append(f"observed:{name}")
        else:
            state = workflows.get(db, scope, sid, "claims-bounce:" + name) or {}
            count = state.get("count", 0) if state.get("anchor") == anchor else 0
            if count >= MAX_BOUNCES:
                events.append(f"exhausted:{name}")
                continue
            workflows.put(db, scope, sid, "claims-bounce:" + name, {"anchor": anchor, "count": count + 1})
            workflows.put(db, scope, sid, "claims-open", {**opened, name: time.time()})
            events.append(f"block:{name}")
            return events, _reason(rule)
    return events, None
