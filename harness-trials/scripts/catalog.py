"""Project-scoped consent, delivery and audit for bundled pieces."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import basic_rules
import claims
import environment
import history
import outbound
import protection
import sheets
import subagents
import texts
import workflows
from runner import DAY, held_out

WEEKLY_OFFERS = 2
# The wait before an offer comes back after the 1st, 2nd, 3rd and every later "later": Chrome's
# cooldown for a sign-in prompt the person closed, which Google documents for FedCM and One Tap
# (developer.chrome.com/docs/identity/fedcm/customization; Chromium
# components/permissions/permission_decision_auto_blocker.cc).
LATER = (2 * 3600, DAY, 7 * DAY, 28 * DAY)


@dataclass(frozen=True)
class Entry:
    id: str
    kind: str
    category: str
    effect: str  # safety, computed, setting, or a session outcome understood by trials.py
    detector: str
    check: str
    instruction: str
    # What changes for the person using Claude, in words that need no coding background. The
    # offer at a session start shows it, and `catalog list` carries it for the review skill.
    plain: str = ""

    @property
    def trial(self):
        return self.effect not in ("computed", "safety", "setting")


SHEETS_INSTRUCTION = (
    "When you change a spreadsheet: keep the original file and write the result to a new file; read "
    "columns of codes and of registration, phone, account or card numbers as text, so leading zeros and "
    "digits after the 15th survive; read a Korean CSV as utf-8-sig or cp949 and write a CSV for Excel as "
    "utf-8-sig; keep an upload template's columns, their order and its date format; when done, tell the "
    "user the row count and the totals of amount columns before and after.")
PLAIN_INSTRUCTION = (
    "The user does not write code and may be new to this tool. Explain in plain words, without commands, "
    "file paths or technical terms unless they ask, and explain a term you must use. Run commands yourself "
    "instead of asking the user to. Change things in small steps and say what changed. When a feature "
    "would help right now, mention it in one sentence: going back (Esc twice in Claude Code, or asking to "
    "restore files when file-history is on), /clear in Claude Code or /new in Codex before an unrelated "
    "task, or keeping a standing instruction in CLAUDE.md or AGENTS.md.")
LANGUAGES = {"ko": "Korean", "ja": "Japanese", "zh": "Chinese"}
UNDO = re.compile(r"되돌려|되돌리|원래대로|원상\s*복구|복구|복원|이전\s*버전|예전\s*버전|날아갔|지워졌|사라졌"
                  r"|\b(?:undo|restore|revert|roll\s*back)\b", re.IGNORECASE)
SHEET_WORDS = re.compile(r"엑셀|스프레드시트|시트|전표|거래\s*내역|통장|카드\s*내역|매입|매출|원장|"
                         r"\b(?:xlsx?|csv|tsv|excel|spreadsheets?)\b", re.IGNORECASE)
# A long command typed out again session after session belongs in a script file. Claude Code runs a
# command joined with pipes, && or ; without asking only when every part of it is allowed, and keeps
# one command approved for the project once the user says not to ask again
# (code.claude.com/docs/en/permissions). A command counts when it has 200 characters or more and pipes,
# chains, loops, feeds a heredoc or runs inline code; one that only runs a script file is already where
# it belongs. Two runs share a shape when they differ only in paths and numbers (command_shape).
REPEATED = "repeated-commands"
LONG_COMMAND = 200
COMPOUND = re.compile(r"\||&&|;\s*\S|\bfor\b|\bwhile\b|<<|\b(?:python3?|py|node|ruby|perl)\s+-[ce]\b|\bjq\s+-[rc]")
SCRIPT_RUN = re.compile(r"^\s*(?:(?:bash|sh|zsh|python3?|py(?:\s+-3)?|node|pwsh|powershell)\s+)?[\w.~/\\:-]*"
                        r"\.(?:sh|py|js|ps1)\b[^|;&<]*$")
REPEAT_SESSIONS = 3
REPEAT_WINDOW = 30 * DAY
REPEAT_INSTRUCTION = (
    "When a long command has been typed out in several sessions, save it as a script file in the project, "
    "with the parts that change as arguments, and run the script from then on instead of typing the command "
    "again. Tell the user in one plain sentence what the script does.")
NEW_PIECES = (
    Entry("file-history", "hook", "safety", "safety", "nogit",
          "Before each prompt, copy the files of a folder without Git that changed since their last copy, "
          "and copy a file before an edit tool changes it. Restore one version or undo the last prompts; "
          "a restore keeps the current content first. Copies stay on this computer for 30 days.", "",
          plain="Before each message, files that changed in this folder are kept on this computer, so you can "
                "ask Claude to put back a file it changed."),
    Entry("send-guard", "hook", "safety", "safety", "nogit",
          "Deny a connector tool that sends, posts, replies, comments, invites or shares, unless the user's "
          "latest message asks for a send or says yes right after Claude asked to send.", "",
          plain="A chat message, mail, comment or invitation that other people receive is sent only when your "
                "latest message says to send it. Until then Claude shows you the draft."),
    Entry("spreadsheet-check", "hook", "verification", "computed", "spreadsheets",
          "After a tool changes an xlsx, csv or tsv file, report its rows and amount totals before and after, "
          "lost leading zeros, ID columns stored as numbers, changed columns, broken Korean text, a CSV Excel "
          "will misread, and formulas replaced by values.", SHEETS_INSTRUCTION,
          plain="When Claude changes an Excel or CSV file, it checks at once for missing rows, lost leading "
                "zeros and Korean text that Excel would show broken."),
    Entry("reply-language", "hook", "communication", "setting", "other-language",
          "With each prompt written in Korean, Japanese or Chinese, tell Claude to reply and to write documents "
          "in that language.", "",
          plain="Claude writes its replies and your documents in the language you write in."),
    Entry("plain-words", "rule", "communication", "reasks", "nogit",
          "Count sessions with a request for another explanation.", PLAIN_INSTRUCTION,
          plain="Claude explains without commands or technical terms, and mentions a feature when it would "
                "help you."),
)
ANSWER = Entry("answer-first", "rule", "communication", "reasks", "reasks",
               "Count sessions with a request for another explanation.",
               "Lead with the answer in one plain sentence, then give supporting details.",
               plain="Claude starts each reply with the answer in one plain sentence, then the details.")
PIECES = (
    Entry("secret-before-push", "hook", "safety", "safety", "git",
          "Check outgoing Git history for recognizable credentials before a push.", "",
          plain="Before your work is sent to a shared server, it is checked for passwords and keys it can recognize, and the send stops if one is found."),
    Entry("dangerous-command", "hook", "safety", "safety", "commands",
          "Stop recognized destructive shell operations and suspicious outgoing transfers.", "",
          plain="A recognized command that would delete work beyond recovery, or send your files off the computer, is stopped before it runs."),
    Entry(REPEATED, "hook", "workflow", "computed", REPEATED,
          "Keep a hash of each long command's shape, never its text. When a shape that ran in three or more "
          "sessions here within 30 days runs again, tell Claude to save it as a script file in the project and "
          "run that instead. Record each hint, and each later session that typed a hinted command out again.",
          REPEAT_INSTRUCTION,
          plain="When Claude types out the same long command again in another conversation, it saves the command "
                "as a script file in this folder and runs that from then on, so the work runs the same way each time."),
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
    Entry("unbacked-claims", "hook", "verification", "safety", "git",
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
    *NEW_PIECES,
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

SCHEMA = workflows.SCHEMA + history.SCHEMA + """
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
CREATE TABLE IF NOT EXISTS catalog_asks (
    project TEXT, piece TEXT, declines INTEGER NOT NULL DEFAULT 0, until REAL, never INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(project,piece));
