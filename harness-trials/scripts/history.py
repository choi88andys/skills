"""file-history: earlier versions of the files in a folder that has no version control.

Claude Code's rewind restores only what its own edit tools changed ("A file that only Bash
commands changed isn't tracked"), and Codex has no undo, so a spreadsheet that a script
rewrote or deleted cannot be brought back. Before each prompt this module copies every file in
the folder that changed since its last copy; before an edit tool writes a file it copies that
file. Every restore keeps the current content first, so it can be undone too. The copies stay
on this computer, in the plugin's private folder, for 30 days.

The database is written only in short transactions with no file read or write inside them, so a
protection in another hook process never waits behind a copy."""
import hashlib
import os
import shutil
import stat as stats
import time
import zlib
from datetime import datetime
from pathlib import Path

import environment
from runner import DAY

SCHEMA = """
CREATE TABLE IF NOT EXISTS history_seen (
    project TEXT, path TEXT, mtime INTEGER, size INTEGER, sha TEXT, PRIMARY KEY(project,path));
CREATE TABLE IF NOT EXISTS history_versions (
    id INTEGER PRIMARY KEY, project TEXT, path TEXT, sha TEXT, size INTEGER, instant REAL, reason TEXT);
CREATE INDEX IF NOT EXISTS history_by_path ON history_versions(project, path, instant);
CREATE TABLE IF NOT EXISTS history_marks (
    project TEXT, instant REAL, session TEXT, mode TEXT, complete INTEGER, PRIMARY KEY(project, instant));
CREATE TABLE IF NOT EXISTS history_unknown (project TEXT, instant REAL, path TEXT, PRIMARY KEY(project, instant, path));
CREATE TABLE IF NOT EXISTS history_targets (project TEXT PRIMARY KEY, until REAL NOT NULL);
"""
MAX_FILE = 50 * 1024 * 1024
MAX_FILES = 20000
SCAN_SECONDS = 3.0
KEEP = 30 * DAY
PROJECT_BUDGET = 2 * 1024 ** 3
FREE_MARGIN = 1024 ** 3
# A folder copied edit by edit is tried whole again after a day: a slow scan may have been a busy disk.
RETRY = DAY
# Windows file attributes OFFLINE, RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS, and macOS SF_DATALESS:
# a file whose content lives in the cloud (OneDrive Files On-Demand, iCloud Drive). Reading it
# downloads it, so a first copy of a synced Desktop would download every such file.
CLOUD_ATTRIBUTES = 0x1000 | 0x40000 | 0x400000
DATALESS = 0x40000000
# Folders that hold installed or generated files, and system folders of the home directory.
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "build", "dist", "Library", "AppData",
             "$RECYCLE.BIN", "System Volume Information"}
SKIP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
# Versions an undo or restore wrote, or kept just before writing: not a change of the person's work.
OWN = ("undone", "restored", "before undo", "before restore")


class Unavailable(ValueError):
    """A restore that cannot run; the message says what the person can do."""


def store():
    return environment.data_dir() / "history"


def _blob(sha):
    return store() / "objects" / sha[:2] / sha


def _put(data):
    """Keep one content; raises OSError when the disk refuses it."""
    sha = hashlib.sha256(data).hexdigest()
    target = _blob(sha)
    for existing in (target, target.with_suffix(".z")):
        if existing.exists():
            os.utime(existing)   # reused: prune's grace period counts from now
            return sha
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    packed = zlib.compress(data, 1)
    # An office file is already a zip; only text-like content is worth keeping compressed.
    path, body = (target.with_suffix(".z"), packed) if len(packed) < 0.9 * len(data) else (target, data)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_bytes(body)
    os.replace(temp, path)
    return sha


def content(sha):
    target = _blob(sha)
    if target.with_suffix(".z").exists():
        return zlib.decompress(target.with_suffix(".z").read_bytes())
    return target.read_bytes()


def cloud_only(stat):
    return bool(getattr(stat, "st_file_attributes", 0) & CLOUD_ATTRIBUTES or getattr(stat, "st_flags", 0) & DATALESS)


