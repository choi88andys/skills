"""Local registry, end-of-session outcomes and once-per-day sequential decisions."""
import fcntl
import json
import math
import os
import re
import shlex
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from metrics import counts, records
from runner import DATABASE, DAY, DURATION

ALPHA = 0.05
ADVISORY_EVENTS = ("UserPromptSubmit", "SessionStart", "PostToolUse")
PROTECTED_NAME = re.compile(r"guard|gate|safety|secret|security|permission|protect|policy|compliance", re.IGNORECASE)
SCHEMA = """
CREATE TABLE IF NOT EXISTS trials (
    piece TEXT PRIMARY KEY, command TEXT NOT NULL, settings TEXT NOT NULL, event TEXT NOT NULL, metric TEXT NOT NULL,
    started REAL NOT NULL, state TEXT NOT NULL, choice TEXT, last_look INTEGER DEFAULT -1,
    announced INTEGER DEFAULT 0, goal REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS active_command ON trials(command) WHERE state!='restored';
CREATE TABLE IF NOT EXISTS samples (
    piece TEXT, session TEXT, arm INTEGER, first_seen REAL, outcome INTEGER,
    PRIMARY KEY(piece, session)
);
CREATE TABLE IF NOT EXISTS ended (session TEXT PRIMARY KEY, path TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots (day TEXT PRIMARY KEY, report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (command TEXT PRIMARY KEY, settings TEXT, event TEXT, piece TEXT UNIQUE, metric TEXT, offered_to TEXT);
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sample_session ON samples(session);
CREATE TABLE IF NOT EXISTS prompts (id INTEGER PRIMARY KEY, instant REAL NOT NULL);
CREATE TABLE IF NOT EXISTS safety (
    piece TEXT PRIMARY KEY, command TEXT UNIQUE NOT NULL, ledger TEXT, rule TEXT
);
"""


def data_dir():
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return Path(os.environ.get("HARNESS_TRIALS_HOME") or base / "harness-trials").expanduser().resolve()


@contextmanager
def database():
    root = data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / DATABASE, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        with db:
            db.execute("INSERT OR IGNORE INTO metadata VALUES('observing_since', ?)", (time.time(),))
            db.commit()
            yield db


