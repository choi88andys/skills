"""Generate a local advisory Skill from repeated project needs. No prompt can supply code or paths."""
import hashlib
import json
import re
import time
from collections import defaultdict

import habits
import patterns

SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, task TEXT, plan TEXT, skill TEXT,
    evidence TEXT, created REAL, state TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS pilot_active ON pilot_versions(project,task) WHERE state='active';
"""
# A closed vocabulary keeps both generation and replay independent of arbitrary transcript text.
VAT = {"포함": "including VAT", "별도": "with VAT itemized separately", "제외": "excluding VAT"}
DATES = ("yyyymmdd", "yyyy-mm-dd", "yyyy/mm/dd", "yyyy.mm.dd")
STEPS = {
    "clarity": "Start with the outcome in ordinary language. Explain an unfamiliar term when it first appears.",
    "correction": "Restate the requested deliverable and constraints briefly. Check each against the result.",
    "recurrence": "Reproduce the reported symptom safely and check the same symptom after the change.",
    "tool-failure": "Check tool availability and required inputs first. Diagnose failures before retrying.",
}
FIELDS = {
    "vat": {k: "Present amounts " + v + "." for k, v in VAT.items()},
    "digits": {n: f"Display {n} decimal places. Preserve the underlying values." for n in patterns.DIGITS},
    "date": {d: "Display dates as " + d.upper() + "." for d in DATES},
    **{signal: {"": instruction} for signal, instruction in STEPS.items()},
}
OVERRIDE = re.compile(r"이번(에|만)|예외|다르게|기본값|부가세|소수\s*점|날짜|년월일|yyyy|"
                      r"\b(?:instead|exception|override|this time|vat|decimals?|date|precision)\b", re.I)
LIMITS = ("Use these defaults only where the current request and project instructions leave a choice. "
          "Preserve permissions, review steps and safety checks. Never send, publish or change settings based on this Skill.")


def render(task, plan):
    """Return canonical Skill Markdown. Reject unsupported combinations even on registry reads."""
    if task not in patterns.TASKS or not isinstance(plan, dict) or not plan:
        raise ValueError("Invalid personal Skill task or plan")
    if any(key not in FIELDS or not isinstance(value, str) or value not in FIELDS[key]
           or (key not in STEPS and task not in patterns.FORMATS) for key, value in plan.items()):
        raise ValueError("Unsupported personal Skill step")
    steps = "\n".join(f"{i}. {FIELDS[k][plan[k]]}" for i, k in enumerate(sorted(plan), 1))
    return (f"---\nname: personal-{task}\ndescription: Project defaults for {task} requests.\n---\n\n"
            f"{LIMITS}\n\n{steps}\n")


def active(db, scope, task):
    return db.execute("SELECT * FROM pilot_versions WHERE project=? AND task=? AND state='active'",
                      (scope, task)).fetchone()


def applicable(task, plan, prompt):
    """A one-off instruction or a multi-task prompt takes precedence over a learned default."""
    return bool(plan and patterns.task_for(prompt) == task and not OVERRIDE.search(prompt)
                and not habits.UNSAFE_TO_GROUP.search(prompt) and not prompt.rstrip().endswith(("?", "？")))


def simulate(task, plan, cases):
    """Replay masked task labels through the live selector and exercise negative controls."""
    started = time.perf_counter_ns()
    text = render(task, plan) if applicable(task, plan, task) else ""
    controls = ("this time " + task, task + "?", "unrelated request", task + " with a different date")
    leaked = sum(applicable(task, plan, prompt) for prompt in controls)
    matched = wrong = 0
    for signal, expected in cases:
        if text and signal in plan:
            matched += int(plan[signal] == expected)
            wrong += int(plan[signal] != expected)
    return dict(matched=matched, conflicts=wrong, unexpected=leaked, instruction_chars=len(text),
                replay_ns=time.perf_counter_ns() - started)


def candidates(db, scope):
    """Train on older sessions and reserve the latest session of each signal for a blind value check."""
    if not patterns.enabled(db, scope):
        return []
    history = defaultdict(lambda: defaultdict(dict))
    for row in db.execute("""SELECT task,signal,session,value FROM pilot_cases
            WHERE project=? AND instant>=? ORDER BY instant,rowid""", (scope, time.time() - patterns.WINDOW)):
        task, signal, sid, value = row
        if task in patterns.TASKS and signal in FIELDS and value in FIELDS[signal]:
            history[task][signal].setdefault(sid, set()).add(value)
    results = []
    for task, signals in sorted(history.items()):
        old = active(db, scope, task)
        before = json.loads(old["plan"]) if old else {}
        if old and render(task, before) != old["skill"]:
            continue
        plan = dict(before)
        cases, counts = [], {}
        for signal, sessions in signals.items():
            values = list(sessions.values())
            if signal in before and any(v != {before[signal]} for v in values):
                plan.pop(signal)
            if len(values) < patterns.MIN_SESSIONS:
                continue
            training = set.union(*values[:-1])
            if len(training) != 1 or len(values[-1]) != 1:
                continue
            value, expected = next(iter(training)), next(iter(values[-1]))
            cases.append((signal, expected))
            plan[signal] = value
            counts[signal] = len(sessions)
        if not plan or plan == before:
            continue
        baseline, candidate = (simulate(task, p, cases) for p in (before, plan))
        if candidate["conflicts"] or candidate["unexpected"] or candidate["matched"] <= baseline["matched"]:
            continue
        skill = render(task, plan)
        parent = old["id"] if old else None
        latest, = db.execute("SELECT max(id) FROM pilot_versions WHERE project=? AND task=?",
                             (scope, task)).fetchone()
        identity = [scope, latest, parent, skill, sorted(counts.items())]
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        results.append(dict(id=digest, parent=parent, task=task, plan=plan, skill=skill,
                            evidence=dict(sessions=counts, checks=len(cases), baseline=baseline, candidate=candidate)))
    return results


def activate(db, scope, token):
    """Recheck evidence under the write lock, so consent never applies to a different Skill."""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    item = next((c for c in candidates(db, scope) if c["id"] == token), None)
    if not item:
        raise ValueError("Candidate is no longer available. Preview the current proposal.")
    if item["parent"]:
        db.execute("UPDATE pilot_versions SET state='superseded' WHERE id=?", (item["parent"],))
    return db.execute("""INSERT INTO pilot_versions(project,task,plan,skill,evidence,created,state)
                         VALUES(?,?,?,?,?,?,'active')""",
                      (scope, item["task"], json.dumps(item["plan"]), item["skill"],
                       json.dumps(item["evidence"]), time.time())).lastrowid


def hint(db, scope, prompt):
    """Deliver only the approved revision for an unambiguous matching request."""
    if not patterns.enabled(db, scope):
        return
    task = patterns.task_for(prompt)
    row = active(db, scope, task) if task else None
    if row:
        plan = json.loads(row["plan"])
        if applicable(task, plan, prompt) and render(task, plan) == row["skill"]:
            return row["skill"]


def execute(db, scope, args):
    """Preview is read-only. Mutations require both a project and explicit consent."""
    if args.operation == "preview":
        return candidates(db, scope)
    if args.operation == "inspect":
        result = patterns.execute(db, scope, args)
        result["skills"] = [dict(row) for row in db.execute(
            "SELECT id,task,state,skill,created FROM pilot_versions WHERE project=? ORDER BY id DESC", (scope,))]
        return result
    if not args.consent:
        raise ValueError("Changing the personal Skill pilot requires --consent")
    if args.operation == "activate":
        return {"activated": activate(db, scope, args.candidate)}
    if args.operation == "remove":
        changed = db.execute("""UPDATE pilot_versions SET state='removed'
                                WHERE project=? AND id=? AND state='active'""", (scope, args.revision))
        if not changed.rowcount:
            raise ValueError("Select an active revision in this project.")
        return {"removed": args.revision}
    if args.operation == "stop":
        db.execute("DELETE FROM pilot_versions WHERE project=?", (scope,))
    return patterns.execute(db, scope, args)
