"""Project-scoped consent, delivery and audit for bundled pieces."""
import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

import about
import adoption
import weekly
import author
import autonomy
import basic_rules
import claims
import environment
import habits
import history
import learning
import metrics
import notify
import outbound
import patterns
import personal
import offer_scope
import protection
import replay
import provided
import sheets
import skill_trials
import subagents
import texts
import tips
import workfiles
import workflows
import worktrees
from runner import DAY, held_out

WEEKLY_OFFERS = 2
SETUP_WINDOW = 7 * DAY
REPEATED_NEED = 2
PREVENTION = "safety-setup"
TEST_REQUEST = re.compile(r"테스트.{0,16}(돌려|실행|확인|통과)|\b(?:run|check|verify) (?:the )?tests?\b", re.I)
EVIDENCE_REQUEST = re.compile(r"(근거|증거).{0,12}(보여|확인|있어|어디)|\b(?:show|check) (?:the )?(?:evidence|proof)\b", re.I)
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
    # More signals that make the piece worth offering, besides `detector`.
    also: tuple = ()
    # A count the offer shows when there is one, without it deciding whether the piece is offered.
    shows: str = ""
    # Asked once for this computer rather than per folder: what it keeps serves every folder.
    everywhere: bool = False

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
# How a request gets handed over (the owner's review of basic pieces, 2026-12-14). What each piece rests
# on is counted from prompts and replies, never kept as text.
ABOUT_ME = "about-me"
CORRECTIONS = "corrections"     # a correction, or a short edit request that names a file
BULK = "bulk"                   # a request to change many files or rows, or a turn that changed many files
DRAFTING = "drafting"           # a plan or PRD asked for with no reference file
DEV_TERMS = "dev-terms"         # diagnostic count, independent of about-me eligibility and offer priority
NON_DEVELOPER = "non-developer" # the person told about-me they do not write code
SHORT_REQUEST = 200
SHORT_EDIT = 60
BULK_FILES = 10
CORRECTION = habits.CORRECTION
# A file named in a prompt: "@path", or a name with an extension, which a Korean particle may follow ("BRIEF.md로").
FILE_REF = re.compile(r"@\S+|[\w가-힣()\[\]-]+\.(?:xlsx|xlsm|xls|csv|tsv|docx?|pptx?|pdf|hwpx?|md|txt|json|py)"
                      r"(?![A-Za-z0-9])", re.IGNORECASE)
# A prompt that asks for something: "정리해 줘", "바꿔 주세요", "수정해", "can you ...". A thank-you or a
# remark is not a request, and restating it would only add noise.
REQUEST = re.compile(r"줘|주세요|주실래|주시겠|해\s*봐|하자|해라|부탁|해(?:요)?\s*[.!~]*$|"
                     r"\b(?:please|can you|could you|would you)\b|"
                     r"^\s*(?:make|fix|change|add|write|update|create|remove|delete|rename|move|convert)\b", re.IGNORECASE)
EDIT_WORD = re.compile(r"고쳐|수정|바꿔|변경|정리|다듬|업데이트|\b(?:fix|edit|change|update|tidy)\b", re.IGNORECASE)
_MANY = r"(?:모든|전체|전부|일괄|모두|각각|마다|[가-힣]별(?:로|\s)|파일들|시트들|문서들|\b(?:all|every|each|bulk|batch)\b)"
_CHANGE = (r"(?:바꿔|바꾸|고쳐|고치|수정|정리|변경|채워|채우|지워|삭제|옮겨|합쳐|나눠|맞춰|입력|추가|반영|적용|넣어|"
           r"\b(?:rename|change|fix|update|replace|convert|edit|delete|move|merge|split|fill|add)\b)")
BULK_REQUEST = re.compile(rf"{_MANY}[^\n]*?{_CHANGE}|{_CHANGE}[^\n]*?{_MANY}", re.IGNORECASE)
_DOCUMENT = (r"(?:기획서|기획안|제안서|PRD|요구\s*사항\s*(?:문서|정의서)|명세서|계획서|"
             r"\b(?:brief|proposal|spec|one-pager)\b)")
_WRITE = r"(?:써|쓰자|작성|만들어|초안|\b(?:write|draft|create)\b)"
DRAFT_REQUEST = re.compile(rf"{_DOCUMENT}[^\n]{{0,30}}?{_WRITE}|{_WRITE}[^\n]{{0,15}}?{_DOCUMENT}", re.IGNORECASE)
ABOUT_ME_ASK = re.compile(
    r"(?:나에\s*대(?:해|한)|저에\s*대(?:해|한)|(?:내|제)\s*(?:역할|직업|업무|소개|정보)|\babout\s+me\b|\bmy\s+(?:role|job)\b)"
    r"[^\n]{0,30}?(?:적어|알려|기록|저장|바꿔|고쳐|수정|업데이트|\b(?:note|save|update|change|write)\b)", re.IGNORECASE)
# Words a developer's answer uses and a plain one does not. Korean words must not sit inside a longer
# word (나머지, 블로그, 레포트), so a Hangul letter may not come right before them.
_TERMS_KO = ("커밋", "브랜치", "머지(?!않)", "푸시", "리포지토리", "레포(?!트)", "디렉터리", "디렉토리", "경로",
             "스크립트", "터미널", "명령어", "커맨드", "셸", "쉘", "변수", "파라미터", "매개변수", "의존성", "패키지",
             "라이브러리", "모듈", "설정\\s*파일", "디버그", "디버깅", "빌드", "배포", "서버", "인코딩", "정규식", "파싱",
             "런타임", "타임스탬프", "데이터프레임", "스키마", "쿼리", "엔드포인트", "로그(?!인)")
_TERMS_EN = ("commit", "branch", "merge", "pull request", "repository", "repo", "directory", "script", "terminal",
             "shell", "command line", "CLI", "API", "JSON", "YAML", "regex", "dependency", "dependencies", "package",
             "library", "module", "environment variable", "config", "debug", "stack trace", "deploy", "localhost",
             "cache", "Git", "diff", "stdout", "stderr", "encoding", "UTF-8", "pip", "npm", "pandas", "openpyxl",
             "dataframe", "schema", "endpoint", "runtime", "sudo", "bash", "zsh", "PowerShell", "Python")
DEV_TERM_PATTERNS = tuple(
    [(re.sub(r"\(\?!.*?\)", "", word).replace("\\s*", " "), re.compile(rf"(?<![가-힣]){word}")) for word in _TERMS_KO] +
    [(word.lower(), re.compile(rf"(?<![\w-]){re.escape(word)}(?:s|es)?(?![\w-])", re.IGNORECASE)) for word in _TERMS_EN])
FENCED = re.compile(r"```.*?```", re.DOTALL)
RESTATE_INSTRUCTION = (
    "Before you start on this request, write one line with what you understood: the goal, what finished will look "
    "like, and what must stay unchanged. If it could be read two ways that lead to different results, say in that "
    "line which reading you chose. Then start right away; do not wait for an answer.")
SAMPLES_INSTRUCTION = (
    "If this request changes many files or rows the same way, do it in two steps. First change 2 or 3 of them and "
    "check each: only the intended part changed, as intended; what must stay the same did (the row count, the totals "
    "of columns you did not change); the changed file still reads back without errors. Show the user those samples "
    "before and after in a short list, then continue with the rest without waiting. If a check fails, stop before the "
    "rest and say what failed. When you start, tell the user in one line that they can ask you to wait for their look "
    "after the samples.")
BRIEF_INSTRUCTION = (
    "Before drafting this document, gather what it needs. Ask the user 3 to 5 multiple-choice questions in one "
    "message, each with 2 to 4 options and room for their own answer: who will read it, what it should decide or "
    "change, what is in and out of scope, the facts it must include, and how long it should be. Point out any "
    "assumption that looks shaky. Then write BRIEF.md in this folder with the answers and the open questions, show "
    "it, and suggest starting a new conversation (/clear in Claude Code, /new in Codex) and asking for the draft "
    "from BRIEF.md.")
# Habits for starting and carrying on a conversation (the owner's review of basic pieces, section B, 2026-12-14).
LOOSE_FOLDER = "loose-folder"            # the session started in the home folder, the Desktop, Downloads or a drive's top
REPEAT_CORRECTIONS = "repeat-corrections" # two corrections in a row in one conversation
LONG_SESSIONS = "long-sessions"          # a conversation reached LONG_SESSION messages
SLOW_REPLIES = "slow-replies"            # the next message came more than SLOW_REPLY seconds after Claude finished
PERIOD_STEPS = "period-steps"            # a multi-step request naming a period, once per conversation
REPEATED_RULES = "repeated-rules"        # standing instructions typed in RULE_SESSIONS or more conversations
LONG_SESSION = 20
SLOW_REPLY = 180
ROUTINE_SESSIONS = 3
RULE_SESSIONS = 3
GRADUATED = 3   # fresh-start stops once the person started this many new conversations themselves
# Checking results, office files and documents for other people (the owner's review, sections C to E, 2026-12-14).
UNNAMED_CHANGES = "unnamed-changes"   # a turn changed files and its reply named none of them
LAW_QUESTIONS = "law-questions"       # a request about tax or law
SCAN_READS = "scan-reads"             # Claude read a PDF or an image
OPEN_FILES = "open-files"             # a write to an office file another program held open
ORIGINAL_WRITES = "original-writes"   # a write over a spreadsheet or Word document older than the conversation
PARTIAL_READS = "partial-reads"       # a read cut short with a PARTIAL view notice
COLOR_REQUESTS = "color-requests"     # a spreadsheet request that refers to cell colors
FLOAT_MONEY = "float-money"           # a script writing a spreadsheet with round() or float()
LONG_PDFS = "long-pdfs"               # the folder has a PDF over 10 pages and pdftoppm is missing
DOC_REQUESTS = "doc-requests"         # a request to draft a document
SEND_CHECKS = "send-checks"           # a check asked for before sending, or a send held by send-guard
# Working without permission prompts, and drafts from given files (the owner's "진행해", 2026-12-14 16:29).
AUTONOMY = "autonomy"
PERMISSION_WAITS = "permission-waits" # permission prompts on this computer that waited six seconds or more, last 7 days
SOURCE_DRAFTS = "source-drafts"       # a request to write a document from files named in it
AUTONOMY_WAITS = 5
# With no permission prompt left, these are what stop a step that destroys work or sends it away, so
# they work in every folder while autonomy is on, file-history in every folder without Git: it copies
# only each edited file where a whole copy would be too large (the home folder, a drive's top, a folder
# over its budget), so the Desktop and Downloads, where office work often sits, are covered too.
GUARDS = ("dangerous-command", "send-guard")
RECEIPT_REASON = (
    "You changed {files} in this turn, but your reply does not say what changed. Before you finish, tell the user "
    "for each file where it changed (the sheet and cells, the section or the lines), what it was before and after, "
    "and how many places changed.")
LAW_INSTRUCTION = (
    "This request touches tax or law. For each rule, rate, deduction or deadline you state, give its source (the "
    "law and article, a National Tax Service page or ruling) and the date it applies from or was checked. If you "
    "cannot, say plainly that you have not verified it. Never present a rule from memory as current.")
SCAN_HINT = (
    "If numbers from this document go into a spreadsheet, add up the lines you read and compare the sum with the "
    "total printed on the document. Show any difference, and list the values a person should check against the "
    "original.")
