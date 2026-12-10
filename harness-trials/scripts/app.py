"""Claude and Codex hook handlers and the local interface used by the review skill."""
import argparse
import fcntl
import json
import os
import re
import shlex
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import catalog
import environment
from metrics import METRICS, diagnose, instant
from trials import (
    ADVISORY_EVENTS,
    PROTECTED_NAME,
    RUNNER,
    adopt,
    collect_outcomes,
    daily,
    data_dir,
    database,
    drop_headless,
    enroll,
    install_runner,
    export_shared,
    inventory,
    notice,
    pooled_arms,
    record_end,
    restore,
    safety_counts,
)

CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
PIECE = re.compile(r"[a-z][a-z0-9-]{0,63}")


def piece_id(value):
    if not PIECE.fullmatch(value):
        raise argparse.ArgumentTypeError("Use a short lowercase name with optional digits and hyphens")
    return value


def report(db, projects, ledger, start, end, exclusions=(), *, recent_only=False):
    if start >= end:
        raise ValueError("The end of the window must follow its start")
    data = diagnose(projects, ledger, start, end, exclusions, recent_only=recent_only,
                    codex_sessions=environment.agents().get("codex"))
    if data["permission_prompts"] is None:
        since, = db.execute("SELECT value FROM metadata WHERE key='observing_since'").fetchone()
        if start >= since:
            data["permission_prompts"], = db.execute(
                "SELECT count(*) FROM prompts WHERE instant>=? AND instant<?", (start, end)).fetchone()
    return data


def background(db):
    # A simultaneous session should never duplicate a corpus scan or wait for one to finish.
    with (data_dir() / "daily.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        drop_headless(db, CLAUDE / "projects")
        collect_outcomes(db)
        daily(db, time.time())
        db.commit()
        export_shared(db)
        today = date.today()
        day = today - timedelta(days=1)
        # A machine with either agent's sessions gets its daily snapshot; a Codex-only machine has no
        # Claude transcript folder at all.
        if not environment.agents():
            return
        if not db.execute("SELECT 1 FROM snapshots WHERE day=?", (str(day),)).fetchone():
            data = report(db, CLAUDE / "projects", CLAUDE / "permission-prompts.jsonl",
                          instant(str(day)), instant(str(today)), recent_only=True)
            db.execute("INSERT OR IGNORE INTO snapshots VALUES(?,?)", (str(day), json.dumps(data)))


def workflows_day(db, scope):
    row = db.execute("SELECT value FROM metadata WHERE key=?", ("catalog-day:" + scope,)).fetchone()
    return row[0] if row else None


def proposal(db, session):
    # Only suggest a named hint with a mechanical outcome. Unrecognized commands
    # stay available for explicit inspection through inventory.
    candidates = (
        (r"(?:turn-clock|clock-hint)", "clock_reads", "clock lookups"),
        (r"[a-z0-9-]*(?:clarity|concise|explanation|answer-shape)[a-z0-9-]*", "reasks", "re-asks"),
        (r"[a-z0-9-]*(?:handoff-hint|next-step-hint|default-hint)[a-z0-9-]*", "handbacks", "hand-backs"),
    )
    path = CLAUDE / "settings.json"
    if not path.is_file():
        return
    for event, hook in inventory(json.loads(path.read_text())):
        command = hook["command"]
        if (event not in ADVISORY_EVENTS or PROTECTED_NAME.search(command) or hook.get("async")
                or hook.get("asyncRewake") or hook.get("once") or hook.get("shell", "bash") != "bash"):
            continue
        try:
            words = shlex.split(command)
        except ValueError:
            continue
        if len(words) == 2 and words[0] in ("bash", "sh", "python3"):
            words = words[1:]
        if len(words) != 1:
            continue
        name = Path(words[0]).stem
        match = next(((metric, label) for pattern, metric, label in candidates if re.fullmatch(pattern, name)), None)
        if not match or not PIECE.fullmatch(name):
            continue
        if db.execute("SELECT 1 FROM trials WHERE command=? OR piece=?", (command, name)).fetchone():
            continue
        if db.execute("SELECT 1 FROM safety WHERE command=? OR piece=?", (command, name)).fetchone():
            continue
        metric, label = match
        inserted = db.execute("INSERT OR IGNORE INTO proposals VALUES(?,?,?,?,?,?)",
                              (command, str(path), event, name, metric, session)).rowcount
        if inserted:
            return {"systemMessage": f"Test {name} in your Claude settings in 4 of 5 sessions and retire it "
                    f"if {label} do not improve within four weeks? Reply yes or no."}


def proposal_reply(db, event):
    # The session-start notice is human-only. Bind a bare answer to the very next
    # prompt in that session so a later "yes" to another question cannot enroll a hook.
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT piece FROM proposals WHERE offered_to=? AND settings IS NOT NULL",
                     (event.get("session_id"),)).fetchone()
    if not row:
        return
    db.execute("UPDATE proposals SET offered_to=NULL WHERE offered_to=?", (event.get("session_id"),))
    reply = (event.get("prompt") or "").strip().casefold()
    if reply in ("no", "아니", "아니요"):
        db.execute("UPDATE proposals SET settings=NULL WHERE piece=?", (row["piece"],))
    if reply in ("yes", "네", "예", "응"):
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
                "The user accepted the pending " + row["piece"] + " hook trial just displayed to them. "
                "Use the harness-trials:review skill to verify the advisory command and apply that proposal."}}


