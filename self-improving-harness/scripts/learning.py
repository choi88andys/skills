"""Separate, revocable consent for local trace analysis and whole-task replay."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time

import habits
import metrics
from runner import DAY

WINDOW = 30 * DAY
MAX_CASES = 120
MAX_CHARS = 12000
MAX_BATCH = 2 * 1024 * 1024
MAX_TOOLS = 32
SECRET = re.compile(r"-----BEGIN [^-]*PRIVATE KEY|(?:api[_-]?key|password|secret|authorization|token)"
                    r"\s*['\"]?\s*[:=]\s*\S+|\b(?:sk-|ghp_|github_pat_|xox[baprs]-|bearer )[\w.-]{8,}", re.I)
REFERENCE = re.compile(r"^(?:정답|기대 결과|expected output)\s*[:=]\s*(.+)$", re.I | re.S)
REVIEW = re.compile(r"^\s*(?:/self-improving-harness:review|새\s*skill\s*검토|review the new skill)", re.I)
SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_projects(
  project TEXT PRIMARY KEY, epoch TEXT NOT NULL, started REAL, capture INTEGER, inputs TEXT, output TEXT);
CREATE TABLE IF NOT EXISTS learning_cases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, sid TEXT, created REAL, request TEXT,
  inputs TEXT, result TEXT, feedback TEXT, expected TEXT, tools TEXT, pieces TEXT,
  complete INTEGER DEFAULT 0, source TEXT, UNIQUE(project,source));
CREATE TABLE IF NOT EXISTS learning_checkouts(case_id INTEGER PRIMARY KEY, checkout TEXT);
CREATE TRIGGER IF NOT EXISTS forget_case_checkout AFTER DELETE ON learning_cases BEGIN
 DELETE FROM learning_checkouts WHERE case_id=OLD.id;
END;
CREATE INDEX IF NOT EXISTS learning_age ON learning_cases(project,created);
CREATE INDEX IF NOT EXISTS learning_latest ON learning_cases(project,sid,id);
"""
# Only non-hidden, explicitly named regular files directly in the enrolled folder can be read.
EXTENSIONS = {".txt", ".csv", ".tsv", ".json", ".md", ".py", ".js", ".ts", ".sql", ".yaml", ".yml", ".xml"}
OPERATIONS = ["weekly", "validate", "start", "stop", "inspect", "import", "reference", "scores", "design", "replay", "audit", "ablate"]


def command(sub, operations, modes, tools, adapters):
    p = sub.add_parser("learn", help="Opt in to local analysis of task examples")
    p.add_argument("operation", choices=[*OPERATIONS, *operations])
    p.add_argument("--worktrees", action="store_true")
    p.add_argument("--owned", action="store_true")
    p.add_argument("--version", type=int)
    p.add_argument("--change", choices=("edit", "merge", "retire"))
    p.add_argument("--adapter", choices=tuple(adapters))
    p.add_argument("--device")
    p.add_argument("--exposed", action="append", choices=tuple(tools), default=[])
    p.add_argument("--mode", choices=[*modes, "inherit"])
    p.add_argument("--auto", action="store_true")
    p.add_argument("--include-user", action="store_true")
    p.add_argument("--measure", action="store_true")
    p.add_argument("--item")
    p.add_argument("--candidate")
    p.add_argument("--revision", type=int)
    p.add_argument("--project", required=True)
    p.add_argument("--consent", action="store_true")
    p.add_argument("--capture", action="store_true")
    p.add_argument("--input", action="append", default=[])
    p.add_argument("--output")
    p.add_argument("--file", type=Path)
    p.add_argument("--case", type=int)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def config(db, scope):
    return db.execute("SELECT * FROM learning_projects WHERE project=?", (scope,)).fetchone()


def check(text):
    """Reject whole examples rather than silently changing inputs or keeping a known secret."""
    if not isinstance(text, str) or len(text) > MAX_CHARS or "\0" in text or SECRET.search(text):
        raise ValueError("Use a shorter, secret-free text example")
    return text


def filename(name):
    if (not isinstance(name, str) or name.startswith((".", "~")) or re.search(r"[\\/:*?<>|\x00-\x1f]", name)
            or Path(name).suffix.lower() not in EXTENSIONS):
        raise ValueError("Use a plain text filename within the selected project")
    return name