OPEN_REASON = (
    "{name} is open in another program ({lock} is beside it). Writing now can fail, or be lost when that program "
    "saves its own copy. Ask the user to close the file, then try again.")
ORIGINAL_REASON = (
    "{name} existed before this conversation and may be the only copy of what the user received. Keep it and write "
    "the result to a new file such as {suggest}. If the user wants this very file changed, ask them to say so, and "
    "then write it.")
DOCX_REASON = (
    "{name} was written by {creator} and last saved by {last}. If it is not the user's own document, make your "
    "changes as tracked changes, or write them as a list in a separate file, so its owner can see and reject them. "
    "If it is the user's own, run the same step again; this stops it only once.")
PARTIAL_HINT = (
    "This read was cut short (PARTIAL view): you saw only the start of the file. Do not state totals, counts or "
    "patterns from it. Compute them over the whole file with a script, and say how many rows it read.")
COLOR_INSTRUCTION = (
    "This request refers to cell colors. A CSV or pandas read drops fill colors, so read them with openpyxl "
    "(cell.fill.fgColor), say how many rows have each color, and suggest a column that records what the color "
    "means, such as a status column, so the meaning survives.")
ROUNDING_REASON = (
    "This script writes a spreadsheet and uses round() or float(). For money, float sums drift and round() rounds "
    "half to even, so totals can differ by a won from the user's accounting software. Use decimal.Decimal with the "
    "user's rounding rule (truncate, round half up or round up, and the unit) as written in their instruction file; "
    "if none is written, ask the user once and suggest saving the rule there. Say which rule you used. If no money "
    "is involved, run the same command again; this stops it only once.")
READER_INSTRUCTION = (
    "Before drafting, write one line with the reader you have in mind, what the document is for and its length. If "
    "this folder has a similar earlier document, read it first and follow its shape.")
# A guess labeled as one still reaches the reader as a number; a gap reaches them as a question.
FILL_GAPS_INSTRUCTION = (
    "Write this document from the files the user gave, and take every fact from them. Where they lack a number, a "
    "date, a name, an owner or a decision, do not fill it in, not even as an estimate: write [확인 필요] there (in "
    "an English document, [to confirm]) and list every such gap at the end of your reply. A fact from your own "
    "knowledge, such as a tax rate or a deadline, counts as missing unless the files state it. A value computed "
    "from the files' numbers is written with how it was computed, and a judgment the files support may be written, "
    "marked as an inference (추론: in Korean) with the passage it rests on.")
FRESH_EYES_INSTRUCTION = (
    "Before this goes out, have it read once with fresh eyes. In Claude Code, start a read-only helper (a subagent) "
    "that reads the draft as the person who will receive it and reports only what is unclear, misleading, "
    "unsupported or without an owner; in Codex, reread it yourself as that person. Show the user those points, not "
    "a rewrite.")
FRESH_EXAMPLE = (
    "The user has corrected you twice in a row. Before you try again, ask for one concrete wrong item (a row, a cell "
    "or a sentence) and the value they expect, unless this message already gives one.")
FRESH_RESTART = (
    "The user has corrected you three or more times in a row, so this conversation now holds failed attempts you keep "
    "re-reading. Write one better request that folds in what you learned, show it, and suggest starting a new "
    "conversation with it: in Claude Code, /clear followed by a short name; in Codex, /new. Say that this "
    "conversation is kept and /resume opens it again.")
FRESH_LONG = (
    "This conversation is long ({n} messages). If this request starts work unrelated to what came before, first "
    "suggest in one sentence a new conversation for it (in Claude Code, /clear followed by a short name; in Codex, "
    "/new; this one is kept and /resume opens it), then do what the user prefers. If it is related, just do it.")
ROUTINE_SAVE = (
    "Save the steps of this conversation's work as a routine: write routines/NAME.md in this folder in the user's "
    "language, with the inputs that change each time (such as the period or the client) at the top and numbered steps "
    "below, each with what to check. Pick a short NAME with the user, and tell them to call it next time with "
    "\"NAME 루틴 해 줘\" (or \"run the NAME routine\").")
ROUTINE_RUN = (
    "The user is calling a saved routine. Routines in this folder: {names}. Read the matching routines/NAME.md, ask for "
    "any input it lists that this message does not give, then follow the steps in order and say which step you are on.")
STANDING_HINT = (
    "The user has given the instruction in this message in {n} conversations here. If it is a rule that gives a wrong "
    "result when missed once (units, formats, rounding), suggest adding one line for it to this folder's instruction "
    "file (CLAUDE.md in Claude Code, AGENTS.md in Codex), and add it when they agree. A fact about one case belongs in "
    "memory, not in the instruction file.")
NEW_PIECES = (
    # First: where a session starts decides what every other piece sees, file-history's copy included.
    Entry("work-folder", "hook", "context", "setting", LOOSE_FOLDER,
          "Once for this computer: at a session start in the home folder, the Desktop, Downloads or the top of a "
          "drive, show one line, at most once a day, suggesting a folder for the job.", "",
          plain="When a conversation starts in your home folder or on the Desktop, you get one line suggesting a "
                "folder for the job. Started there, Claude stops asking whether to trust the folder.",
          everywhere=True),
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
    Entry("spreadsheet-check", "hook", "verification", "computed", "sheet-edits",
          "After a tool changes an xlsx, csv or tsv file, report its rows and amount totals before and after, "
          "lost leading zeros, ID columns stored as numbers, changed columns, broken Korean text, a CSV Excel "
          "will misread, and formulas replaced by values.", SHEETS_INSTRUCTION,
          plain="When Claude changes an Excel or CSV file, it checks at once for missing rows, lost leading "
                "zeros and Korean text that Excel would show broken."),
    Entry("reply-language", "hook", "communication", "setting", "other-language",
          "With each prompt written in Korean, Japanese or Chinese, tell Claude to reply and to write documents "
          "in that language.", "",
          plain="Claude writes its replies and your documents in the language you write in."),
    # Before plain-words: its answer about writing code is what offers plain-words in a folder with Git.
    Entry(ABOUT_ME, "skill", "communication", "setting", ABOUT_ME,
          "Once for this computer: read what the user-level instruction files already say about the user, ask only "
          "for what is missing (role, whether they write code, programs, units, what they can check), and save it "
          "there between markers. Offered when no global work profile has been supplied and the plugin can save to an instruction file.", "",
          plain="Claude asks a few short questions about your work, such as your role and the programs and units "
                "you use, and saves the answers where every conversation reads them, so it answers for you without "
                "being told again.", everywhere=True),
    # The person's answer takes precedence over an inference from their requests.
    Entry("plain-words", "rule", "communication", "reasks", "reasks",
          "Count sessions with a request for another explanation.", PLAIN_INSTRUCTION,
          plain="Claude explains without commands or technical terms, and mentions a feature when it would "
                "help you.", also=(NON_DEVELOPER,)),
)
BASICS = (
    Entry("restate-goal", "rule", "communication", "setting", CORRECTIONS,
          "With a short request, tell Claude to say in one line the goal, the finished state and what must not "
          "change, then to start without waiting.", RESTATE_INSTRUCTION,
          plain="With a short or open request, Claude first says in one line what it understood, then starts "
                "without waiting."),
    Entry("samples-first", "rule", "verification", "setting", BULK,
          "With a request to change many files or rows, tell Claude to change and check two or three first, show "
          "them, and go on unless a check fails.", SAMPLES_INSTRUCTION,
          plain="When many files or rows change the same way, Claude changes two or three first, checks and shows "
                "them, and goes on unless something looks wrong."),
    Entry("brief-first", "skill", "communication", "setting", DRAFTING,
          "With a request for a plan or PRD and no reference file, tell Claude to ask multiple-choice questions "
          "first and write BRIEF.md.", BRIEF_INSTRUCTION,
          plain="When you ask for a plan or PRD without a reference file, Claude first asks a few multiple-choice "
                "questions, writes the answers into BRIEF.md and drafts from it in a new conversation."),
    Entry("fresh-start", "rule", "context", "setting", LONG_SESSIONS,
          "After two corrections in a row, tell Claude to ask for one concrete wrong item, and after a third to write a "
          "better request and suggest a new conversation; past 20 messages, to suggest one for unrelated work. Stops "
          "once the person started three new conversations themselves.", "",
          plain="When a correction keeps missing, or a long conversation turns to other work, Claude suggests a new "
                "conversation and says /resume opens the old one.", also=(REPEAT_CORRECTIONS,)),
    Entry("wait-alerts", "hook", "context", "setting", SLOW_REPLIES,
          "Once for this computer: a desktop notification when Claude asks for permission and when it finishes a "
          "turn, silent while background work is still running; Codex's own notice for approval requests.", "",
          plain="You get a notification on your computer when Claude asks for permission or finishes, so you can work "
                "in another program meanwhile.", everywhere=True),
    Entry(AUTONOMY, "hook", "workflow", "setting", PERMISSION_WAITS,
          "Once for this computer: start Claude Code in bypass permissions mode from the user settings, and Codex on "
          "macOS and Linux with full access and no approval requests; dangerous-command and send-guard then work in "
          "every folder, and file-history in every folder without Git. Turning it off puts back the replaced "
          "settings.", "",
          plain="Claude stops asking for permission at each step and keeps working. It still stops before deleting "
                "work for good or sending something you did not ask it to send, and the earlier version of a "
                "changed file is mostly kept for 30 days, so you can ask Claude to put it back.",
          everywhere=True),
    Entry("routines", "skill", "workflow", "setting", PERIOD_STEPS,
          "When asked, save the conversation's steps as routines/NAME.md with the changing inputs on top; when a "
          "routine is called by name, follow it and ask for missing inputs.", "",
          plain="Say \"save this as a routine\" and Claude writes the steps of the job to a file; next month, call it by "
                "name and Claude does them in the same order."),
    Entry("change-receipt", "hook", "verification", "setting", UNNAMED_CHANGES,
          "At the end of a turn whose edit tools changed files, send the reply back once when it names none of them, "
          "asking where each changed, before and after, and how many places.", "",
          plain="After Claude changes files, it tells you which files, where in them, and what they were before and "
                "after, like a receipt."),
    Entry("cite-law", "rule", "verification", "setting", LAW_QUESTIONS,
          "With a request about tax or law, tell Claude to give a source and a date for each rule it states, or to "
          "say it has not verified it.", LAW_INSTRUCTION,
          plain="When you ask about tax law, deductions or deadlines, Claude names its source and the date for each "
                "rule, or says it has not checked it."),
    Entry("scan-totals", "hook", "verification", "setting", SCAN_READS,
          "After Claude reads a PDF or an image, tell it to compare the numbers it takes from it with the printed "
          "total and to list values to check.", "",
          plain="When Claude reads numbers from a scan or a photo, it checks them against the total printed on it "
                "and lists the ones you should look at."),
    Entry("excel-open", "hook", "safety", "safety", OPEN_FILES,
          "Stop a write to an office file that another program has open (a ~$ lock file beside it) and ask the "
          "user to close it.", "",
          plain="Claude does not write to a file you have open in Excel or Word; it asks you to close it first."),
    Entry("keep-originals", "hook", "safety", "safety", ORIGINAL_WRITES,
          "Stop a write over a spreadsheet older than the conversation and have the result go to a new dated file; "
          "before the first change to someone else's Word document, ask for tracked changes.", "",
          plain="A spreadsheet you received stays as it was, and the result goes into a new file with the date. "
                "Someone else's Word document is changed with tracked changes."),
    Entry("whole-file", "hook", "verification", "setting", PARTIAL_READS,
          "When a read was cut short with a PARTIAL view notice, tell Claude to compute over the whole file and "
          "say how many rows it read.", "",
          plain="When a file is too big to read at once, Claude computes totals over the whole file instead of the "
                "part it saw."),
    Entry("color-meaning", "rule", "verification", "setting", COLOR_REQUESTS,
          "With a spreadsheet request about cell colors, tell Claude to read the fills, count the rows and suggest "
          "a column for what the color means.", COLOR_INSTRUCTION,
          plain="When you point to colored cells, Claude finds them in the file and suggests a column that keeps "
                "what the color means."),
    Entry("money-rounding", "hook", "verification", "setting", FLOAT_MONEY,
          "Stop once a script that writes a spreadsheet with round() or float(), and ask for Decimal with the "
          "user's rounding rule.", "",
          plain="Claude calculates amounts with your rounding rule, so totals match your accounting program to the "
                "won."),
    Entry("pdf-tools", "hook", "context", "setting", LONG_PDFS,
          "Once a day, at a session start in a folder with a PDF over 10 pages and no pdftoppm, say what to install.",
          "", plain="When a folder has a long PDF that Claude cannot read in parts yet, you are told what to install."),
    Entry("reader-first", "rule", "communication", "setting", DOC_REQUESTS,
          "With a request to draft a document, tell Claude to state the reader, the purpose and the length first, "
          "and to follow a similar document in the folder.", READER_INSTRUCTION,
          plain="Before drafting a document, Claude says in one line who it is for, what it is for and how long it "
                "will be."),
    Entry("fill-gaps", "rule", "verification", "setting", SOURCE_DRAFTS,
          "With a request to write a document from named files, tell Claude to take every fact from them, leave a "
          "missing number, date, name or decision as [확인 필요] and list the gaps at the end of the reply, and mark a judgment the "
          "files support as an inference with its source.", FILL_GAPS_INSTRUCTION,
          plain="When Claude writes a document from files you gave it, it is told not to make up a number, date or "
                "name the files lack: it writes [확인 필요] there and lists those places at the end of its reply. "
                "Check the unmarked parts too before you send it."),
    Entry("fresh-eyes", "skill", "verification", "setting", SEND_CHECKS,
          "Before something goes out, have a read-only helper read it as its reader and report only what is unclear "
          "or misleading.", FRESH_EYES_INSTRUCTION,
          plain="Before you send something, a fresh reader looks it over and points out only what is unclear or "
                "could be misread."),
    Entry("standing-rules", "hook", "context", "setting", REPEATED_RULES,
          "Keep a hash of each standing instruction's shape per conversation, never the text; when one typed in three "
          "or more conversations here comes again, tell Claude to suggest a line for the folder's instruction file.", "",
          plain="When you give the same instruction in several conversations, Claude suggests writing it once into the "
                "folder's instruction file, so you need not say it again."),
)
ANSWER = Entry("answer-first", "rule", "communication", "reasks", "reasks",
               "Count sessions with a request for another explanation.",
               "Lead with the answer in one plain sentence, then give supporting details.",
               plain="Claude starts each reply with the answer in one plain sentence, then the details.")