CODEX_ASK = ("This protection would ask you here, and a Codex hook cannot ask, so the call is held. "
             "Decide it yourself, then run it outside this session or change the project choice "
             "with the harness-trials review skill. The protection said: ")


def patch_files(event):
    """The files one Codex apply_patch touches, as Claude-shaped Write events (absolute paths)."""
    text = (event.get("tool_input") or {}).get("command") or (event.get("tool_input") or {}).get("input") or ""
    files = re.findall(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$", text, re.MULTILINE)
    cwd = Path(event.get("cwd") or Path.cwd())
    for added, moved in files:
        name = (added or moved).strip()
        yield dict(event, tool_name="Write", tool_input={"file_path": str(cwd / name)})


def codex_catalog(db, event):
    """catalog.dispatch for a Codex hook. Codex sends Claude-shaped payloads, except that a file
    edit is one apply_patch, judged here per file. What Codex cannot honor is changed: an ask lets
    the call run in Codex, so it becomes a denial; a systemMessage has no owner channel there and
    is dropped. test-outcomes needs a command's exit code, which a Codex PostToolUse does not
    carry, so it never runs for Codex; nor do the subagent pieces (catalog.CLAUDE_ONLY), since a
    Codex hook can neither read a subagent's task nor tell which subagent ran a command."""
    events = list(patch_files(event)) if event.get("tool_name") == "apply_patch" else [event]
    if event.get("tool_name") == "apply_patch" and not events and event.get("session_id"):
        # A patch whose files cannot be read cannot be judged; with a write protection on, hold it.
        scope = catalog.project(event.get("cwd") or Path.cwd())
        if db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND piece='protected-write' AND enabled=1",
                      (scope,)).fetchone():
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                    "permissionDecisionReason": "The patch names no file this plugin can read, so the branch "
                    "protection cannot judge it. Send the edit as a patch with file headers."}}
    hints = []
    for one in events:
        result = catalog.dispatch(db, one, skip=("test-outcomes", *catalog.CLAUDE_ONLY))
        if not result:
            continue
        out = result.get("hookSpecificOutput") or {}
        if out.get("permissionDecision") in ("deny", "ask"):
            reason = out.get("permissionDecisionReason") or ""
            if out["permissionDecision"] == "ask":
                reason = CODEX_ASK + reason
            return {"hookSpecificOutput": {"hookEventName": event.get("hook_event_name"),
                                           "permissionDecision": "deny", "permissionDecisionReason": reason}}
        if result.get("decision") == "block":
            return {"decision": "block", "reason": result.get("reason", "")}
        if out.get("additionalContext"):
            hints.append(out["additionalContext"])
    if hints:
        return {"hookSpecificOutput": {"hookEventName": event.get("hook_event_name"), "additionalContext": "\n".join(hints)}}


