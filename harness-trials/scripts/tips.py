"""Tips: one sentence about a Claude Code or Codex feature, handed to the agent at the moment a prompt
shows it would help, each once a conversation. They come with plain-words, so turning that off turns
them off. A feature the documentation describes but a person new to the tool would not find, where not
knowing it costs a mistake or a detour. Sources: code.claude.com/docs (checkpointing, permission-modes,
common-workflows, interactive-mode, commands, sessions, fullscreen), developers.openai.com/codex
(slash commands), cmux.com."""
# leak-guard:allow: cmux here is the public Mac terminal at cmux.com, which the maintainer chose to
# recommend for running several conversations (review of the basic pieces, B4, 2026-12-14).
import re
import sys
from collections import namedtuple

Tip = namedtuple("Tip", "id cue lines")

UNDO = re.compile(r"되돌려|되돌리|원래대로|원상\s*복구|되살려|멈춰|그만\s*해|중단해|"
                  r"\b(?:undo|revert|roll\s*back|stop)\b", re.I)
PLAN = re.compile(r"계획(?:부터|만|을\s*먼저)|먼저\s*(?:보여|알려|설명)|어떻게\s*할지|바꾸기\s*전에|손대기\s*전에|"
                  r"\bplan (?:first|only)\b", re.I)
NAMED_FILE = re.compile(r"[\w가-힣()\[\]-]+\.(?:xlsx|xlsm|xls|csv|tsv|docx?|pptx?|pdf|hwpx?|txt)(?![A-Za-z0-9])", re.I)
SCREEN = re.compile(r"화면에|화면이|캡처|스크린샷|오류\s*(?:창|메시지가)|팝업|창이\s*떠|떠요|떴어|뜨는데|"
                    r"\bscreenshot\b|\bon (?:my|the) screen\b", re.I)
RESUME = re.compile(r"(?:어제|아까|지난번에?)\s*하던|이어서\s*(?:하|해|진행)|하던\s*(?:거|것|일)\s*(?:이어|계속)|"
                    r"\b(?:continue|pick up) where\b", re.I)
SIDE = re.compile(r"잠깐\s*(?:다른|딴|하나)|딴\s*얘기|다른\s*얘기(?:인데|지만)|곁가지|"
                  r"\bby the way\b|\bunrelated question\b", re.I)
FEATURES = re.compile(r"(?:무슨|어떤)\s*기능|(?:뭘|뭐)\s*할\s*수|사용법|쓰는\s*(?:법|방법)|기능\s*(?:좀\s*)?(?:알려|배우|소개)|"
                      r"\bwhat can you do\b|\bhow do i use\b", re.I)
BROKEN = re.compile(r"(?:글자|문자)가?\s*깨|깨져\s*(?:보|나|있)|화면이\s*(?:깨|이상|깜빡)|깜빡(?:여|거)|"
                    r"\bflicker|\bgarbled\b|mojibake", re.I)
WINDOWS = re.compile(r"창\s*(?:여러|두\s*개|2\s*개)|여러\s*(?:창|대화|개\s*(?:띄|열))|동시에\s*(?:여러|두)|다른\s*창에서|"
                     r"탭\s*여러|\bmultiple (?:windows|sessions|conversations|tabs)\b", re.I)
REMEMBER = re.compile(r"기억해|기억\s*해\s*(?:둬|줘)|잊지\s*마|\bremember (?:this|that)\b", re.I)
TERMINAL = ("cmux, a free terminal for Mac (Apple silicon, macOS 14 or later), marks in its windows, tabs and Dock "
            "icon which conversation waits for an answer: cmux.com")


def _paste():
    keys = "Alt+V" if sys.platform == "win32" else "Ctrl+V (Cmd+V in iTerm2)"
    return f"a screen capture can be pasted into the message with {keys}, instead of describing the screen"


TIPS = (
    Tip("undo", UNDO, {"claude": "Esc stops Claude in the middle of a step, and Esc twice on an empty input or /rewind "
                                 "goes back to an earlier point; a file that only commands changed does not come back "
                                 "that way"}),
    Tip("plan", PLAN, {"claude": "Shift+Tab switches to plan mode, where Claude shows its plan before changing anything",
                       "claude-bypass": "to see the plan first, ask for the plan only and say nothing may change yet; "
                                        "while permission prompts are off, plan mode alone does not hold a change back",
                       "codex": "/plan switches Codex to planning before a large change"}),
    Tip("attach", None, {"claude": "typing @ and the start of a file name picks the file from a list, so Claude gets "
                                   "exactly that file"}),
    Tip("paste", SCREEN, {"claude": None}),
    Tip("resume", RESUME, {"claude": "claude --continue reopens the last conversation in this folder, and /rename gives a "
                                     "conversation a name that is easy to find with /resume",
                           "codex": "/resume reopens an earlier conversation from a list"}),
    Tip("side", SIDE, {"claude": "/btw asks a question about the current work without adding it to the conversation"}),
    Tip("features", FEATURES, {"claude": "/powerup teaches Claude Code's features in short interactive lessons"}),
    Tip("screen", BROKEN, {"claude": "/tui fullscreen switches to the full-screen view, which stops flicker, and "
                                     "/tui default switches back"}),
    Tip("windows", WINDOWS, {"claude": TERMINAL, "codex": TERMINAL}),
    Tip("memories", REMEMBER, {"codex": "Codex's memories are off by default, and `codex features enable memories` in a "
                                        "terminal turns them on"}),
)


def matching(prompt, agent, bypass=False):
    """The tips this prompt calls for, as (id, instruction), in this agent. `bypass`: Claude Code starts
    without permission prompts here, so plan mode is no promise that nothing changes (permission-modes)."""
    found = []
    for tip in TIPS:
        if tip.id == "attach":
            hit = agent == "claude" and NAMED_FILE.search(prompt) and "@" not in prompt
        elif tip.id == "windows":
            hit = sys.platform == "darwin" and WINDOWS.search(prompt)
        else:
            hit = tip.cue.search(prompt)
        if not hit:
            continue
        key = "claude-bypass" if agent == "claude" and bypass and "claude-bypass" in tip.lines else agent
        if key not in tip.lines:
            continue
        line = tip.lines[key] or _paste()
        found.append((tip.id, "When it fits, end your reply with one sentence in the user's language telling them that "
                               + line + "."))
    return found