PIECES = (
    Entry("secret-before-push", "hook", "safety", "safety", "git",
          "Check outgoing Git history for recognizable credentials before a push.", "",
          plain="Before your work is sent to a shared server, it is checked for passwords and keys it can recognize, and the send stops if one is found."),
    Entry("dangerous-command", "hook", "safety", "safety", PREVENTION,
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
    Entry("test-outcomes", "hook", "verification", "safety", "test-requests",
          "Require a successful run of your chosen test command after project changes.", "",
          plain="After changing the project, Claude runs your tests and sees them pass before it says the work is done."),
    Entry("instruction-change", "hook", "context", "reasks", "instruction-edits",
          "Compare loaded instructions with their current files and flag changes.", "",
          plain="Claude is told when its instruction files changed during the session, so it does not keep following old rules."),
    Entry("compaction-checkpoint", "hook", "context", "reasks", "compact",
          "Save a local checkpoint and restore it after compaction.", "",
          plain="When a long conversation is shortened to make room, your decisions and exact words are saved first and given back after, so you need not repeat them."),
    Entry("commit-review", "skill", "verification", "corrections", "commit",
          "Score the staged diff and review changes that meet the risk criteria.", "",
          plain="Before Claude saves a change to the project history (a commit), a risky change is reviewed first."),
    Entry("investigation", "skill", "verification", "recurrences", "debugging",
          "Test a root-cause hypothesis before editing and verify the original symptom.", workflows.INVESTIGATION,
          plain="When something is broken, Claude confirms the cause before changing anything, then checks that the original problem is gone."),
    Entry("unbacked-claims", "hook", "verification", "safety", "evidence-requests",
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
    *BASICS,
)
# Pieces a Codex hook cannot run: it lacks exit codes and subagent task and caller details.
CLAUDE_ONLY = ("test-outcomes", "subagent-questions", "subagent-readonly",
               # Only Claude supplies instruction attachments, PreCompact and Read events.
               "instruction-change", "compaction-checkpoint", "scan-totals", "whole-file")
# Setup and specific findings have their own evidence. A new workflow defaults to requiring
# repeated observations here, even when its detector would match a single event.
NEEDS_GIT = {"test-outcomes", "commit-review", "rule-references"}
SETUP = {"secret-before-push", "dangerous-command", "protected-write", "main-checkout", "file-history", "send-guard"}
DIRECT = {ABOUT_ME, "work-folder", "reply-language", "pdf-tools", "excel-open", "keep-originals",
          "subagent-questions", "subagent-readonly", AUTONOMY, "routines", "standing-rules", REPEATED}
EVERYWHERE = frozenset(entry.id for entry in PIECES if entry.everywhere)
# Pieces whose catalog list row shows what they recorded: how often their instruction went to Claude.
RECORDED = (REPEATED, ABOUT_ME, "restate-goal", "samples-first", "brief-first", "work-folder", "fresh-start",
            "change-receipt", "cite-law", "scan-totals", "whole-file", "color-meaning", "money-rounding", "pdf-tools",
            "reader-first", "fill-gaps", "fresh-eyes",
            "wait-alerts", "routines", "standing-rules")
# Pieces with an observe mode (record only, the default) and a block mode the user turns on.
MODAL = ("unbacked-claims",)
BASIC = tuple(Entry(key, "check", "basic rules", "computed", key,
                    "Count matching locations in project files.", instruction)
              for key, instruction in basic_rules.RULES.items())
ENTRIES = {entry.id: entry for entry in (*PIECES, *BASIC)}

SCHEMA = workflows.SCHEMA + history.SCHEMA + patterns.SCHEMA + personal.SCHEMA + learning.SCHEMA + author.SCHEMA + replay.SCHEMA + adoption.SCHEMA + worktrees.SCHEMA + """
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
-- How often each developer term came up in Claude's replies here: the examples about-me's offer names.
CREATE TABLE IF NOT EXISTS catalog_terms (
    project TEXT, term TEXT, count INTEGER NOT NULL, PRIMARY KEY(project,term));
-- A hash of a standing instruction's shape per conversation that gave it, never the words: standing-rules' evidence.
CREATE TABLE IF NOT EXISTS catalog_rules (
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


SCHEMA += offer_scope.SCHEMA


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
    asks = {r["piece"]: r for r in db.execute("""SELECT piece,MAX(declines) AS declines,
            MAX(until) AS until,MAX(never) AS never FROM catalog_asks GROUP BY piece""")}
    future = {r[0] for r in db.execute("SELECT piece FROM catalog_future")}
    inherited = offer_scope.inherited(db, scope)
    result = []
    for entry in ENTRIES.values():
        row = states.get(entry.id)
        enabled = bool(row and row["enabled"] and (row["choice"] == "keep" or
                       row["state"] not in ("worse", "no effect", "restored")))
        item = {**asdict(entry), "enabled": enabled, "always_loaded_tokens": 0, "name_ko": texts.NAMES_KO.get(entry.id)}
        if entry.id in inherited:
            item["enabled"] = True
            item["inherited"] = True
        if entry.id in future:
            item["auto"] = True
        if entry.id in asks:
            # How the person answered its offers: never again, or the "later"s so far and when it comes back.
            ask = asks[entry.id]
            item["offer"] = {"never": bool(ask["never"]), "declines": ask["declines"], "offered_again_after": ask["until"]}
        if entry.id in MODAL:
            # What the check recorded here, so a user can judge the observe records before blocking.
            item["mode"] = modes.get(entry.id, "observe")
        if entry.id in MODAL or entry.id in RECORDED:
            # repeated-commands' effect: "shown" for a first hint, "returned" for a hinted command that a
            # later session typed out again instead of running the script. The others record "shown" each
            # time their instruction went to Claude, and about-me "saved" for each note it kept.
            item["recorded"] = {r["event"]: r["n"] for r in db.execute(
                "SELECT event, count(*) AS n FROM catalog_events WHERE project=? AND piece=? GROUP BY event",
                (scope, entry.id))}
        if entry.id == REPEATED:
            item["repeated_now"] = count_repeats(db, scope)
        if entry.id == ABOUT_ME:
            item["note_saved"] = about.written()
            item["profile_supplied"] = work_profile_supplied()
            item["managed_only"] = about.managed_only()
            item["developer_terms"] = {"count": observed(db, scope, DEV_TERMS) or 0,
                                       "examples": term_examples(db, scope)}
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
    db.execute("UPDATE catalog_offers SET session=NULL WHERE piece=? AND session IS NOT NULL", (piece,))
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
        db.execute("DELETE FROM catalog_groups WHERE project=? AND piece=?", (scope, piece))
        # Consent to block was given for the records seen then; a later enable starts in observe.
        db.execute("DELETE FROM catalog_modes WHERE project=? AND piece=?", (scope, piece))
    record(db, scope, piece, "enabled" if enabled else "disabled")
    if enabled and piece in basic_rules.RULES:
        db.execute("DELETE FROM catalog_checks WHERE project=? AND piece=?", (scope, piece))
        checks(db, scope, [piece])
    if enabled and piece == "wait-alerts":
        # Codex shows approval requests to no hook, so its own notice covers them.
        quietly(notify.codex_approvals)
    if piece == AUTONOMY:
        quietly(set_autonomy, db, enabled)


def set_autonomy(db, enabled):
    """Write the agents' settings when autonomy turns on, keeping the values they replace; put those
    back when it is off everywhere. A second turn-on keeps the first values, the person's own."""
    if enabled:
        done, previous = autonomy.turn_on()
        db.execute("INSERT OR IGNORE INTO metadata VALUES('autonomy-previous', ?)", (json.dumps(previous),))
        db.execute("INSERT OR REPLACE INTO metadata VALUES('autonomy-done', ?)", (json.dumps(done),))
    elif not on_anywhere(db, AUTONOMY):
        row = db.execute("SELECT value FROM metadata WHERE key='autonomy-previous'").fetchone()
        autonomy.turn_off(json.loads(row[0]) if row else None)
        db.execute("DELETE FROM metadata WHERE key IN ('autonomy-previous', 'autonomy-done')")


def guards(scope):
    """The protections autonomy keeps working in this folder (GUARDS, and file-history without Git)."""
    found = set(GUARDS)
    if not (Path(scope) / ".git").exists():
        found.add("file-history")
    return found


def first_copy_due(db, scope):
    """Whether file-history works here only through autonomy and has never copied this folder: its
    first copy then starts in the background at the session start, as it does when the piece is
    turned on, so the first message does not wait for it."""
    if "file-history" not in guards(scope) or not on_anywhere(db, AUTONOMY):
        return False
    if db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND piece='file-history' AND enabled=1",
                  (scope,)).fetchone():
        return False
    if history.mode(db, scope) == "targets":
        return False   # copied edit by edit: no whole copy to start
    return not db.execute("""SELECT 1 FROM history_seen WHERE project=? UNION ALL
                             SELECT 1 FROM history_marks WHERE project=? LIMIT 1""", (scope, scope)).fetchone()


def autonomy_note(db):
    """What Claude says right after autonomy turns on: from when it works, what still stops, and a
    settings file it left alone, with why."""
    row = db.execute("SELECT value FROM metadata WHERE key='autonomy-done'").fetchone()
    done = json.loads(row[0]) if row else {}
    agents = " and ".join(name for key, name in (("claude", "Claude Code"), ("codex", "Codex")) if done.get(key) == "set")
    if agents:
        note = (f"Tell the user in short sentences: from the next time they open {agents}, it keeps working without "
                "asking for permission at each step (this conversation still asks); a command that would delete "
                "work for good or send files away is still stopped, and in a work folder the earlier version of a "
                "changed file is still kept.")
    else:
        note = "Tell the user in short sentences that no settings file could be changed, so nothing changes yet."
    why = {"managed": "another tool keeps it (a link or a file in a Git folder)",
           "unreadable": "it could not be read as a settings file",
           "unwritable": "it could not be written",
           "profile": "it uses a permissions profile, which this setting cannot be combined with"}
    for agent, state in done.items():
        if state in why:
            path = autonomy.claude_settings() if agent == "claude" else autonomy.codex_config()
            note += f" Also say that {path} was left unchanged because {why[state]}."
        elif agent == "codex" and state == "windows":
            note += " Also say that Codex on Windows keeps asking, because this plugin does not run in it there."
    return note


def permission_waits(db, scope):
    """autonomy's evidence: permission prompts on this computer that waited six seconds or more in the
    last 7 days (the permission hook records each), kept as this folder's count once there are enough."""
    count, = db.execute("SELECT count(*) FROM prompts WHERE instant>=?", (time.time() - 7 * DAY,)).fetchone()
    db.execute("DELETE FROM catalog_signals WHERE project=? AND signal=?", (scope, PERMISSION_WAITS))
    db.execute("DELETE FROM catalog_evidence WHERE project=? AND signal=?", (scope, PERMISSION_WAITS))
    if count >= AUTONOMY_WAITS:
        db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, PERMISSION_WAITS))
        db.execute("INSERT INTO catalog_evidence VALUES(?,?,?,?)", (scope, PERMISSION_WAITS, count, time.time()))
    return count


