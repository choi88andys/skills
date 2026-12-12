"""file-history: earlier versions of the files in a folder that has no version control.

Claude Code's rewind restores only what its own edit tools changed ("A file that only Bash
commands changed isn't tracked"), and Codex has no undo, so a spreadsheet that a script
rewrote or deleted cannot be brought back. Before each prompt this module copies every file in
the folder that changed since its last copy; before an edit tool writes a file it copies that
file. A restore first saves the current content, so a restore can be undone too. The copies
stay on this computer, in the plugin's private folder, for 30 days."""
import hashlib
import os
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
CREATE INDEX IF NOT EXISTS history_by_path ON history_versions(project, path, id);
CREATE TABLE IF NOT EXISTS history_marks (project TEXT, instant REAL, PRIMARY KEY(project, instant));
CREATE TABLE IF NOT EXISTS history_modes (project TEXT PRIMARY KEY, mode TEXT NOT NULL);
"""
MAX_FILE = 50 * 1024 * 1024
# Windows file attributes OFFLINE, RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS, and macOS SF_DATALESS:
# a file whose content lives in the cloud (OneDrive Files On-Demand, iCloud Drive). Reading it
# downloads it, so a first copy of a synced Desktop would download every such file.
CLOUD_ATTRIBUTES = 0x1000 | 0x40000 | 0x400000
DATALESS = 0x40000000
MAX_FILES = 20000
SCAN_SECONDS = 3.0
KEEP = 30 * DAY
PROJECT_BUDGET = 2 * 1024 ** 3
# Folders that hold installed or generated files, and system folders of the home directory.
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "build", "dist", "Library", "AppData",
             "$RECYCLE.BIN", "System Volume Information"}
SKIP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}


class Unavailable(ValueError):
    """A restore that cannot run; the message says what the person can do."""


def store():
    return environment.data_dir() / "history"


def _blob(sha):
    return store() / "objects" / sha[:2] / sha


def _put(data):
    sha = hashlib.sha256(data).hexdigest()
    target = _blob(sha)
    for existing in (target, target.with_suffix(".z")):
        if existing.exists():
            os.utime(existing)   # reused: prune's grace period counts from now
            return sha
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    packed = zlib.compress(data, 1)
    # An office file is already a zip; only text-like content is worth keeping compressed.
    path, content = (target.with_suffix(".z"), packed) if len(packed) < 0.9 * len(data) else (target, data)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_bytes(content)
    os.replace(temp, path)
    return sha


def content(sha):
    target = _blob(sha)
    if target.with_suffix(".z").exists():
        return zlib.decompress(target.with_suffix(".z").read_bytes())
    return target.read_bytes()


def cloud_only(stat):
    return bool(getattr(stat, "st_file_attributes", 0) & CLOUD_ATTRIBUTES or getattr(stat, "st_flags", 0) & DATALESS)


def _skipped(scope):
    """Folders too broad or too private to copy whole: the home folder and a drive root."""
    root = Path(scope)
    return root == Path.home().resolve() or root.parent == root


def _walk(scope, deadline):
    """[(relative path, absolute path, stat or None)] for the folder's files, None meaning a file
    too large to keep but still present; the whole result is None when over the scan budget."""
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


def before_turn(db, scope, relative):
    """The content a file had when the current prompt arrived, if it was kept; else None."""
    mark = db.execute("SELECT max(instant) FROM history_marks WHERE project=?", (scope,)).fetchone()[0]
    if mark is None:
        return None
    row = db.execute("""SELECT sha FROM history_versions WHERE project=? AND path=? AND instant<=?
                        ORDER BY id DESC LIMIT 1""", (scope, relative, mark)).fetchone()
    if not row or not row[0]:
        return None
    try:
        return content(row[0])
    except (OSError, zlib.error):
        return None


def mode(db, scope):
    row = db.execute("SELECT mode FROM history_modes WHERE project=?", (scope,)).fetchone()
    return row[0] if row else ("targets" if _skipped(scope) else "folder")


def _latest(db, scope, path):
    return db.execute("SELECT sha FROM history_versions WHERE project=? AND path=? ORDER BY id DESC LIMIT 1",
                      (scope, path)).fetchone()


def _record(db, scope, path, sha, size, reason, now):
    last = _latest(db, scope, path)
    if last is not None and last[0] == sha:
        return False
    if last is None and sha is None:
        return False
    db.execute("INSERT INTO history_versions(project,path,sha,size,instant,reason) VALUES(?,?,?,?,?,?)",
               (scope, path, sha, size, now, reason))
    return True


def sync(db, scope, reason="prompt", mark=True):
    """Copy the files of `scope` that changed since their last copy and note those that are gone.
    Returns the number of new versions, or None when the folder is too large to copy whole; it
    then keeps only the files an edit tool is about to change. The caller's open transaction is
    committed first and progress is committed every few seconds: a first copy of a large folder
    takes a while and must neither hold the database locked nor be lost to a hook timeout."""
    if db.in_transaction:
        db.commit()
    now = time.time()
    if mark:
        db.execute("INSERT OR IGNORE INTO history_marks VALUES(?,?)", (scope, now))
        db.commit()
    if mode(db, scope) == "targets":
        return None
    seen = {r[0]: tuple(r[1:]) for r in db.execute(
        "SELECT path, mtime, size, sha FROM history_seen WHERE project=?", (scope,))}
    files = _walk(scope, time.monotonic() + SCAN_SECONDS)
    if files is None:
        db.execute("INSERT OR REPLACE INTO history_modes VALUES(?, 'targets')", (scope,))
        db.commit()
        return None
    saved, flushed = 0, time.monotonic()
    for relative, absolute, stat in files:
        known = seen.pop(relative, None)
        if stat is None or (known and known[0] == stat.st_mtime_ns and known[1] == stat.st_size and known[2]):
            continue
        try:
            data = absolute.read_bytes()
        except OSError:
            continue   # open in another program, or gone since the scan; the next prompt retries
        sha = _put(data)
        db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?,?,?,?)",
                   (scope, relative, stat.st_mtime_ns, len(data), sha))
        saved += _record(db, scope, relative, sha, len(data), reason, now)
        if time.monotonic() - flushed > 2:
            db.commit()
            flushed = time.monotonic()
    for relative in seen:   # kept before, missing now: deleted or moved
        db.execute("DELETE FROM history_seen WHERE project=? AND path=?", (scope, relative))
        saved += _record(db, scope, relative, None, 0, "deleted", now)
    db.commit()
    return saved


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


def keep_target(db, scope, target):
    """Copy one file an edit tool is about to change, unless its content is already kept."""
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
        return False
    try:
        data = path.read_bytes()
    except OSError:
        return False
    sha = _put(data)
    db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?,?,?,?)", (scope, relative, stat.st_mtime_ns, len(data), sha))
    return _record(db, scope, relative, sha, len(data), "edit", time.time())


def _when(instant):
    return datetime.fromtimestamp(instant).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def versions(db, scope, path=None, limit=30):
    query = "SELECT id, path, sha, size, instant, reason FROM history_versions WHERE project=?"
    args = [scope]
    if path:
        query += " AND path=?"
        args.append(_relative(scope, path))
    rows = db.execute(query + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
    return [{"version": r[0], "file": r[1], "time": _when(r[4]), "size": r[3],
             "deleted": r[2] is None, "kept": r[5]} for r in rows]


def _relative(scope, path):
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate.resolve().relative_to(Path(scope)).as_posix()
    return candidate.as_posix()


def _write(scope, relative, data):
    target = Path(scope) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.harness-trials-restore")
    try:
        temp.write_bytes(data)
        os.replace(temp, target)
    except PermissionError:
        temp.unlink(missing_ok=True)
        raise Unavailable(f"{relative} is open in another program. Close it there, then restore again.") from None


def restore(db, scope, version):
    """Put one kept version back, after keeping the file's current content."""
    row = db.execute("SELECT path, sha FROM history_versions WHERE project=? AND id=?", (scope, version)).fetchone()
    if not row:
        raise Unavailable("No kept version has that number in this folder. List the versions first.")
    if row[1] is None:
        raise Unavailable("That entry records a deletion. Restore the version before it.")
    sync(db, scope, reason="before restore", mark=False)
    if mode(db, scope) == "targets":
        keep_target(db, scope, Path(scope) / row[0])
    _write(scope, row[0], content(row[1]))
    sync(db, scope, reason="restored", mark=False)
    return {"restored": row[0], "version": version}


