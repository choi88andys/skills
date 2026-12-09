"""Stable hook entry point copied next to the private trial database at enrollment."""
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

CONTROL_FRACTION = 5
DAY = 86400
DURATION = 28 * DAY
DATABASE = "trials.sqlite3"


def held_out(db, piece, session, now, command):
    """Assign once per session. Missing, expired and withdrawn enrollments run normally."""
    if not isinstance(session, str) or not session:
        return False
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT started, state, choice FROM trials WHERE piece=? AND command=?", (piece, command)).fetchone()
    if not row:
        return False
    started, state, choice = row
    if choice:
        return choice == "remove"
    if state in ("worse", "no effect"):
        return True
    if state != "running" or now >= started + DURATION:
        return False
    # A headless run (claude -p, the SDK) has no person whose next reply could show an effect, so
    # it runs the hook as usual and joins no group. Claude Code tells hooks with this variable.
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return False
    db.execute("INSERT OR IGNORE INTO samples(piece, session, arm, first_seen) VALUES(?,?,?,?)",
               (piece, session, int(secrets.randbelow(CONTROL_FRACTION) != 0), now))
    arm, = db.execute("SELECT arm FROM samples WHERE piece=? AND session=?", (piece, session)).fetchone()
    return arm == 0


def main():
    piece, shell, command = sys.argv[1:]
    # The original command receives identical bytes, working directory, environment and exit channel.
    with tempfile.TemporaryFile() as saved:
        raw = sys.stdin.buffer.read()
        saved.write(raw)
        saved.seek(0)
        os.dup2(saved.fileno(), 0)
        try:
            session = json.loads(raw).get("session_id")
            path = Path(__file__).resolve().with_name(DATABASE)
            with sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1) as db:
                skip = held_out(db, piece, session, time.time(), command)
        except (ValueError, AttributeError, sqlite3.Error, OSError):
            skip = False
        if not skip:
            os.execlp(shell, shell, "-c", command)


if __name__ == "__main__":
    main()