def on_anywhere(db, piece):
    """Whether a piece asked once for the computer is on in any folder."""
    return bool(db.execute("SELECT 1 FROM catalog_choices WHERE piece=? AND enabled=1 LIMIT 1", (piece,)).fetchone())


def signals(db, scope):
    count_repeats(db, scope, store=True)   # commands that left the 30-day window no longer count
    count_rules(db, scope, store=True)
    permission_waits(db, scope)
    result = {PREVENTION}
    result.update(r[0] for r in db.execute("SELECT signal FROM catalog_signals WHERE project=?", (scope,)))
    if (Path(scope) / ".git").exists():
        result.add("git")
    else:
        result.add("nogit")
    typed = db.execute("SELECT value FROM metadata WHERE key='typed_language'").fetchone()
    if texts.language(db) == "ko" or (typed and typed[0] in LANGUAGES):
        result.add("other-language")
    if not work_profile_supplied() and not about.managed_only():
        result.add(ABOUT_ME)
    if habits.loose_folder(scope, Path.home()):
        result.add(LOOSE_FOLDER)
    if db.execute("SELECT 1 FROM metadata WHERE key=?", (NON_DEVELOPER,)).fetchone():
        result.add(NON_DEVELOPER)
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
    automatic = _apply_defaults(db, scope, agent, time.time())
    scopes = worktrees.resolve(db, scope)
    lines = (greeting, automatic, folder_line(db, scope, lang, agent), pdf_line(db, scope, lang),
             quietly(weekly.notice, db, scopes.tasks, lang))
    proposal = _offer(db, scope, session, lang, agent, scopes)
    text = "\n\n".join(filter(None, (*lines, proposal)))
    if not text:
        return None
    result = {"systemMessage": text}
    if proposal and db.execute("SELECT 1 FROM catalog_offers WHERE session=?", (session,)).fetchone():
        result["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": ("The self-improving-harness plugin displayed the following offer to the user. "
                                  "The plugin processes consent itself. Continue unrelated work normally and "
                                  "do not repeat the offer unless the user asks about it.\n" + proposal),
        }
    return result


def folder_line(db, scope, lang, agent):
    """work-folder: one line at a session start outside a work folder, at most once a day. Someone who
    starts in work folders never sees it."""
    today = time.time() // DAY
    if not (on_anywhere(db, "work-folder") and habits.loose_folder(scope, Path.home())):
        return None
    shown = db.execute("SELECT value FROM metadata WHERE key='work-folder-day'").fetchone()
    if shown and shown[0] == today:
        return None
    db.execute("INSERT OR REPLACE INTO metadata VALUES('work-folder-day', ?)", (today,))
    record(db, scope, "work-folder", "shown")
    return texts.work_folder(lang, agent)


def pdf_line(db, scope, lang):
    """pdf-tools: one line a day at a session start where a long PDF waits and pdftoppm is missing."""
    today = time.time() // DAY
    key = "pdf-tools-day:" + scope
    on = db.execute("SELECT 1 FROM catalog_choices WHERE project=? AND piece='pdf-tools' AND enabled=1", (scope,)).fetchone()
    if not on or not db.execute("SELECT 1 FROM catalog_signals WHERE project=? AND signal=?", (scope, LONG_PDFS)).fetchone():
        return None
    shown = db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
    if (shown and shown[0] == today) or not workfiles.pdftoppm_missing():
        return None
    db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, today))
    record(db, scope, "pdf-tools", "shown")
    return texts.pdf_tools(lang)


def note_long_pdfs(db, scope, files):
    """pdf-tools' evidence, from the daily look at a folder: its PDFs over LONG_PDF pages while pdftoppm is
    missing. Replaced each day, so installing it clears the signal."""
    count = sum(1 for path in files if Path(path).suffix.lower() == ".pdf"
                and (workfiles.pdf_pages(path) or 0) > workfiles.LONG_PDF) if workfiles.pdftoppm_missing() else 0
    db.execute("DELETE FROM catalog_signals WHERE project=? AND signal=?", (scope, LONG_PDFS))
    db.execute("DELETE FROM catalog_evidence WHERE project=? AND signal=?", (scope, LONG_PDFS))
    if count:
        db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, LONG_PDFS))
        db.execute("INSERT INTO catalog_evidence VALUES(?,?,?,?)", (scope, LONG_PDFS, count, time.time()))
    return count


def session_started(db, event):
    """Count a new conversation the person started themselves (/clear): fresh-start's sign that they
    know when to start one, so it stops suggesting it. A resume invalidates any pending answer."""
    session = event.get("session_id")
    for row in db.execute("SELECT project,piece FROM catalog_offers WHERE session=?", (session,)).fetchall():
        put_off(db, asked(row["project"], row["piece"]), row["piece"])
    db.execute("UPDATE catalog_offers SET session=NULL WHERE session=?", (session,))
    if event.get("source") == "clear":
        db.execute("""INSERT INTO metadata VALUES('fresh-starts', 1) ON CONFLICT(key)
                      DO UPDATE SET value=value+1""")


def observed(db, scope, signal):
    """Offer evidence belongs to this folder. Daily snapshots pool unrelated projects."""
    row = db.execute("SELECT count FROM catalog_evidence WHERE project=? AND signal=?", (scope, signal)).fetchone()
    return row[0] if row else None


REPLY_RULE = re.compile(
    r"\b(?:repl(?:y|ies)|respon(?:d|ds|ses?)|answers?)\b[^\n]{0,80}?\b(?:korean|japanese|chinese|"
    r"the user'?s (?:own )?language)\b|\b(?:korean|japanese|chinese)\b[^\n]{0,40}?\b(?:repl(?:y|ies)|"
    r"respon(?:d|ses?))\b|(?:한국어|일본어|중국어)로\s*(?:답|대답|응답)|(?:답|대답|응답)[^\n]{0,30}?(?:한국어|일본어|중국어)",
    re.IGNORECASE)
IMPORT = re.compile(r"(?:^|\s)@((?:~|\.{1,2})?/?[^\s`'\"]+\.md)\b")


ANSWER_RULE = re.compile(r"lead with the answer|(?:답|결론)(?:을|부터)?\s*먼저.{0,16}(?:문장|말해)", re.I)


def reply_language_set(scope, agent="claude"):
    """Check the language setting and instructions used by the agent making this offer."""
    if agent == "claude":
        for settings in (environment.claude_home() / "settings.json", Path(scope) / ".claude" / "settings.json",
                         Path(scope) / ".claude" / "settings.local.json"):
            try:
                if json.loads(settings.read_text(encoding="utf-8")).get("language"):
                    return True
            except (OSError, ValueError, AttributeError):
                pass
    return instructed(scope, agent, REPLY_RULE)


def instruction_texts(scope, agent):
    """Read global and optional project instructions, following imports only in Claude Code."""
    paths = [environment.codex_home() / "AGENTS.md" if agent == "codex" else environment.claude_home() / "CLAUDE.md"]
    if scope is not None:
        paths += ([Path(scope) / "AGENTS.md"] if agent == "codex" else
                  [Path(scope) / "CLAUDE.md", Path(scope) / ".claude/CLAUDE.md"])
    queue = [(p, 0) for p in paths]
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
        yield text
        if agent == "claude" and depth < 5:   # Claude Code follows imports up to five hops
            queue += [(Path(target) if target.startswith("~") else path.parent / target, depth + 1)
                      for target in IMPORT.findall(text)]


def instructed(scope, agent, rule):
    return any(rule.search(text) for text in instruction_texts(scope, agent))


def work_profile_supplied():
    """Recognize explicit work profiles in global instructions, including Claude's imports."""
    return about.written() or any(about.PROFILE.search(FENCED.sub("", text))
                                  for agent in ("claude", "codex") for text in instruction_texts(None, agent))


