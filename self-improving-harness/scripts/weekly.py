"""Local weekly impact for the full-task pilot. Report observations, never inferred labor savings."""
from collections import Counter
import json
import time

import learning
import skill_trials
from runner import DAY

WEEK = 7 * DAY
AUTHORING = ("discover", "author", "repair", "revise")
SCHEMA = """
CREATE TABLE IF NOT EXISTS weekly_reports(project TEXT PRIMARY KEY, shown REAL, report TEXT);
CREATE TABLE IF NOT EXISTS learned_exits(project TEXT, revision INTEGER, state TEXT, instant REAL);
CREATE TRIGGER IF NOT EXISTS record_learned_exit AFTER UPDATE OF state ON pilot_versions
WHEN OLD.task GLOB 'learned-*' AND OLD.state='active' AND NEW.state IN ('removed','retired')
BEGIN
 INSERT INTO learned_exits VALUES(OLD.project,OLD.id,NEW.state,(julianday('now')-2440587.5)*86400);
END;
"""


def arm(count, failures):
    return dict(sessions=count, rework_or_error=failures, rate=failures / count if count else None)


def outcomes(db, scope, start, end):
    """Count a session when its feedback window matures, at most once per studied revision."""
    rows = db.execute("""SELECT s.revision,s.arm,count(*),sum(s.failed) FROM pilot_samples s
        JOIN pilot_versions v ON s.revision=v.id JOIN pilot_trials t ON t.revision=v.id
        WHERE v.project=? AND v.task GLOB 'learned-*' AND s.completed IS NOT NULL
        AND s.completed>=? AND s.completed<? AND (t.judged_at IS NULL OR s.completed+?<=t.judged_at)
        GROUP BY s.revision,s.arm""",
        (scope, start - skill_trials.FEEDBACK_WINDOW, end - skill_trials.FEEDBACK_WINDOW, skill_trials.FEEDBACK_WINDOW))
    details = {}
    totals = [[0, 0], [0, 0]]
    for rev, group, count, failed in rows:
        details.setdefault(str(rev), {"off": arm(0, 0), "on": arm(0, 0)})[("off", "on")[group]] = arm(count, failed)
        totals[group][0] += count
        totals[group][1] += failed
    return dict(off=arm(*totals[0]), on=arm(*totals[1]), revisions=details,
                interpretation="descriptive-only" if any(r["off"]["sessions"] and r["on"]["sessions"]
                                                         for r in details.values()) else "insufficient-evidence")


def report(db, scope, now):
    """A rolling window covers only enrolled work. No request, example, path or command text leaves storage."""
    cfg = learning.config(db, scope)
    if not cfg:
        return {"enabled": False}
    start = max(cfg["started"], now - WEEK)
    window = (scope, start, now)

    def rows(query):
        return db.execute(query, window)

    def count(query):
        return rows(query).fetchone()[0]

    drafts = {json.loads(row[0])["name"] for row in rows("""SELECT draft FROM learning_drafts
        WHERE project=? AND created>=? AND created<? AND draft IS NOT NULL""")}
    runs = [json.loads(row[0]) for row in rows("""SELECT report FROM learning_runs
        WHERE project=? AND created>=? AND created<?""")]
    changes = [json.loads(row[0]) for row in rows("""SELECT payload FROM advisory_changes
        WHERE project=? AND created>=? AND created<?""")]
    applied = Counter(r[0] for r in rows("""SELECT action FROM advisory_changes
        WHERE project=? AND applied>=? AND applied<?"""))
    accepted = count("""SELECT count(*) FROM pilot_versions WHERE project=? AND created>=? AND created<?
                        AND task GLOB 'learned-*'""")
    exits = Counter(r[0] for r in rows("SELECT state FROM learned_exits WHERE project=? AND instant>=? AND instant<?"))
    regressions = sum(pair["before"]["passed"] and not pair["after"]["passed"]
                      for result in runs + changes for pair in result["rows"])
    worse = count("""SELECT count(*) FROM pilot_versions v JOIN pilot_trials t ON v.id=t.revision
        WHERE v.project=? AND t.judged_at>=? AND t.judged_at<? AND v.task GLOB 'learned-*' AND t.verdict='worse'""")
    costs = {}
    for purpose, calls, measured, tokens, elapsed in rows("""SELECT purpose,count(*),count(tokens),sum(tokens),
            sum(elapsed_ms) FROM learning_usage WHERE project=? AND instant>=? AND instant<? GROUP BY purpose"""):
        costs[purpose] = dict(calls=calls, unmeasured=calls - measured, tokens=tokens, elapsed_ms=elapsed)
    pairs = [json.loads(r[0]) for r in rows("""SELECT value FROM learning_progress
        WHERE project=? AND created>=? AND created<? AND stage GLOB 'pair-*'""")]
    comparisons = {side: {metric: sum(pair[side][metric] for pair in pairs)
                          for metric in ("tokens", "elapsed_ms")} for side in ("before", "after")}
    fixtures = [dict(row) for row in rows("""SELECT adapter,status,count(*) AS runs,sum(elapsed_ms) AS elapsed_ms
        FROM fixture_results WHERE project=? AND instant>=? AND instant<? GROUP BY adapter,status""")]
    return dict(enabled=True, start=start, end=now, routines=len(drafts),
                proposed=sum(r["eligible"] for r in runs + changes), accepted=accepted + sum(applied.values()),
                learned_versions=accepted, component_actions=dict(applied), consolidations=applied["merge"],
                retirements=applied["retire"] + exits["retired"], removed=exits["removed"],
                restored=count("SELECT count(*) FROM advisory_changes WHERE project=? AND restored>=? AND restored<?"),
                replay_regressions=regressions, worse_trials=worse, outcomes=outcomes(db, scope, start, now),
                model_usage=costs, authoring_tokens=sum(c["tokens"] or 0 for p, c in costs.items() if p in AUTHORING),
                tokens=sum(c["tokens"] or 0 for c in costs.values()), model_ms=sum(c["elapsed_ms"] or 0 for c in costs.values()),
                unmeasured_calls=sum(c["unmeasured"] for c in costs.values()), human_minutes_saved=None,
                replay=dict(comparisons, pairs=len(pairs)), fixtures=fixtures)


