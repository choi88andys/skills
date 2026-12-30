"""Local offer decisions. Keep the list a person answered separate from live recommendations."""
import json
import re
from pathlib import Path

import worktrees
from runner import DAY

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_groups(owner TEXT, piece TEXT, project TEXT, device TEXT, inode TEXT,
    PRIMARY KEY(owner,piece));
CREATE TABLE IF NOT EXISTS catalog_future(piece TEXT PRIMARY KEY, since REAL);
CREATE TABLE IF NOT EXISTS catalog_menu(project TEXT, piece TEXT, session TEXT, offered REAL,
    options TEXT, PRIMARY KEY(project,piece));
CREATE TRIGGER IF NOT EXISTS clear_menu AFTER UPDATE OF session ON catalog_offers
    WHEN NEW.session IS NULL BEGIN
    DELETE FROM catalog_menu WHERE project=OLD.project AND piece=OLD.piece;
END;
"""
# A list of projects never grants access to copy files, write instructions or settings,
# run a command, or change permission handling.
# Explicit list so a new feature defaults to local consent.
ADVICE = {
    "commit-review", "investigation", "plain-words", "restate-goal", "samples-first", "brief-first",
    "fresh-start", "change-receipt", "cite-law", "scan-totals", "whole-file", "color-meaning",
    "money-rounding", "reader-first", "fill-gaps", "fresh-eyes", "answer-first", "reply-language",
    "instruction-change", "compaction-checkpoint", "unbacked-claims", "send-guard", "spreadsheet-check",
    "excel-open", "dangerous-command", "secret-before-push", "main-checkout", "subagent-questions",
    "subagent-readonly", "keep-originals",
}
MAX_OTHERS = 5
RECENT = 30 * DAY


def shareable(entry):
    return entry.id in ADVICE and not entry.everywhere


def repository(scope):
    """The local checkout group and the identity of the directory shown at offer time."""
    path = Path(scope)
    try:
        marker = path / ".git"
        if not path.is_absolute() or marker.is_symlink() or not marker.exists():
            return None
        if path.resolve(strict=True) != path:
            return None
        owner = worktrees.primary(scope)
        if owner == scope and not marker.is_dir():
            return None
        info = (Path(owner) / ".git").stat()
        return [owner, str(info.st_dev), str(info.st_ino)]
    except (ValueError, OSError, RuntimeError):
        return None


def recent(db, entry, now):
    """Only folders with local evidence, in most recently observed order."""
    signals = (entry.detector, *entry.also)
    marks = ",".join("?" for _ in signals)
    return db.execute(f"""SELECT project FROM catalog_evidence WHERE signal IN ({marks}) AND last>=?
        GROUP BY project ORDER BY MAX(last) DESC, project LIMIT 100""", (*signals, now - RECENT)).fetchall()


def remember(db, scope, entry, session, now, projects, agent):
    db.execute("INSERT OR REPLACE INTO catalog_menu VALUES(?,?,?,?,?)",
               (scope, entry.id, session, now, json.dumps([agent, projects])))


def menu(db, scope, row, session):
    saved = db.execute("""SELECT options FROM catalog_menu
        WHERE project=? AND piece=? AND session=? AND offered=?""",
                       (scope, row["piece"], session, row["offered"])).fetchone()
    return json.loads(saved[0]) if saved else (None, [])


def selection(prompt, size):
    """Match only complete scope decisions. A bare yes is deliberately handled separately."""
    if not size:
        return None
    text = prompt.strip().lower().rstrip(".!").strip()
    if text in ("this repo only", "here only", "이 저장소만", "여기만", "이 레포만"):
        return [0], False
    if text in ("auto apply", "자동 적용", "앞으로 자동 적용"):
        return list(range(size)), True
    if size > 1 and text in ("recommended", "추천 전체", "추천 레포에 켜기"):
        return list(range(size)), False
    match = re.fullmatch(r"(?:select|선택)\s+([1-9](?:\s*,\s*[1-9])*)", text)
    if match:
        numbers = sorted({int(n) - 1 for n in match[1].split(",")})
        if numbers[-1] < size:
            return numbers, False
    return None


def clear_pending(db, piece):
    db.execute("UPDATE catalog_offers SET session=NULL WHERE piece=? AND session IS NOT NULL", (piece,))
    db.execute("DELETE FROM catalog_future WHERE piece=?", (piece,))


def project_label(scope):
    """Render only a single safe folder label, never an arbitrary path in model context."""
    return re.sub(r"[^\w. -]", "_", Path(scope).name)[:56]


def inherited(db, scope):
    """Share the decision for a verified checkout group. Explicit local choices win."""
    if not db.execute("SELECT 1 FROM catalog_groups LIMIT 1").fetchone():
        return {}
    root = repository(scope)
    if not root:
        return {}
    return dict(db.execute("""SELECT g.piece,g.project FROM catalog_groups g JOIN catalog_choices c
        ON c.project=g.project AND c.piece=g.piece LEFT JOIN trials t ON t.piece=c.trial
        WHERE g.owner=? AND g.device=? AND g.inode=?
        AND (c.trial IS NULL OR t.choice='keep' OR (t.choice IS NULL AND t.state='running'))
        AND c.enabled=1 AND NOT EXISTS (SELECT 1 FROM catalog_choices WHERE project=? AND piece=g.piece)""",
                           (*root, scope)))


def register(db, scope, piece, root):
    db.execute("INSERT OR REPLACE INTO catalog_groups VALUES(?,?,?,?,?)", (root[0], piece, scope, *root[1:]))


def shared_answers(db):
    """Include decisions made before 0.22, without copying any activation into a second project."""
    return {r[0] for r in db.execute("""SELECT piece FROM catalog_choices
        UNION SELECT piece FROM catalog_offers WHERE session IS NOT NULL
        UNION SELECT piece FROM catalog_future""")}


def fresh(db, scope, entry, now):
    return any(db.execute("SELECT 1 FROM catalog_evidence WHERE project=? AND signal=? AND last>=?",
                          (scope, signal, now - RECENT)).fetchone()
               for signal in (entry.detector, *entry.also))