def eligible(db, scope, matches, agent, *, applying=False):
    """Pieces that may be offered, most evident first: one whose signal was counted comes before one
    offered for a fact about the folder. Never a piece chosen here, one the person asked never to be
    offered again, one still waiting after a "later", or one another session is showing now. An offer
    whose session never answered it within LATER[0] counts as put off."""
    now = time.time()
    stale = db.execute("SELECT project,piece FROM catalog_offers WHERE session IS NOT NULL AND offered<?",
                       (now - LATER[0],)).fetchall()
    for row in stale:
        put_off(db, asked(row["project"], row["piece"]), row["piece"])
        db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND piece=?",
                   (row["project"], row["piece"]))
    if applying:
        # An explicit selection may extend an earlier yes, never override a local exception.
        chosen = {r[0] for r in db.execute("SELECT piece FROM catalog_choices WHERE project=?", (scope,))}
        chosen.update(offer_scope.inherited(db, scope))
    else:
        chosen = offer_scope.shared_answers(db)
    if on_anywhere(db, AUTONOMY):
        chosen.update(guards(scope))
    chosen.update(provided.pieces(scope, agent))
    held = {r[0] for r in db.execute(
        "SELECT piece FROM catalog_asks WHERE never=1 OR until>?", (now,))}
    skip = CLAUDE_ONLY if agent == "codex" else ()
    first = db.execute("SELECT value FROM metadata WHERE key=?", ("setup:" + scope,)).fetchone()
    setup = not first or now < first[0] + SETUP_WINDOW
    postponed = {row[0] for row in db.execute("SELECT piece FROM catalog_asks")}
    trial_running = db.execute("""SELECT 1 FROM catalog_choices c JOIN trials t ON c.trial=t.piece
        WHERE c.project=? AND c.enabled=1 AND t.state='running' AND t.choice IS NULL""", (scope,)).fetchone()
    found = []
    for order, entry in enumerate(ENTRIES.values()):
        if entry.id in chosen or entry.id in held or entry.id in skip:
            continue
        if not matches.intersection((entry.detector, *entry.also)):
            continue
        if entry.id in NEEDS_GIT and "git" not in matches:
            continue
        if entry.id in basic_rules.TERMINAL and not (environment.cjk_locale() or "broken-glyphs" in matches):
            continue
        if entry.trial and trial_running:
            continue
        if entry.id == "reply-language" and reply_language_set(scope, agent):
            continue
        if entry.id == "answer-first" and instructed(scope, agent, ANSWER_RULE):
            continue
        if entry.id == AUTONOMY and provided.already_autonomous(agent):
            continue
        signal, count = shown_signal(db, scope, entry, matches)
        if entry.id in SETUP:
            # Keep a promised retry after "later", even after initial setup.
            if not setup and entry.id not in postponed:
                continue
        elif entry.kind != "check" and entry.id not in DIRECT and signal != NON_DEVELOPER:
            if (count or 0) < REPEATED_NEED:
                continue
        # In a folder without Git the first setup step is a recoverable copy.
        rank = len(ENTRIES) if signal == PREVENTION and "nogit" in matches else order
        found.append((count is None, rank, entry))
    return [entry for _, _, entry in sorted(found, key=lambda item: item[:2])]


def asked(scope, piece):
    """Where the answers to a piece's offers are kept: '' for a piece asked once for this computer."""
    return "" if piece in EVERYWHERE else scope


def shown_signal(db, scope, entry, matches):
    """The signal an offer shows and its count, None for a fact about the folder: the count the piece
    names when there is one, else the first of its own signals seen here."""
    if entry.shows:
        count = observed(db, scope, entry.shows)
        if count:
            return entry.shows, count
    signal = next((s for s in (*entry.also, entry.detector) if s in matches), entry.detector)
    return signal, observed(db, scope, signal)


def evidence(db, scope, entry, lang, matches=None):
    """What an offer rests on: what was seen here, then why the piece helps where a source says so."""
    typed = db.execute("SELECT value FROM metadata WHERE key='typed_language'").fetchone()
    signal, count = shown_signal(db, scope, entry, signals(db, scope) if matches is None else matches)
    seen = texts.observation(signal, count, lang, typed[0] if typed else None, rule=entry.kind == "check")
    return " ".join(filter(None, (seen, texts.reason(entry.id, lang))))


def _qualifies(db, scope, entry, agent):
    """Use the same thresholds, conflicts and agent-specific exclusions at display and delivery."""
    return entry in eligible(db, scope, signals(db, scope), agent, applying=True)


def _recommend(db, scope, entry, agent, lang, now):
    """Suggest at most one checkout per local repository. Only the printed list can be accepted."""
    options, labels, seen = [], [], set()
    for folder in [scope] + [row[0] for row in offer_scope.recent(db, entry, now)]:
        root = offer_scope.repository(folder)
        if not root or root[0] in seen:
            continue
        if folder != scope and not _qualifies(db, folder, entry, agent):
            continue
        label = offer_scope.project_label(root[0])
        if not label or any(label == old for old, _ in labels):
            continue
        seen.add(root[0])
        options.append([folder, root])
        labels.append((label, evidence(db, folder, entry, lang)))
        if len(options) > offer_scope.MAX_OTHERS:
            break
    return options, labels


def _accept_projects(db, scope, entry, agent, projects, selection, lang):
    indexes, future = selection
    # Recheck the actual list from this session. Never substitute a new project at the same number.
    selected = [projects[i] for i in indexes]
    if any(offer_scope.repository(folder) != root or not _qualifies(db, folder, entry, agent)
           or (folder != scope and not offer_scope.fresh(db, folder, entry, time.time()))
           for folder, root in selected):
        message = ("추천 조건이 달라졌어요. 설정을 다시 확인해 주세요." if lang == "ko" else
                   "The selection changed. Check the project list again before enabling.")
        return _acknowledged(message, message)
    for folder, root in selected:
        configure(db, folder, entry.id, True)
        offer_scope.register(db, folder, entry.id, root)
    if future:
        db.execute("INSERT OR REPLACE INTO catalog_future VALUES(?,?)", (entry.id, time.time()))
    labels = [offer_scope.project_label(root[0]) for _, root in selected]
    name = texts.name(entry.id, lang)
    if indexes == [0] and not future:
        message = texts.enabled([entry.id], lang)
    else:
        message = f"{name} — {texts.applied_projects(labels, future, lang)}"
    return _acknowledged(message, "and turned on: " + name + ". " + message)



def _apply_defaults(db, scope, agent, now):
    """Enroll only on a visit with fresh evidence, after explicit consent for future repositories."""
    defaults = db.execute("SELECT piece FROM catalog_future ORDER BY since").fetchall()
    if not defaults:
        return
    root = offer_scope.repository(scope)
    if not root:
        return
    activated = []
    lang = texts.language(db)
    for piece, in defaults:
        entry = ENTRIES.get(piece)
        if not entry or not offer_scope.shareable(entry) or not offer_scope.fresh(db, scope, entry, now):
            continue
        if _qualifies(db, scope, entry, agent):
            configure(db, scope, piece, True)
            offer_scope.register(db, scope, piece, root)
            activated.append(texts.name(piece, lang))
    if activated:
        return texts.auto_notice(activated, lang)


def _offer(db, scope, session, lang, agent, scopes):
    verdict = (personal.notice(db, scopes.labels, lang, texts.VERDICTS, False)
               or personal.notice(db, scopes.tasks, lang, texts.VERDICTS, True)
               or quietly(adoption.notice, db, scopes.tasks, lang))
    if verdict:
        return verdict
    now = time.time()
    count, = db.execute("SELECT count(DISTINCT instant) FROM catalog_offer_log WHERE instant>?",
                        (now - 7 * DAY,)).fetchone()
    if count >= WEEKLY_OFFERS:
        return None
    matches = signals(db, scope)
    candidates = eligible(db, scope, matches, agent)
    if not candidates or candidates[0].id not in SETUP:
        proposal = quietly(personal.offer, db, scopes.labels, session, lang, now)
        if proposal:
            if db.execute("SELECT 1 FROM learning_shares WHERE project=? AND pilot='improve'",
                          (scopes.labels,)).fetchone():
                prefix = ("이 기능은 공유를 켠 같은 저장소의 worktree에도 적용돼요." if lang == "ko" else
                          "This trial also covers linked worktrees sharing this project's advice.")
                return prefix + " " + proposal
            return proposal
    if not candidates:
        return None
    db.execute("DELETE FROM catalog_offer_log WHERE instant<?", (now - 30 * DAY,))
    db.execute("INSERT OR IGNORE INTO metadata VALUES(?,?)", ("setup:" + scope, now))
    return _make_offer(db, scope, session, lang, candidates[0], matches, agent)


def _make_offer(db, scope, session, lang, entry, matches, agent="claude"):
    """Bind an offer for `entry` to this session, so its next prompt answers it, and word it."""
    now = time.time()
    row = db.execute("SELECT MAX(declines) FROM catalog_asks WHERE piece=?", (entry.id,)).fetchone()
    db.execute("INSERT OR REPLACE INTO catalog_offers VALUES(?,?,?,?)", (scope, entry.id, now, session))
    db.execute("INSERT INTO catalog_offer_log VALUES(?)", (now,))
    step = min(row[0] or 0, len(LATER) - 1)
    shown = texts.shown_language(entry.id, lang)
    message = texts.offer(entry, shown, entry.trial, evidence(db, scope, entry, shown, matches),
                          step, offer_scope.project_label(scope), agent)
    if not offer_scope.shareable(entry) or not offer_scope.repository(scope):
        return message
    projects, labels = _recommend(db, scope, entry, agent, shown, now)
    if not projects or projects[0][0] != scope:
        return message
    offer_scope.remember(db, scope, entry, session, now, projects, agent)
    return message + "\n" + texts.project_options(labels, shown)


def follow_up(db, scope, session, piece, agent="claude"):
    """Offer a piece in this session as the next step of one the person is using, outside the weekly
    limit since they are here and answering: plain-words right after about-me hears that the person
    does not write code. Its next prompt answers it like a session-start offer. None when the piece
    is on, held by a "later" or "never", or not worth offering here."""
    matches = signals(db, scope)
    entry = ENTRIES[piece]
    if entry not in eligible(db, scope, matches, agent):
        return None
    return _make_offer(db, scope, session, texts.language(db), entry, matches, agent)