CREATE TABLE IF NOT EXISTS catalog_offer_log (instant REAL NOT NULL);
CREATE TABLE IF NOT EXISTS catalog_evidence (
    project TEXT, signal TEXT, count INTEGER NOT NULL, last REAL, PRIMARY KEY(project,signal));
-- A hash of a long command's shape per session that ran it, never the command: repeated-commands' evidence.
CREATE TABLE IF NOT EXISTS catalog_commands (
    project TEXT, shape TEXT, session TEXT, instant REAL NOT NULL, hinted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(project,shape,session));
""" + "".join(f"""
UPDATE OR IGNORE catalog_choices SET piece='{new}' WHERE piece='{old}';
DELETE FROM catalog_choices WHERE piece='{old}';
UPDATE OR IGNORE catalog_offers SET piece='{new}' WHERE piece='{old}';
DELETE FROM catalog_offers WHERE piece='{old}';
DELETE FROM catalog_checks WHERE piece='{old}';""" for old, new in basic_rules.RENAMED.items()) + """
-- personal-id left the catalog in 0.6.0: its choices and offers go with it.
DELETE FROM catalog_choices WHERE piece='personal-id';
DELETE FROM catalog_offers WHERE piece='personal-id';
DELETE FROM catalog_asks WHERE piece='personal-id';
DELETE FROM catalog_signals WHERE signal='personal-ids';
-- The weekly limit counts offers in this log, since an offer made again replaces its catalog_offers row.
INSERT INTO catalog_offer_log SELECT DISTINCT offered FROM catalog_offers
    WHERE offered > CAST(strftime('%s','now') AS REAL) - 8 * 86400 AND NOT EXISTS (SELECT 1 FROM catalog_offer_log);
