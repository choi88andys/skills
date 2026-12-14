"""Context and verification pieces. Private session state never enters a report card."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from metrics import records
from protection import SCRIPTS, SHELL_TOOLS, git

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_session (
    project TEXT, session TEXT, name TEXT, value TEXT NOT NULL, PRIMARY KEY(project,session,name));
CREATE TABLE IF NOT EXISTS catalog_tests (project TEXT PRIMARY KEY, command TEXT NOT NULL);
"""
MAX_CONTEXT = 6000
MAX_FILES = 30
COMMIT = re.compile(r"\bcommit\b|커밋", re.I)
BUG = re.compile(r"\b(?:bug|broken|debug|investigate|regression|crashes)\b|오류|버그|왜 안", re.I)


def get(db, scope, sid, key):
    row = db.execute("SELECT value FROM catalog_session WHERE project=? AND session=? AND name=?",
                     (scope, sid, key)).fetchone()
    return json.loads(row[0]) if row else None


def put(db, scope, sid, key, value):
    db.execute("INSERT OR REPLACE INTO catalog_session VALUES(?,?,?,?)",
               (scope, sid, key, json.dumps(value)))


def drift(db, scope, sid, event):
    """Compare only instructions the client loaded. Rebaseline at each new load or compaction."""
    path = event.get("transcript_path")
    if not path or event.get("agent_id") or not Path(path).is_file():
        return
    offset, baseline = get(db, scope, sid, "instructions") or (0, {})
    with open(path, "rb") as stream:
        if os.fstat(stream.fileno()).st_size < offset:
            offset, baseline = 0, {}
        stream.seek(offset)
        for line in stream:
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            if b'"attachment"' not in line:
                continue
            try:
                loaded = json.loads(line).get("attachment") or {}
            except (ValueError, AttributeError):
                continue
            if loaded.get("type") == "instructions":
                baseline = {f["path"]: digest(f.get("content") or "") for f in loaded.get("files", [])
                            if f.get("path") and f.get("type") != "AutoMem"}
    changes = []
    for name, previous in list(baseline.items()):
        try:
            current = digest(Path(name).read_text(errors="replace"))
        except OSError:
            current = None
        if current != previous:
            changes.append(name)
            baseline[name] = current
    put(db, scope, sid, "instructions", [offset, baseline])
    if changes:
        return "Instructions loaded in this session changed on disk. Read the current files and their imports: " + ", ".join(changes)[:MAX_CONTEXT]


def digest(text):
    return hashlib.sha256(text.rstrip("\n").encode()).hexdigest()


def checkpoint(db, scope, sid, event):
    name = event["hook_event_name"]
    if name == "SessionStart" and event.get("source") == "compact":
        saved = get(db, scope, sid, "checkpoint")
        if saved:
            put(db, scope, sid, "checkpoint", None)
            return saved
    if name != "PreCompact":
        return
    path = event.get("transcript_path")
    if not path or not Path(path).is_file():
        return
    messages, files, commands = [], {}, []
    for row in records(Path(path)):
        if row.get("isMeta") or row.get("isSidechain") or row.get("isCompactSummary"):
            continue
        content = (row.get("message") or {}).get("content")
        if row.get("type") == "user" and isinstance(content, str) and not content.startswith("<"):
            messages = (messages + [content[:750]])[-4:]
        if row.get("type") == "assistant" and isinstance(content, list):
            for block in content:
                if block.get("type") != "tool_use":
                    continue
                data = block.get("input") or {}
                file = data.get("file_path") or data.get("notebook_path")
                if block.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit") and file:
                    files[file] = None
                if block.get("name") in SHELL_TOOLS:
                    commands = (commands + [str(data.get("command", ""))[:160]])[-4:]
    state = {"latest_user_messages": messages, "edited_files": list(files)[-MAX_FILES:],
             "recent_commands": commands, "latest_test": get(db, scope, sid, "test-result")}
    saved = "Pre-compaction record. Read earlier decisions and results in " + path + "\n" + json.dumps(state, ensure_ascii=False)
    prepared = get(db, scope, sid, "prepared")
    if prepared:
        saved = "Prepared checkpoint from this session:\n" + prepared + "\n" + saved
        put(db, scope, sid, "prepared", None)
    put(db, scope, sid, "checkpoint", saved[:MAX_CONTEXT])
    return "Preserve the user's decisions, test outcomes, open items and next action in the summary."


def fingerprint(scope):
    """Include HEAD, staged content, and unstaged or new paths. Keep only the digest locally."""
    h = hashlib.sha256(git(scope, "rev-parse", "--verify", "HEAD", check=False))
    h.update(git(scope, "ls-files", "--stage", "-z"))
    names = git(scope, "ls-files", "-m", "-o", "--exclude-standard", "-z")
    for name in sorted(set(names.split(b"\0")) - {b""}):
        path = Path(scope) / os.fsdecode(name)
        h.update(name + b"\0")
        try:
            st = path.lstat()
        except FileNotFoundError:
            h.update(b"deleted")
        else:
            h.update(str((st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)).encode())
    return h.hexdigest()


def verify(db, scope, sid, event):
    name = event["hook_event_name"]
    cmd, = db.execute("SELECT command FROM catalog_tests WHERE project=?", (scope,)).fetchone()
    if name == "UserPromptSubmit":
        put(db, scope, sid, "baseline", fingerprint(scope))
        put(db, scope, sid, "bounces", 0)
    elif name in ("PostToolUse", "PostToolUseFailure"):
        tool_input = event.get("tool_input") or {}
        if (event.get("tool_name") in SHELL_TOOLS and Path(event["cwd"]).resolve() == Path(scope)
                and not tool_input.get("run_in_background") and tool_input.get("command", "").strip() == cmd):
            result = event.get("tool_response") or {}
            passed = name == "PostToolUse" and (not isinstance(result, dict) or
                     (not result.get("interrupted") and result.get("exitCode", result.get("exit_code", 0)) == 0
                      and not result.get("backgroundTaskId")))
            put(db, scope, sid, "test-result", [fingerprint(scope), passed])
            return "passed" if passed else "failed"
    elif name == "Stop":
        base = get(db, scope, sid, "baseline")
        if base:
            current = fingerprint(scope)
            if current != base and get(db, scope, sid, "test-result") != [current, True]:
                count = get(db, scope, sid, "bounces") or 0
                if count < 3:
                    put(db, scope, sid, "bounces", count + 1)
                    return "Run the configured test in the project root and inspect its outcome before finishing: " + cmd
                return "exhausted"


def commit_review(scope):
    run = subprocess.run(["bash", str(SCRIPTS / "commit-review.sh")], cwd=scope, capture_output=True,
                         text=True, timeout=10, check=True)
    if "RUN review" in run.stdout:
        return ("Review the staged diff before committing. Check data loss, failure and retry paths, "
                "concurrent writes and public contracts. Address reproducible findings, then rerun verification.")
    return "Inspect and stage the intended changes, then score the staged diff with the catalog commit-review workflow before committing."


INVESTIGATION = ("Collect the symptom and reproduce it. Trace the failing path and compare a working case. "
                 "Write a falsifiable root-cause hypothesis and test one variable at a time. Add observability "
                 "after two failed fixes. After three rejected hypotheses, present the evidence and ask for direction. "
                 "Fix the confirmed cause, add a regression check and rerun the original scenario.")