def skipped(scope):
    return _skipped(scope)


def _skipped(scope):
    """Folders too broad or too private to copy whole: the home folder and a drive root."""
    root = Path(scope)
    return root == Path.home().resolve() or root.parent == root


def _walk(scope, deadline):
    """[(relative path, absolute path, stat or None)] for the folder's files, None meaning a file
    present but not to be kept (too large, or only in the cloud); the result is None when over
    the scan budget."""
    found = []
    pending = [Path(scope)]
    private = environment.data_dir()
    while pending:
        folder = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name in SKIP_FILES or name.startswith("~$"):
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if name not in SKIP_DIRS and Path(entry.path) != private:
                        pending.append(Path(entry.path))
                    continue
                stat = entry.stat()
            except OSError:
                continue
            relative = Path(entry.path).relative_to(scope).as_posix()
            keep = stat.st_size <= MAX_FILE and not cloud_only(stat)
            found.append((relative, Path(entry.path), stat if keep else None))
            if len(found) > MAX_FILES or time.monotonic() > deadline:
                return None
    return found


def walk(scope, seconds):
    """_walk with a time budget in seconds."""
    return _walk(scope, time.monotonic() + seconds)


def mode(db, scope):
    """"folder" when every file is copied at each prompt, "targets" when only edit targets are."""
    if _skipped(scope):
        return "targets"
    row = db.execute("SELECT until FROM history_targets WHERE project=?", (scope,)).fetchone()
    return "targets" if row and row[0] > time.time() else "folder"


def _to_targets(db, scope):
    db.execute("INSERT OR REPLACE INTO history_targets VALUES(?,?)", (scope, time.time() + RETRY))
    db.commit()



def _latest(db, scope, path):
    return db.execute("""SELECT sha FROM history_versions WHERE project=? AND path=?
                         ORDER BY instant DESC, id DESC LIMIT 1""", (scope, path)).fetchone()


def _record(db, scope, path, sha, size, reason, instant):
    last = _latest(db, scope, path)
    if (last is not None and last[0] == sha) or (last is None and sha is None):
        return False
    db.execute("INSERT INTO history_versions(project,path,sha,size,instant,reason) VALUES(?,?,?,?,?,?)",
               (scope, path, sha, size, instant, reason))
    return True