-- Before 0.6.0 an offer was made once and any reply but yes declined it for good; it now counts as one "later".
INSERT OR IGNORE INTO catalog_asks(project,piece,declines,until,never)
    SELECT o.project, o.piece, 1, o.offered + 7200, 0 FROM catalog_offers o WHERE o.session IS NULL AND NOT EXISTS
    (SELECT 1 FROM catalog_choices c WHERE c.project=o.project AND c.piece=o.piece);
"""


def project(path):
    folder = Path(path).expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Select a project directory")
    return str(next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder))


def scope_for(db, folder):
    """The project a folder belongs to: its Git root, else the nearest folder at or above it where
    a piece is on, else the folder itself. A session that moves into a subfolder, and a file
    edited there, keep the choices made for the folder the person said yes in. The home folder
    and a drive root never claim the folders below them: a yes given there would otherwise stop
    every folder below from being copied whole. A folder renamed or removed during the session
    resolves to its nearest existing parent, so a protection still decides."""
    raw = Path(folder).expanduser()
    for given in dict.fromkeys((raw, Path(os.path.realpath(raw)))):
        # A folder renamed or removed during the session: the choices made for it still hold.
        candidate = given
        while not candidate.exists() and candidate != candidate.parent:
            if db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND enabled=1 LIMIT 1",
                          (str(candidate),)).fetchone():
                return str(candidate)
            candidate = candidate.parent
    path = raw
    while not path.is_dir() and path != path.parent:
        path = path.parent
    root = project(path)
    if (Path(root) / ".git").exists():
        return root
    for candidate in (Path(root), *Path(root).parents):
        if candidate != Path(root) and history.skipped(candidate):
            break
        if db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND enabled=1 LIMIT 1",
                      (str(candidate),)).fetchone():
            return str(candidate)
    return root


def quietly(action, *args):
    """Run a side effect whose failure must not cost the hook its other answers."""
    try:
        return action(*args)
    except (OSError, ValueError, sqlite3.Error):
        return None


def record(db, scope, piece, event):
    db.execute("INSERT INTO catalog_events(project,piece,event,instant) VALUES(?,?,?,?)",
               (scope, piece, event, time.time()))


def describe(db, scope):
    states = {r["piece"]: r for r in db.execute("""SELECT c.piece,c.enabled,t.state,t.choice
                  FROM catalog_choices c LEFT JOIN trials t ON t.piece=c.trial WHERE project=?""", (scope,))}
    modes = {r["piece"]: r["mode"] for r in db.execute("SELECT piece,mode FROM catalog_modes WHERE project=?", (scope,))}
    asks = {r["piece"]: r for r in db.execute("SELECT piece,declines,until,never FROM catalog_asks WHERE project=?",
                                              (scope,))}
    result = []
    for entry in ENTRIES.values():
        row = states.get(entry.id)
        enabled = bool(row and row["enabled"] and (row["choice"] == "keep" or
                       row["state"] not in ("worse", "no effect", "restored")))
        item = {**asdict(entry), "enabled": enabled, "always_loaded_tokens": 0, "name_ko": texts.NAMES_KO.get(entry.id)}
        if entry.id in asks:
            # How the person answered its offers: never again, or the "later"s so far and when it comes back.
            ask = asks[entry.id]
            item["offer"] = {"never": bool(ask["never"]), "declines": ask["declines"], "offered_again_after": ask["until"]}
        if entry.id in MODAL:
            # What the check recorded here, so a user can judge the observe records before blocking.
            item["mode"] = modes.get(entry.id, "observe")
        if entry.id in MODAL or entry.id == REPEATED:
            # repeated-commands' effect: "shown" for a first hint, "returned" for a hinted command that a
            # later session typed out again instead of running the script.
            item["recorded"] = {r["event"]: r["n"] for r in db.execute(
                "SELECT event, count(*) AS n FROM catalog_events WHERE project=? AND piece=? GROUP BY event",
                (scope, entry.id))}
        if entry.id == REPEATED:
            item["repeated_now"] = count_repeats(db, scope)
        result.append(item)
    return result


def checks(db, scope, selected=None):
    results = basic_rules.inspect(scope, selected)
    for key, detail in results.items():
        count = detail["matches"]
        db.execute("DELETE FROM catalog_signals WHERE project=? AND signal=?", (scope, key))
        db.execute("DELETE FROM catalog_evidence WHERE project=? AND signal=?", (scope, key))
        if count:
            db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, key))
            db.execute("INSERT INTO catalog_evidence VALUES(?,?,?,?)", (scope, key, count, time.time()))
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
    count_repeats(db, scope, store=True)   # commands that left the 30-day window no longer count
    latest = db.execute("SELECT report FROM snapshots ORDER BY day DESC LIMIT 1").fetchone()
    result = {"install"}
    result.update(r[0] for r in db.execute("SELECT signal FROM catalog_signals WHERE project=?", (scope,)))
    if (Path(scope) / ".git").exists():
        result.add("git")
    else:
        result.add("nogit")
    typed = db.execute("SELECT value FROM metadata WHERE key='typed_language'").fetchone()
    if texts.language(db) == "ko" or (typed and typed[0] in LANGUAGES):
        result.add("other-language")
    if any((Path(scope) / name).is_file() for name in ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md")):
        result.add("instructions")
    if latest:
        result.update(k for k, v in json.loads(latest[0]).items() if isinstance(v, int) and v > 0)
    return result


def offer(db, scope, session, agent="claude"):
    """The session-start message: a first-run welcome on this computer, then at most one offer, with
    what was seen here that makes the piece worth turning on."""
    if not session:
        return
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    lang = texts.language(db)
    greeting = None
    if not db.execute("SELECT 1 FROM metadata WHERE key='welcomed'").fetchone():
        db.execute("INSERT INTO metadata VALUES('welcomed', ?)", (time.time(),))
        greeting = texts.welcome(lang, agent)
    text = "\n\n".join(filter(None, (greeting, _offer(db, scope, session, lang, agent))))
    return {"systemMessage": text} if text else None


def observed(db, scope, signal):
    """How often the plugin saw a signal: counted here, or in the latest daily report. None for a fact
    about the folder, such as having no Git, which has no count."""
    row = db.execute("SELECT count FROM catalog_evidence WHERE project=? AND signal=?", (scope, signal)).fetchone()
    if row:
        return row[0]
    latest = db.execute("SELECT report FROM snapshots ORDER BY day DESC LIMIT 1").fetchone()
    value = json.loads(latest[0]).get(signal) if latest else None
    return value if isinstance(value, int) and value > 0 else None


REPLY_RULE = re.compile(
    r"\b(?:repl(?:y|ies)|respon(?:d|ds|ses?)|answers?)\b[^\n]{0,80}?\b(?:korean|japanese|chinese|"
    r"the user'?s (?:own )?language)\b|\b(?:korean|japanese|chinese)\b[^\n]{0,40}?\b(?:repl(?:y|ies)|"
    r"respon(?:d|ses?))\b|(?:한국어|일본어|중국어)로\s*(?:답|대답|응답)|(?:답|대답|응답)[^\n]{0,30}?(?:한국어|일본어|중국어)",
    re.IGNORECASE)
IMPORT = re.compile(r"(?:^|\s)@((?:~|\.{1,2})?/?[^\s`'\"]+\.md)\b")


def reply_language_set(scope):
    """Whether Claude already replies in a chosen language: Claude Code's language setting, or an
    instruction file the session loads, with the files it imports, that names the reply language.
    reply-language would only add the same instruction twice there."""
    for settings in (environment.claude_home() / "settings.json", Path(scope) / ".claude" / "settings.json",
                     Path(scope) / ".claude" / "settings.local.json"):
        try:
            if json.loads(settings.read_text(encoding="utf-8")).get("language"):
                return True
        except (OSError, ValueError, AttributeError):
            pass
    queue = [(Path(p), 0) for p in environment.instructions(scope) if Path(p).suffix == ".md"]
    seen = set()
    while queue and len(seen) < 30:
        path, depth = queue.pop(0)
        try:
            path = path.expanduser().resolve()
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            text = path.read_text(encoding="utf-8", errors="replace")[:256_000]
        except OSError:
            continue
        if REPLY_RULE.search(text):
            return True
        if depth < 5:   # Claude Code follows imports up to five hops
            queue += [(Path(target) if target.startswith("~") else path.parent / target, depth + 1)
                      for target in IMPORT.findall(text)]
    return False


def eligible(db, scope, matches, agent):
    """Pieces that may be offered, most evident first: one whose signal was counted comes before one
    offered for a fact about the folder. Never a piece chosen here, one the person asked never to be
    offered again, one still waiting after a "later", or one another session is showing now. An offer
    whose session never answered it within LATER[0] counts as put off, like a prompt that ignored it."""
    now = time.time()
    stale = db.execute("SELECT piece FROM catalog_offers WHERE project=? AND session IS NOT NULL AND offered<?",
                       (scope, now - LATER[0])).fetchall()
    for row in stale:
        put_off(db, scope, row["piece"])
    db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND session IS NOT NULL AND offered<?",
               (scope, now - LATER[0]))
    chosen = {r[0] for r in db.execute("""SELECT piece FROM catalog_choices WHERE project=?
                  UNION SELECT piece FROM catalog_offers WHERE project=? AND session IS NOT NULL""", (scope, scope))}
    held = {r[0] for r in db.execute("SELECT piece FROM catalog_asks WHERE project=? AND (never=1 OR until>?)",
                                      (scope, now))}
    skip = CLAUDE_ONLY if agent == "codex" else ()
    trial_running = db.execute("""SELECT 1 FROM catalog_choices c JOIN trials t ON c.trial=t.piece
        WHERE c.project=? AND c.enabled=1 AND t.state='running' AND t.choice IS NULL""", (scope,)).fetchone()
    found = []
    for order, entry in enumerate(ENTRIES.values()):
        if entry.id in chosen or entry.id in held or entry.id in skip or entry.detector not in matches:
            continue
        if entry.id in basic_rules.TERMINAL and not (environment.cjk_locale() or "broken-glyphs" in matches):
            continue
        if entry.trial and trial_running:
            continue
        if entry.id == "reply-language" and reply_language_set(scope):
            continue
        found.append((observed(db, scope, entry.detector) is None, order, entry))
    return [entry for _, _, entry in sorted(found, key=lambda item: item[:2])]


def evidence(db, scope, entry, lang):
    """What an offer rests on: what was seen here, then why the piece helps where a source says so."""
    typed = db.execute("SELECT value FROM metadata WHERE key='typed_language'").fetchone()
    seen = texts.observation(entry.detector, observed(db, scope, entry.detector), lang,
                             typed[0] if typed else None, rule=entry.kind == "check")
    return " ".join(filter(None, (seen, texts.reason(entry.id, lang))))


def _offer(db, scope, session, lang, agent):
    now = time.time()
    count, = db.execute("SELECT count(DISTINCT instant) FROM catalog_offer_log WHERE instant>?",
                        (now - 7 * DAY,)).fetchone()
    if count >= WEEKLY_OFFERS:
        return None
    matches = signals(db, scope)
    if "nogit" in matches and "spreadsheets" not in matches and sheets.present(scope):
        db.execute("INSERT OR IGNORE INTO catalog_signals VALUES(?,?)", (scope, "spreadsheets"))
        matches.add("spreadsheets")
    candidates = eligible(db, scope, matches, agent)
    if not candidates:
        return None
    entry = candidates[0]
    row = db.execute("SELECT declines FROM catalog_asks WHERE project=? AND piece=?", (scope, entry.id)).fetchone()
    db.execute("INSERT OR REPLACE INTO catalog_offers VALUES(?,?,?,?)", (scope, entry.id, now, session))
    db.execute("INSERT INTO catalog_offer_log VALUES(?)", (now,))
    db.execute("DELETE FROM catalog_offer_log WHERE instant<?", (now - 30 * DAY,))
    step = min(row[0] if row else 0, len(LATER) - 1)
    shown = texts.shown_language(entry.id, lang)
    return texts.offer(entry, shown, entry.trial, evidence(db, scope, entry, shown), step)


def answer(db, scope, session, prompt):
    """The first prompt after the offer shown at this session's start answers it: "yes" turns the piece
    on, "never" stops offering it, and "later", a bare "no" or a prompt about something else offers it
    again after a wait that grows with each decline (LATER). Only that first prompt counts, so a later
    "yes" to something else cannot turn anything on."""
    rows = db.execute("SELECT piece FROM catalog_offers WHERE project=? AND session=?", (scope, session)).fetchall()
    if not rows:
        return
    db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND session=?", (scope, session))
    lang = texts.language(db)
    pieces = [r["piece"] for r in rows]
    kind = texts.reply_kind(prompt)
    if kind == "yes":
        if pieces == ["test-outcomes"]:
            return {"systemMessage": texts.choose_test(lang)}
        turned = [p for p in pieces if p != "test-outcomes"]
        for piece in turned:
            configure(db, scope, piece, True)
        return _acknowledged(texts.enabled(turned, lang), "and turned on: " + ", ".join(turned))
    if kind == "never":
        for piece in pieces:
            db.execute("""INSERT INTO catalog_asks(project,piece,never) VALUES(?,?,1)
                          ON CONFLICT(project,piece) DO UPDATE SET never=1""", (scope, piece))
        return _acknowledged(texts.never(pieces, lang), "so it is never offered again")
    step = 0
    for piece in pieces:
        step = put_off(db, scope, piece)
    if kind in ("later", "no"):
        return _acknowledged(texts.later(pieces, step, lang), "so it is offered again later")
    return None


def put_off(db, project, piece):
    """Record one more "later" for an offer and return the step of LATER it now waits. A proposal to
    test one of the user's own hooks is kept under the project ''."""
    row = db.execute("SELECT declines FROM catalog_asks WHERE project=? AND piece=?", (project, piece)).fetchone()
    declines = (row[0] if row else 0) + 1
    step = min(declines, len(LATER)) - 1
    db.execute("""INSERT INTO catalog_asks(project,piece,declines,until) VALUES(?,?,?,?)
                  ON CONFLICT(project,piece) DO UPDATE SET declines=excluded.declines, until=excluded.until""",
               (project, piece, declines, time.time() + LATER[step]))
    return step


