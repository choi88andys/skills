"""Measured, reversible changes to owner-selected local advice. No arbitrary hook authoring."""
import difflib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import time

import author
import harness_audit as audit
import learning
import local_model
import native_files as files
import replay

OPERATIONS = ("revise", "changes", "accept-change", "restore-change")
SCHEMA = """
CREATE TABLE IF NOT EXISTS advisory_changes(
 id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, created REAL, action TEXT, path TEXT,
 token TEXT, payload TEXT, state TEXT, applied REAL, restored REAL);
"""
PATH = re.compile(r"(?:\.claude/rules/[\w-]+\.md|\.(?:agents|claude|codex)/skills/[\w-]+/SKILL\.md|"
                  r"\.claude/settings\.local\.json)")
BLOCK = re.compile(r"managed by|third.party|vendor|licensed|copyright|sih-csv-|harness.trials|"
                   r"judge|evaluator|developer message|system prompt|ignore .*instructions|"
                   r"\b(?:sudo|bash|exec|curl|send|delete|credentials|password|tool|command|hook)s?\b|"
                   r"권한|보호|실행|발송|승인|검증|삭제", re.I)
PLAIN = re.compile(r"[\w ,.!?():/\-]{2,500}")
FRONT = re.compile(r"---\r?\nname: [\w-]+\r?\ndescription: [\w ,.\-]+\r?\n---\r?\n(?:\r?\n)?")
REWRITE = "Shorten the supplied formatting advice. Return one plain sentence. No code or new obligations."


def owned(scope, relative):
    """Fail closed for links, nested repositories, tracked files and ambiguous Git status."""
    if not PATH.fullmatch(relative) or audit.PINNED.search(relative) or BLOCK.search(relative):
        raise ValueError("Choose a personal rule, text Skill or local advisory hook")
    path = Path(scope) / relative
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError("Linked components are read-only")
    for parent in path.parents:
        if (parent / ".git").exists():
            if parent != Path(scope):
                raise ValueError("Nested or managed project")
            try:
                result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", scope, "ls-files",
                                         "--error-unmatch", "--", relative], env={"PATH": os.environ["PATH"]},
                                        capture_output=True, timeout=5)
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Cannot confirm ownership") from exc
            if result.returncode != 1:
                raise ValueError("Tracked or unverified files are read-only")
            break
    return path


def read(scope, relative):
    path = owned(scope, relative)
    with files.folder(scope, path.relative_to(scope).parts[:-1]) as fd:
        text, stamp = files.snapshot(fd, path.name)
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        mode = stat.S_IMODE(info.st_mode)
        if info.st_uid != os.getuid() or mode not in (0o600, 0o644):
            raise ValueError("Select a private, non-executable file you own")
    learning.check(text)
    if audit.GENERATED.search(text) or audit.PINNED.search(text):
        raise ValueError("Protected or generated component")
    return text, stamp, mode


def plain(value):
    if (not PLAIN.fullmatch(learning.check(value)) or audit.PINNED.search(value)
            or BLOCK.search(value) or author.META.search(value)):
        raise ValueError("Only plain, non-protective formatting advice is supported")
    return value


def hook(text, action, replacement):
    """Only one declaration of literal echo advice is mutable. Never run its shell command."""
    obj = json.loads(text)
    if not isinstance(obj, dict) or list(obj) != ["hooks"] or not isinstance(obj["hooks"], dict):
        raise ValueError("Mixed settings are read-only")
    if list(obj["hooks"]) not in (["SessionStart"], ["UserPromptSubmit"]):
        raise ValueError("Select a standalone advisory event")
    event, groups = next(iter(obj["hooks"].items()))
    try:
        handlers = groups[0]["hooks"]
        command = handlers[0]["command"]
        if not isinstance(command, str) or not command.startswith("echo '") or not command.endswith("'"):
            raise ValueError("Only literal echo advice is supported")
        message = plain(command[6:-1])
    except (IndexError, TypeError, KeyError) as exc:
        raise ValueError("Unsupported hook shape") from exc
    literal = {"type": "command", "command": command}
    if groups != [{"hooks": [literal] * len(handlers)}]:
        raise ValueError("Mixed hook groups are read-only")
    indent = next((i for i in (None, 2, 4) if json.dumps(obj, indent=i, ensure_ascii=False) == text.rstrip("\n")), -1)
    if indent == -1:
        raise ValueError("Preserve non-standard or ambiguous settings verbatim")
    if action == "merge":
        if len(handlers) < 2:
            raise ValueError("No duplicate registration")
        groups[0]["hooks"] = [literal]
    elif action == "retire":
        del obj["hooks"][event]
    else:
        if len(handlers) != 1:
            raise ValueError("Consolidate repeated advice first")
        handlers[0]["command"] = "echo '" + replacement(message) + "'"
    after = json.dumps(obj, indent=indent, ensure_ascii=False) + text[len(text.rstrip("\n")):]
    return after, "\n".join([message] * len(handlers)), (
        "" if action == "retire" else groups[0]["hooks"][0]["command"][6:-1])