def sync(db, scope, reason="prompt", mark=True, session=None):
    """Copy the files of `scope` that changed since their last copy and note those that are gone.
    With `mark`, this is the copy taken when a prompt arrives: the prompt's mark is written first
    and called complete only when the copy finished, a file that could not be read is listed as
    unknown at that mark, and every version is dated at the prompt, since the hook holds the
    prompt until it returns. A copy that runs beside a turn (`mark` false) dates each version when
    it read the file. Returns the number of new versions, or None when the folder is copied edit by
    edit instead: too many files, a scan over budget, more to copy than the folder's budget, or a
    disk without room."""
    if db.in_transaction:
        db.commit()
    if not Path(scope).is_dir():
        return None   # renamed or removed: a scan would take every kept file for deleted
    now = time.time()
    current = mode(db, scope)
    if mark:
        db.execute("INSERT OR IGNORE INTO history_marks VALUES(?,?,?,?,0)", (scope, now, session or "", current))
        db.commit()
    if current == "targets":
        return None
    seen = {r[0]: tuple(r[1:]) for r in db.execute(
        "SELECT path, mtime, size, sha FROM history_seen WHERE project=?", (scope,))}
    files = _walk(scope, time.monotonic() + SCAN_SECONDS)
    if files is None:
        _to_targets(db, scope)
        return None
    present = {relative for relative, _, _ in files}
    pending = []
    for relative, absolute, stat in files:
        known = seen.get(relative)
        if stat is None or (known and known[0] == stat.st_mtime_ns and known[1] == stat.st_size and known[2]):
            continue
        pending.append((relative, absolute, stat))
    need = sum(stat.st_size for _, _, stat in pending)
    try:
        free = shutil.disk_usage(environment.data_dir()).free
    except OSError:
        free = None   # unknown: the copy itself stops at the first write the disk refuses
    if need > PROJECT_BUDGET or (free is not None and free - need < FREE_MARGIN):
        _to_targets(db, scope)
        return None
    saved, rows, unknown, flushed = 0, [], [], time.monotonic()

    def flush():
        nonlocal saved, flushed
        for relative, mtime, size, sha, stamp in rows:
            db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?,?,?,?)", (scope, relative, mtime, size, sha))
            saved += _record(db, scope, relative, sha, size, reason, stamp)
        db.commit()
        rows.clear()
        flushed = time.monotonic()

    for index, (relative, absolute, stat) in enumerate(pending):
        stamp = now if mark else time.time()
        try:
            data = absolute.read_bytes()
        except OSError:
            unknown.append(relative)   # open in another program, or gone since the scan
            continue
        try:
            sha = _put(data)
        except OSError:
            unknown += [r for r, _, _ in pending[index:]]   # the disk refused; the rest are not kept
            break
        rows.append((relative, stat.st_mtime_ns, len(data), sha, stamp))
        if len(rows) >= 200 or time.monotonic() - flushed > 1:
            flush()
    flush()
    for relative in set(seen) - present:   # kept before, missing now: deleted or moved
        db.execute("DELETE FROM history_seen WHERE project=? AND path=?", (scope, relative))
        saved += _record(db, scope, relative, None, 0, "deleted", now if mark else time.time())
    if mark:
        db.executemany("INSERT OR IGNORE INTO history_unknown VALUES(?,?,?)", [(scope, now, r) for r in unknown])
        db.execute("UPDATE history_marks SET complete=1 WHERE project=? AND instant=?", (scope, now))
    db.commit()
    return saved


def keep_target(db, scope, target, reason="edit"):
    """Keep one file's current content before an edit tool changes it. A row is written even when
    that content is already kept: it marks an edit attempt, which an undo in a folder copied edit
    by edit looks for."""
    path = Path(target)
    try:
        relative = path.resolve().relative_to(Path(scope)).as_posix()
        stat = path.stat()
    except (OSError, ValueError):
        return False
    if not path.is_file() or stat.st_size > MAX_FILE or cloud_only(stat):
        return False
    known = db.execute("SELECT mtime, size, sha FROM history_seen WHERE project=? AND path=?",
                       (scope, relative)).fetchone()
    if known and tuple(known[:2]) == (stat.st_mtime_ns, stat.st_size) and known[2]:
        sha, size = known[2], known[1]
    else:
        try:
            data = path.read_bytes()
            sha, size = _put(data), len(data)
        except OSError:
            return False
        db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?,?,?,?)", (scope, relative, stat.st_mtime_ns, size, sha))
    db.execute("INSERT INTO history_versions(project,path,sha,size,instant,reason) VALUES(?,?,?,?,?,?)",
               (scope, relative, sha, size, time.time(), reason))
    db.commit()
    return True


def latest_mark(db, scope):
    return db.execute("SELECT max(instant) FROM history_marks WHERE project=?", (scope,)).fetchone()[0]


def at_mark(db, scope, relative, mark):
    """The content a file had at a prompt's mark, if it was kept; else None."""
    row = db.execute("""SELECT sha FROM history_versions WHERE project=? AND path=? AND instant<=?
                        ORDER BY instant DESC, id DESC LIMIT 1""", (scope, relative, mark)).fetchone()
    if not row or not row[0]:
        return None
    try:
        return content(row[0])
    except (OSError, zlib.error):
        return None


def _when(instant):
    return datetime.fromtimestamp(instant).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def versions(db, scope, path=None, limit=30):
    query = "SELECT id, path, sha, size, instant, reason FROM history_versions WHERE project=?"
    args = [scope]
    if path:
        query += " AND path=?"
        args.append(_relative(scope, path))
    rows = db.execute(query + " ORDER BY instant DESC, id DESC LIMIT ?", (*args, limit)).fetchall()
    return [{"version": r[0], "file": r[1], "time": _when(r[4]), "size": r[3],
             "deleted": r[2] is None, "kept": r[5]} for r in rows]