def _acknowledged(message, what):
    return {"systemMessage": message, "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
            "This reply answered the harness-trials offer shown at the session start, " + what + ". It asks for "
            "nothing else. Acknowledge it in one short sentence in the user's language."}}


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


def command_shape(command):
    """What stays the same between two runs of the same work: the command with paths, numbers and long
    hex ids replaced by placeholders, inside quotes too. Quoted text itself stays: two commit messages
    are two pieces of work, and taking them out made every long `git commit -m` one repeated command."""
    shape = re.sub(r"(?:~|/)[\w./@%+-]*", "P", command)
    shape = re.sub(r"\b[0-9a-f]{7,}\b|\b\d+\b", "N", shape)
    return " ".join(shape.split())


def count_repeats(db, scope, store=False):
    """How many command shapes ran in REPEAT_SESSIONS or more sessions here within REPEAT_WINDOW, the
    evidence a repeated-commands offer shows. `store` keeps it as this project's signal and count."""
    repeated, = db.execute("""SELECT count(*) FROM (SELECT shape FROM catalog_commands WHERE project=? AND instant>=?
                              GROUP BY shape HAVING count(*)>=?)""",
                           (scope, time.time() - REPEAT_WINDOW, REPEAT_SESSIONS)).fetchone()
    if store:
        db.execute("DELETE FROM catalog_signals WHERE project=? AND signal=?", (scope, REPEATED))
        db.execute("DELETE FROM catalog_evidence WHERE project=? AND signal=?", (scope, REPEATED))
        if repeated:
            db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, REPEATED))
            db.execute("INSERT INTO catalog_evidence VALUES(?,?,?,?)", (scope, REPEATED, repeated, time.time()))
    return repeated