def current(db):
    trials = []
    for row in db.execute("SELECT * FROM trials ORDER BY started"):
        trials.append({key: row[key] for key in ("piece", "metric", "state", "choice", "goal")})
        samples = pooled_arms(db, row["piece"], row["command"])
        trials[-1]["arms"] = {key: dict(zip(("sessions", "with_event"), samples.get(arm, (0, 0))))
                              for arm, key in [(0, "off"), (1, "on")]}
        trials[-1]["assigned"], = db.execute("SELECT COUNT(*) FROM samples WHERE piece=?", (row["piece"],)).fetchone()
    safety = {r["piece"]: safety_counts(r) for r in db.execute("SELECT * FROM safety")}
    last = db.execute("SELECT day,report FROM snapshots ORDER BY day DESC LIMIT 1").fetchone()
    return {"trials": trials, "safety": safety,
            "last_daily": {"day": last["day"], **json.loads(last["report"])} if last else None}


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    hook = sub.add_parser("hook")
    hook.add_argument("event", choices=("start", "reply", "background", "end", "permission", "catalog"))
    hook.add_argument("--agent", choices=("claude", "codex"), default="claude")
    env = sub.add_parser("environment")
    env.add_argument("--project", type=Path)
    sub.add_parser("daily")
    sub.add_parser("status")
    sub.add_parser("pending")
    sub.add_parser("decline").add_argument("piece", type=piece_id)
    sub.add_parser("restore").add_argument("piece", type=piece_id)
    sub.add_parser("card")
    inv = sub.add_parser("inventory")
    inv.add_argument("--settings", type=Path, default=CLAUDE / "settings.json")
    diag = sub.add_parser("diagnose")
    diag.add_argument("--since", default=str(date.today() - timedelta(days=14)))
    diag.add_argument("--until", default=str(date.today() + timedelta(days=1)))
    diag.add_argument("--projects", type=Path, default=CLAUDE / "projects")
    diag.add_argument("--permission-ledger", type=Path, default=CLAUDE / "permission-prompts.jsonl")
    diag.add_argument("--exclude", nargs=2, action="append", default=[], metavar=("START", "END"))
    trial = sub.add_parser("enroll")
    trial.add_argument("piece", type=piece_id)
    trial.add_argument("--event", required=True, choices=ADVISORY_EVENTS)
    trial.add_argument("--command", required=True)
    trial.add_argument("--settings", type=Path, required=True)
    trial.add_argument("--metric", choices=METRICS, required=True)
    trial.add_argument("--goal", type=float)
    trial.add_argument("--consent-advisory", action="store_true")
    safe = sub.add_parser("observe-safety")
    safe.add_argument("piece", type=piece_id)
    safe.add_argument("--command", required=True)
    safe.add_argument("--ledger", required=True, type=Path)
    safe.add_argument("--rule", required=True)
    choice = sub.add_parser("choose")
    choice.add_argument("piece", type=piece_id)
    choice.add_argument("decision", choices=("keep", "remove"))
    catalog.command(sub)
    return p.parse_args()