def _relative(scope, path):
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate.resolve().relative_to(Path(scope)).as_posix()
    return candidate.as_posix()


def _marks(db, scope, session):
    """(instant, mode, complete) of the prompts in this folder, newest first: this session's when it
    has any, so an undo in one session does not step through another session's prompts."""
    query = "SELECT instant, mode, complete FROM history_marks WHERE project=?"
    if session and db.execute("SELECT 1 FROM history_marks WHERE project=? AND session=? LIMIT 1",
                              (scope, session)).fetchone():
        return db.execute(query + " AND session=? ORDER BY instant DESC", (scope, session)).fetchall()
    return db.execute(query + " ORDER BY instant DESC", (scope,)).fetchall()


def _changes(db, scope, start, end, targets):
    """The files the person's work changed between two marks: versions a copy recorded, except an
    undo's or restore's own writes; in a folder copied edit by edit, the files an edit tool was
    about to change."""
    if targets:
        query = "reason='edit'"
    else:
        query = "reason NOT IN ('edit', " + ", ".join(f"'{r}'" for r in OWN) + ")"
    return [r[0] for r in db.execute(f"""SELECT DISTINCT path FROM history_versions WHERE project=? AND instant>?
                                         AND instant<=? AND {query} ORDER BY path""", (scope, start, end))]


def changes(db, scope, session=None, limit=8):
    """The latest turns, newest first, with the files each changed: what an undo would put back
    with --steps 1, 2, and so on."""
    marks = _marks(db, scope, session)
    result = []
    for i in range(1, min(len(marks), limit + 1)):
        start, end = marks[i][0], marks[i - 1][0]
        files = _changes(db, scope, start, end, marks[i][1] == "targets")
        if files:
            result.append({"step": len(result) + 1, "turn_started": _when(start), "files": files[:50],
                           "usable": bool(marks[i][2]) or marks[i][1] == "targets"})
    return result


def _now_sha(db, scope, relative):
    """The current content's hash, from the copy cache when the file did not change since."""
    path = Path(scope) / relative
    try:
        stat = path.stat()
    except OSError:
        return None
    known = db.execute("SELECT mtime, size, sha FROM history_seen WHERE project=? AND path=?",
                       (scope, relative)).fetchone()
    if known and tuple(known[:2]) == (stat.st_mtime_ns, stat.st_size) and known[2]:
        return known[2]
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _writable(scope, relative):
    """Whether a file can be replaced now: every existing folder on its way is a folder, the nearest
    one accepts a new file, and Windows lets it be opened (it refuses a file another program has
    open)."""
    target = Path(scope) / relative
    folder = target.parent
    while not folder.exists():
        if folder == folder.parent:
            return False
        folder = folder.parent
    if not folder.is_dir() or not os.access(folder, os.W_OK):
        return False
    if target.exists():
        if not target.is_file():
            return False
        try:
            with open(target, "r+b"):
                pass
        except OSError:
            return False
    return True


