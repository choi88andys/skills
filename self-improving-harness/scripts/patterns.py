"""Local, project-scoped evidence for the personal Skill pilot."""
import os
import re
import time

import habits
import metrics
from runner import DAY

WINDOW = 30 * DAY
MIN_SESSIONS = 3
DIGITS = tuple(str(n) for n in range(10))
SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_projects (project TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pilot_turns (
    project TEXT, session TEXT, task TEXT, instant REAL, PRIMARY KEY(project,session));
CREATE TABLE IF NOT EXISTS pilot_cases (
    project TEXT, session TEXT, task TEXT, signal TEXT, value TEXT, instant REAL,
    PRIMARY KEY(project,session,task,signal,value));
CREATE INDEX IF NOT EXISTS pilot_age ON pilot_cases(project,instant);
"""
TASKS = {
    "quote": r"견적서?|\b(?:quote|estimate)s?\b",
    "invoice": r"청구서|세금계산서|\binvoices?\b",
    "settlement": r"정산|\b(?:settlement|reconciliation)s?\b",
    "report": r"보고서|리포트|\breports?\b",
    "spreadsheet": r"엑셀|스프레드시트|\b(?:excel|spreadsheet|xlsx|csv)\b",
    "debug": r"오류|버그|\b(?:debug|bug|crash)\b",
    "test": r"테스트|\btests?\b",
    "commit": r"커밋|\bcommit\b",
    "draft": r"초안|\bdraft\b",
}
FORMATS = {"quote", "invoice", "settlement", "report", "spreadsheet"}
REMEDIES = {"correction": "restate-goal", "recurrence": "investigation", "clarity": "plain-words",
            "tool-failure": "investigation"}


def task_for(prompt):
    """Avoid carrying a default between two kinds of work in one request."""
    tasks = {key for key, pattern in TASKS.items() if re.search(pattern, prompt, re.I)}
    if len(tasks) > 1:
        tasks.discard("spreadsheet")  # A file format can qualify a more specific deliverable.
    return next(iter(tasks)) if len(tasks) == 1 else None


def enabled(db, scope):
    return bool(db.execute("SELECT 1 FROM pilot_projects WHERE project=?", (scope,)).fetchone())


def record(db, scope, sid, task, signal, value=""):
    """Count a session once per outcome. Only fixed labels and normalized choices enter the store."""
    db.execute("INSERT OR REPLACE INTO pilot_cases VALUES(?,?,?,?,?,?)",
               (scope, sid, task, signal, value, time.time()))


def current_task(db, scope, sid):
    row = db.execute("SELECT task FROM pilot_turns WHERE project=? AND session=? AND instant>=?",
                     (scope, sid, time.time() - WINDOW)).fetchone()
    return row[0] if row else None


def observe(db, scope, sid, prompt, answered):
    """Associate feedback with the preceding completed turn, never an unrelated project."""
    if not enabled(db, scope) or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return
    previous = current_task(db, scope, sid)
    task = task_for(prompt)
    preference_task = task
    now = time.time()
    db.execute("DELETE FROM pilot_cases WHERE project=? AND instant<?", (scope, now - WINDOW))
    db.execute("DELETE FROM pilot_turns WHERE project=? AND instant<?", (scope, now - WINDOW))
    if previous and answered and not metrics.NEW_TOPIC.search(prompt) and task in (previous, None):
        if habits.is_correction(prompt):
            record(db, scope, sid, previous, "correction")
            if not any(re.search(pattern, prompt, re.I) for pattern in TASKS.values()):
                preference_task = previous
        if metrics.RECURRENCE.search(prompt):
            record(db, scope, sid, previous, "recurrence")
        if metrics.is_reask(prompt):
            record(db, scope, sid, previous, "clarity")
    db.execute("INSERT OR REPLACE INTO pilot_turns VALUES(?,?,?,?)", (scope, sid, task, now))
    if preference_task in FORMATS:
        for key, value in habits.preferences(prompt).items():
            if key != "digits" or value in DIGITS:
                record(db, scope, sid, preference_task, key, value)


def failed_tool(db, scope, sid):
    """A failure event is evidence. A command string alone cannot establish failure."""
    task = current_task(db, scope, sid)
    if task and enabled(db, scope):
        record(db, scope, sid, task, "tool-failure")


def findings(db, scope):
    """Return repeated patterns in this project, including conflicting preferences for review."""
    if not enabled(db, scope):
        return []
    rows = db.execute("""SELECT task,signal,value,count(*) AS n FROM pilot_cases
                         WHERE project=? AND instant>=? GROUP BY task,signal,value
                         ORDER BY n DESC,task,signal,value""", (scope, time.time() - WINDOW)).fetchall()
    result = []
    for task, signal, value, n in rows:
        if n < MIN_SESSIONS:
            continue
        conflict = any(t == task and s == signal and v != value for t, s, v, _ in rows)
        result.append(dict(task=task, signal=signal, value=value, sessions=n,
                           conflict=conflict, catalog=REMEDIES.get(signal)))
    return result


def execute(db, scope, args):
    """Start or stop project observation with consent. Inspection never opts a project in."""
    if args.operation != "inspect" and not args.consent:
        raise ValueError("Changing local observation requires --consent")
    if args.operation == "start":
        db.execute("INSERT OR IGNORE INTO pilot_projects VALUES(?)", (scope,))
    elif args.operation == "stop":
        db.execute("DELETE FROM pilot_projects WHERE project=?", (scope,))
        db.execute("DELETE FROM pilot_turns WHERE project=?", (scope,))
        db.execute("DELETE FROM pilot_cases WHERE project=?", (scope,))
    return {"observing": enabled(db, scope), "patterns": findings(db, scope)}