def execute(args, db):
    if args.action == "hook":
        event = json.load(sys.stdin)
        if getattr(args, "agent", "claude") == "codex":
            # Codex runs measurement and the project's chosen pieces. Claude settings wrappers,
            # human-only offers and replies to them stay with Claude.
            if args.event == "catalog":
                return codex_catalog(db, event)
            if args.event == "background":
                # Claude runs this hook asynchronously; Codex would wait for it at session start,
                # so it runs detached and the session starts at once.
                import subprocess
                child = subprocess.Popen([sys.executable, "-B", __file__, "hook", "background"],
                                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True)
                child.stdin.write(json.dumps(event).encode())
                child.stdin.close()
            return None
        if args.event == "start":
            # The runner beside the database is what wrapped hooks execute; keep it the plugin's
            # current copy, or a fix to it waits for the next enrollment.
            if (data_dir() / RUNNER).is_file():
                install_runner()
            # A wrapper that reached this machine through a shared settings file starts here.
            adopt(db, CLAUDE / "settings.json")
            # A restart, resume or compaction invalidates every unanswered offer in this session.
            # Clear both sources even when a verdict or the weekly limit prevents a new offer.
            session = event.get("session_id")
            db.execute("UPDATE catalog_offers SET session=NULL WHERE session=?", (session,))
            db.execute("UPDATE proposals SET offered_to=NULL WHERE offered_to=?", (session,))
            db.commit()
            return (notice(db) or proposal(db, session) or
                    catalog.offer(db, catalog.project(event.get("cwd") or Path.cwd()), event.get("session_id")))
        if args.event == "reply":
            return proposal_reply(db, event) or catalog.answer(
                db, catalog.project(event.get("cwd") or Path.cwd()), event.get("session_id"), event.get("prompt") or "")
        if args.event == "catalog":
            return catalog.dispatch(db, event)
        if args.event == "background":
            background(db)
            scope = catalog.project(event.get("cwd") or Path.cwd())
            today = date.today().toordinal()
            if workflows_day(db, scope) != today:
                catalog.checks(db, scope)
                db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", ("catalog-day:" + scope, today))
        elif args.event == "end":
            record_end(db, event)
        elif args.event == "permission":
            db.execute("INSERT INTO prompts(instant) VALUES(?)", (time.time(),))
    elif args.action == "catalog":
        return catalog.execute(db, args)
    elif args.action == "environment":
        return environment.profile(args.project)
    elif args.action == "daily":
        background(db)
    elif args.action == "diagnose":
        return report(db, args.projects, args.permission_ledger, instant(args.since), instant(args.until),
                      [(instant(a), instant(b)) for a, b in args.exclude])
    elif args.action == "status":
        return current(db)
    elif args.action == "card":
        # A preview with fixed metric labels and aggregate counts. No command, path or user-entered name.
        return [{"metric": r["metric"], "on": r["arms"]["on"], "off": r["arms"]["off"]}
                for r in current(db)["trials"]] + [
                    {"metric": row["piece"], "blocks": row["blocks"], "reviewed": row["reviewed"],
                     "wrong": row["wrong"]} for row in db.execute("""SELECT piece,count(*) AS blocks,
                     count(wrong) AS reviewed,coalesce(sum(wrong),0) AS wrong FROM catalog_events
                     WHERE event='block' OR event LIKE 'block:%' GROUP BY piece""") if row["piece"] in catalog.ENTRIES]
    elif args.action == "inventory":
        return [{"event": event, "command": h["command"]} for event, h in inventory(json.loads(args.settings.read_text()))]
    elif args.action == "pending":
        return [dict(r) for r in db.execute("SELECT * FROM proposals WHERE settings IS NOT NULL AND command NOT IN (SELECT command FROM trials)")]
    elif args.action == "decline":
        db.execute("UPDATE proposals SET settings=NULL WHERE piece=?", (args.piece,))
    elif args.action == "restore":
        return restore(db, args.piece)
    elif args.action == "enroll":
        return enroll(db, args)
    elif args.action == "observe-safety":
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM trials WHERE (piece=? OR command=?) AND state!='restored'", (args.piece, args.command)).fetchone():
            raise ValueError("This command already has a trial. Restore the original hook before registering it as safety")
        db.execute("INSERT INTO safety VALUES(?,?,?,?)", (args.piece, args.command, str(args.ledger.resolve()), args.rule))
    elif args.action == "choose":
        changed = db.execute("UPDATE trials SET choice=? WHERE piece=? AND state!='restored'",
                             (args.decision, args.piece)).rowcount
        if not changed:
            raise ValueError("Unknown trial")


def main():
    args = cli()
    os.umask(0o077)
    try:
        with database() as db:
            result = execute(args, db)
        if result is not None:
            print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error) as exc:
        if args.action != "hook":
            sys.exit(str(exc))
        print("Harness Trials could not complete its local measurement: " + type(exc).__name__, file=sys.stderr)


if __name__ == "__main__":
    main()
