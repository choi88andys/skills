"""Claude and Codex hook handlers and the local interface used by the review skill."""
import argparse
import json
import os
import re
import shlex
import sqlite3
import sys
import time
from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path

import catalog
import adoption
import execution
import fixtures
import revisions
import native
import environment
import history
import learning
import locks
import personal
import texts
import worktrees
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
    with ExitStack() as stack:
        try:
            stack.enter_context(locks.exclusive(data_dir() / "daily.lock", wait=False))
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


def folder_day(db, scope):
    """Once a day per folder, in the background: the basic-rule checks, the first full copy for
    file-history (so the first prompt does not wait for it), its 30-day clean-up, and the search for
    long PDFs."""
    today = date.today().toordinal()
    if workflows_day(db, scope) == today:
        return
    catalog.checks(db, scope)
    db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", ("catalog-day:" + scope, today))
    db.commit()
    if db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND piece='file-history' AND enabled=1",
                  (scope,)).fetchone():
        history.sync(db, scope, reason="daily", mark=False)
        history.prune(db)
    found = history.walk(scope, 2.0) or []
    # pdf-tools: at most 20 PDFs a day, each read at its start and end only.
    catalog.note_long_pdfs(db, scope, [Path(scope) / rel for rel, _, _ in found if rel.lower().endswith(".pdf")][:20])


def workflows_day(db, scope):
    row = db.execute("SELECT value FROM metadata WHERE key=?", ("catalog-day:" + scope,)).fetchone()
    return row[0] if row else None


def proposal(db, session):
    # Only suggest a named hint with a mechanical outcome. Unrecognized commands
    # stay available for explicit inspection through inventory.
    candidates = (
        (r"(?:turn-clock|clock-hint)", "clock_reads"),
        (r"[a-z0-9-]*(?:clarity|concise|explanation|answer-shape)[a-z0-9-]*", "reasks"),
        (r"[a-z0-9-]*(?:handoff-hint|next-step-hint|default-hint)[a-z0-9-]*", "handbacks"),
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
        metric = next((metric for pattern, metric in candidates if re.fullmatch(pattern, name)), None)
        if not metric or not PIECE.fullmatch(name):
            continue
        if db.execute("SELECT 1 FROM trials WHERE command=? OR piece=?", (command, name)).fetchone():
            continue
        if db.execute("SELECT 1 FROM safety WHERE command=? OR piece=?", (command, name)).fetchone():
            continue
        inserted = db.execute("INSERT OR IGNORE INTO proposals VALUES(?,?,?,?,?,?)",
                              (command, str(path), event, name, metric, session)).rowcount
        if inserted:
            return {"systemMessage": proposal_text(name, event, metric, 0)}


PROPOSED_METRICS = {"clock_reads": "clock lookups", "reasks": "re-asks", "handbacks": "hand-backs"}


def proposal_text(name, event, metric, step):
    """A proposal to test one of the user's own hooks: what it rests on, and the three answers to it."""
    label = PROPOSED_METRICS.get(metric, metric)
    return (f"Test {name} in your Claude settings in 4 of 5 sessions and retire it if {label} do not improve "
            f"within four weeks?\nWhy: your settings run {name} at {event}, and nothing has measured whether "
            f"it lowers {label}.\nReply yes to start the test, later to be asked again in "
            f"{texts.WAITS['en'][step]}, or never to stop asking.")


def due_proposal(db, session):
    """A proposal put off with "later", a bare "no" or no answer, asked again once its wait has passed."""
    row = db.execute("""SELECT p.piece, p.event, p.metric, a.declines FROM proposals p JOIN catalog_asks a
        ON a.project='' AND a.piece=p.piece WHERE p.settings IS NOT NULL AND p.offered_to IS NULL
        AND a.never=0 AND a.until<=? AND p.command NOT IN (SELECT command FROM trials)
        ORDER BY a.until LIMIT 1""", (time.time(),)).fetchone()
    if not row:
        return None
    db.execute("UPDATE proposals SET offered_to=? WHERE piece=?", (session, row["piece"]))
    step = min(row["declines"], len(catalog.LATER) - 1)
    return {"systemMessage": proposal_text(row["piece"], row["event"], row["metric"], step)}


def proposal_reply(db, event):
    """The very next prompt in the session answers the proposal shown at its start, so a later "yes"
    to another question cannot enroll a hook. "never" drops it; "later", a bare "no" or a prompt about
    something else asks again after catalog.LATER's growing wait."""
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT piece FROM proposals WHERE offered_to=? AND settings IS NOT NULL",
                     (event.get("session_id"),)).fetchone()
    if not row:
        return
    db.execute("UPDATE proposals SET offered_to=NULL WHERE offered_to=?", (event.get("session_id"),))
    kind = texts.reply_kind(event.get("prompt") or "")
    if kind == "yes":
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
                "The user accepted the pending " + row["piece"] + " hook trial just displayed to them. "
                "Use the self-improving-harness:review skill to verify the advisory command and apply that proposal."}}
    if kind == "never":
        db.execute("UPDATE proposals SET settings=NULL WHERE piece=?", (row["piece"],))
        return {"systemMessage": f"{row['piece']} will not be proposed again."}
    step = catalog.put_off(db, "", row["piece"])
    if kind in ("later", "no"):
        return {"systemMessage": f"{row['piece']} will be proposed again in {texts.WAITS['en'][step]}."}


