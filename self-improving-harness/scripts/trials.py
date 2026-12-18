"""Local registry, end-of-session outcomes and once-per-day sequential decisions."""
import difflib
import hashlib
import json
import math
import os
import platform
import re
import shlex
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from metrics import METRICS, counts, headless, records
from basic_rules import RENAMED
from catalog import SCHEMA as CATALOG_SCHEMA
import locks
import skill_trials
from environment import data_dir
from runner import DATABASE, DAY, DURATION

ALPHA = 0.05
ADVISORY_EVENTS = ("UserPromptSubmit", "SessionStart", "PostToolUse")
PROTECTED_NAME = re.compile(r"guard|gate|safety|secret|security|permission|protect|policy|compliance", re.IGNORECASE)
RUNNER = "runner-v1.py"
# The runner's location as a shell expression, resolved on the machine that runs the hook. A
# wrapper committed to a settings file that several machines share must not name one machine's
# home directory or user. The path and the header line below keep the plugin's name before 0.12.0
# (harness-trials): wrappers already written into settings files must still be found and kept.
RUNNER_EXPR = '"${HARNESS_TRIALS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/harness-trials}/' + RUNNER + '"'
WRAPPER_HEADER = re.compile(r"\A# harness-trials v1 piece=([a-z][a-z0-9-]{0,63}) metric=([a-z_]+)\n")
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
# Changes whenever either schema text changes, so a new table or rename runs once per machine.
SCHEMA_VERSION = int(hashlib.sha256((SCHEMA + CATALOG_SCHEMA).encode()).hexdigest()[:7], 16)


# The hooks of one event start together, so right after an install (or a schema change) the three
# SessionStart hooks all find the schema stale at once. SQLite answers the switch to WAL with
# "database is locked" at once instead of waiting the connection's timeout: on 0.11.0, 11 of 24
# such hooks over 8 fresh installs ended there and did nothing (2026-12-15). So the loser waits for
# the winner and then finds the schema current.
MIGRATE_TRIES = 50
MIGRATE_PAUSE = 0.1


def _migrate(db):
    for attempt in range(MIGRATE_TRIES):
        try:
            if db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION and not _renamed_rows(db):
                return
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA + CATALOG_SCHEMA)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == MIGRATE_TRIES - 1:
                raise
            time.sleep(MIGRATE_PAUSE)


def _renamed_rows(db):
    """Whether a choice still carries a name the catalog has since replaced: another agent may run an
    older copy of this plugin and write one after this copy migrated the database."""
    names = list(RENAMED)
    if not names:
        return False
    marks = ",".join("?" * len(names))
    return db.execute(f"""SELECT 1 FROM catalog_choices WHERE piece IN ({marks}) UNION ALL
                          SELECT 1 FROM catalog_offers WHERE piece IN ({marks}) LIMIT 1""", names * 2).fetchone() is not None


@contextmanager
def database():
    """The registry. A hook opens it without writing when the schema is current, and the file is in
    WAL mode, where readers never wait for a writer: a protection that only reads then decides even
    while file-history copies a large folder in another process. A locked open used to end the hook
    with no decision, which lets the tool call through."""
    root = data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / DATABASE, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        _migrate(db)
        with db:
            if not db.execute("SELECT 1 FROM metadata WHERE key='observing_since'").fetchone():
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


def wrapped_command(piece, command, metric):
    """The hook command during a trial. Without the runner or Python it runs the original command
    unchanged, so a machine without the plugin, or with a broken one, keeps the hook working."""
    return (f"# harness-trials v1 piece={piece} metric={metric}\n"
            f"r={RUNNER_EXPR}\n"
            f"if [ -r \"$r\" ] && command -v python3 >/dev/null; then "
            f"exec python3 -B \"$r\" {shlex.quote(piece)} bash {shlex.quote(command)}; "
            f"else\n{command}\nfi")


