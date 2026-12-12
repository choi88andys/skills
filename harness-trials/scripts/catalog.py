"""Project-scoped consent, delivery and audit for bundled pieces."""
import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import basic_rules
import claims
import environment
import protection
import subagents
import workflows
from runner import DAY, held_out

WEEKLY_OFFERS = 2


@dataclass(frozen=True)
class Entry:
    id: str
    kind: str
    category: str
    effect: str  # safety, computed, or a session outcome understood by trials.py
    detector: str
    check: str
    instruction: str
    # What changes for the person using Claude, in words that need no coding background. The
    # offer at a session start shows it, and `catalog list` carries it for the review skill.
    plain: str = ""

    @property
    def trial(self):
        return self.effect not in ("computed", "safety")


ANSWER = Entry("answer-first", "rule", "communication", "reasks", "reasks",
               "Count sessions with a request for another explanation.",
               "Lead with the answer in one plain sentence, then give supporting details.",
               plain="Claude starts each reply with the answer in one plain sentence, then the details.")
PIECES = (
    Entry("secret-before-push", "hook", "safety", "safety", "git",
          "Check outgoing Git history for recognizable credentials before a push.", "",
          plain="Before your work is sent to a shared server, it is checked for passwords and keys it can recognize, and the send stops if one is found."),
    Entry("dangerous-command", "hook", "safety", "safety", "install",
          "Stop recognized destructive shell operations and suspicious outgoing transfers.", "",
          plain="A recognized command that would delete work beyond recovery, or send your files off the computer, is stopped before it runs."),
    Entry("protected-write", "hook", "concurrent work", "safety", "git",
          "Block edits on the default, main, master and develop branches.", "",
          plain="Claude does not edit the main line of a project (main, master, develop), so unfinished work never lands there by accident."),
    Entry("main-checkout", "hook", "concurrent work", "safety", "git",
          "Keep a primary protected checkout on its branch during branch switches.", "",
          plain="Your main project folder stays on its main line, so switching tasks never leaves it on half-done work."),
    Entry("test-outcomes", "hook", "verification", "safety", "git",
          "Require a successful run of your chosen test command after project changes.", "",
          plain="After changing the project, Claude runs your tests and sees them pass before it says the work is done."),
    Entry("instruction-change", "hook", "context", "reasks", "instructions",
          "Compare loaded instructions with their current files and flag changes.", "",
          plain="Claude is told when its instruction files changed during the session, so it does not keep following old rules."),
    Entry("compaction-checkpoint", "hook", "context", "reasks", "compact",
          "Save a local checkpoint and restore it after compaction.", "",
          plain="When a long conversation is shortened to make room, your decisions and exact words are saved first and given back after, so you need not repeat them."),
    Entry("commit-review", "skill", "verification", "handbacks", "commit",
          "Score the staged diff and review changes that meet the risk criteria.", "",
          plain="Before Claude saves a change to the project history (a commit), a risky change is reviewed first."),
    Entry("investigation", "skill", "verification", "handbacks", "debugging",
          "Test a root-cause hypothesis before editing and verify the original symptom.", workflows.INVESTIGATION,
          plain="When something is broken, Claude confirms the cause before changing anything, then checks that the original problem is gone."),
    Entry("unbacked-claims", "hook", "verification", "safety", "install",
          "At the end of a turn, find a reply that says tests or CI passed, or promises later work, with "
          "nothing in the turn behind it. It only records until you turn blocking on.", "",
          plain="Notes a reply that says tests passed or promises later work when nothing Claude did backs it. It only takes notes until you ask it to stop such replies."),
    Entry("subagent-questions", "hook", "verification", "safety", "subagents",
          "Add one sentence to every subagent task: on a judgment call that needs you, the subagent stops "
          "and returns the question instead of choosing for you. Claude Code only.", "",
          plain="When Claude hands part of a task to a helper, the helper brings a decision that needs you back to you instead of guessing. Claude Code only."),
    Entry("subagent-readonly", "hook", "safety", "safety", "subagents",
          "Stop a subagent from committing, pushing, merging, or writing a pull request, issue or release; "
          "the main session does that after reading its report. Claude Code only.", "",
          plain="A helper that Claude starts cannot save, publish or post anything; Claude does that after reading what the helper found. Claude Code only."),
    ANSWER,
)
# Pieces a Codex hook cannot run: it cannot read a subagent's task or tell which subagent ran a command.
CLAUDE_ONLY = ("subagent-questions", "subagent-readonly")
# Pieces with an observe mode (record only, the default) and a block mode the user turns on.
MODAL = ("unbacked-claims",)
BASIC = tuple(Entry(key, "check", "basic rules", "computed", key,
                    "Count matching locations in project files.", instruction)
              for key, instruction in basic_rules.RULES.items())