def remember_command(db, scope, sid, command):
    """Keep a hash of the shape of a long command this session ran, whether or not repeated-commands
    is on, so an offer can rest on the repeats. Returns the hash and the number of sessions here that
    ran the shape within REPEAT_WINDOW, or None for a command that is not long."""
    if not sid or len(command) < LONG_COMMAND or not COMPOUND.search(command) or SCRIPT_RUN.match(command):
        return None
    shape = hashlib.sha256(command_shape(command).encode()).hexdigest()[:16]
    now = time.time()
    db.execute("DELETE FROM catalog_commands WHERE instant<?", (now - REPEAT_WINDOW,))
    db.execute("""INSERT INTO catalog_commands(project,shape,session,instant) VALUES(?,?,?,?)
                  ON CONFLICT(project,shape,session) DO UPDATE SET instant=excluded.instant""", (scope, shape, sid, now))
    sessions, = db.execute("SELECT count(*) FROM catalog_commands WHERE project=? AND shape=?",
                           (scope, shape)).fetchone()
    count_repeats(db, scope, store=True)
    return shape, sessions


def command_hint(db, scope, sid, shape, sessions):
    """repeated-commands: once a session, tell Claude that the long command it just ran was typed out in
    REPEAT_SESSIONS or more sessions here. A hint after one given in an earlier session records
    "returned": the command was typed out again instead of run as a script."""
    if sessions < REPEAT_SESSIONS:
        return None
    row = db.execute("SELECT hinted FROM catalog_commands WHERE project=? AND shape=? AND session=?",
                     (scope, shape, sid)).fetchone()
    if not row or row[0]:
        return None
    earlier = db.execute("SELECT 1 FROM catalog_commands WHERE project=? AND shape=? AND session<>? AND hinted=1",
                         (scope, shape, sid)).fetchone()
    db.execute("UPDATE catalog_commands SET hinted=1 WHERE project=? AND shape=? AND session=?", (scope, shape, sid))
    record(db, scope, REPEATED, "returned" if earlier else "shown")
    return f"This long command has now been typed out in {sessions} sessions in this project. {REPEAT_INSTRUCTION}"