def legacy_wrapped_command(runner, piece, command):
    """The unreleased first form, which named one machine's runner by absolute path. Recognized
    only so a trial enrolled with it can still be restored."""
    quote = shlex.quote
    return (
        f"if [ -r {quote(str(runner))} ] && command -v python3 >/dev/null; then "
        f"exec python3 -B {quote(str(runner))} {quote(piece)} bash {quote(command)}; "
        f"else\n{command}\nfi")


def parse_wrapper(text):
    """(piece, metric, original command) of a wrapper this plugin wrote, else None. Anything that
    does not round-trip exactly is ignored rather than guessed at."""
    match = WRAPPER_HEADER.match(text)
    if not match:
        return None
    piece, metric = match.groups()
    head = (f"r={RUNNER_EXPR}\nif [ -r \"$r\" ] && command -v python3 >/dev/null; then "
            f"exec python3 -B \"$r\" {shlex.quote(piece)} bash ")
    rest = text[match.end():]
    if not rest.startswith(head) or not rest.endswith("\nfi"):
        return None
    quoted, sep, original = rest[len(head):-len("\nfi")].partition("; else\n")
    if not sep or shlex.quote(original) != quoted:
        return None
    return piece, metric, original


def settings_source(path):
    """The file to change, and whether something other than this plugin manages it. A symlinked
    or git-tracked settings file belongs to a dotfiles repository or a team: an in-place edit
    would leave that repository dirty and the change unreviewed, so it gets a patch instead."""
    given = Path(path).expanduser().absolute()
    real = given.resolve()
    if given.is_symlink():
        return real, True
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        tracked = subprocess.run(["git", "-C", str(real.parent), "ls-files", "--error-unmatch", "--", real.name],
                                 capture_output=True, timeout=10, env=env).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        tracked = False
    return real, tracked


def literal_swap(source, original, old, new):
    """(new file bytes, unified diff) replacing the one JSON string literal of `old`. Everything
    else stays byte for byte, so the managing repository reviews a one-line change."""
    text = original.decode()
    for ensure_ascii in (False, True):
        before, after = json.dumps(old, ensure_ascii=ensure_ascii), json.dumps(new, ensure_ascii=ensure_ascii)
        if text.count(before) == 1:
            changed = text.replace(before, after)
            diff = "".join(difflib.unified_diff(text.splitlines(True), changed.splitlines(True),
                                                str(source), str(source)))
            return changed.encode(), diff
    raise ValueError("The settings file does not hold exactly one copy of this command. Change it by hand")


def install_runner():
    runner = data_dir() / RUNNER
    content = Path(__file__).with_name("runner.py").read_bytes()
    if not runner.is_file() or runner.read_bytes() != content:
        atomic_write(runner, content, 0o600)
    return runner