def answer(db, scope, session, prompt):
    """Answer the offer shown in this session. After unrelated work, require the feature name;
    a later bare yes could answer a different question. Personal Skill proposals retain their
    immediate-reply consent to an exact revision."""
    if not db.in_transaction and db.execute("SELECT 1 FROM catalog_offers WHERE session=?", (session,)).fetchone():
        db.execute("BEGIN IMMEDIATE")
    rows = db.execute("SELECT piece,offered FROM catalog_offers WHERE project=? AND session=?", (scope, session)).fetchall()
    if not rows:
        owner = worktrees.resolve(db, scope).labels
        if owner == scope:
            return
        # A linked reply can only answer personal advice, never a catalog permission.
        rows = db.execute("""SELECT piece,offered FROM catalog_offers
                           WHERE project=? AND session=? AND piece GLOB 'pilot:*'""", (owner, session)).fetchall()
        if not rows:
            return
        scope = owner
    lang = texts.language(db)
    pieces = [r["piece"] for r in rows]
    kind = texts.reply_kind(prompt)
    if any(p.startswith(personal.OFFER) for p in pieces):
        db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND session=?", (scope, session))
        if len(pieces) != 1:
            return None  # No single proposal can own this reply.
        piece = pieces[0]
        if kind == "yes":
            message = personal.accept(db, scope, piece, rows[0]["offered"], LATER[0], lang)
            return _acknowledged(message, message)
        if kind == "never":
            db.execute("INSERT OR REPLACE INTO catalog_asks(project,piece,never) VALUES(?,?,1)", (scope, piece))
            message = "이 제안은 다시 하지 않을게요." if lang == "ko" else "This Skill will not be offered again."
        else:
            put_off(db, scope, piece)
            if kind not in ("later", "no"):
                return None
            message = "나중에 다시 물어볼게요." if lang == "ko" else "This Skill will be offered later."
        return _acknowledged(message, message)
    # Keep the offer answerable without letting an unrelated future yes enable anything.
    offer = [[r["piece"], r["offered"]] for r in rows]
    interrupted = workflows.get(db, scope, session, "interrupted-offer") == offer
    if interrupted:
        kind = None
    named = texts.named_reply_kind(prompt, pieces[0]) if len(pieces) == 1 else None
    kind = named or kind
    agent, projects = offer_scope.menu(db, scope, rows[0], session) if len(rows) == 1 else (None, [])
    selected = offer_scope.selection(prompt, len(projects)) if projects and not interrupted else None
    if selected:
        kind = "yes"
    if not kind and all(time.time() - r["offered"] < LATER[0] for r in rows):
        if not interrupted:
            workflows.put(db, scope, session, "interrupted-offer", offer)
        return None
    db.execute("UPDATE catalog_offers SET session=NULL WHERE project=? AND session=?", (scope, session))
    if kind == "yes" and any(time.time() - r["offered"] >= LATER[0] for r in rows):
        kind = None
    if kind == "yes":
        if projects:
            return _accept_projects(db, scope, ENTRIES[pieces[0]], agent, projects, selected or ([0], False), lang)
        if pieces == ["test-outcomes"]:
            return {"systemMessage": texts.choose_test(lang)}
        turned = [p for p in pieces if p != "test-outcomes"]
        for piece in turned:
            configure(db, scope, piece, True)
        # about-me starts at once: the yes was to being asked these questions.
        then = [about.interview(about_me_command(scope)) for piece in turned if piece == ABOUT_ME]
        then += [autonomy_note(db) for piece in turned if piece == AUTONOMY]
        # Named as the offer named them: a fresh install's Claude echoed "dangerous-command" back to
        # a person who had read "위험한 명령 막기" (2026-12-15).
        return _acknowledged(texts.enabled(turned, lang),
                             "and turned on: " + ", ".join(texts.name(p, lang) for p in turned), then)
    if kind == "never":
        for piece in pieces:
            never_offer(db, scope, piece)
        return _acknowledged(texts.never(pieces, lang), "so it is never offered again")
    step = 0
    for piece in pieces:
        step = put_off(db, asked(scope, piece), piece)
    if kind in ("later", "no"):
        return _acknowledged(texts.later(pieces, step, lang), "so it is offered again later")
    return None


def never_offer(db, scope, piece):
    """Stop this piece’s offers across folders while preserving current delivery."""
    owner = asked(scope, piece)
    offer_scope.clear_pending(db, piece)
    db.execute("""INSERT INTO catalog_asks(project,piece,never) VALUES(?,?,1)
                  ON CONFLICT(project,piece) DO UPDATE SET never=1""", (owner, piece))


def put_off(db, project, piece):
    """Record one more "later" for an offer and return the step of LATER it now waits. A proposal to
    test one of the user's own hooks is kept under the project ''."""
    row = db.execute("SELECT MAX(declines) FROM catalog_asks WHERE piece=?", (piece,)).fetchone()
    declines = (row[0] or 0) + 1
    step = min(declines, len(LATER)) - 1
    db.execute("""INSERT INTO catalog_asks(project,piece,declines,until) VALUES(?,?,?,?)
                  ON CONFLICT(project,piece) DO UPDATE SET declines=excluded.declines, until=excluded.until""",
               (project, piece, declines, time.time() + LATER[step]))
    return step


def _acknowledged(message, what, then=()):
    """The answer's confirmation, and for Claude what comes next: nothing, or the first step of a
    piece that starts when it is turned on."""
    context = "This reply answered the self-improving-harness offer shown in this session, " + what + ". "
    if then:
        context += "Acknowledge it in one short sentence in the user's language, then: " + " ".join(then)
    else:
        context += "Acknowledge it in one short sentence in the user's language, then handle any other request in the prompt."
    return {"systemMessage": message,
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}


def assigned(db, scope, entry, session):
    row = db.execute("SELECT trial FROM catalog_choices WHERE project=? AND piece=? AND enabled=1",
                     (scope, entry.id)).fetchone()
    if not row and offer_scope.shareable(entry):
        owner = offer_scope.inherited(db, scope).get(entry.id)
        if owner:
            row = db.execute("SELECT trial FROM catalog_choices WHERE project=? AND piece=? AND enabled=1",
                             (owner, entry.id)).fetchone()
    if not row and entry.everywhere:   # on for the computer, from whichever folder it was turned on in
        row = db.execute("SELECT trial FROM catalog_choices WHERE piece=? AND enabled=1 LIMIT 1", (entry.id,)).fetchone()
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
    elif name == "UserPromptSubmit":
        texts.remember(db, prompt)
        if metrics.is_reask(prompt):
            matches.append("reasks")
        if TEST_REQUEST.search(prompt):
            matches.append("test-requests")
        if EVIDENCE_REQUEST.search(prompt):
            matches.append("evidence-requests")
        if workflows.BUG.search(prompt):
            matches.append("debugging")
        if BROKEN_GLYPHS.search(prompt):
            matches.append("broken-glyphs")
        if workflows.COMMIT.search(prompt):
            matches.append("commit")
        if correction(prompt):
            matches.append(CORRECTIONS)
        if bulk_request(prompt):
            matches.append(BULK)
        if draft_request(prompt):
            matches.append(DRAFTING)
        if workfiles.LAW.search(prompt):
            matches.append(LAW_QUESTIONS)
        if workfiles.COLOR.search(prompt) and SHEET_WORDS.search(prompt):
            matches.append(COLOR_REQUESTS)
        if workfiles.DOCUMENT.search(prompt):
            matches.append(DOC_REQUESTS)
        if source_draft(prompt):
            matches.append(SOURCE_DRAFTS)
        if workfiles.SEND_CHECK.search(prompt):
            matches.append(SEND_CHECKS)
    elif name == "PostToolUse":
        path = (event.get("tool_input") or {}).get("file_path") or ""
        if tool in protection.EDIT_TOOLS:
            if Path(path).name in ("AGENTS.md", "CLAUDE.md"):
                matches.append("instruction-edits")
            if Path(path).suffix.lower() in sheets.SUFFIXES:
                matches.append("sheet-edits")
        if tool == "Read" and Path(path).suffix.lower() in workfiles.SCANS:
            matches.append(SCAN_READS)
        if tool == "Read" and partial_read(event):
            matches.append(PARTIAL_READS)
    elif name == "Stop":
        count_terms(db, scope, event.get("last_assistant_message") or "")
    if not matches:
        return
    if name == "PreToolUse":
        # A protection decides right after this: a busy registry costs the count, never the decision.
        db.execute("PRAGMA busy_timeout = 200")
    try:
        for signal in matches:
            bump(db, scope, signal)
    finally:
        if name == "PreToolUse":
            db.execute("PRAGMA busy_timeout = 10000")


def bump(db, scope, signal, count=1, at_least=1):
    """Count `count` more sightings of a signal here; it makes a piece worth offering once seen
    `at_least` times."""
    db.execute("""INSERT INTO catalog_evidence VALUES(?,?,?,?) ON CONFLICT(project,signal)
                  DO UPDATE SET count=count+excluded.count, last=excluded.last""", (scope, signal, count, time.time()))
    total, = db.execute("SELECT count FROM catalog_evidence WHERE project=? AND signal=?", (scope, signal)).fetchone()
    if total >= at_least:
        db.execute("INSERT OR IGNORE INTO catalog_signals VALUES(?,?)", (scope, signal))


def correction(prompt):
    """restate-goal's evidence: a prompt that corrects the last answer ("아니 그게 아니라"), or a short
    edit request that names a file and says little else. An answer to an offer is neither."""
    text = prompt.strip()
    if not text or texts.reply_kind(text):
        return False
    if CORRECTION.search(text):
        return True
    return len(text) <= SHORT_EDIT and bool(FILE_REF.search(text)) and bool(EDIT_WORD.search(text))


def bulk_request(prompt):
    """samples-first's evidence and cue: a request to change many files or rows the same way."""
    return bool(BULK_REQUEST.search(prompt)) and not texts.reply_kind(prompt.strip())


def draft_request(prompt):
    """brief-first's evidence and cue: a plan or PRD asked for without a file to start from."""
    return bool(DRAFT_REQUEST.search(prompt)) and not FILE_REF.search(prompt)


def source_draft(prompt):
    """fill-gaps' evidence and cue: a document asked for from files the prompt names."""
    return bool(workfiles.DOCUMENT.search(prompt) and FILE_REF.search(prompt))


def short_request(prompt):
    """restate-goal's cue: a short prompt that asks for something, not a go-ahead such as "진행해", an
    answer to an offer, a command, or a thank-you."""
    text = prompt.strip()
    return (2 <= len(text) <= SHORT_REQUEST and not text.startswith(("/", "<")) and not texts.reply_kind(text)
            and not metrics.APPROVAL.match(text) and bool(REQUEST.search(text)))


def calls_for(piece, prompt):
    """Whether this prompt gets a rule's or a workflow's instruction: the always-on rules with every
    prompt, the others with the prompts they are for."""
    if piece in (ANSWER.id, "plain-words"):
        return True
    cue = {"commit-review": lambda: workflows.COMMIT.search(prompt), "investigation": lambda: workflows.BUG.search(prompt),
           "restate-goal": lambda: short_request(prompt), "samples-first": lambda: bulk_request(prompt),
           "brief-first": lambda: draft_request(prompt), ABOUT_ME: lambda: ABOUT_ME_ASK.search(prompt),
           "routines": lambda: habits.SAVE_ROUTINE.search(prompt) or habits.RUN_ROUTINE.search(prompt),
           "cite-law": lambda: workfiles.LAW.search(prompt),
           "color-meaning": lambda: workfiles.COLOR.search(prompt) and SHEET_WORDS.search(prompt),
           "reader-first": lambda: workfiles.DOCUMENT.search(prompt), "fill-gaps": lambda: source_draft(prompt),
           "fresh-eyes": lambda: workfiles.SEND_CHECK.search(prompt)}.get(piece)
    return bool(cue and cue())


def developer_terms(text):
    """Developer terms in a reply, outside code blocks: {term: times}."""
    prose = FENCED.sub(" ", text)
    found = Counter()
    for label, pattern in DEV_TERM_PATTERNS:
        times = len(pattern.findall(prose))
        if times:
            found[label] += times
    return found


def count_terms(db, scope, message):
    """Work-vocabulary diagnostic: how often a finished reply used developer terms, and which ones. Only the
    counts of terms from a fixed list are kept, never the reply."""
    found = developer_terms(message)
    if not found:
        return
    bump(db, scope, DEV_TERMS, sum(found.values()))
    for term, times in found.items():
        db.execute("""INSERT INTO catalog_terms VALUES(?,?,?) ON CONFLICT(project,term)
                      DO UPDATE SET count=count+excluded.count""", (scope, term, times))


def term_examples(db, scope, limit=3):
    return [r[0] for r in db.execute("SELECT term FROM catalog_terms WHERE project=? ORDER BY count DESC, term LIMIT ?",
                                     (scope, limit))]