def operational_signals(db, scope, event):
    """Count what this hook event shows about the work here, so an offer can say what it rests on."""
    name = event.get("hook_event_name")
    prompt = event.get("prompt") or ""
    tool = event.get("tool_name")
    matches = []
    if name == "PreCompact":
        matches.append("compact")
    elif name == "PreToolUse" and tool == "Agent":
        matches.append("subagents")   # the subagent pieces are offered once this project uses one
    elif name == "PreToolUse" and tool == "Bash":
        matches.append("commands")    # dangerous-command is offered once Claude runs commands here
    elif name == "UserPromptSubmit":
        texts.remember(db, prompt)
        if workflows.BUG.search(prompt):
            matches.append("debugging")
        if BROKEN_GLYPHS.search(prompt):
            matches.append("broken-glyphs")
        if workflows.COMMIT.search(prompt):
            matches.append("commit")
        if SHEET_WORDS.search(prompt):
            matches.append("spreadsheets")
    elif name == "PostToolUse":
        path = (event.get("tool_input") or {}).get("file_path") or ""
        if Path(path).suffix.lower() in sheets.SUFFIXES:
            matches.append("spreadsheets")
    if not matches:
        return
    if name == "PreToolUse":
        # A protection decides right after this: a busy registry costs the count, never the decision.
        db.execute("PRAGMA busy_timeout = 200")
    try:
        for signal in matches:
            db.execute("INSERT OR IGNORE INTO catalog_signals VALUES(?,?)", (scope, signal))
            db.execute("""INSERT INTO catalog_evidence VALUES(?,?,1,?) ON CONFLICT(project,signal)
                          DO UPDATE SET count=count+1, last=excluded.last""", (scope, signal, time.time()))
    finally:
        if name == "PreToolUse":
            db.execute("PRAGMA busy_timeout = 10000")