def read_text(file, limit):
    """Reject symlinks and non-regular files before opening. Bound the read even on growth."""
    if file.is_symlink() or not file.is_file():
        raise ValueError("Select a regular local file")
    fd = os.open(file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Example exceeds the local input limit")
    return data.decode("utf-8")


def prune(db, scope):
    for table in ("learning_progress", "learning_runs"):
        db.execute(f"DELETE FROM {table} WHERE project=? AND created<?", (scope, time.time() - WINDOW))
    db.execute("DELETE FROM learning_drafts WHERE project=? AND created<?", (scope, time.time() - WINDOW))
    db.execute("""DELETE FROM learning_cases WHERE project=? AND (created<? OR id NOT IN
        (SELECT id FROM learning_cases WHERE project=? ORDER BY id DESC LIMIT ?))""",
               (scope, time.time() - WINDOW, scope, MAX_CASES))


def add(db, scope, sid, request, inputs, result=None, feedback=None, expected=None):
    """Return the new case ID, or None for an identical import. Keep pre-task inputs immutable."""
    if not isinstance(inputs, dict) or not check(request).strip() or not isinstance(sid, str) or not sid:
        raise ValueError("Each example needs session, request and optional file inputs")
    files = {filename(k): check(v) for k, v in inputs.items()}
    check(json.dumps(files, ensure_ascii=False))
    for value in (result, feedback, expected):
        if value is not None:
            check(value)
    fingerprint = digest([sid, request, files, result, feedback, expected]) if result is not None else None
    inserted = db.execute("""INSERT OR IGNORE INTO learning_cases
        (project,sid,created,request,inputs,result,feedback,expected,tools,pieces,complete,source)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (scope, digest(sid), time.time(), request, json.dumps(files),
        result, feedback, expected, "[]", "[]", int(result is not None), fingerprint))
    return inserted.lastrowid if inserted.rowcount else None


def observe(db, scope, event, pieces=(), checkout=None):
    """Return true only after capturing this request. Named files belong to the active checkout."""
    folder = Path(checkout or scope)
    cfg = config(db, scope)
    sid = event.get("session_id")
    if (not cfg or not cfg["capture"] or not sid or event.get("agent_id")
            or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")):
        return
    name = event.get("hook_event_name")
    # A session can switch checkouts. Keep its holdout identity but never attach a reply,
    # file or tool outcome from one directory to a request captured in a different one.
    previous = db.execute("""SELECT c.*,w.checkout FROM learning_cases c
                             LEFT JOIN learning_checkouts w ON w.case_id=c.id
                             WHERE c.project=? AND c.sid=? ORDER BY c.id DESC LIMIT 1""",
                          (scope, digest(sid))).fetchone()
    if previous and (previous["checkout"] or scope) != str(folder):
        previous = None
    if name == "UserPromptSubmit":
        prune(db, scope)
        if REVIEW.match(event.get("prompt") or ""):
            return
        if previous and previous["feedback"] is None:
            db.execute("UPDATE learning_cases SET feedback='' WHERE id=?", (previous["id"],))
        prompt = check(event.get("prompt") or "")
        if previous and previous["complete"] and previous["feedback"] is None:
            reference = REFERENCE.fullmatch(prompt.strip())
            db.execute("UPDATE learning_cases SET feedback=?,expected=coalesce(expected,?) WHERE id=?",
                       (prompt, reference[1] if reference else None, previous["id"]))
            if reference:
                return
        if not prompt.strip() or metrics.APPROVAL.fullmatch(prompt.strip()):
            return
        files = {filename(n): read_text(folder / n, MAX_CHARS) for n in json.loads(cfg["inputs"])}
        case = add(db, scope, sid, prompt, files)
        if str(folder) != scope:
            db.execute("INSERT INTO learning_checkouts VALUES(?,?)", (case, str(folder)))
        prune(db, scope)
    elif previous and not previous["complete"] and previous["feedback"] is None:
        if name == "Stop":
            result = (read_text(folder / filename(cfg["output"]), MAX_CHARS)
                      if cfg["output"] else event.get("last_assistant_message") or "")
            if check(result).strip():
                db.execute("UPDATE learning_cases SET result=?,complete=1 WHERE id=?", (result, previous["id"]))
        elif name in ("PostToolUse", "PostToolUseFailure"):
            tools = json.loads(previous["tools"])
            if len(tools) < MAX_TOOLS:
                tool = str(event.get("tool_name") or "")
                if re.fullmatch(r"[\w.-]{1,100}", tool):
                    tools.append([tool, name == "PostToolUseFailure"])
                    db.execute("UPDATE learning_cases SET tools=? WHERE id=?", (json.dumps(tools), previous["id"]))
    if pieces and (name == "UserPromptSubmit" or previous):
        db.execute("""UPDATE learning_cases SET pieces=? WHERE id=(SELECT max(id) FROM learning_cases
                    WHERE project=? AND sid=? AND complete=0 AND feedback IS NULL)""",
                   (json.dumps(sorted(set(pieces))), scope, digest(sid)))
    return name == "UserPromptSubmit"


def cases(db, scope):
    """Return complete examples in chronological order, omitting stale and interrupted turns."""
    rows = db.execute("SELECT * FROM learning_cases WHERE project=? AND complete=1 AND created>=? ORDER BY id",
                      (scope, time.time() - WINDOW))
    return [{**dict(r), **{k: json.loads(r[k]) for k in ("inputs", "tools", "pieces")}} for r in rows]


def failure(case):
    """Independent task oracle first. Feedback and tool errors can nominate an unscored case."""
    if case["expected"] is not None:
        return case["result"].strip() != case["expected"].strip()
    reply = case["feedback"] or ""
    return bool(habits.is_correction(reply) or metrics.is_reask(reply) or metrics.RECURRENCE.search(reply)
                or any(failed for _, failed in case["tools"]))


def scores(db, scope, entries):
    """Separate observed exposures, judged outcomes and blocks. A hint alone proves no benefit."""
    records = cases(db, scope)
    result = {}
    for piece, entry in entries.items():
        counts = dict(db.execute("""SELECT event,count(*) FROM catalog_events
                                    WHERE project=? AND piece=? GROUP BY event""", (scope, piece)))
        detail = {"criterion": entry.check, "events": counts}
        if entry.effect == "safety":
            reviewed, wrong = db.execute("""SELECT count(wrong),sum(wrong) FROM catalog_events
                WHERE project=? AND piece=? AND (event='block' OR event LIKE 'block:%')""", (scope, piece)).fetchone()
            detail.update(reviewed=reviewed, wrong=wrong if reviewed else None)
        elif entry.effect == "computed":
            check_row = db.execute("SELECT baseline,latest FROM catalog_checks WHERE project=? AND piece=?",
                                   (scope, piece)).fetchone()
            if check_row:
                detail.update(baseline=check_row[0], latest=check_row[1])
            if piece == "repeated-commands":
                detail.update(retyped=counts.get("returned", 0))
        else:
            exposed = [c for c in records if piece in c["pieces"]]
            judged = [c for c in exposed if c["expected"] is not None]
            detail.update(exposures=len(exposed), judged=len(judged),
                          failed=sum(map(failure, judged)) if judged else None)
            if entry.trial:
                row = db.execute("""SELECT t.metric, t.state, c.trial FROM catalog_choices c
                    JOIN trials t ON t.piece=c.trial WHERE c.project=? AND c.piece=?""", (scope, piece)).fetchone()
                if row:
                    detail.update(metric=row[0], state=row[1], arms=[dict(r) for r in db.execute(
                        """SELECT arm,count(*) AS sessions,sum(outcome) AS failures FROM samples
                           WHERE piece=? AND outcome>=0 GROUP BY arm""", (row[2],))])
        result[piece] = detail
    return result


def execute(db, scope, args):
    """Require separate consent for storage. A reference file is read only on explicit selection."""
    if args.operation == "inspect":
        cfg = config(db, scope)
        return {"enabled": bool(cfg), "capture": bool(cfg and cfg["capture"]),
                "cases": [dict(id=c["id"], failed=failure(c), scored=c["expected"] is not None,
                               pieces=c["pieces"], tools=len(c["tools"])) for c in cases(db, scope)]}
    if not args.consent:
        raise ValueError("Local task learning requires --consent")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if args.operation == "stop":
        for table in ("learning_progress", "learning_runs"):
            db.execute(f"DELETE FROM {table} WHERE project=?", (scope,))
        db.execute("DELETE FROM learning_drafts WHERE project=?", (scope,))
        db.execute("DELETE FROM learning_usage WHERE project=?", (scope,))
        db.execute("DELETE FROM learning_cases WHERE project=?", (scope,))
        db.execute("DELETE FROM learning_projects WHERE project=?", (scope,))
        return {"enabled": False}
    if args.operation == "start":
        options = (int(args.capture), json.dumps(sorted(map(filename, args.input))),
                   filename(args.output) if args.output else None)
        old = config(db, scope)
        if old and tuple(old[k] for k in ("capture", "inputs", "output")) != options:
            raise ValueError("Stop the previous enrollment before changing its capture scope")
        db.execute("INSERT OR IGNORE INTO learning_projects VALUES(?,?,?,?,?,?)",
                   (scope, secrets.token_hex(16), time.time(), *options))
        return {"enabled": True, "capture": args.capture}
    if not config(db, scope) or not args.file:
        raise ValueError("Start learning in this project and supply the selected --file")
    if args.operation == "reference":
        expected = check(read_text(args.file, MAX_CHARS))
        updated = db.execute("""UPDATE learning_cases SET expected=? WHERE project=? AND id=? AND complete=1
                                AND expected IS NULL""", (expected, scope, args.case))
        if not updated.rowcount:
            raise ValueError("Select an unscored completed case in this project")
        return {"referenced": args.case}
    rows = json.loads(read_text(args.file, MAX_BATCH))
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_CASES:
        raise ValueError("Supply a bounded JSON array of task examples")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("result"), str):
            raise ValueError("Each example needs the actual result")
        add(db, scope, row.get("session"), row.get("request"), row.get("inputs", {}),
            row["result"], row.get("feedback"), row.get("expected"))
    prune(db, scope)
    return {"complete": len(cases(db, scope))}
