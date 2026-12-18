"""Local session trials for personal Skills, including agents without a session-end hook."""
import json
import os
import secrets
import time

import habits
import metrics
import patterns
from runner import CONTROL_FRACTION, DAY, DURATION

SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_trials (
    revision INTEGER PRIMARY KEY, verdict TEXT DEFAULT 'running', last_day INTEGER DEFAULT 0,
    announced INTEGER DEFAULT 0, judged_at REAL);
CREATE TABLE IF NOT EXISTS pilot_samples (
    revision INTEGER, session TEXT, arm INTEGER, completed REAL, closed INTEGER DEFAULT 0,
    failed INTEGER DEFAULT 0, PRIMARY KEY(revision,session));
CREATE INDEX IF NOT EXISTS pilot_session ON pilot_samples(session,closed);
"""
FEEDBACK_WINDOW = DAY


def deliver(db, revision, sid):
    """Use one assignment per version and session. Keep user choices independent of the trial."""
    test = db.execute("SELECT verdict FROM pilot_trials WHERE revision=?", (revision,)).fetchone()
    if not test or test[0] != "running":
        return bool(test and test[0] in ("better", "keep"))
    if not sid or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return False
    db.execute("INSERT OR IGNORE INTO pilot_samples(revision,session,arm) VALUES(?,?,?)",
               (revision, sid, int(secrets.randbelow(CONTROL_FRACTION) != 0)))
    return db.execute("SELECT arm FROM pilot_samples WHERE revision=? AND session=?", (revision, sid)).fetchone()[0]


def event(db, scope, sid, name, prompt, learned=None):
    """Only the first matching answer and its next user reply can contribute a session outcome."""
    now = time.time()
    for row in db.execute("""SELECT s.*,v.plan,v.task FROM pilot_samples s JOIN pilot_versions v ON v.id=s.revision
                             JOIN pilot_trials t ON t.revision=v.id
                             WHERE s.session=? AND s.closed=0 AND v.project=? AND v.state='active'
                             AND t.verdict='running'""", (sid, scope)).fetchall():
        if learned is not None and row["task"].startswith("learned-") != learned:
            continue
        key = (row["revision"], sid)
        if row["completed"] is None:
            if name == "Stop":
                db.execute("UPDATE pilot_samples SET completed=? WHERE revision=? AND session=?", (now, *key))
            elif name == "PostToolUseFailure":
                db.execute("UPDATE pilot_samples SET failed=1 WHERE revision=? AND session=?", key)
            elif name == "UserPromptSubmit":
                # An interrupted turn must never borrow the result of a later prompt.
                db.execute("UPDATE pilot_samples SET closed=1 WHERE revision=? AND session=?", key)
        elif name == "UserPromptSubmit":
            related = (row["task"].startswith("learned-") or patterns.task_for(prompt) in (None, row["task"]))
            related = related and not metrics.NEW_TOPIC.search(prompt)
            rework = (habits.is_correction(prompt) or metrics.is_reask(prompt) or metrics.RECURRENCE.search(prompt)
                      or any(k in json.loads(row["plan"]) for k in habits.preferences(prompt)))
            failed = int(bool(related and rework and now < row["completed"] + FEEDBACK_WINDOW))
            db.execute("UPDATE pilot_samples SET closed=1,failed=max(failed,?) WHERE revision=? AND session=?",
                       (failed, *key))


def arms(db, revision, now):
    """Freeze a full feedback window per completed session before the daily comparison."""
    return {arm: (n, bad) for arm, n, bad in db.execute("""SELECT arm,count(*),sum(failed)
               FROM pilot_samples WHERE revision=? AND completed<=? GROUP BY arm""",
                                                        (revision, now - FEEDBACK_WINDOW))}


def daily(db, now, judge):
    """Use the existing sequential verdict once per elapsed day. A manual choice ends the trial."""
    for version, started, last in db.execute("""SELECT v.id,v.created,t.last_day FROM pilot_versions v
            JOIN pilot_trials t ON t.revision=v.id WHERE v.state='active' AND t.verdict='running'""").fetchall():
        day = min(DURATION // DAY, int((now - started) // DAY))
        if day <= last:
            continue
        cutoff = min(now, started + DURATION)
        result = judge(arms(db, version, cutoff), day == DURATION // DAY)
        db.execute("UPDATE pilot_trials SET verdict=?,last_day=?,judged_at=? WHERE revision=?",
                   (result, day, cutoff if result != "running" else None, version))
        if result in ("no effect", "worse"):
            db.execute("UPDATE pilot_versions SET state='retired' WHERE id=?", (version,))


def report(db, scope, learned=False):
    """Return local comparison counts. A missing cohort has no evidence."""
    results = []
    for version in db.execute("""SELECT v.*,t.verdict,t.last_day,t.judged_at FROM pilot_versions v
            LEFT JOIN pilot_trials t ON t.revision=v.id WHERE v.project=? ORDER BY v.id DESC""", (scope,)):
        if version["task"].startswith("learned-") != learned:
            continue
        item = dict(version)
        if item["state"] != "active" and item["verdict"] == "running":
            item["verdict"] = "stopped"
        item["plan"] = json.loads(item["plan"])
        item["evidence"] = json.loads(item["evidence"])
        # A late answer entering its feedback window must not rewrite a completed decision.
        sample = arms(db, item["id"], item["judged_at"] or min(time.time(), item["created"] + DURATION))
        item["arms"] = {label: dict(zip(("sessions", "with_event"), sample.get(arm, (0, 0))))
                        for arm, label in enumerate(("off", "on"))}
        results.append(item)
    return results


def clear(db, scope):
    """Remove only this project's personal experiments along with the project opt-out."""
    for table in ("pilot_samples", "pilot_trials"):
        db.execute(f"DELETE FROM {table} WHERE revision IN (SELECT id FROM pilot_versions WHERE project=? AND task NOT GLOB 'learned-*')", (scope,))
