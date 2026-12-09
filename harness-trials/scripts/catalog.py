"""Project-scoped consent, delivery and audit for bundled pieces."""
import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from runner import DAY, held_out

WEEKLY_OFFERS = 2


@dataclass(frozen=True)
class Entry:
    id: str
    kind: str
    category: str
    effect: str  # safety, computed, or a session outcome understood by trials.py
    detector: str
    check: str
    instruction: str

    @property
    def trial(self):
        return self.effect not in ("computed", "safety")


ANSWER = Entry("answer-first", "rule", "communication", "reasks", "reasks",
               "Count sessions with a request for another explanation.",
               "Lead with the answer in one plain sentence, then give supporting details.")
ENTRIES = {ANSWER.id: ANSWER}

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_choices (
    project TEXT, piece TEXT, enabled INTEGER NOT NULL, trial TEXT, PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_offers (
    project TEXT, piece TEXT, offered REAL, session TEXT, PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_events (
    id INTEGER PRIMARY KEY, project TEXT, piece TEXT, event TEXT, instant REAL, wrong INTEGER);
CREATE INDEX IF NOT EXISTS catalog_event_scope ON catalog_events(project,piece,event);
"""


def project(path):
    folder = Path(path).expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Select a project directory")
    return str(next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder))


def record(db, scope, piece, event):
    db.execute("INSERT INTO catalog_events(project,piece,event,instant) VALUES(?,?,?,?)",
               (scope, piece, event, time.time()))


def describe(db, scope):
    states = {r["piece"]: bool(r["enabled"]) for r in db.execute(
        "SELECT piece,enabled FROM catalog_choices WHERE project=?", (scope,))}
    return [{**asdict(e), "enabled": states.get(e.id, False), "always_loaded_tokens": 0}
            for e in ENTRIES.values()]


def configure(db, scope, piece, enabled):
    entry = ENTRIES[piece]
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    old = db.execute("SELECT enabled,trial FROM catalog_choices WHERE project=? AND piece=?",
                     (scope, piece)).fetchone()
    if old and bool(old["enabled"]) == enabled:
        return
    trial = old["trial"] if old else None
    if enabled and entry.trial:
        busy = db.execute("""SELECT 1 FROM catalog_choices c JOIN trials t ON t.piece=c.trial
            WHERE project=? AND enabled=1 AND state='running' AND choice IS NULL""", (scope,)).fetchone()
        if busy:
            raise ValueError("Finish or disable the current catalog trial in this project first")
        # Reserve a separate namespace from user-enrolled hooks. A new consent starts a new cohort.
        trial = piece + ":" + hashlib.sha256(scope.encode()).hexdigest()[:12] + ":" + str(time.time_ns())
        db.execute("""INSERT INTO trials(piece,command,settings,event,metric,started,state)
                      VALUES(?,?,?,'catalog',?,?,'running')""",
                   (trial, trial, scope, entry.effect, time.time()))
    elif trial and not enabled:
        db.execute("UPDATE trials SET state='restored',choice='remove',announced=1 WHERE piece=?", (trial,))
    db.execute("INSERT OR REPLACE INTO catalog_choices VALUES(?,?,?,?)", (scope, piece, enabled, trial))
    record(db, scope, piece, "enabled" if enabled else "disabled")


def signals(db, scope):
    latest = db.execute("SELECT report FROM snapshots ORDER BY day DESC LIMIT 1").fetchone()
    result = {"install"}
    if latest:
        result.update(k for k, v in json.loads(latest[0]).items() if isinstance(v, int) and v > 0)
    return result


def offer(db, scope, session):
    if not session:
        return
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    now = time.time()
    count, = db.execute("SELECT count(*) FROM catalog_offers WHERE offered>?", (now - 7 * DAY,)).fetchone()
    if count >= WEEKLY_OFFERS:
        return
    known = {r[0] for r in db.execute("""SELECT piece FROM catalog_choices WHERE project=?
                  UNION SELECT piece FROM catalog_offers WHERE project=?""", (scope, scope))}
    db.execute("UPDATE catalog_offers SET session=NULL WHERE session=?", (session,))
    matches = signals(db, scope)
    for entry in ENTRIES.values():
        if entry.id in known or entry.detector not in matches:
            continue
        if entry.trial and db.execute("""SELECT 1 FROM catalog_choices c JOIN trials t ON c.trial=t.piece
            WHERE c.project=? AND c.enabled=1 AND t.state='running' AND t.choice IS NULL""", (scope,)).fetchone():
            continue
        db.execute("INSERT INTO catalog_offers VALUES(?,?,?,?)", (scope, entry.id, now, session))
        terms = (" Test in about four of five sessions and retire after four weeks without improvement."
                 if entry.trial else "")
        return {"systemMessage": f"Enable {entry.id} for this project? {entry.check}{terms} Reply yes or no."}


def answer(db, scope, session, prompt):
    row = db.execute("SELECT piece FROM catalog_offers WHERE project=? AND session=?",
                     (scope, session)).fetchone()
    if not row:
        return
    db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND session=?", (scope, session))
    if prompt.strip().casefold() in ("yes", "네", "예", "응"):
        configure(db, scope, row["piece"], True)
        return {"systemMessage": f"Enabled {row['piece']} in this project."}


def assigned(db, scope, entry, session):
    row = db.execute("SELECT trial FROM catalog_choices WHERE project=? AND piece=? AND enabled=1",
                     (scope, entry.id)).fetchone()
    if not row:
        return False
    if not entry.trial:
        return True
    return bool(session) and not held_out(db, row["trial"], session, time.time(), row["trial"])


def dispatch(db, event):
    scope = project(event.get("cwd") or Path.cwd())
    if event.get("hook_event_name") == "UserPromptSubmit" and assigned(db, scope, ANSWER, event.get("session_id")):
        record(db, scope, ANSWER.id, "shown")
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ANSWER.instruction}}


def command(parser):
    cat = parser.add_parser("catalog")
    cat.add_argument("operation", choices=("list", "enable", "disable", "audit", "review-block", "keep"))
    cat.add_argument("piece", nargs="?", choices=ENTRIES)
    cat.add_argument("--project", default=".")
    cat.add_argument("--consent", action="store_true")
    cat.add_argument("--block", type=int)
    cat.add_argument("--judgment", choices=("correct", "wrong"))


def execute(db, args):
    scope = project(args.project)
    if args.operation == "list":
        return describe(db, scope)
    if args.operation == "audit":
        return [dict(r) for r in db.execute("""SELECT id,piece,event,wrong FROM catalog_events
                      WHERE project=? ORDER BY id DESC LIMIT 100""", (scope,))]
    if not args.piece:
        raise ValueError("Name a catalog entry")
    if args.operation == "review-block":
        if not args.judgment or not db.execute("""UPDATE catalog_events SET wrong=?
                WHERE project=? AND piece=? AND id=? AND event='block'""",
                (args.judgment == "wrong", scope, args.piece, args.block)).rowcount:
            raise ValueError("Select a recorded block and a judgment")
    elif args.operation == "keep":
        if not args.consent or not db.execute("""UPDATE trials SET choice='keep' WHERE piece IN (
                SELECT trial FROM catalog_choices WHERE project=? AND piece=? AND enabled=1)""",
                (scope, args.piece)).rowcount:
            raise ValueError("Explicit consent and an enabled catalog trial are required")
    else:
        if args.operation == "enable" and not args.consent:
            raise ValueError("Explicit consent is required to enable a catalog entry")
        configure(db, scope, args.piece, args.operation == "enable")
    return {"piece": args.piece, "operation": args.operation}