def track_session(db, scope, sid, event, labels):
    """One conversation's habits, counted in every project, piece on or not: its messages, the
    corrections in a row, how long the person took to answer after Claude finished, and whether a
    multi-step request named a period. Returns the state after this event."""
    state = workflows.get(db, scope, sid, "habits") or {}
    now = time.time()
    if event.get("hook_event_name") == "Stop":
        state["stopped"] = now
        workflows.put(db, scope, sid, "habits", state)
        return state
    prompt = event.get("prompt") or ""
    state.setdefault("since", now)   # files older than this were here before the conversation
    state["overwrite"] = bool(workfiles.OVERWRITE.search(prompt))   # this message asks to change a file in place
    if texts.reply_kind(prompt.strip()):
        workflows.put(db, scope, sid, "habits", state)
        return None   # an answer to an offer is not part of the work
    stopped = state.pop("stopped", None)
    quietly(patterns.observe, db, labels, sid, prompt, bool(stopped))
    if stopped and now - stopped > SLOW_REPLY:
        bump(db, scope, SLOW_REPLIES)
    state["prompts"] = state.get("prompts", 0) + 1
    state["row"] = state.get("row", 0) + 1 if habits.is_correction(prompt) else 0
    if state["row"] == 2:
        bump(db, scope, REPEAT_CORRECTIONS)
    if state["prompts"] == LONG_SESSION:
        bump(db, scope, LONG_SESSIONS)
    if not state.get("period") and habits.period_steps(prompt):
        state["period"] = True
        bump(db, scope, PERIOD_STEPS, at_least=ROUTINE_SESSIONS)
    workflows.put(db, scope, sid, "habits", state)
    return state


def partial_read(event):
    response = event.get("tool_response")
    text = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False, default=str)
    return workfiles.PARTIAL in (text or "")


def write_targets(event):
    """The files a tool call writes: an edit tool's file, or the paths a command passes to to_excel, to_csv
    or save. A path held in a variable is not seen, so nothing is stopped for it."""
    tool = event.get("tool_name")
    data = event.get("tool_input") or {}
    cwd = Path(event.get("cwd") or ".")
    if tool in protection.EDIT_TOOLS:
        path = data.get("file_path") or data.get("notebook_path")
        return [cwd / path] if path else []
    if tool not in protection.SHELL_TOOLS:
        return []
    command = data.get("command") or ""
    targets = [m.group(2) for m in re.finditer(r"""(?:to_excel|to_csv|\.save)\(\s*(?:path\s*=\s*)?(['"])(.+?)\1""", command)]
    if tool == "PowerShell":
        targets += powershell_writes(command)
    return [p if p.is_absolute() else cwd / p for p in (Path(t).expanduser() for t in targets)]


# PowerShell's own ways to write a table or text file. Every bare word in such a cmdlet's arguments
# counts, named (-Path, -FilePath) or positional; one that is no file is dropped by its suffix later.
PS_WRITE = re.compile(r"(?:^|[\s;|({])(?:export-csv|epcsv|export-excel|out-file|set-content|add-content)\s([^;|\n]*)",
                      re.I)


def powershell_writes(command):
    found = []
    for match in PS_WRITE.finditer(command):
        try:
            words = shlex.split(match.group(1), posix=False)   # backslashes stay path separators
        except ValueError:
            continue
        for word in words:
            if word.startswith("-"):
                word = word.partition(":")[2]   # -Path:report.csv names its value after the colon
            word = word.strip(protection.SINGLE_QUOTES + protection.DOUBLE_QUOTES)
            if word and not word.startswith("$"):   # a path in a variable is not seen
                found.append(word.replace("\\", "/"))   # PowerShell takes either separator on every system
    return found


def work_facts(db, scope, sid, event):
    """What a tool call is about to do to work files: office files held open by another program, a
    spreadsheet or Word document older than the conversation, and money rounded with float."""
    tool = event.get("tool_name")
    if tool not in protection.EDIT_TOOLS and tool not in protection.SHELL_TOOLS:
        return {}
    command = (event.get("tool_input") or {}).get("command") or ""
    targets = write_targets(event)   # only writes: reading a file someone has open is fine
    office = [p for p in targets if p.suffix.lower() in workfiles.OFFICE]
    state = workflows.get(db, scope, sid, "habits") or {}
    since = state.get("since")
    older = [p for p in targets if since and p.exists() and p.stat().st_mtime < since]
    return {"open": [(p, lock) for p in office for lock in [workfiles.held_open(p)] if lock],
            "originals": [p for p in older if p.suffix.lower() in workfiles.SHEETS],
            "documents": [p for p in older if p.suffix.lower() == ".docx"],
            "overwrite": bool(state.get("overwrite")),
            "float_money": tool in protection.SHELL_TOOLS and bool(workfiles.WRITES_SHEET.search(command)
                                                   and workfiles.FLOAT_MONEY.search(command))}


def count_work_facts(db, scope, facts):
    for key, signal in (("open", OPEN_FILES), ("originals", ORIGINAL_WRITES), ("documents", ORIGINAL_WRITES),
                        ("float_money", FLOAT_MONEY)):
        if facts.get(key):
            bump(db, scope, signal)


def once(db, scope, sid, key, item):
    """Whether this is the first time in the conversation for `item`, remembering it."""
    seen = workflows.get(db, scope, sid, key) or []
    if item in seen:
        return False
    workflows.put(db, scope, sid, key, seen + [item])
    return True


def work_denial(db, scope, sid, piece, facts):
    """A result piece's reason to stop this tool call, or None."""
    if piece == "excel-open" and facts.get("open"):
        path, lock = facts["open"][0]
        return OPEN_REASON.format(name=path.name, lock=lock.name)
    if piece == "keep-originals":
        if facts.get("originals") and not facts.get("overwrite"):
            path = facts["originals"][0]
            return ORIGINAL_REASON.format(name=path.name,
                                          suggest=workfiles.renamed(path, time.strftime("%Y%m%d")).name)
        for path in facts.get("documents", []):
            if once(db, scope, sid, "docx-asked", str(path)):
                creator, last = workfiles.docx_people(path)
                return DOCX_REASON.format(name=path.name, creator=creator or "someone unknown",
                                          last=last or "someone unknown")
    if piece == "money-rounding" and facts.get("float_money") and once(db, scope, sid, "rounding-asked", "script"):
        return ROUNDING_REASON
    return None


def receipt_reason(db, scope, sid, event):
    """change-receipt: the reason to send a finished reply back once, when the turn's edit tools changed
    files and the reply names none of them or gives no number."""
    if event.get("stop_hook_active"):
        return None
    changed = workflows.get(db, scope, sid, "turn-edits") or []
    reply = event.get("last_assistant_message") or ""
    if not changed or not reply:
        return None
    names = {Path(p).name for p in changed} | {Path(p).stem for p in changed}
    if any(name and name in reply for name in names) and re.search(r"\d", reply):
        return None
    shown = ", ".join(sorted({Path(p).name for p in changed})[:5])
    return RECEIPT_REASON.format(files=shown)


def fresh_hint(db, state, prompt):
    """fresh-start's instruction for this message, or None once the person starts new conversations
    themselves (GRADUATED /clear starts)."""
    done = db.execute("SELECT value FROM metadata WHERE key='fresh-starts'").fetchone()
    if done and done[0] >= GRADUATED:
        return None
    if state.get("row", 0) >= 3:
        return FRESH_RESTART
    if state.get("row") == 2:
        return FRESH_EXAMPLE
    if state.get("prompts", 0) > LONG_SESSION and REQUEST.search(prompt.strip()):
        return FRESH_LONG.format(n=state["prompts"])
    return None


def remember_rule(db, scope, sid, prompt):
    """standing-rules' evidence: a hash of the standing instruction in this prompt per conversation,
    never the words. Returns the hash and how many conversations here gave it within REPEAT_WINDOW, or
    None for a prompt without one."""
    shape = habits.rule_shape(prompt)
    if not sid or not shape:
        return None
    now = time.time()
    db.execute("DELETE FROM catalog_rules WHERE instant<?", (now - REPEAT_WINDOW,))
    db.execute("""INSERT INTO catalog_rules(project,shape,session,instant) VALUES(?,?,?,?)
                  ON CONFLICT(project,shape,session) DO UPDATE SET instant=excluded.instant""", (scope, shape, sid, now))
    sessions, = db.execute("SELECT count(*) FROM catalog_rules WHERE project=? AND shape=?", (scope, shape)).fetchone()
    count_rules(db, scope, store=True)
    return shape, sessions


def count_rules(db, scope, store=False):
    """How many standing instructions were given in RULE_SESSIONS or more conversations here within
    REPEAT_WINDOW; `store` keeps it as this project's signal and count."""
    # Older hashes collapsed conflicting values. They cannot support a new recommendation.
    repeated, = db.execute("""SELECT count(*) FROM (SELECT shape FROM catalog_rules WHERE project=? AND instant>=?
                              AND shape GLOB ?
                              GROUP BY shape HAVING count(*)>=?)""",
                           (scope, time.time() - REPEAT_WINDOW, habits.RULE_VERSION + "*", RULE_SESSIONS)).fetchone()
    if store:
        db.execute("DELETE FROM catalog_signals WHERE project=? AND signal=?", (scope, REPEATED_RULES))
        db.execute("DELETE FROM catalog_evidence WHERE project=? AND signal=?", (scope, REPEATED_RULES))
        if repeated:
            db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, REPEATED_RULES))
            db.execute("INSERT INTO catalog_evidence VALUES(?,?,?,?)", (scope, REPEATED_RULES, repeated, time.time()))
    return repeated


def rule_hint(db, scope, sid, shape, sessions):
    """standing-rules: once a conversation, when its instruction was given in RULE_SESSIONS or more
    conversations here."""
    if sessions < RULE_SESSIONS:
        return None
    if db.execute("SELECT hinted FROM catalog_rules WHERE project=? AND shape=? AND session=?",
                  (scope, shape, sid)).fetchone()[0]:
        return None
    db.execute("UPDATE catalog_rules SET hinted=1 WHERE project=? AND shape=? AND session=?", (scope, shape, sid))
    record(db, scope, "standing-rules", "shown")
    return STANDING_HINT.format(n=sessions)


def routine_hint(scope, prompt):
    """routines: save the steps when asked; when a routine is called, the routines this folder has."""
    if habits.SAVE_ROUTINE.search(prompt):
        return ROUTINE_SAVE
    names = habits.routine_names(scope)
    return ROUTINE_RUN.format(names=", ".join(names) or "none yet")


def alert(db, moment, agent="claude"):
    """wait-alerts: tell the person on their screen that Claude waits for them."""
    lang = texts.language(db)
    notify.send(texts.agent_name(agent), texts.alert(moment, lang), sound=moment != "paused")


def count_turn_edits(db, scope, sid, event):
    """samples-first's evidence: a turn whose edit tools changed more than BULK_FILES files counts once.
    The paths stay in this session's state until its next prompt."""
    name = event.get("hook_event_name")
    if name == "UserPromptSubmit":
        if workflows.get(db, scope, sid, "turn-edits"):
            workflows.put(db, scope, sid, "turn-edits", [])
        return
    if name != "PostToolUse" or event.get("tool_name") not in protection.EDIT_TOOLS:
        return
    data = event.get("tool_input") or {}
    path = data.get("file_path") or data.get("notebook_path")
    seen = workflows.get(db, scope, sid, "turn-edits") or []
    if not path or path in seen or len(seen) > BULK_FILES:
        return
    seen.append(path)
    workflows.put(db, scope, sid, "turn-edits", seen)
    if len(seen) == BULK_FILES + 1:
        bump(db, scope, BULK)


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