def enroll(db, args):
    """Only the uniquely identified, explicitly approved advisory command may be wrapped. A
    managed settings file is not edited: the result carries the change to make through the
    repository that manages it, and the trial starts on each machine once that change is live."""
    source, managed = settings_source(args.settings)
    with locks.exclusive(data_dir() / "settings.lock"):
        original = source.read_bytes()
        config = json.loads(original)
        wrapper = wrapped_command(args.piece, args.command, args.metric)
        hooks = [h for event, h in inventory(config)
                 if event == args.event and h["command"] in (args.command, wrapper)]
        if len(hooks) != 1:
            raise ValueError("Select exactly one existing command at this event")
        hook = hooks[0]
        if (args.event not in ADVISORY_EVENTS or PROTECTED_NAME.search(args.command) or RUNNER in args.command
                or hook.get("async") or hook.get("asyncRewake") or hook.get("once")
                or hook.get("shell", "bash") != "bash"):
            raise ValueError("This hook is ineligible for hold-out")
        if not args.consent_advisory:
            raise ValueError("Confirm that the command only supplies optional advice and approve its hold-out")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM safety WHERE piece=? OR command=?", (args.piece, args.command)).fetchone():
            raise ValueError("A safety hook can only be observed")
        existing = db.execute("SELECT * FROM trials WHERE piece=?", (args.piece,)).fetchone()
        same = existing is not None and existing["state"] != "restored" and (
            existing["command"], existing["settings"], existing["event"], existing["metric"]) == (
            args.command, str(source), args.event, args.metric)
        if existing is not None and not same:
            raise ValueError("This trial name is already in use")
        if same and hook["command"] == wrapper:
            return None
        install_runner()
        if managed:
            _, diff = literal_swap(source, original, args.command, wrapper)
            if not same:
                db.execute("""INSERT INTO trials(piece,command,settings,event,metric,started,state,goal)
                              VALUES(?,?,?,?,?,?,'pending',?)""",
                           (args.piece, args.command, str(source), args.event, args.metric, time.time(), args.goal))
            db.commit()
            return {"managed": True, "settings": str(source), "command": wrapper, "patch": diff,
                    "next": "Apply this change through the repository that manages the file. "
                            "Each machine starts the trial at its next session once the change is live."}
        hook["command"] = wrapper
        if not same:
            db.execute("""INSERT INTO trials(piece,command,settings,event,metric,started,state,goal)
                          VALUES(?,?,?,?,?,?,'running',?)""",
                       (args.piece, args.command, str(source), args.event, args.metric, time.time(), args.goal))
        replace_settings(source, original, config)
        db.commit()
        return None


def adopt(db, path):
    """Start the trials whose wrapper is live in the effective settings. A managed file reaches
    this machine through its repository, so a wrapper committed on another machine is adopted
    here with no local enrollment, and a pending enrollment starts once its change lands. A
    running trial whose wrapper has left its settings file ends, so a restore made through the
    repository ends the trial on every machine. Only the user's own settings and files this
    machine enrolled are read: a wrapper in a team's shared file never starts a trial for a
    user who did not enroll it. Safety commands and anything that does not parse are left alone."""
    files = {Path(path).expanduser().resolve()}
    files.update(Path(r["settings"]) for r in db.execute(
        "SELECT settings FROM trials WHERE event!='catalog' AND state!='restored'").fetchall())
    started = []
    for file in sorted(files):
        try:
            config = json.loads(file.read_text())
        except (OSError, ValueError):
            continue
        live = set()
        for event, hook in inventory(config):
            parsed = parse_wrapper(hook["command"])
            if not parsed:
                continue
            piece, metric, original = parsed
            live.add(piece)
            if (event not in ADVISORY_EVENTS or metric not in METRICS or PROTECTED_NAME.search(original)
                    or db.execute("SELECT 1 FROM safety WHERE piece=? OR command=?", (piece, original)).fetchone()):
                continue
            row = db.execute("SELECT * FROM trials WHERE piece=?", (piece,)).fetchone()
            if row is not None and (row["command"] != original or row["state"] != "pending"):
                continue
            install_runner()
            if row is None:
                inserted = db.execute("""INSERT OR IGNORE INTO trials(piece,command,settings,event,metric,started,state)
                                         VALUES(?,?,?,?,?,?,'running')""",
                                      (piece, original, str(file), event, metric, time.time())).rowcount
                if not inserted:
                    continue
            else:
                db.execute("UPDATE trials SET state='running', started=? WHERE piece=?", (time.time(), piece))
            started.append(piece)
        commands = {h["command"] for _, h in inventory(config)}
        for row in db.execute("SELECT * FROM trials WHERE state='running' AND settings=?", (str(file),)).fetchall():
            legacy = legacy_wrapped_command(data_dir() / RUNNER, row["piece"], row["command"])
            if row["piece"] not in live and legacy not in commands and row["command"] in commands:
                db.execute("UPDATE trials SET state='restored', choice='keep', announced=1 WHERE piece=?",
                           (row["piece"],))
    db.commit()
    return started