CODEX_ASK = ("This protection would ask you here, and a Codex hook cannot ask, so the call is held. "
             "Decide it yourself, then run it outside this session or change the project choice "
             "with the self-improving-harness review skill. The protection said: ")


def patch_files(event):
    """The files one Codex apply_patch touches, as Claude-shaped Write events (absolute paths)."""
    text = (event.get("tool_input") or {}).get("command") or (event.get("tool_input") or {}).get("input") or ""
    files = re.findall(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$", text, re.MULTILINE)
    cwd = Path(event.get("cwd") or Path.cwd())
    for added, moved in files:
        name = (added or moved).strip()
        yield dict(event, tool_name="Write", tool_input={"file_path": str(cwd / name)})


def answered(db, event):
    """A reply to the session's offer; turning file-history on starts the folder's first copy."""
    scope = catalog.scope_for(db, event.get("cwd") or Path.cwd())
    result = catalog.answer(db, scope, event.get("session_id"), event.get("prompt") or "")
    if result and "file-history" in result.get("hookSpecificOutput", {}).get("additionalContext", ""):
        db.commit()
        history.sync_detached(scope)
    return result


def first_copy(db, event):
    """file-history's first copy of a folder where autonomy, not the person, turned it on: in the
    background at the session start, as answered() starts it, so the first message never waits."""
    scope = catalog.scope_for(db, event.get("cwd") or Path.cwd())
    if catalog.first_copy_due(db, scope):
        db.commit()
        history.sync_detached(scope)


def codex_start(db, event):
    """A Codex session start: the background work runs detached, since Codex waits for its hooks,
    and the welcome or offer comes back as a systemMessage, which Codex shows as a warning line."""
    import subprocess
    flags = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} \
        if os.name == "nt" else {"start_new_session": True}
    child = subprocess.Popen([sys.executable, "-X", "utf8", "-B", __file__, "hook", "background"],
                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    child.stdin.write(json.dumps(event).encode())
    child.stdin.close()
    session = event.get("session_id")
    catalog.session_started(db, event)
    db.commit()
    first_copy(db, event)
    return notice(db) or catalog.offer(db, catalog.scope_for(db, event.get("cwd") or Path.cwd()), session, agent="codex")


def codex_catalog(db, event):
    """catalog.dispatch for a Codex hook. Codex sends Claude-shaped payloads, except that a file
    edit is one apply_patch, judged here per file. What Codex cannot honor is changed: an ask lets
    the call run in Codex, so it becomes a denial; a systemMessage from tool dispatch is dropped,
    while prompt-hook acknowledgments retain their message and context. test-outcomes needs a command's
    exit code, which a Codex PostToolUse does not carry, so it never runs for Codex; nor do the
    subagent pieces (catalog.CLAUDE_ONLY), since a
    Codex hook can neither read a subagent's task nor tell which subagent ran a command."""
    reply = None
    if event.get("hook_event_name") == "UserPromptSubmit":
        reply = answered(db, event)
        if reply and texts.reply_kind(event.get("prompt") or ""):
            return reply
    events = list(patch_files(event)) if event.get("tool_name") == "apply_patch" else [event]
    if event.get("tool_name") == "apply_patch" and not events and event.get("session_id"):
        # A patch whose files cannot be read cannot be judged; with a write protection on, hold it.
        scope = catalog.scope_for(db, event.get("cwd") or Path.cwd())
        if db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND piece='protected-write' AND enabled=1",
                      (scope,)).fetchone():
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                    "permissionDecisionReason": "The patch names no file this plugin can read, so the branch "
                    "protection cannot judge it. Send the edit as a patch with file headers."}}
    hints = []
    if reply:
        context = reply.get("hookSpecificOutput", {}).get("additionalContext")
        if context:
            hints.append(context)
    for one in events:
        result = catalog.dispatch(db, one, skip=catalog.CLAUDE_ONLY, agent="codex")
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
        return {**(reply or {}), "hookSpecificOutput": {"hookEventName": event.get("hook_event_name"),
                                                        "additionalContext": "\n".join(hints)}}
    return reply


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
    kept = sub.add_parser("history", help="Earlier versions that file-history kept in a folder")
    kept.add_argument("operation", choices=("list", "changes", "undo", "restore", "status", "sync"))
    kept.add_argument("version", nargs="?", type=int)
    kept.add_argument("--project", default=".")
    kept.add_argument("--file")
    kept.add_argument("--steps", type=int, default=1)
    kept.add_argument("--limit", type=int, default=30)
    env = sub.add_parser("environment")
    env.add_argument("--project", type=Path)
    sub.add_parser("daily")
    sub.add_parser("status")
    sub.add_parser("pending")
    sub.add_parser("decline").add_argument("piece", type=piece_id)
    sub.add_parser("restore").add_argument("piece", type=piece_id)
    sub.add_parser("card")
    pilot = sub.add_parser("improve", help="Inspect or opt into local project feedback analysis")
    pilot.add_argument("operation", choices=("inspect", "start", "stop", "preview", "activate", "remove",
                                             "keep", "rollback"))
    pilot.add_argument("--candidate")
    pilot.add_argument("--revision", type=int)
    pilot.add_argument("--project", default=".")
    pilot.add_argument("--worktrees", action="store_true")
    pilot.add_argument("--consent", action="store_true")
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
    learning.command(sub, (*adoption.OPERATIONS, *execution.OPERATIONS, *native.OPERATIONS, *revisions.OPERATIONS),
                     execution.MODES,
                     execution.TOOLS, fixtures.CHECKS)
    return p.parse_args()