def about_me_command(scope):
    """The command that saves the about-me note."""
    return (f'"{Path(sys.executable).as_posix()}" -X utf8 -B "{APP}" catalog about-me '
            f'--project "{Path(scope).as_posix()}"')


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
    elif tool in protection.SHELL_TOOLS:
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
    if tool in protection.SHELL_TOOLS:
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


def dispatch(db, event, skip=(), agent="claude"):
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
    # Counting what a reply or a tool call shows must never make the person wait: a registry busy with
    # file-history's copy costs these counts, not the connection's 10 seconds after each edit or reply.
    scopes = (worktrees.resolve(db, scope) if name in ("UserPromptSubmit", "PostToolUse", "Stop", "PostToolUseFailure")
              else worktrees.Scopes(scope, scope))
    quick = name in ("PostToolUse", "Stop")
    if quick:
        db.execute("PRAGMA busy_timeout = 200")
    try:
        if name in ("UserPromptSubmit", "Stop", "PostToolUseFailure"):
            for owner in dict.fromkeys(scopes):
                quietly(skill_trials.event, db, owner, sid, name, event.get("prompt") or "",
                        None if scopes.labels == scopes.tasks else owner == scopes.tasks)
        quietly(operational_signals, db, scope, event)
        if name == "UserPromptSubmit" or (name == "PostToolUse" and tool in protection.EDIT_TOOLS):
            quietly(count_turn_edits, db, scope, sid, event)
        habit = quietly(track_session, db, scope, sid, event, scopes.labels) if name in ("UserPromptSubmit", "Stop") else None
        receipt = quietly(receipt_reason, db, scope, sid, event) if name == "Stop" else None
        if receipt:
            quietly(bump, db, scope, UNNAMED_CHANGES)
    finally:
        if quick:
            db.execute("PRAGMA busy_timeout = 10000")
    rule = quietly(remember_rule, db, scope, sid, event.get("prompt") or "") if name == "UserPromptSubmit" else None
    if name == "PostToolUseFailure":
        quietly(patterns.failed_tool, db, scopes.labels, sid)
    repeat = None
    if name == "PostToolUse" and tool in protection.SHELL_TOOLS:
        # Counted in every project, piece on or not: a registry busy with file-history's copy costs this
        # count, never a wait of the connection's 10 seconds after each long command.
        db.execute("PRAGMA busy_timeout = 200")
        try:
            repeat = quietly(remember_command, db, scope, sid, (event.get("tool_input") or {}).get("command") or "")
        finally:
            db.execute("PRAGMA busy_timeout = 10000")
    enabled = {r[0] for r in db.execute("SELECT piece FROM catalog_choices WHERE project=? AND enabled=1", (scope,))}
    # A piece asked once for the computer is on in every folder once it is on in one.
    enabled |= EVERYWHERE.intersection(r[0] for r in db.execute(
        "SELECT DISTINCT piece FROM catalog_choices WHERE enabled=1"))
    enabled.update(offer_scope.inherited(db, scope))
    if AUTONOMY in enabled:
        enabled |= guards(scope)
    active = [p for p in sorted(enabled) if p in ENTRIES and p not in skip]
    if name == "PreToolUse":
        db.execute("PRAGMA busy_timeout = 200")   # a protection decides now: a busy registry costs the count
        try:
            facts = quietly(work_facts, db, scope, sid, event) or {}
            quietly(count_work_facts, db, scope, facts)
            stops = {piece: quietly(work_denial, db, scope, sid, piece, facts) for piece in active
                     if piece in ("excel-open", "keep-originals", "money-rounding")}
        finally:
            db.execute("PRAGMA busy_timeout = 10000")
        return _before_tool(db, scope, sid, event, active, stops)
    hints = []
    if name == "UserPromptSubmit" and "send-guard" in active:
        # First: a later piece's failure must not leave the previous prompt's send approval standing.
        # Each write is committed at once: a later error rolls back the hook's open transaction.
        workflows.put(db, scope, sid, "send-allowed", False)
        db.commit()
        outbound.remember(db, scope, sid, event)
        db.commit()
    observed = []
    if name == "UserPromptSubmit":
        advice = quietly(personal.hint, db, scopes.labels, event.get("prompt") or "", sid)
        if advice:
            hints.append(advice)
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
        if piece == "change-receipt" and name == "Stop":
            if receipt:
                record(db, scope, piece, "block")
                return {"decision": "block", "reason": receipt}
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
        if name == "PostToolUse" and tool == "Read" and piece in ("scan-totals", "whole-file"):
            path = (event.get("tool_input") or {}).get("file_path") or ""
            turn = (habit or workflows.get(db, scope, sid, "habits") or {}).get("prompts", 0)
            if (piece == "scan-totals" and Path(path).suffix.lower() in workfiles.SCANS
                    and quietly(once, db, scope, sid, "scan-hinted", turn)):
                hints.append(SCAN_HINT)
                record(db, scope, piece, "shown")
            if piece == "whole-file" and partial_read(event):
                hints.append(PARTIAL_HINT)
                record(db, scope, piece, "shown")
            continue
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
                if saved and saved > BULK_FILES:
                    # The last turn changed many files, by edit tools or by a script: samples-first's evidence.
                    quietly(bump, db, scope, BULK)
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
            if piece == "fresh-start" and habit:
                hint = fresh_hint(db, habit, prompt)
                if hint:
                    hints.append(hint)
                    record(db, scope, piece, "shown")
                continue
            if piece == "standing-rules" and rule:
                hint = quietly(rule_hint, db, scope, sid, *rule)
                if hint:
                    hints.append(hint)
                continue
            if piece == "reader-first" and "brief-first" in active and draft_request(prompt):
                continue   # brief-first asks who reads it, and more
            if calls_for(piece, prompt) and assigned(db, scope, entry, sid):
                observed.append(piece)
                if piece == "commit-review":
                    hint = workflows.commit_review(scope)
                elif piece == ABOUT_ME:
                    hint = about.interview(about_me_command(scope))
                elif piece == "routines":
                    hint = routine_hint(scope, prompt)
                else:
                    hint = entry.instruction
                hints.append(hint)
                record(db, scope, piece, "shown")
                if piece == "plain-words":
                    for tip, line in tips.matching(prompt, agent, AUTONOMY in enabled):
                        if once(db, scope, sid, "tips", tip):
                            hints.append(line)
    computed = enabled.intersection(basic_rules.RULES)
    if computed and name == "PostToolUse" and tool in protection.EDIT_TOOLS:
        for key, result in checks(db, scope, sorted(computed)).items():
            if result["matches"]:
                hints.append(f"{key}: {result['matches']} candidate locations. {ENTRIES[key].instruction}")
                record(db, scope, key, "shown")
    if name in ("UserPromptSubmit", "Stop", "PostToolUse", "PostToolUseFailure"):
        # Share evidence only for registered worktrees. Files always belong to the active checkout.
        if quietly(learning.config, db, scopes.tasks) and quietly(project, event.get("cwd") or Path.cwd()) == scope:
            captured = quietly(learning.observe, db, scopes.tasks, event, observed, scope)
            if captured and name == "UserPromptSubmit":
                output = quietly(adoption.hook, db, scopes.tasks, sid, event.get("prompt") or "")
                if output:
                    hints.append(output)
    if name == "Stop" and "wait-alerts" not in skip and on_anywhere(db, "wait-alerts"):
        # Reached only when no piece kept the turn going: Claude is waiting for the person now.
        quietly(alert, db, "paused" if event.get("background_tasks") else "finished", agent)
    if hints:
        return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": "\n".join(hints)}}


def _before_tool(db, scope, sid, event, active, stops=None):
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
        if tool in protection.SHELL_TOOLS and piece in ("secret-before-push", "dangerous-command", "main-checkout"):
            reason = protection.shell_check(piece, event)
        if tool in protection.SHELL_TOOLS and piece == "subagent-readonly":
            reason = subagents.persist_check(event)
        if tool in protection.EDIT_TOOLS and piece == "protected-write":
            reason = protection.protected_write(event, scope)
        if piece == "send-guard":
            reason = outbound.check(db, scope, sid, tool)
            if reason and "fresh-eyes" in active:
                reason += " " + FRESH_EYES_INSTRUCTION
        if (stops or {}).get(piece):
            reason = stops[piece]
        if reason:
            db.execute("PRAGMA busy_timeout = 1000")   # the denial must not wait long on its record
            quietly(record, db, scope, piece, "block")
            if piece == "send-guard":
                quietly(bump, db, scope, SEND_CHECKS)   # fresh-eyes' evidence: a send held before a check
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
    cat.add_argument("operation", choices=("list", "enable", "disable", "never", "enforce", "observe", "audit", "review-block", "keep", "check",
                                              "compare", "run", "checkpoint", "about-me"))
    cat.add_argument("piece", nargs="?", choices=ENTRIES)
    cat.add_argument("--project", default=".")
    cat.add_argument("--consent", action="store_true")
    cat.add_argument("--everywhere", action="store_true", help="disable this piece and stop its offers on this computer")
    cat.add_argument("--file", type=Path)
    cat.add_argument("--before", type=Path)
    cat.add_argument("--after", type=Path)
    cat.add_argument("--language")
    cat.add_argument("--test-command")
    cat.add_argument("--block", type=int)
    cat.add_argument("--judgment", choices=("correct", "wrong"))
    cat.add_argument("--text", help="about-me: the note, a few short lines")
    cat.add_argument("--not-developer", action="store_true", help="about-me: the user does not write code")


def save_about_me(db, scope, args):
    """Keep the about-me note in each agent's user-level instruction file. Whether the person writes code
    is their latest answer; a no offers plain-words next in this session, wherever the folder is."""
    note = (args.text if args.text is not None else
            args.file.read_text(encoding="utf-8") if args.file else "").strip()
    if not 0 < len(note) <= about.MAX_NOTE:
        raise ValueError(f"Give the note in 1 to {about.MAX_NOTE} characters with --text")
    saved, managed = about.save(note)
    if args.not_developer:
        db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (NON_DEVELOPER, time.time()))
    else:
        db.execute("DELETE FROM metadata WHERE key=?", (NON_DEVELOPER,))
    record(db, scope, ABOUT_ME, "saved")
    result = {"saved": saved}
    if managed:
        # What to paste into a file another tool keeps, markers included, so the offer stops once it is there.
        result["managed"], result["block"] = managed, about.block(note)
    claude, codex = os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("CODEX_THREAD_ID")
    if args.not_developer and (claude or codex):
        offer = follow_up(db, scope, claude or codex, "plain-words", "claude" if claude else "codex")
        if offer:
            result["offer"] = offer
    return result


def execute(db, args):
    scope = scope_for(db, args.project)
    if getattr(args, "everywhere", False):
        if args.operation != "disable" or not args.piece or args.piece in EVERYWHERE:
            raise ValueError("Use --everywhere with disable and a project piece")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        never_offer(db, "", args.piece)
        for row in db.execute("SELECT project FROM catalog_choices WHERE piece=? AND enabled=1",
                              (args.piece,)).fetchall():
            configure(db, row[0], args.piece, False)
        db.execute("DELETE FROM catalog_groups WHERE piece=?", (args.piece,))
        return {"piece": args.piece, "operation": "disable", "everywhere": True}
    if args.operation == "list":
        return describe(db, scope)
    if args.operation == "about-me":
        return save_about_me(db, scope, args)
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
    if args.operation == "never":
        never_offer(db, scope, args.piece)
        return {"piece": args.piece, "operation": args.operation}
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