def shared_dir():
    """A folder the user syncs between their own machines (a dotfiles repository, a synced
    drive). Unset means each machine judges alone. Only counts are written there."""
    value = os.environ.get("HARNESS_TRIALS_SHARED")
    return Path(value).expanduser() if value else None


def host_name():
    return re.sub(r"[^A-Za-z0-9-]", "-", platform.node().split(".")[0]) or "host"


def command_key(command):
    return hashlib.sha256(command.encode()).hexdigest()[:16]


def export_shared(db):
    """Write this machine's arm counts for its own other machines. No command, path or text."""
    folder = shared_dir()
    if folder is None or not folder.is_dir():
        return
    data = {"schema": 1, "host": host_name(), "trials": {}}
    for row in db.execute("SELECT piece, command, metric FROM trials WHERE state!='restored' AND event!='catalog'").fetchall():
        data["trials"][row["piece"]] = {"command": command_key(row["command"]), "metric": row["metric"],
                                        "arms": {str(arm): list(pair) for arm, pair in arms(db, row["piece"]).items()}}
    content = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    path = folder / (host_name() + ".json")
    if not path.is_file() or path.read_bytes() != content:
        atomic_write(path, content, 0o644)


def pooled_arms(db, piece, command):
    return pooled(db, piece, command)[0]


def pooled(db, piece, command):
    """(arms, machines): this machine's arms plus those its user's other machines exported for
    the same piece and command, and how many machines contributed. The own export is skipped, so
    no session counts twice."""
    total = {arm: list(pair) for arm, pair in arms(db, piece).items()}
    machines = 1
    folder = shared_dir()
    if folder is not None and folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            if path.name == host_name() + ".json":
                continue
            try:
                entry = json.loads(path.read_text())["trials"][piece]
                if entry["command"] != command_key(command):
                    continue
                extra = {int(arm): (int(pair[0]), int(pair[1])) for arm, pair in entry["arms"].items()}
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                continue
            machines += 1
            for arm, (n, bad) in extra.items():
                current = total.setdefault(arm, [0, 0])
                current[0] += n
                current[1] += bad
    return {arm: tuple(pair) for arm, pair in total.items()}, machines