def execute(args, db):
    if args.action == "hook":
        event = json.load(sys.stdin)   # UTF-8: main() reconfigures the stream
        if getattr(args, "agent", "claude") == "codex":
            # Codex runs measurement, the project's chosen pieces, the welcome and the catalog offers.
            # Claude settings wrappers and their proposals stay with Claude.
            if args.event == "catalog":
                return codex_catalog(db, event)
            if args.event in ("start", "background"):
                return codex_start(db, event)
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
            db.execute("UPDATE proposals SET offered_to=NULL WHERE offered_to=?", (session,))
            catalog.session_started(db, event)
            db.commit()
            first_copy(db, event)
            return (notice(db) or proposal(db, session) or due_proposal(db, session) or
                    catalog.offer(db, catalog.scope_for(db, event.get("cwd") or Path.cwd()), event.get("session_id"),
                                  agent="claude"))
        if args.event == "reply":
            return proposal_reply(db, event) or answered(db, event)
        if args.event == "catalog":
            return catalog.dispatch(db, event)
        if args.event == "background":
            background(db)
            folder_day(db, catalog.scope_for(db, event.get("cwd") or Path.cwd()))
            db.commit()
            root = catalog.project(event.get("cwd") or Path.cwd())
            adoption.automatic(db, worktrees.resolve(db, root).tasks)
        elif args.event == "end":
            record_end(db, event)
        elif args.event == "permission":
            db.execute("INSERT INTO prompts(instant) VALUES(?)", (time.time(),))
            if catalog.on_anywhere(db, "wait-alerts"):
                catalog.quietly(catalog.alert, db, "permission", "claude")
    elif args.action == "catalog":
        return catalog.execute(db, args)
    elif args.action == "improve":
        return worktrees.command(db, catalog.scope_for(db, args.project), args,
                                 lambda scope: personal.execute(db, scope, args))
    elif args.action == "learn":
        return worktrees.command(db, catalog.project(args.project), args,
                                 lambda scope: adoption.execute(db, scope, args, catalog.ENTRIES))
    elif args.action == "history":
        return history_command(db, args)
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


def history_command(db, args):
    scope = catalog.scope_for(db, args.project)
    try:
        if args.operation == "list":
            return history.versions(db, scope, args.file, args.limit)
        # The session that runs this command: its own prompts mark the turns an undo steps through.
        session = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CODEX_THREAD_ID")
        if args.operation == "sync":
            return {"kept": history.sync(db, scope, reason="first copy", mark=False)}
        if args.operation == "changes":
            return history.changes(db, scope, session)
        if args.operation == "undo":
            result = history.undo(db, scope, max(1, args.steps), session)
        elif args.operation == "restore":
            if args.version is None:
                raise history.Unavailable("Name the version to restore; list the versions first.")
            result = history.restore(db, scope, args.version)
        else:
            count, = db.execute("SELECT count(*) FROM history_versions WHERE project=?", (scope,)).fetchone()
            enabled = db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND piece='file-history' AND enabled=1",
                                 (scope,)).fetchone()
            return {"project": scope, "enabled": bool(enabled), "mode": history.mode(db, scope), "versions": count}
    except history.Unavailable as exc:
        return {"error": str(exc)}
    catalog.record(db, scope, "file-history", "restored")
    return result


def main():
    # Hooks send UTF-8; Windows Python would read and print in the ANSI code page and mangle Korean.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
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
        print("self-improving-harness could not complete its local measurement: " + type(exc).__name__, file=sys.stderr)


if __name__ == "__main__":
    main()