def _write(scope, relative, data):
    target = Path(scope) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    mode_bits = stats.S_IMODE(target.stat().st_mode) if target.exists() else 0o644
    temp = target.with_name(f".{target.name}.harness-trials-restore")
    try:
        temp.write_bytes(data)
        os.chmod(temp, mode_bits)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _put_back(db, scope, plan, reason):
    """Write each (relative path, kept content), all or none. Every file that would be overwritten is
    kept first; a file that cannot be written or kept stops the whole change before anything is
    written, and a write that fails midway puts back the files already written."""
    blocked = [relative for relative, _ in plan if not _writable(scope, relative)]
    if blocked:
        raise Unavailable("These files are open in another program or cannot be written: "
                          + ", ".join(blocked[:5]) + ". Close them there, then ask again; nothing was changed.")
    before = "before undo" if reason == "undone" else "before restore"
    current = {}
    for relative, _ in plan:
        target = Path(scope) / relative
        if not target.exists():
            continue
        try:
            data = target.read_bytes()
            current[relative] = (_put(data), len(data))
        except OSError:
            raise Unavailable(f"{relative} could not be kept before it is replaced (unreadable, or no room in "
                              "the plugin's folder); nothing was changed.") from None
    now = time.time()
    for relative, (sha, size) in current.items():
        db.execute("INSERT INTO history_versions(project,path,sha,size,instant,reason) VALUES(?,?,?,?,?,?)",
                   (scope, relative, sha, size, now, before))
    db.commit()
    written = []
    try:
        for relative, sha in plan:
            _write(scope, relative, content(sha))
            written.append(relative)
    except (OSError, zlib.error) as exc:
        for relative in written:
            try:
                if relative in current:
                    _write(scope, relative, content(current[relative][0]))
                else:
                    (Path(scope) / relative).unlink()
            except (OSError, zlib.error):
                pass
        raise Unavailable(f"Writing failed ({type(exc).__name__}); the files written before it were put back, "
                          "so nothing was changed.") from None
    for relative, sha in plan:
        stat = (Path(scope) / relative).stat()
        db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?,?,?,?)", (scope, relative, stat.st_mtime_ns, stat.st_size, sha))
        _record(db, scope, relative, sha, stat.st_size, reason, time.time())
    db.commit()


def restore(db, scope, version):
    """Put one kept version back, after keeping the file's current content."""
    row = db.execute("SELECT path, sha FROM history_versions WHERE project=? AND id=?", (scope, version)).fetchone()
    if not row:
        raise Unavailable("No kept version has that number in this folder. List the versions first.")
    if row[1] is None:
        raise Unavailable("That entry records a deletion. Restore the version before it.")
    _put_back(db, scope, [(row[0], row[1])], "restored")
    return {"restored": row[0], "version": version}


def _live_change(db, scope, relative):
    """Whether a kept file changed after its latest copy: edited or removed in the current turn."""
    known = db.execute("SELECT mtime, size FROM history_seen WHERE project=? AND path=?", (scope, relative)).fetchone()
    if not known:
        return False
    try:
        stat = (Path(scope) / relative).stat()
    except OSError:
        return True
    return (stat.st_mtime_ns, stat.st_size) != tuple(known)


