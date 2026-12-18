"""Generate a local advisory Skill from repeated project needs. No prompt can supply code or paths."""
import hashlib
import json
import re
import time
from collections import defaultdict

import habits
import patterns
import skill_trials

SCHEMA = skill_trials.SCHEMA + """
CREATE TABLE IF NOT EXISTS pilot_proposals (project TEXT, piece TEXT, token TEXT, PRIMARY KEY(project,piece));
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
    return install(db, scope, item["task"], item["plan"], item["evidence"])


def install(db, scope, task, plan, evidence):
    """Preserve the replaced Skill and its results. Each new revision starts its own trial."""
    skill = render(task, plan)
    db.execute("UPDATE pilot_versions SET state='superseded' WHERE project=? AND task=? AND state='active'",
               (scope, task))
    revision = db.execute("""INSERT INTO pilot_versions(project,task,plan,skill,evidence,created,state)
                             VALUES(?,?,?,?,?,?,'active')""",
                          (scope, task, json.dumps(plan), skill, json.dumps(evidence), time.time())).lastrowid
    db.execute("INSERT INTO pilot_trials(revision) VALUES(?)", (revision,))
    return revision


def hint(db, scope, prompt, sid=None):
    """Deliver only the approved revision for an unambiguous matching request."""
    if not patterns.enabled(db, scope):
        return
    task = patterns.task_for(prompt)
    row = active(db, scope, task) if task else None
    if row:
        plan = json.loads(row["plan"])
        if (applicable(task, plan, prompt) and render(task, plan) == row["skill"]
                and skill_trials.deliver(db, row["id"], sid)):
            return row["skill"]


def overlaps(db, scope):
    """Flag overlapping catalog advice for review. Never change catalog choices."""
    chosen = {row[0] for row in db.execute("""SELECT c.piece FROM catalog_choices c
                LEFT JOIN trials t ON t.piece=c.trial WHERE c.project=? AND c.enabled=1 AND
                (t.choice='keep' OR t.state IS NULL OR t.state IN ('running','better'))""", (scope,))}
    return {signal: entry for signal, entry in patterns.REMEDIES.items() if entry in chosen}


def execute(db, scope, args):
    """Preview is read-only. Mutations require both a project and explicit consent."""
    if args.operation == "preview":
        return candidates(db, scope)
    if args.operation == "inspect":
        result = patterns.execute(db, scope, args)
        result["skills"] = skill_trials.report(db, scope)
        covered = overlaps(db, scope)
        for item in result["skills"]:
            if item["state"] == "active":
                item["review_overlap"] = {k: covered[k] for k in item["plan"] if k in covered}
                item["review_conflicts"] = [k for k, value in item["plan"].items() if db.execute(
                    """SELECT 1 FROM pilot_cases WHERE project=? AND task=? AND signal=? AND value!=?
                       AND instant>=? LIMIT 1""", (scope, item["task"], k, value, time.time() - patterns.WINDOW)
                ).fetchone()]
        return result
    if not args.consent:
        raise ValueError("Changing the personal Skill pilot requires --consent")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if args.operation == "activate":
        return {"activated": activate(db, scope, args.candidate)}
    if args.operation == "rollback":
        row = db.execute("SELECT * FROM pilot_versions WHERE project=? AND task NOT GLOB 'learned-*' AND id=? AND state!='active'",
                         (scope, args.revision)).fetchone()
        if not row or not patterns.enabled(db, scope) or render(row["task"], json.loads(row["plan"])) != row["skill"]:
            raise ValueError("Select a valid previously approved revision in this project.")
        return {"activated": install(db, scope, row["task"], json.loads(row["plan"]), {"rollback": row["id"]})}
    if args.operation == "keep":
        changed = db.execute("""UPDATE pilot_trials SET verdict='keep',announced=1 WHERE revision=? AND
                                revision IN (SELECT id FROM pilot_versions WHERE project=? AND task NOT GLOB 'learned-*' AND state='active')""",
                             (args.revision, scope))
        if not changed.rowcount:
            raise ValueError("Select an active trial in this project.")
        return {"kept": args.revision}
    if args.operation == "remove":
        changed = db.execute("""UPDATE pilot_versions SET state='removed'
                                WHERE project=? AND task NOT GLOB 'learned-*' AND id=? AND state='active'""", (scope, args.revision))
        if not changed.rowcount:
            raise ValueError("Select an active revision in this project.")
        return {"removed": args.revision}
    if args.operation == "stop":
        skill_trials.clear(db, scope)
        db.execute("DELETE FROM catalog_offers WHERE project=? AND piece GLOB 'pilot:*'", (scope,))
        db.execute("DELETE FROM pilot_proposals WHERE project=?", (scope,))
        db.execute("DELETE FROM pilot_versions WHERE project=? AND task NOT GLOB 'learned-*'", (scope,))
    return patterns.execute(db, scope, args)


OFFER = "pilot:"
TASK_KO = {"quote": "견적서", "invoice": "청구서", "settlement": "정산", "report": "보고서",
           "spreadsheet": "스프레드시트", "debug": "오류 조사", "test": "테스트", "commit": "커밋", "draft": "초안"}
STEP_KO = {"clarity": "쉬운 말로 결론부터 설명", "correction": "요청과 결과 대조",
           "recurrence": "수정 전후 같은 증상 확인", "tool-failure": "도구와 입력값 먼저 확인",
           "vat": "부가세 {}", "digits": "소수점 {}자리 표시", "date": "날짜 형식 {}"}


def offer(db, scope, session, lang, now):
    """Offer one exact revision. Share catalog cooldowns and do not re-offer a retired Skill."""
    for item in candidates(db, scope):
        if overlaps(db, scope).keys() & item["plan"].keys():
            continue
        task = item["task"]
        piece = OFFER + task
        if db.execute("""SELECT 1 FROM catalog_asks WHERE project=? AND piece=? AND (never=1 OR until>?)
                         UNION ALL SELECT 1 FROM catalog_offers WHERE project=? AND piece=? AND session IS NOT NULL
                         UNION ALL SELECT 1 FROM pilot_versions WHERE project=? AND skill=?""",
                      (scope, piece, now, scope, piece, scope, item["skill"])).fetchone():
            continue
        db.execute("INSERT OR REPLACE INTO pilot_proposals VALUES(?,?,?)", (scope, piece, item["id"]))
        db.execute("INSERT OR REPLACE INTO catalog_offers VALUES(?,?,?,?)", (scope, piece, now, session))
        db.execute("INSERT INTO catalog_offer_log VALUES(?)", (now,))
        plan = item["plan"]
        # The smallest count bounds the evidence for every proposed addition.
        n = min(item["evidence"]["sessions"].values())
        if lang == "ko":
            details = ", ".join(STEP_KO[k].format(v.upper()) for k, v in sorted(plan.items()))
            change = "바꿔" if item["parent"] else "새로 만들어"
            return (f"이 폴더에서 {TASK_KO[task]} 작업을 도울 기능을 {change} 볼까요? {details}. "
                    f"이런 요청이나 문제가 대화 {n}개 이상에서 반복됐어요. "
                    "대화 다섯 번 중 한 번은 꺼 두고 비교해요. 4주 안에 개선이 뚜렷하지 않으면 꺼요. "
                    "네, 나중에, 다시 묻지 마세요 중 하나로 답해 주세요.")
        details = " ".join(FIELDS[k][v] for k, v in sorted(plan.items()))
        change = "Replace the current" if item["parent"] else "Try a new"
        return (f"{change} {task} Skill in this project? {details} Each new step has evidence from at least "
                f"{n} conversations. We skip about one in five sessions and retire it after four weeks "
                "without a clear improvement. Reply yes, later or never.")


def accept(db, scope, piece, offered, ttl, lang):
    """A delayed or superseded approval cannot enable another revision."""
    row = db.execute("SELECT token FROM pilot_proposals WHERE project=? AND piece=?", (scope, piece)).fetchone()
    if row and offered >= time.time() - ttl:
        try:
            activate(db, scope, row[0])
        except ValueError:
            pass
        else:
            return "개인용 기능을 켰어요." if lang == "ko" else "Personal Skill trial started."
    return ("제안이 만료되었거나 바뀌어서 적용하지 않았어요." if lang == "ko"
            else "The proposal expired or changed. Nothing was enabled.")


def notice(db, scope, lang, verdicts, learned):
    """Keep an automatic decision visible once, only in its own project."""
    row = db.execute("""SELECT t.revision,t.verdict,v.task FROM pilot_trials t JOIN pilot_versions v
                  ON v.id=t.revision WHERE v.project=? AND v.state IN ('active','retired') AND t.announced=0
                  AND (v.task GLOB 'learned-*')=? AND t.verdict IN ('better','worse','no effect')
                  ORDER BY t.revision LIMIT 1""", (scope, learned)).fetchone()
    if row:
        db.execute("UPDATE pilot_trials SET announced=1 WHERE revision=?", (row[0],))
        label = TASK_KO.get(row[2], "학습한") + " 개인용 기능" if lang == "ko" else row[2] + " Skill"
        return label + " - " + verdicts[lang][row[1]]