def undo(db, scope, steps=1):
    """Put every file back as it was before the last `steps` prompts were handled. A file created
    since then is left in place and listed, so an undo deletes nothing."""
    marks = [r[0] for r in db.execute("SELECT instant FROM history_marks WHERE project=? ORDER BY instant DESC LIMIT ?",
                                      (scope, steps + 1))]
    if len(marks) < steps + 1:
        raise Unavailable("There is no earlier point kept for this folder yet.")
    boundary = marks[steps]
    restored, created = [], []
    if mode(db, scope) == "targets":
        # Only edit-tool targets were kept: the first copy after the boundary is the content
        # each file had before its first edit since then.
        first = {}
        for path, sha in db.execute("""SELECT path, sha FROM history_versions WHERE project=? AND instant>?
                                       AND reason='edit' ORDER BY id""", (scope, boundary)).fetchall():
            first.setdefault(path, sha)
        for path, sha in first.items():
            keep_target(db, scope, Path(scope) / path)
            _write(scope, path, content(sha))
            restored.append(path)
        db.commit()
        return {"restored": sorted(restored), "created_since_and_left": [], "as_of": _when(boundary)}
    sync(db, scope, reason="before undo", mark=False)
    for (path,) in db.execute("SELECT DISTINCT path FROM history_versions WHERE project=?", (scope,)).fetchall():
        then = db.execute("""SELECT sha FROM history_versions WHERE project=? AND path=? AND instant<=?
                             ORDER BY id DESC LIMIT 1""", (scope, path, boundary)).fetchone()
        now = _latest(db, scope, path)
        if now is None or (then is not None and then[0] == now[0]):
            continue
        if then is None or then[0] is None:
            if now[0] is not None:
                created.append(path)
            continue
        _write(scope, path, content(then[0]))
        restored.append(path)
    sync(db, scope, reason="undone", mark=False)
    return {"restored": sorted(restored), "created_since_and_left": sorted(created), "as_of": _when(boundary)}


def prune(db, now=None):
    """Drop versions older than 30 days, except each file's latest, keep each folder under its
    budget by dropping its oldest versions, then delete copies nothing refers to that were not
    written or reused in the last day."""
    now = now or time.time()
    db.execute("""DELETE FROM history_versions WHERE instant < ? AND id NOT IN (
                  SELECT max(id) FROM history_versions GROUP BY project, path)""", (now - KEEP,))
    db.execute("DELETE FROM history_marks WHERE instant < ?", (now - KEEP,))
    for (scope,) in db.execute("SELECT DISTINCT project FROM history_versions").fetchall():
        rows = db.execute("""SELECT id, sha, size FROM history_versions WHERE project=? AND sha IS NOT NULL
                             ORDER BY id DESC""", (scope,)).fetchall()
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