def undo(db, scope, steps=1, session=None):
    """Put back the files the last turn that changed files changed, as they were when that turn's
    prompt arrived; with `steps`, the turn that many changes back. The prompt asking for the undo
    starts the current turn and is never the point. An undo's own writes are not a change, so
    asking again changes nothing more and never redoes. A file created since is left in place, a
    file whose state at that point is unknown is left and named, and the whole change is all or
    nothing."""
    steps = max(1, steps)
    marks = _marks(db, scope, session)
    point = None
    found = 0
    for i in range(1, len(marks)):
        if _changes(db, scope, marks[i][0], marks[i - 1][0], marks[i][1] == "targets"):
            found += 1
            if found == steps:
                point = marks[i]
                break
    if point is None:
        raise Unavailable("No earlier change is kept for this folder. List the turns with `history changes`.")
    boundary, point_mode, complete = point
    plan, created, unknown = [], [], []
    if point_mode == "targets" or mode(db, scope) == "targets":
        # Only edit targets were kept: the first copy after the point is each file's content
        # before its first edit since then.
        first = {}
        for path, sha in db.execute("""SELECT path, sha FROM history_versions WHERE project=? AND instant>?
                                       AND reason='edit' ORDER BY instant, id""", (scope, boundary)).fetchall():
            first.setdefault(path, sha)
        plan = [(path, sha) for path, sha in first.items() if _now_sha(db, scope, path) != sha]
    else:
        if not complete:
            raise Unavailable("The copy taken at that point did not finish, so it cannot be used. List the turns "
                              "with `history changes` and choose another with --steps.")
        missing = {r[0] for r in db.execute("SELECT path FROM history_unknown WHERE project=? AND instant=?",
                                             (scope, boundary))}
        own = ", ".join(f"'{r}'" for r in OWN)
        for (path,) in db.execute("SELECT DISTINCT path FROM history_versions WHERE project=?", (scope,)).fetchall():
            changed = db.execute(f"""SELECT 1 FROM history_versions WHERE project=? AND path=? AND instant>?
                                     AND reason NOT IN ('edit', {own}) LIMIT 1""", (scope, path, boundary)).fetchone()
            if not changed and not _live_change(db, scope, path):
                continue
            if path in missing:
                unknown.append(path)
                continue
            then = db.execute("""SELECT sha FROM history_versions WHERE project=? AND path=? AND instant<=?
                                 ORDER BY instant DESC, id DESC LIMIT 1""", (scope, path, boundary)).fetchone()
            now = _now_sha(db, scope, path)
            if then is None or then[0] is None:
                if now is not None:
                    created.append(path)
            elif now != then[0]:
                plan.append((path, then[0]))
    _put_back(db, scope, plan, "undone")
    result = {"restored": sorted(p for p, _ in plan), "created_since_and_left": sorted(created),
              "unknown_and_left": sorted(unknown), "as_of": _when(boundary)}
    if point_mode == "targets" or mode(db, scope) == "targets":
        result["note"] = ("Between those prompts only files an edit tool changed were kept. A file a script "
                          "changed can be put back one version at a time: list its versions.")
    return result


def prune(db, now=None):
    """Drop versions older than 30 days, except each file's latest, keep each folder under its
    budget by dropping its oldest versions, then delete copies nothing refers to that were not
    written or reused in the last day."""
    now = now or time.time()
    db.execute("""DELETE FROM history_versions WHERE instant < ? AND id NOT IN (
                  SELECT max(id) FROM history_versions GROUP BY project, path)""", (now - KEEP,))
    db.execute("DELETE FROM history_marks WHERE instant < ?", (now - KEEP,))
    db.execute("DELETE FROM history_unknown WHERE instant < ?", (now - KEEP,))
    db.execute("DELETE FROM history_targets WHERE until < ?", (now,))
    for (scope,) in db.execute("SELECT DISTINCT project FROM history_versions").fetchall():
        rows = db.execute("""SELECT id, sha, size FROM history_versions WHERE project=? AND sha IS NOT NULL
                             ORDER BY instant DESC, id DESC""", (scope,)).fetchall()
        total, kept = 0, set()
        latest = {r[0] for r in db.execute("SELECT max(id) FROM history_versions WHERE project=? GROUP BY path", (scope,))}
        for version, sha, size in rows:
            if sha not in kept:
                total += size
                kept.add(sha)
            if total > PROJECT_BUDGET and version not in latest:
                db.execute("DELETE FROM history_versions WHERE id=?", (version,))
    db.commit()
    used = {r[0] for r in db.execute("SELECT DISTINCT sha FROM history_versions WHERE sha IS NOT NULL")}
    used |= {r[0] for r in db.execute("SELECT DISTINCT sha FROM history_seen WHERE sha IS NOT NULL")}
    objects = store() / "objects"
    if objects.is_dir():
        for path in objects.glob("*/*"):
            try:
                recent = path.stat().st_mtime > now - DAY
            except OSError:
                continue
            # A copy written or reused in the last day may belong to a sync not yet committed.
            if path.name.split(".")[0] not in used and not recent:
                path.unlink(missing_ok=True)


def sync_detached(scope):
    """Start the first full copy of a folder in its own process, right after file-history is
    turned on, so the person's next message does not wait for it."""
    import subprocess
    import sys
    flags = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} \
        if os.name == "nt" else {"start_new_session": True}
    app = Path(__file__).resolve().with_name("app.py")
    subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(app), "history", "sync", "--project", str(scope)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