ENTRIES = {entry.id: entry for entry in (*PIECES, *BASIC)}

SCHEMA = workflows.SCHEMA + """
CREATE TABLE IF NOT EXISTS catalog_checks (
    project TEXT, piece TEXT, baseline INTEGER, latest INTEGER, PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_signals(project TEXT, signal TEXT, PRIMARY KEY(project,signal));
CREATE TABLE IF NOT EXISTS catalog_choices (
    project TEXT, piece TEXT, enabled INTEGER NOT NULL, trial TEXT, PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_offers (
    project TEXT, piece TEXT, offered REAL, session TEXT, PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_modes (
    project TEXT, piece TEXT, mode TEXT NOT NULL, PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_events (
    id INTEGER PRIMARY KEY, project TEXT, piece TEXT, event TEXT, instant REAL, wrong INTEGER);
CREATE INDEX IF NOT EXISTS catalog_event_scope ON catalog_events(project,piece,event);
""" + "".join(f"""
UPDATE OR IGNORE catalog_choices SET piece='{new}' WHERE piece='{old}';
DELETE FROM catalog_choices WHERE piece='{old}';
UPDATE OR IGNORE catalog_offers SET piece='{new}' WHERE piece='{old}';
DELETE FROM catalog_offers WHERE piece='{old}';
DELETE FROM catalog_checks WHERE piece='{old}';""" for old, new in basic_rules.RENAMED.items())


def project(path):
    folder = Path(path).expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Select a project directory")
    return str(next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder))


def record(db, scope, piece, event):
    db.execute("INSERT INTO catalog_events(project,piece,event,instant) VALUES(?,?,?,?)",
               (scope, piece, event, time.time()))


def describe(db, scope):
    states = {r["piece"]: r for r in db.execute("""SELECT c.piece,c.enabled,t.state,t.choice
                  FROM catalog_choices c LEFT JOIN trials t ON t.piece=c.trial WHERE project=?""", (scope,))}
    modes = {r["piece"]: r["mode"] for r in db.execute("SELECT piece,mode FROM catalog_modes WHERE project=?", (scope,))}
    result = []
    for entry in ENTRIES.values():
        row = states.get(entry.id)
        enabled = bool(row and row["enabled"] and (row["choice"] == "keep" or
                       row["state"] not in ("worse", "no effect", "restored")))
        item = {**asdict(entry), "enabled": enabled, "always_loaded_tokens": 0}
        if entry.id in MODAL:
            # What the check recorded here, so a user can judge the observe records before blocking.
            item["mode"] = modes.get(entry.id, "observe")
            item["recorded"] = {r["event"]: r["n"] for r in db.execute(
                "SELECT event, count(*) AS n FROM catalog_events WHERE project=? AND piece=? GROUP BY event",
                (scope, entry.id))}
        result.append(item)
    return result


def checks(db, scope, selected=None):
    results = basic_rules.inspect(scope, selected)
    for key, detail in results.items():
        count = detail["matches"]
        db.execute("DELETE FROM catalog_signals WHERE project=? AND signal=?", (scope, key))
        if count:
            db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, key))
        active = db.execute("SELECT enabled FROM catalog_choices WHERE project=? AND piece=?", (scope,key)).fetchone()
        if active and active[0]:
            db.execute("""INSERT INTO catalog_checks VALUES(?,?,?,?) ON CONFLICT(project,piece)
                          DO UPDATE SET latest=excluded.latest""", (scope, key, count, count))
            baseline, = db.execute("SELECT baseline FROM catalog_checks WHERE project=? AND piece=?", (scope,key)).fetchone()
            detail["change_since_enable"] = count - baseline
    return results


