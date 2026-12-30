"""Optional learning scope for linked checkouts. Never resolve file operations through this module."""
import os
from pathlib import Path
from typing import NamedTuple

import learning

SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_shares(
 project TEXT, pilot TEXT, device INTEGER, inode INTEGER, PRIMARY KEY(project,pilot));
CREATE TABLE IF NOT EXISTS learning_exclusions(
 project TEXT, pilot TEXT, checkout TEXT, PRIMARY KEY(project,pilot,checkout));
CREATE TRIGGER IF NOT EXISTS forget_exclusions AFTER DELETE ON learning_shares BEGIN
 DELETE FROM learning_exclusions WHERE project=OLD.project AND pilot=OLD.pilot;
END;
CREATE TRIGGER IF NOT EXISTS forget_label_share AFTER DELETE ON pilot_projects BEGIN
 DELETE FROM learning_shares WHERE project=OLD.project AND pilot='improve';
END;
CREATE TRIGGER IF NOT EXISTS forget_task_share AFTER DELETE ON learning_projects BEGIN
 DELETE FROM learning_shares WHERE project=OLD.project AND pilot='learn';
END;
"""
# Audit, native execution, revisions and settings continue to address the physical checkout.
TASK_ACTIONS = {"start", "stop", "inspect", "weekly", "scores", "import", "reference", "design",
                "replay", "preview", "approve", "apply", "remove", "keep", "rollback", "validate"}
MAX_POINTER = 8192


class Scopes(NamedTuple):
    labels: str
    tasks: str


def pointer(path, prefix=""):
    """Git metadata can be absolute or relative to the file that contains the path."""
    value = learning.read_text(path, MAX_POINTER).rstrip("\r\n")
    if not value.startswith(prefix) or not value[len(prefix):] or "\n" in value:
        raise ValueError("Invalid Git worktree pointer")
    return Path(os.path.abspath(path.parent / value[len(prefix):]))


def identity(dotgit):
    if dotgit.is_symlink() or not dotgit.is_dir() or not (dotgit / "HEAD").is_file():
        raise ValueError("Use the primary checkout of a non-bare Git repository")
    info = dotgit.stat()
    return info.st_dev, info.st_ino


def primary(root):
    """Group linked checkouts only after verifying both Git pointers, without invoking Git."""
    marker = Path(root) / ".git"
    try:
        if not marker.is_file() or marker.is_symlink():
            return root
        admin = pointer(marker, "gitdir: ")
        common = admin.parent.parent
        if admin.parent.name != "worktrees" or common.name != ".git":
            return root
        owner = str(common.parent)
        if admin.resolve(strict=True) != admin or pointer(admin / "commondir") != common:
            return root
        if pointer(admin / "gitdir") != marker:
            return root
        identity(common)
    except (ValueError, OSError, RuntimeError):
        return root
    return owner


def resolve(db, root):
    """Require Git's reciprocal registration. Separate clones, submodules and stale links stay local."""
    local = Scopes(root, root)
    owner = primary(root)
    if owner == root:
        return local
    try:
        key = identity(Path(owner) / ".git")
        shares = dict((r[0], (r[1], r[2])) for r in db.execute(
            """SELECT pilot,device,inode FROM learning_shares WHERE project=? AND pilot NOT IN
               (SELECT pilot FROM learning_exclusions WHERE project=? AND checkout=?)""", (owner, owner, root)))
    except (ValueError, OSError):
        return local
    # An earlier checkout-specific enrollment always wins. Do not silently pool its history.
    labels = shares.get("improve") == key and not db.execute(
        "SELECT 1 FROM pilot_projects WHERE project=?", (root,)).fetchone()
    tasks = shares.get("learn") == key and not learning.config(db, root)
    return Scopes(owner if labels else root, owner if tasks else root)


def command(db, root, args, run):
    """Resolve only pilot data. Consent is independent per pilot and defaults to one checkout."""
    share = getattr(args, "worktrees", False)
    if share and (args.operation != "start" or not args.consent):
        raise ValueError("Use --worktrees only with start and --consent in the primary checkout")
    if args.action == "learn" and args.operation not in TASK_ACTIONS:
        return run(root)
    if args.operation in ("start", "stop") and not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    scopes = resolve(db, root)
    owner = scopes.labels if args.action == "improve" else scopes.tasks
    if root != owner and args.operation in ("start", "stop"):
        raise ValueError(f"Change the shared enrollment in its primary checkout: {owner}")
    key = identity(Path(root) / ".git") if share else None
    result = run(owner)
    if args.operation == "stop":
        # Stopping a local override must not silently enable a wider capture policy.
        inherited = resolve(db, root)
        parent = inherited.labels if args.action == "improve" else inherited.tasks
        if parent != root:
            db.execute("INSERT OR IGNORE INTO learning_exclusions VALUES(?,?,?)", (parent, args.action, root))
    if share:
        db.execute("""INSERT INTO learning_shares VALUES(?,?,?,?) ON CONFLICT(project,pilot)
                   DO UPDATE SET device=excluded.device,inode=excluded.inode""", (root, args.action, *key))
    if args.operation in ("start", "inspect") and db.execute(
            "SELECT 1 FROM learning_shares WHERE project=? AND pilot=?", (owner, args.action)).fetchone():
        result["worktrees"] = dict(primary=owner, checkout=root)
    return result