def atomic_write(path, content, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            os.chmod(temp, mode)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def inventory(settings):
    result = []
    for event, groups in settings.get("hooks", {}).items():
        for group in groups:
            for hook in group.get("hooks", []):
                if hook.get("type") == "command" and isinstance(hook.get("command"), str):
                    result.append((event, hook))
    return result


def wrapped_command(runner, piece, command):
    quote = shlex.quote
    # Keep the original command available even if the plugin or Python disappears.
    return (
        f"if [ -r {quote(str(runner))} ] && command -v python3 >/dev/null; then "
        f"exec python3 -B {quote(str(runner))} {quote(piece)} bash {quote(command)}; "
        f"else\n{command}\nfi")


def enroll(db, args):
    """Only the uniquely identified, explicitly approved advisory command may be wrapped."""
    path = args.settings.expanduser().absolute()
    if path.is_symlink():
        raise ValueError("Enroll in the settings source or a standalone pilot copy")
    with (data_dir() / "settings.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        original = path.read_bytes()
        config = json.loads(original)
        runner = data_dir() / "runner-v1.py"
        wrapper = wrapped_command(runner, args.piece, args.command)
        hooks = [h for event, h in inventory(config)
                 if event == args.event and h["command"] in (args.command, wrapper)]
        if len(hooks) != 1:
            raise ValueError("Select exactly one existing command at this event")
        hook = hooks[0]
        if (args.event not in ADVISORY_EVENTS or PROTECTED_NAME.search(args.command) or str(runner) in args.command
                or hook.get("async") or hook.get("asyncRewake") or hook.get("once")
                or hook.get("shell", "bash") != "bash"):
            raise ValueError("This hook is ineligible for hold-out")
        if not args.consent_advisory:
            raise ValueError("Confirm that the command only supplies optional advice and approve its hold-out")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM safety WHERE piece=? OR command=?", (args.piece, args.command)).fetchone():
            raise ValueError("A safety hook can only be observed")
        existing = db.execute("SELECT * FROM trials WHERE piece=?", (args.piece,)).fetchone()
        if existing:
            if (existing["command"] == args.command and existing["settings"] == str(path)
                    and existing["event"] == args.event and existing["metric"] == args.metric
                    and existing["state"] != "restored" and hook["command"] == wrapper):
                return
            raise ValueError("This trial name is already in use")
        atomic_write(runner, Path(__file__).with_name("runner.py").read_bytes(), 0o600)
        hook["command"] = wrapper
        db.execute("""INSERT INTO trials(piece,command,settings,event,metric,started,state,goal)
                      VALUES(?,?,?,?,?,?,'running',?)""",
                   (args.piece, args.command, str(path), args.event, args.metric, time.time(), args.goal))
        replace_settings(path, original, config)
        db.commit()


def replace_settings(path, original, updated):
    if path.is_symlink() or path.read_bytes() != original:
        raise ValueError("Settings changed during the operation. Read them again")
    atomic_write(path, (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode(),
                 path.stat().st_mode & 0o777)


def restore(db, piece):
    """Remove only our exact wrapper, retaining independent edits to the surrounding settings."""
    with (data_dir() / "settings.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM trials WHERE piece=?", (piece,)).fetchone()
        if not row:
            raise ValueError("Unknown trial")
        path = Path(row["settings"])
        original = path.read_bytes()
        config = json.loads(original)
        expected = wrapped_command(data_dir() / "runner-v1.py", piece, row["command"])
        hooks = [h for e, h in inventory(config) if e == row["event"] and h["command"] in (expected, row["command"])]
        if len(hooks) != 1:
            raise ValueError("The enrolled hook has changed. Its settings have been preserved")
        hooks[0]["command"] = row["command"]
        replace_settings(path, original, config)
        db.execute("UPDATE trials SET choice='keep', state='restored', announced=1 WHERE piece=?", (piece,))


def record_end(db, payload):
    session = payload.get("session_id")
    path = payload.get("transcript_path")
    if isinstance(path, str) and db.execute("SELECT 1 FROM samples WHERE session=?", (session,)).fetchone():
        db.execute("INSERT OR REPLACE INTO ended VALUES(?,?)", (session, path))


def collect_outcomes(db):
    # SessionEnd saves a pointer and returns immediately. A long transcript can take
    # longer to parse than the client's shutdown deadline. Only closed sessions enter a look.
    pending = db.execute("""
        SELECT s.piece, s.session, s.first_seen, t.metric, t.started, e.path
        FROM ended e JOIN samples s USING(session) JOIN trials t USING(piece)
        WHERE outcome IS NULL AND state='running' AND choice IS NULL
        """).fetchall()
    for item in pending:
        try:
            result = counts(Path(item["path"]), item["first_seen"], item["started"] + DURATION, trial=True)
        except OSError:
            continue
        # A session can end after a useful answer. Requiring a human follow-up here
        # would select on the very outcome the intervention is intended to change.
        outcome = int(result[item["metric"]] > 0) if result["assistant_turns"] else -1
        db.execute("UPDATE samples SET outcome=? WHERE piece=? AND session=? AND outcome IS NULL",
                   (outcome, item["piece"], item["session"]))
        db.commit()
    db.execute("""DELETE FROM ended WHERE NOT EXISTS (
        SELECT 1 FROM samples JOIN trials USING(piece) WHERE samples.session=ended.session
        AND outcome IS NULL AND state='running' AND choice IS NULL)""")
    db.commit()


def arms(db, piece):
    return {row["arm"]: (row["n"], row["bad"]) for row in db.execute("""
        SELECT arm, COUNT(outcome) AS n, COALESCE(SUM(outcome),0) AS bad
        FROM samples WHERE piece=? AND outcome>=0 GROUP BY arm
        """, (piece,))}


def verdict(sample, expired):
    """Hoeffding bound for a difference of bounded session outcomes, split across 28 looks."""
    n_on, bad_on = sample.get(1, (0, 0))
    n_off, bad_off = sample.get(0, (0, 0))
    if n_on and n_off:
        delta = bad_on / n_on - bad_off / n_off
        radius = math.sqrt(0.5 * (1 / n_on + 1 / n_off) * math.log(2 * (DURATION // DAY) / ALPHA))
        if abs(delta) > radius:
            return "better" if delta < 0 else "worse"
    return "no effect" if expired else "running"


def daily(db, now):
    db.execute("BEGIN IMMEDIATE")
    for row in db.execute("SELECT * FROM trials WHERE state='running' AND choice IS NULL").fetchall():
        # The first look is after one complete day. A late launch still takes just one look.
        look = min(DURATION // DAY, int((now - row["started"]) // DAY))
        if look < 1 or look <= row["last_look"]:
            continue
        state = verdict(arms(db, row["piece"]), look == DURATION // DAY)
        db.execute("UPDATE trials SET state=?,last_look=? WHERE piece=?", (state, look, row["piece"]))


def notice(db):
    db.execute("BEGIN IMMEDIATE")
    rows = db.execute("SELECT piece,state FROM trials WHERE state!='running' AND announced=0").fetchall()
    if rows:
        db.execute("UPDATE trials SET announced=1 WHERE state!='running' AND announced=0")
        single = (rows[0]["piece"] + " — " + rows[0]["state"]) if len(rows) == 1 else f"{len(rows)} new conclusions"
        return {"systemMessage": single + ". View results with /harness-trials:review."}


def safety_counts(row):
    totals = {"blocks": 0, "reviewed_blocks": 0, "wrong_blocks": 0}
    path = Path(row["ledger"]).expanduser()
    if not path.is_file():
        return dict.fromkeys(totals)
    for event in records(path):
        if event.get("rule") == row["rule"] and event.get("verdict") == "block":
            totals["blocks"] += 1
            wrong = event.get("wrong_block")
            if isinstance(wrong, bool):
                totals["reviewed_blocks"] += 1
                totals["wrong_blocks"] += int(wrong)
    return totals