def configure(db, scope, piece, enabled):
    entry = ENTRIES[piece]
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    old = db.execute("SELECT enabled,trial FROM catalog_choices WHERE project=? AND piece=?",
                     (scope, piece)).fetchone()
    if old and bool(old["enabled"]) == enabled:
        return
    trial = old["trial"] if old else None
    if enabled and entry.trial:
        busy = db.execute("""SELECT 1 FROM catalog_choices c JOIN trials t ON t.piece=c.trial
            WHERE project=? AND enabled=1 AND state='running' AND choice IS NULL""", (scope,)).fetchone()
        if busy:
            raise ValueError("Finish or disable the current catalog trial in this project first")
        # Reserve a separate namespace from user-enrolled hooks. A new consent starts a new cohort.
        trial = piece + ":" + hashlib.sha256(scope.encode()).hexdigest()[:12] + ":" + str(time.time_ns())
        db.execute("""INSERT INTO trials(piece,command,settings,event,metric,started,state)
                      VALUES(?,?,?,'catalog',?,?,'running')""",
                   (trial, trial, scope, entry.effect, time.time()))
    elif trial and not enabled:
        db.execute("UPDATE trials SET state='restored',choice='remove',announced=1 WHERE piece=?", (trial,))
    db.execute("INSERT OR REPLACE INTO catalog_choices VALUES(?,?,?,?)", (scope, piece, enabled, trial))
    if not enabled:
        # Consent to block was given for the records seen then; a later enable starts in observe.
        db.execute("DELETE FROM catalog_modes WHERE project=? AND piece=?", (scope, piece))
    record(db, scope, piece, "enabled" if enabled else "disabled")
    if enabled and piece in basic_rules.RULES:
        db.execute("DELETE FROM catalog_checks WHERE project=? AND piece=?", (scope, piece))
        checks(db, scope, [piece])