def replace_settings(path, original, updated):
    if path.is_symlink() or path.read_bytes() != original:
        raise ValueError("Settings changed during the operation. Read them again")
    atomic_write(path, (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode(),
                 path.stat().st_mode & 0o777)


def restore(db, piece):
    """Remove only our exact wrapper, retaining independent edits to the surrounding settings. A
    managed file gets the reverse change to apply through its repository; the trial ends here
    at once, and a restored trial's runner always runs the original command meanwhile."""
    with locks.exclusive(data_dir() / "settings.lock"):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM trials WHERE piece=?", (piece,)).fetchone()
        if not row:
            raise ValueError("Unknown trial")
        source, managed = settings_source(row["settings"])
        original = source.read_bytes()
        config = json.loads(original)
        wrappers = (wrapped_command(piece, row["command"], row["metric"]),
                    legacy_wrapped_command(data_dir() / RUNNER, piece, row["command"]))
        hooks = [h for e, h in inventory(config) if e == row["event"] and h["command"] in wrappers + (row["command"],)]
        if len(hooks) != 1:
            raise ValueError("The enrolled hook has changed. Its settings have been preserved")
        result = None
        if hooks[0]["command"] != row["command"]:
            if managed:
                _, diff = literal_swap(source, original, hooks[0]["command"], row["command"])
                result = {"managed": True, "settings": str(source), "command": row["command"], "patch": diff,
                          "next": "Apply this change through the repository that manages the file."}
            else:
                hooks[0]["command"] = row["command"]
                replace_settings(source, original, config)
        db.execute("UPDATE trials SET choice='keep', state='restored', announced=1 WHERE piece=?", (piece,))
        return result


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
            if headless(Path(item["path"])):
                # Enrolled before the runner skipped headless runs: it never belonged to a group.
                db.execute("DELETE FROM samples WHERE piece=? AND session=?", (item["piece"], item["session"]))
                db.commit()
                continue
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


def drop_headless(db, projects):
    """Remove samples whose session was headless, found by session id under Claude's transcript
    folder. Runners before 0.2.2 enrolled such runs, and an already measured one is no longer in
    the `ended` queue collect_outcomes reads. A sample checked once is remembered."""
    db.execute("CREATE TABLE IF NOT EXISTS checked_samples(session TEXT PRIMARY KEY)")
    for (session,) in db.execute("""SELECT DISTINCT session FROM samples
                                    WHERE session NOT IN (SELECT session FROM checked_samples)""").fetchall():
        found = next(iter(Path(projects).glob(f"*/{session}.jsonl")), None) if Path(projects).is_dir() else None
        if found is None:
            continue
        if headless(found):
            db.execute("DELETE FROM samples WHERE session=?", (session,))
        db.execute("INSERT OR IGNORE INTO checked_samples VALUES(?)", (session,))
    db.commit()


def arms(db, piece):
    return {row["arm"]: (row["n"], row["bad"]) for row in db.execute("""
        SELECT arm, COUNT(outcome) AS n, COALESCE(SUM(outcome),0) AS bad
        FROM samples WHERE piece=? AND outcome>=0 GROUP BY arm
        """, (piece,))}


def verdict(sample, expired, machines=1):
    """Hoeffding bound for a difference of bounded session outcomes, split across 28 looks on
    each contributing machine: every machine of one user looks at the pooled counts on its own
    schedule, so the error budget is shared by all of their looks."""
    n_on, bad_on = sample.get(1, (0, 0))
    n_off, bad_off = sample.get(0, (0, 0))
    if n_on and n_off:
        delta = bad_on / n_on - bad_off / n_off
        radius = math.sqrt(0.5 * (1 / n_on + 1 / n_off)
                           * math.log(2 * (DURATION // DAY) * max(1, machines) / ALPHA))
        if abs(delta) > radius:
            return "better" if delta < 0 else "worse"
    return "no effect" if expired else "running"


def daily(db, now):
    db.execute("BEGIN IMMEDIATE")
    skill_trials.daily(db, now, verdict)
    for row in db.execute("SELECT * FROM trials WHERE state='running' AND choice IS NULL").fetchall():
        # The first look is after one complete day. A late launch still takes just one look.
        look = min(DURATION // DAY, int((now - row["started"]) // DAY))
        if look < 1 or look <= row["last_look"]:
            continue
        sample, machines = pooled(db, row["piece"], row["command"])
        state = verdict(sample, look == DURATION // DAY, machines)
        db.execute("UPDATE trials SET state=?,last_look=? WHERE piece=?", (state, look, row["piece"]))


# A verdict as the person reading the notice needs it: what the trial found and what happened
# to the piece. A favorable verdict keeps the piece on; the other two retire it (runner.py,
# catalog.describe), and an explicit keep or remove choice still overrides either.
VERDICT_WORDS = {
    "better": "it helped, so it stays on",
    "worse": "it made things worse, so it is now off",
    "no effect": "no clear difference after the trial, so it is now off",
}


def notice(db):
    db.execute("BEGIN IMMEDIATE")
    # Only a verdict is news; a pending trial is still waiting for its settings change.
    verdicts = "state IN ('better','worse','no effect') AND announced=0"
    rows = db.execute("SELECT piece,state FROM trials WHERE " + verdicts).fetchall()
    if rows:
        db.execute("UPDATE trials SET announced=1 WHERE " + verdicts)
        single = (rows[0]["piece"].split(":")[0] + ": " + VERDICT_WORDS[rows[0]["state"]]) if len(rows) == 1 \
            else f"{len(rows)} trials finished"
        return {"systemMessage": single + ". View results with /self-improving-harness:review."}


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