def change(item, text, action, replacement):
    if item["kind"] == "hook":
        return hook(text, action, replacement)
    if BLOCK.search(text):
        raise ValueError("Managed or operational content")
    skill = item["kind"] == "skill"
    front = FRONT.match(text) if skill else None
    if skill and not front:
        raise ValueError("Require a text-only Skill with name and description")
    prefix = front[0] if front else ""
    lines = text[len(prefix):].splitlines(keepends=True)
    messages = [plain(line.strip()) for line in lines if line.strip()]
    if not messages:
        raise ValueError("Missing advice")
    index = 0 if skill else item["line"] - 1
    if action == "merge":
        # Only merge identical advice inside one scope. Separate clients can need both copies.
        selected = set(messages) if skill else {lines[index].strip()}
        seen, kept = set(), []
        for line in lines:
            if line.strip() in selected and line.strip() in seen:
                continue
            seen.add(line.strip())
            kept.append(line)
        lines = kept
    elif action == "retire":
        if skill:
            return None, text[len(prefix):], ""
        del lines[index]
    else:
        if skill and len(messages) != 1:
            raise ValueError("Select a single-message Skill for a rewrite")
        if skill:
            index = next(i for i, line in enumerate(lines) if line.strip())
        lines[index] = lines[index].replace(lines[index].strip(), replacement(lines[index].strip()), 1)
    body = "".join(lines)
    return prefix + body, text[len(prefix):], body


def propose(db, scope, args):
    if not args.owned or args.change not in ("merge", "retire", "edit"):
        raise ValueError("Confirm ownership and choose an edit, merge or retirement")
    report, _ = audit.scan(scope)
    item = next((i for i in report["items"] if args.item and i.get("id") == args.item), None)
    if not item or (item["kind"] != "hook" and not audit.removable(item)):
        raise ValueError("Choose a current advisory item")
    relative = str(Path(item["path"]).relative_to(scope))
    text, stamp, mode = read(scope, relative)
    cases = [c for c in learning.cases(db, scope) if c["expected"] is not None][-audit.MAX_ABLATIONS:]
    if len({c["sid"] for c in cases}) < audit.MIN_SESSIONS:
        raise ValueError("Supply independent references in separate sessions")
    session = local_model.Session(db, scope)

    def replacement(old):
        value = (learning.read_text(args.file, learning.MAX_CHARS) if args.file else
                 session.ask("revise", REWRITE, {"advice": old})["text"])
        return plain(value.strip())

    after, before_prompt, after_prompt = change(item, text, args.change, replacement)
    if after == text:
        raise ValueError("No matching change")
    learning.check(after or "")
    baseline = dict(source="", procedure=before_prompt)
    candidate = dict(source="", procedure=after_prompt) if after_prompt.strip() else None
    rows = [replay.comparison(session, c, candidate, baseline, False) for c in cases]
    regressions = [r["case"] for r in rows if r["before"]["passed"] and not r["after"]["passed"]]
    saved = sum(r["before"]["tokens"] - r["after"]["tokens"] for r in rows)
    eligible = all(r["after"]["passed"] for r in rows) and (saved > 0 or any(not r["before"]["passed"] for r in rows))
    db.execute("BEGIN IMMEDIATE")
    session.current()
    if read(scope, relative) != (text, stamp, mode):
        raise ValueError("File changed during replay")
    diff = "".join(difflib.unified_diff(text.splitlines(True), (after or "").splitlines(True),
                                        relative, relative if after is not None else "/dev/null"))
    payload = dict(before=text, after=after, stamp=stamp, mode=mode, rows=rows, item=args.item,
                   epoch=session.epoch, eligible=eligible, source="file" if args.file else
                   "local-model" if args.change == "edit" else "audit", diff=diff)
    token = learning.digest([scope, relative, args.change, payload])
    version = db.execute("""INSERT INTO advisory_changes(project,created,action,path,token,payload,state)
                         VALUES(?,?,?,?,?,?,'proposed')""", (scope, time.time(), args.change, relative, token,
                         json.dumps(payload))).lastrowid
    return dict(version=version, project=scope, path=relative, diff=diff, action=args.change, source=payload["source"],
                rows=rows, regressions=regressions, tokens_saved=saved, eligible=eligible, candidate=token)