APP = (Path(__file__).resolve().parent / "app.py").as_posix()


def history_hint(scope):
    run = f'"{Path(sys.executable).as_posix()}" -X utf8 -B "{APP}" history'
    where = f'--project "{Path(scope).as_posix()}"'
    return (f"file-history keeps earlier versions of the files in this folder. To put every file back as it was "
            f"before the last turn that changed them, run: {run} undo {where}. To see the latest turns and the "
            f"files each changed: {run} changes {where}; to undo the turn N changes back, add --steps N. To list kept "
            f"versions: {run} list {where} [--file PATH]. To restore one: {run} restore VERSION {where}. Each keeps "
            "the current content first, so it can be undone too, and asking again changes nothing more. Tell the user "
            "in plain words which files you restored, and name any file it left as unknown."
            + (" In PowerShell, start the command with & ." if os.name == "nt" else ""))


def language_hint(typed):
    lang = LANGUAGES[typed]
    return (f"The user writes {lang}. Reply in {lang}, and write documents for the user in {lang} unless they "
            "ask for another language. Keep code, commands, file names and quoted text as they are.")


def _relative(scope, path):
    try:
        return Path(path).resolve().relative_to(Path(scope)).as_posix()
    except (OSError, ValueError):
        return Path(path).name


def _sheet_files(scope):
    found = history.walk(scope, 1.5)
    if found is None:
        return None
    return {rel: [stat.st_mtime_ns, stat.st_size] for rel, _, stat in found
            if stat and Path(rel).suffix.lower() in sheets.SUFFIXES}


