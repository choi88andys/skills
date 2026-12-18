"""Project execution preferences are never grants to operate on a file."""
import json
import os
import secrets
import shutil
import time

import harness_audit
import learning
from runner import DAY

MODES = ("sandbox", "manual", "automatic")
OPERATIONS = ("capabilities", "policy", "revoke")
DEFAULT = 0  # SQLite revision IDs start at one.
SCHEMA = """
CREATE TABLE IF NOT EXISTS execution_policy(
 project TEXT, revision INTEGER, mode TEXT NOT NULL, generation TEXT NOT NULL,
 PRIMARY KEY(project,revision));
"""
TOOLS = {
    "agent_shell": ("bash", "shell_command", "exec_command", "powershell"),
    "agent_edit": ("edit", "write", "apply_patch"),
    "browser": ("mcp__playwright__", "mcp__chrome", "browser_"),
    "connector": ("mcp__",),
}
BINARIES = ("git", "python3", "swift", "docker", "xcrun", "emulator", "adb", "claude", "codex")


def capabilities(db, scope, include_user, exposed=()):
    """Report bounded evidence only. A binary or past tool call cannot prove current access."""
    report, _ = harness_audit.scan(scope, include_user)
    facts = {}

    def record(key, available, evidence):
        state = "unknown" if available is None else "available" if available else "unavailable"
        facts[key] = dict(state=state, evidence=evidence)

    for name in BINARIES:
        record(name, bool(shutil.which(name)), "executable on PATH")
    incomplete = report["skipped"] or report["truncated"]
    for kind in ("skill", "hook"):
        count = sum(i["kind"] == kind for i in report["items"])
        record(kind, True if count else None if incomplete else False, f"{count} visible inventory entries")
    # Do not query a device, browser or connected account just to test access.
    seen = set()
    for row in db.execute("SELECT tools FROM learning_cases WHERE project=? AND created>=?",
                          (scope, time.time() - DAY)):
        seen.update(tool.lower() for tool, failed in json.loads(row[0]) if not failed)
    for key, prefixes in TOOLS.items():
        used = any(t.startswith(prefixes) if key in ("browser", "connector") else t in prefixes for t in seen)
        if key in exposed:
            record(key, True, "reported in active tool list, permission untested")
            continue
        record(key, None, "success in past day, current access unknown" if used else "no recent success observed")
    for key, binary in (("ios_simulator", "xcrun"), ("android_emulator", "emulator")):
        record(key, None, f"see {binary} availability, no devices queried")
    record("csv_adapter", os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX no-follow support")
    return dict(capabilities=facts, include_user=include_user, incomplete=bool(incomplete),
                policy=policy(db, scope))


def policy(db, scope, revision=None):
    """A generation change invalidates outstanding plans even after switching modes back."""
    if revision is not None and (revision <= 0 or not db.execute(
            """SELECT 1 FROM pilot_versions WHERE project=? AND id=? AND state='active'
               AND task GLOB 'learned-*'""", (scope, revision)).fetchone()):
        raise ValueError("Select an active learned revision in this project")
    rows = {r["revision"]: r for r in db.execute(
        "SELECT * FROM execution_policy WHERE project=? AND revision IN (?,?)", (scope, DEFAULT, revision))}
    default = rows[DEFAULT]["mode"] if DEFAULT in rows else MODES[0]
    override = rows[revision]["mode"] if revision in rows else None
    if override == "inherit":
        override = None
    return dict(default=default, override=override, mode=override or default, revision=revision,
                generation=learning.digest([rows[k]["generation"] if k in rows else None for k in (DEFAULT, revision)]))


def execute(db, scope, args):
    """Changing a preference needs consent. Project revocation resets all overrides."""
    if args.operation == "capabilities":
        return capabilities(db, scope, args.include_user, getattr(args, "exposed", ()))
    revision = args.revision
    if args.operation == "policy" and args.mode is None:
        return policy(db, scope, revision)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if not args.consent or not learning.config(db, scope):
        raise ValueError("Execution settings require project enrollment and consent")
    policy(db, scope, revision)
    mode = args.mode
    if args.operation == "revoke":
        if revision is None:
            db.execute("DELETE FROM execution_policy WHERE project=?", (scope,))
        mode = MODES[0]
    # Keep a generation for "inherit" so removing an override cannot resurrect a grant.
    if mode not in MODES and not (mode == "inherit" and revision is not None):
        raise ValueError("Choose a project mode or inherit on one revision")
    db.execute("INSERT OR REPLACE INTO execution_policy VALUES(?,?,?,?)",
               (scope, revision or DEFAULT, mode, secrets.token_hex(16)))
    return policy(db, scope, revision)