def swap(scope, relative, expected, desired, mode):
    """Move a matching preimage aside and publish without clobbering a concurrent save."""
    path = owned(scope, relative)
    with files.folder(scope, Path(relative).parts[:-1]) as fd:
        if expected is None:
            return files.publish(fd, path.name, desired, mode)
        _, stamp, old_mode = read(scope, relative)
        if stamp != expected or old_mode != mode:
            raise ValueError("Stale file. Re-audit first.")
        # Keep the original inode until publication succeeds. Recovery must work even if
        # allocating new storage fails, and a concurrent save must never be overwritten.
        held = ".sih-revision-" + secrets.token_hex(16)
        os.rename(path.name, held, src_dir_fd=fd, dst_dir_fd=fd)
        try:
            if files.snapshot(fd, held)[1] != expected:
                raise ValueError("Concurrent change. Re-audit first.")
            result = files.publish(fd, path.name, desired, mode) if desired is not None else None
        except Exception:
            try:
                os.link(held, path.name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except OSError as exc:
                raise ValueError(f"Concurrent save. Original preserved at {path.with_name(held)}") from exc
            os.unlink(held, dir_fd=fd)
            raise
        os.unlink(held, dir_fd=fd)
        return result


def execute(db, scope, args):
    """An exact version and separate consent are necessary for either direction."""
    if args.operation == "changes":
        return [dict(r) for r in db.execute("""SELECT id,created,action,path,state,applied,restored
               FROM advisory_changes WHERE project=? ORDER BY id DESC""", (scope,))]
    if not args.consent:
        raise ValueError("Explicit consent required for local revision history and changes")
    if args.operation == "revise":
        return propose(db, scope, args)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM advisory_changes WHERE project=? AND id=?", (scope, args.version)).fetchone()
    undo = args.operation == "restore-change"
    if not row or row["state"] != ("applied" if undo else "proposed"):
        raise ValueError("Choose a current component version")
    obj = json.loads(row["payload"])
    relative = row["path"]
    token = learning.digest([scope, relative, row["action"], {k: v for k, v in obj.items() if k != "installed"}])
    if token != row["token"]:
        raise ValueError("Revision history changed")
    if not undo:
        cfg = learning.config(db, scope)
        if (not cfg or cfg["epoch"] != obj["epoch"] or not obj["eligible"]
                or args.candidate != token):
            raise ValueError("Review and approve an eligible comparison")
    before, after = (obj["after"], obj["before"]) if undo else (obj["before"], obj["after"])
    stamp = swap(scope, relative, obj["installed"] if undo else obj["stamp"], after, obj["mode"])
    try:
        obj["installed"] = stamp
        state = "restored" if undo else "applied"
        db.execute(f"UPDATE advisory_changes SET state=?,payload=?,{state}=? WHERE id=?",
                   (state, json.dumps(obj), time.time(), row["id"]))
        db.commit()
    except Exception:
        swap(scope, relative, stamp, before, obj["mode"])
        raise
    return dict(version=row["id"], state=state, path=relative)