def summary(data, lang):
    """Show denominators and uncertainty even when one trial arm has no samples."""
    def rate(key):
        group = data["outcomes"][key]
        n = group["sessions"]
        return f'{group["rework_or_error"]}/{n} ({group["rate"]:.0%})' if n else "n=0"

    discovered, proposed, accepted = data["routines"], data["proposed"], data["accepted"]
    merges, retired = data["consolidations"], data["retirements"]
    lost, worse = data["replay_regressions"], data["worse_trials"]
    tokens, author, elapsed, missing = (data[k] for k in ("tokens", "authoring_tokens", "model_ms", "unmeasured_calls"))
    sparse = data["outcomes"]["interpretation"] == "insufficient-evidence"
    if lang == "ko":
        caution = "비교할 자료가 부족해요." if sparse else "관찰값만으로 효과를 단정할 수 없어요."
        return (f"지난 7일간 반복 작업 {discovered}개 발견, {proposed}건 제안, {accepted}건 적용, "
                f"{merges}건 통합, {retired}건 사용 중단. 재작업 또는 오류는 적용 {rate('on')}, 미적용 {rate('off')}. "
                f"재검사 악화 {lost}건, 실사용 악화 {worse}건. 모델 {tokens}토큰(이 중 작성에 {author}토큰), "
                f"{elapsed}ms, 미측정 {missing}건. {caution} 사람의 절약 시간은 측정하지 않았어요.")
    caution = "Insufficient evidence." if sparse else "Descriptive rates only."
    return (f"Last 7 days: {discovered} routines, {proposed} proposed, {accepted} applied, {merges} merged, "
            f"{retired} retired. Rework or errors on {rate('on')}, off {rate('off')}. Regressions "
            f"{lost} replay, {worse} live. Model {tokens} tokens ({author} for authoring), {elapsed}ms, "
            f"{missing} calls unmeasured. {caution} Human time saved is unknown.")


def notice(db, scope, lang):
    """Claim once inside the session-start writer transaction, shared across both agents."""
    now = time.time()
    cfg = learning.config(db, scope)
    if not cfg or now - cfg["started"] < WEEK:
        return
    last = db.execute("SELECT shown FROM weekly_reports WHERE project=?", (scope,)).fetchone()
    if last and now - last[0] < WEEK:
        return
    try:
        data = report(db, scope, now)
        text = summary(data, lang)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError):
        # A malformed legacy comparison must not suppress other session-start messages.
        return
    db.execute("INSERT OR REPLACE INTO weekly_reports VALUES(?,?,?)", (scope, now, json.dumps(data)))
    return text


def inspect(db, scope):
    last = db.execute("SELECT report FROM weekly_reports WHERE project=?", (scope,)).fetchone()
    try:
        return dict(current=report(db, scope, time.time()), last_shown=json.loads(last[0]) if last else None)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
        raise ValueError("Incomplete local comparison data. Weekly summary unavailable.") from exc