def signals(db, scope):
    latest = db.execute("SELECT report FROM snapshots ORDER BY day DESC LIMIT 1").fetchone()
    result = {"install"}
    result.update(r[0] for r in db.execute("SELECT signal FROM catalog_signals WHERE project=?", (scope,)))
    if (Path(scope) / ".git").exists():
        result.add("git")
    if any((Path(scope) / name).is_file() for name in ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md")):
        result.add("instructions")
    if latest:
        result.update(k for k, v in json.loads(latest[0]).items() if isinstance(v, int) and v > 0)
    return result


def offer(db, scope, session):
    if not session:
        return
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    now = time.time()
    count, = db.execute("SELECT count(*) FROM catalog_offers WHERE offered>?", (now - 7 * DAY,)).fetchone()
    if count >= WEEKLY_OFFERS:
        return
    known = {r[0] for r in db.execute("""SELECT piece FROM catalog_choices WHERE project=?
                  UNION SELECT piece FROM catalog_offers WHERE project=?""", (scope, scope))}
    matches = signals(db, scope)
    for entry in ENTRIES.values():
        if entry.id in known or entry.detector not in matches:
            continue
        if entry.id in basic_rules.TERMINAL and not (environment.cjk_locale() or "broken-glyphs" in matches):
            continue
        if entry.trial and db.execute("""SELECT 1 FROM catalog_choices c JOIN trials t ON c.trial=t.piece
            WHERE c.project=? AND c.enabled=1 AND t.state='running' AND t.choice IS NULL""", (scope,)).fetchone():
            continue
        db.execute("INSERT INTO catalog_offers VALUES(?,?,?,?)", (scope, entry.id, now, session))
        description = entry.plain or (entry.instruction if entry.kind == "check" else entry.check)
        terms = (" Claude uses it in about four of five sessions to compare, and turns it off by itself"
                 " after four weeks without a clear improvement." if entry.trial else "")
        return {"systemMessage": f"Turn on {entry.id} in this project? {description}{terms} Reply yes or no."}


def answer(db, scope, session, prompt):
    row = db.execute("SELECT piece FROM catalog_offers WHERE project=? AND session=?",
                     (scope, session)).fetchone()
    if not row:
        return
    db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND session=?", (scope, session))
    if prompt.strip().casefold() in ("yes", "네", "예", "응"):
        if row["piece"] == "test-outcomes":
            return {"systemMessage": "Choose a foreground test command with /harness-trials:review to enable test verification."}
        configure(db, scope, row["piece"], True)
        return {"systemMessage": f"Enabled {row['piece']} in this project."}


def assigned(db, scope, entry, session):
    row = db.execute("SELECT trial FROM catalog_choices WHERE project=? AND piece=? AND enabled=1",
                     (scope, entry.id)).fetchone()
    if not row:
        return False
    if not entry.trial:
        return True
    return bool(session) and not held_out(db, row["trial"], session, time.time(), row["trial"])


BROKEN_GLYPHS = re.compile(r"(글자가?\s*깨|문자가?\s*깨|깨져\s*(보|나|있)|mojibake|garbled|broken (characters|glyphs)"
                           r"|文字化け|乱码)", re.IGNORECASE)


def operational_signals(db, scope, event):
    name = event.get("hook_event_name")
    prompt = event.get("prompt") or ""
    matches = []
    if name == "PreCompact":
        matches.append("compact")
    elif name == "PreToolUse" and event.get("tool_name") == "Agent":
        matches.append("subagents")   # the subagent pieces are offered once this project uses one
    elif name == "UserPromptSubmit":
        if workflows.BUG.search(prompt):
            matches.append("debugging")
        if BROKEN_GLYPHS.search(prompt):
            matches.append("broken-glyphs")
        if workflows.COMMIT.search(prompt):
            matches.append("commit")
    for signal in matches:
        db.execute("INSERT OR IGNORE INTO catalog_signals VALUES(?,?)", (scope, signal))


def merge_base(scope):
    """The commit the project's default branch shares with HEAD, or None outside such a repo."""
    for ref in ("origin/HEAD", "origin/main", "origin/master", "origin/develop"):
        run = subprocess.run(["git", "-C", scope, "merge-base", "HEAD", ref], capture_output=True, text=True, timeout=10)
        if run.returncode == 0 and run.stdout.strip():
            return run.stdout.strip()
    return None


def references_at_stop(db, scope, sid, name):
    """rule-references at the end of a turn that changed the project: a reference the change
    broke (missing now, not already missing at the merge base) stops the turn, at most three
    times in one turn. Matches the turn-end link checks of documentation builds."""
    if name == "UserPromptSubmit":
        workflows.put(db, scope, sid, "references-baseline", workflows.fingerprint(scope))
        workflows.put(db, scope, sid, "references-bounces", 0)
        return None
    base = workflows.get(db, scope, sid, "references-baseline")
    if not base or workflows.fingerprint(scope) == base:
        return None
    broken = basic_rules.broken_references(scope, merge_base(scope))
    count = workflows.get(db, scope, sid, "references-bounces") or 0
    if not broken or count >= 3:
        return None
    workflows.put(db, scope, sid, "references-bounces", count + 1)
    shown = "; ".join(f"{f} -> {ref}" for f, ref in broken[:10])
    return ("A reference in the project instructions now points at nothing: " + shown +
            ". Fix the reference or restore its file before finishing.")


def dispatch(db, event, skip=()):
    """The enabled pieces' answer to one hook event. `skip` names pieces an agent cannot run."""
    name = event.get("hook_event_name")
    sid = event.get("session_id")
    if not sid:
        return
    scope = project(event.get("cwd") or Path.cwd())
    if name == "PreToolUse" and event.get("tool_name") in protection.EDIT_TOOLS:
        tool_input = event.get("tool_input") or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if path:
            target = (Path(event["cwd"]) / path).resolve()
            scope = project(next(p for p in target.parents if p.is_dir()))
    operational_signals(db, scope, event)
    enabled = {r[0] for r in db.execute("SELECT piece FROM catalog_choices WHERE project=? AND enabled=1", (scope,))}
    tool = event.get("tool_name")
    hints = []
    for piece in sorted(enabled):
        if piece not in ENTRIES or piece in skip:
            continue
        entry = ENTRIES[piece]
        if name == "PreToolUse":
            reason = None
            if tool == "Agent" and piece == "subagent-questions":
                result = subagents.escape_sentence(event)
                if result:
                    record(db, scope, piece, "appended")
                    return result   # no other piece judges an Agent call
                continue
            if tool == "Bash" and piece in ("secret-before-push", "dangerous-command", "main-checkout"):
                reason = protection.bash_check(piece, event)
            if tool == "Bash" and piece == "subagent-readonly":
                reason = subagents.persist_check(event)
            if tool in protection.EDIT_TOOLS and piece == "protected-write":
                reason = protection.protected_write(event, scope)
            if reason:
                record(db, scope, piece, "block")
                return {"hookSpecificOutput": {"hookEventName": name, "permissionDecision": "deny",
                                               "permissionDecisionReason": reason}}
            continue
        if piece == "test-outcomes":
            value = workflows.verify(db, scope, sid, event)
            if value in ("passed", "failed", "exhausted"):
                record(db, scope, piece, value)
                if value == "exhausted":
                    return {"systemMessage": "Verification is still incomplete after three reminders."}
            elif value:
                record(db, scope, piece, "block")
                return {"decision": "block", "reason": value}
            continue
        if piece == "unbacked-claims" and name == "Stop":
            mode = db.execute("SELECT mode FROM catalog_modes WHERE project=? AND piece=?", (scope, piece)).fetchone()
            try:
                events, reason = claims.at_stop(db, scope, sid, event, blocking=bool(mode and mode[0] == "block"))
            except (OSError, ValueError, re.error):
                continue  # an unreadable turn must not trap it, nor stop the other pieces' answers
            for one in events:
                record(db, scope, piece, one)
            if reason:
                return {"decision": "block", "reason": reason}
            continue
        if piece == "rule-references" and name in ("UserPromptSubmit", "Stop"):
            reason = references_at_stop(db, scope, sid, name)
            if reason:
                record(db, scope, piece, "block")
                return {"decision": "block", "reason": reason}
            continue
        if piece == "instruction-change" and name in ("PostToolUse", "UserPromptSubmit"):
            if assigned(db, scope, entry, sid):
                hint = workflows.drift(db, scope, sid, event)
                if hint:
                    hints.append(hint)
                    record(db, scope, piece, "shown")
        if piece == "compaction-checkpoint" and (name == "PreCompact" or
                (name == "SessionStart" and event.get("source") == "compact")) and assigned(db, scope, entry, sid):
            hint = workflows.checkpoint(db, scope, sid, event)
            if hint:
                record(db, scope, piece, "saved" if name == "PreCompact" else "restored")
                if name == "PreCompact":
                    return hint
                hints.append(hint)
        if name == "UserPromptSubmit":
            prompt = event.get("prompt") or ""
            if (piece == ANSWER.id or (piece == "commit-review" and workflows.COMMIT.search(prompt)) or
                    (piece == "investigation" and workflows.BUG.search(prompt))):
                if assigned(db, scope, entry, sid):
                    hint = workflows.commit_review(scope) if piece == "commit-review" else entry.instruction
                    hints.append(hint)
                    record(db, scope, piece, "shown")
    computed = enabled.intersection(basic_rules.RULES)
    if computed and name == "PostToolUse" and tool in protection.EDIT_TOOLS:
        for key, result in checks(db, scope, sorted(computed)).items():
            if result["matches"]:
                hints.append(f"{key}: {result['matches']} candidate locations. {ENTRIES[key].instruction}")
                record(db, scope, key, "shown")
    if hints:
        return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": "\n".join(hints)}}


def command(parser):
    cat = parser.add_parser("catalog")
    cat.add_argument("operation", choices=("list", "enable", "disable", "enforce", "observe", "audit", "review-block", "keep", "check",
                                              "compare", "run", "checkpoint"))
    cat.add_argument("piece", nargs="?", choices=ENTRIES)
    cat.add_argument("--project", default=".")
    cat.add_argument("--consent", action="store_true")
    cat.add_argument("--file", type=Path)
    cat.add_argument("--before", type=Path)
    cat.add_argument("--after", type=Path)
    cat.add_argument("--language")
    cat.add_argument("--test-command")
    cat.add_argument("--block", type=int)
    cat.add_argument("--judgment", choices=("correct", "wrong"))


def execute(db, args):
    scope = project(args.project)
    if args.operation == "list":
        return describe(db, scope)
    if args.operation == "check":
        if args.piece and args.piece not in basic_rules.RULES:
            raise ValueError("Select a computed basic rule to check")
        return checks(db, scope, [args.piece] if args.piece else None)
    if args.operation in ("run", "checkpoint"):
        piece = "compaction-checkpoint" if args.operation == "checkpoint" else args.piece
        if piece not in ("investigation", "commit-review", "compaction-checkpoint"):
            raise ValueError("Choose an enabled catalog workflow")
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
        if not sid:
            raise ValueError("Run this workflow from the current Claude Code session")
        if not assigned(db, scope, ENTRIES[piece], sid):
            return {"delivered": False}
        if args.operation == "checkpoint":
            if not args.file or args.file.stat().st_size > 24000:
                raise ValueError("Supply a short checkpoint file with the goal, decisions, evidence and next action")
            note = args.file.read_text(encoding="utf-8").strip()
            if not 0 < len(note) <= workflows.MAX_CONTEXT:
                raise ValueError("Keep the checkpoint between 1 and 6000 characters")
            workflows.put(db, scope, sid, "prepared", note)
            record(db, scope, piece, "prepared")
            return {"saved": True}
        if piece == "compaction-checkpoint":
            raise ValueError("Use the checkpoint operation and supply --file")
        record(db, scope, piece, "shown")
        return {"instructions": workflows.commit_review(scope) if piece == "commit-review" else workflows.INVESTIGATION}
    if args.operation == "compare":
        return basic_rules.compare(args.before, args.after, args.language)
    if args.operation == "audit":
        return [dict(r) for r in db.execute("""SELECT id,piece,event,wrong FROM catalog_events
                      WHERE project=? ORDER BY id DESC LIMIT 100""", (scope,))]
    if not args.piece:
        raise ValueError("Name a catalog entry")
    if args.operation in ("enforce", "observe"):
        if args.piece not in MODAL:
            raise ValueError("Only " + ", ".join(MODAL) + " has an observe and a block mode")
        if args.operation == "enforce" and not args.consent:
            raise ValueError("Explicit consent is required to turn blocking on")
        if args.operation == "enforce":
            db.execute("INSERT OR REPLACE INTO catalog_modes VALUES(?,?,?)", (scope, args.piece, "block"))
        else:
            db.execute("DELETE FROM catalog_modes WHERE project=? AND piece=?", (scope, args.piece))
        record(db, scope, args.piece, args.operation)
        return {"piece": args.piece, "operation": args.operation}
    if args.operation == "review-block":
        if not args.judgment or not db.execute("""UPDATE catalog_events SET wrong=?
                WHERE project=? AND piece=? AND id=? AND (event='block' OR event LIKE 'block:%')""",
                (args.judgment == "wrong", scope, args.piece, args.block)).rowcount:
            raise ValueError("Select a recorded block and a judgment")
    elif args.operation == "keep":
        if not args.consent or not db.execute("""UPDATE trials SET choice='keep' WHERE piece IN (
                SELECT trial FROM catalog_choices WHERE project=? AND piece=? AND enabled=1)""",
                (scope, args.piece)).rowcount:
            raise ValueError("Explicit consent and an enabled catalog trial are required")
    else:
        if args.operation == "enable" and not args.consent:
            raise ValueError("Explicit consent is required to enable a catalog entry")
        if args.operation == "enable" and args.piece == "test-outcomes":
            if not args.test_command or not (Path(scope) / ".git").exists():
                raise ValueError("Choose a foreground test command and a Git project")
            if any(ch in args.test_command for ch in (";", "&", "|", "\n", "`", "$", ">", "<")):
                raise ValueError("Choose a single foreground test invocation")
            db.execute("INSERT OR REPLACE INTO catalog_tests VALUES(?,?)", (scope, args.test_command.strip()))
        configure(db, scope, args.piece, args.operation == "enable")
    return {"piece": args.piece, "operation": args.operation}