def sheet_check(db, scope, sid, event):
    """Facts about the spreadsheets one tool call changed, against their content when the prompt
    arrived when file-history copied the folder at that prompt, as one hint; None when none
    changed. Files are parsed before anything is written, so no write lock waits on a parse."""
    tool = event.get("tool_name")
    data = event.get("tool_input") or {}
    targets, baseline_now = [], None
    if tool in protection.EDIT_TOOLS:
        path = data.get("file_path") or data.get("notebook_path")
        if path and Path(path).suffix.lower() in sheets.SUFFIXES:
            targets.append(Path(event.get("cwd") or scope) / path)
    elif tool == "Bash":
        # No baseline: the folder proved too large to scan within budget, so skip the walk.
        baseline = workflows.get(db, scope, sid, "sheet-baseline")
        if baseline is None:
            return None
        baseline_now = _sheet_files(scope)
        if baseline_now is not None:
            targets = [Path(scope) / rel for rel in
                       sorted(r for r, mark in baseline_now.items() if baseline.get(r) != mark)[:5]]
    mark = workflows.get(db, scope, sid, "history-mark")
    if mark is not None and mark != history.latest_mark(db, scope):
        mark = None   # another prompt's copy, or file-history did not copy the folder at this one
    lines, kinds = [], []
    for target in targets:
        after = sheets.summary(target)
        if after is None:
            continue
        relative = _relative(scope, target)
        kept = history.at_mark(db, scope, relative, mark) if mark is not None else None
        before = sheets.summary_of(kept, relative) if kept is not None else None
        lines.append("- " + relative + ": " + " | ".join(sheets.totals(after, before)))
        found = sheets.findings(relative, after, before)
        lines += ["  - " + sentence for _, sentence in found]
        kinds += ["found:" + kind for kind, _ in found] or ["checked"]
    if tool == "Bash":
        workflows.put(db, scope, sid, "sheet-baseline", baseline_now)
    for kind in kinds:
        record(db, scope, "spreadsheet-check", kind)
    if not lines:
        return None
    return ("Spreadsheet check after this step (before = when the user's latest message arrived):\n" + "\n".join(lines) +
            "\nTell the user these numbers in plain words, and fix any change they did not ask for.")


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
    """The enabled pieces' answer to one hook event. `skip` names pieces an agent cannot run.
    A protection's denial is decided before any side effect, and a failing side effect never costs
    a denial or another piece's hint."""
    name = event.get("hook_event_name")
    sid = event.get("session_id")
    if not sid:
        return
    scope = scope_for(db, event.get("cwd") or Path.cwd())
    tool = event.get("tool_name")
    if name == "PreToolUse" and tool in protection.EDIT_TOOLS:
        tool_input = event.get("tool_input") or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if path:
            target = (Path(event["cwd"]) / path).resolve()
            scope = scope_for(db, next(p for p in target.parents if p.is_dir()))
    quietly(operational_signals, db, scope, event)
    repeat = None
    if name == "PostToolUse" and tool == "Bash":
        # Counted in every project, piece on or not: a registry busy with file-history's copy costs this
        # count, never a wait of the connection's 10 seconds after each long command.
        db.execute("PRAGMA busy_timeout = 200")
        try:
            repeat = quietly(remember_command, db, scope, sid, (event.get("tool_input") or {}).get("command") or "")
        finally:
            db.execute("PRAGMA busy_timeout = 10000")
    enabled = {r[0] for r in db.execute("SELECT piece FROM catalog_choices WHERE project=? AND enabled=1", (scope,))}
    active = [p for p in sorted(enabled) if p in ENTRIES and p not in skip]
    if name == "PreToolUse":
        return _before_tool(db, scope, sid, event, active)
    hints = []
    if name == "UserPromptSubmit" and "send-guard" in active:
        # First: a later piece's failure must not leave the previous prompt's send approval standing.
        # Each write is committed at once: a later error rolls back the hook's open transaction.
        workflows.put(db, scope, sid, "send-allowed", False)
        db.commit()
        outbound.remember(db, scope, sid, event)
        db.commit()
    for piece in active:
        entry = ENTRIES[piece]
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
        if name == "PostToolUse" and piece == "spreadsheet-check":
            hint = quietly(sheet_check, db, scope, sid, event)
            if hint:
                hints.append(hint)
        if piece == REPEATED and repeat:
            hint = quietly(command_hint, db, scope, sid, *repeat)
            if hint:
                hints.append(hint)
        if name == "UserPromptSubmit":
            prompt = event.get("prompt") or ""
            if piece == "file-history":
                saved = quietly(history.sync, db, scope, "prompt", True, sid)
                # The spreadsheet check compares with this prompt's copy, and only with it.
                quietly(workflows.put, db, scope, sid, "history-mark",
                        history.latest_mark(db, scope) if saved is not None else None)
                if saved:
                    quietly(record, db, scope, piece, "kept")
                if UNDO.search(prompt):
                    hints.append(history_hint(scope))
            if piece == "spreadsheet-check":
                # One scan per prompt; a folder that once proved too large stays unscanned this session.
                if not workflows.get(db, scope, sid, "sheet-too-large"):
                    found = _sheet_files(scope)
                    workflows.put(db, scope, sid, "sheet-baseline", found)
                    if found is None:
                        workflows.put(db, scope, sid, "sheet-too-large", True)
                if SHEET_WORDS.search(prompt) and not workflows.get(db, scope, sid, "sheet-instructed"):
                    workflows.put(db, scope, sid, "sheet-instructed", True)
                    hints.append(SHEETS_INSTRUCTION)
                    record(db, scope, piece, "shown")
            if piece == "reply-language" and texts.written(prompt) in LANGUAGES:
                hints.append(language_hint(texts.written(prompt)))
            if (piece in (ANSWER.id, "plain-words") or (piece == "commit-review" and workflows.COMMIT.search(prompt)) or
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


def _before_tool(db, scope, sid, event, active):
    """PreToolUse: every protection decides first and the first denial returns, its record written
    when the database allows; file-history copies an edit target only for a call that goes ahead."""
    tool = event.get("tool_name")
    for piece in active:
        reason = None
        if tool == "Agent" and piece == "subagent-questions":
            result = subagents.escape_sentence(event)
            if result:
                quietly(record, db, scope, piece, "appended")
                return result   # no other piece judges an Agent call
            continue
        if tool == "Bash" and piece in ("secret-before-push", "dangerous-command", "main-checkout"):
            reason = protection.bash_check(piece, event)
        if tool == "Bash" and piece == "subagent-readonly":
            reason = subagents.persist_check(event)
        if tool in protection.EDIT_TOOLS and piece == "protected-write":
            reason = protection.protected_write(event, scope)
        if piece == "send-guard":
            reason = outbound.check(db, scope, sid, tool)
        if reason:
            db.execute("PRAGMA busy_timeout = 1000")   # the denial must not wait long on its record
            quietly(record, db, scope, piece, "block")
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": reason}}
    if tool in protection.EDIT_TOOLS and "file-history" in active:
        data = event.get("tool_input") or {}
        target = data.get("file_path") or data.get("notebook_path")
        if target and quietly(history.keep_target, db, scope, Path(event.get("cwd") or scope) / target):
            quietly(record, db, scope, "file-history", "kept")
    return None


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
    scope = scope_for(db, args.project)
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
