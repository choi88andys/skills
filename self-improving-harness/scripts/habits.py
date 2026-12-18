"""What the habit pieces read in a prompt or a folder (the owner's review of basic pieces, section B,
2026-12-14): where a session starts, a correction, a multi-step request for a period, a standing
instruction, and a call to save or run a routine. Pure functions; catalog.py counts and delivers.
"""
import hashlib
import re
from pathlib import Path

# work-folder: folders a terminal opens in or files land in, not made for one job. In the home folder
# Claude Code keeps the trust answer for that session only (code.claude.com/docs/en/security).
LOOSE = ("", "Desktop", "Downloads", "OneDrive/Desktop", "OneDrive/바탕 화면")
# fresh-start: a correction of the last answer. "아니요" alone answers an offer and is not one.
CORRECTION = re.compile(
    r"^\W*(?:아니(?:요|오)?[\s,.!~]+\S|아뇨[\s,.!~]+\S|그게\s*아니|그거\s*말고|그\s*말이\s*아니|내\s*말은|"
    r"잘못\s*(?:이해|알아|했|고쳤|바꿨)|틀렸|no[\s,.!]+(?:i\s+(?:meant|said|asked)|that)|"
    r"that'?s\s+not\s+(?:what|it|right)|not\s+what\s+i\s+(?:meant|asked|wanted)|you\s+misunderstood)",
    re.IGNORECASE)
# routines: a request that names a period and has more than one step, the shape of month-end work.
PERIOD = re.compile(r"\d{1,2}\s*월|월말|월초|분기|반기|이번\s*달|지난\s*달|다음\s*달|매달|매월|"
                    r"\b(?:monthly|quarter(?:ly)?|month[- ]end)\b", re.IGNORECASE)
STEPS = re.compile(r"하고|한\s*(?:뒤|다음|후)에?|다음에|그리고|그\s*다음|\bthen\b|\band then\b|^\s*\d+[.)]",
                   re.IGNORECASE | re.MULTILINE)
SAVE_ROUTINE = re.compile(r"(?:루틴|순서|절차)\s*(?:으로|로)?\s*(?:저장|만들어|남겨|적어)|"
                          r"\b(?:save|keep|make)\s+(?:this|it)\s+(?:as\s+)?a\s+routine\b", re.IGNORECASE)
RUN_ROUTINE = re.compile(r"\S+\s*루틴\s*(?:을|를)?\s*(?:해|돌려|실행|시작)|\brun\s+(?:the\s+)?\S+\s+routine\b",
                         re.IGNORECASE)
# standing-rules: what one says again and again when a rule is missing. Named rules count whatever the
# wording ("원 단위로", "금액은 원 단위"); another sentence counts when it says it holds from now on.
RULES = {"won": r"원\s*단위", "thousand-won": r"천\s*원\s*단위", "round": r"반올림", "truncate": r"절사|버림",
         "separators": r"천\s*단위\s*(?:쉼표|콤마)|(?:쉼표|콤마)\s*(?:찍|넣)"}
VAT = re.compile(r"부가세\s*(포함|별도|제외)")
PRECISION = re.compile(r"소수\s*점\s*(?:이하\s*)?(\d+|첫|두|둘|세|셋|네|넷|다섯|여섯)\s*(?:번\s*째|째|자리)")
ORDINALS = {"첫": "1", "두": "2", "둘": "2", "세": "3", "셋": "3", "네": "4", "넷": "4",
            "다섯": "5", "여섯": "6"}
DATE_FORMAT = re.compile(r"yyyy(?:[-/.]?mm[-/.]?dd)\b", re.I | re.ASCII)
UNSAFE_TO_GROUP = re.compile(r"말고|하지\s*마|않|아니[라면]|금지|없이|\b(?:never|not|don't)\b", re.I)
RULE_VERSION = "v2:"
STANDING = re.compile(r"항상|앞으로는|매번|언제나|\b(?:always|from now on|every time)\b", re.IGNORECASE)


def loose_folder(folder, home):
    """Whether a session that starts here starts outside a folder made for its work: the home folder,
    the Desktop, Downloads, or the top of a drive."""
    path = Path(folder).expanduser().resolve()
    return path == path.parent or any(path == (Path(home) / name).resolve() for name in LOOSE)


def is_correction(prompt):
    return bool(CORRECTION.search(prompt.strip()))


def period_steps(prompt):
    return bool(PERIOD.search(prompt)) and len(STEPS.findall(prompt)) >= 1 and len(prompt.strip()) >= 20


def preferences(prompt):
    """Return explicit choices, with no prose. Ambiguous values cannot train a default."""
    values = {}
    if UNSAFE_TO_GROUP.search(prompt) or prompt.rstrip().endswith(("?", "？")):
        return values
    for key, pattern in (("vat", VAT), ("digits", PRECISION), ("date", DATE_FORMAT)):
        matches = {ORDINALS.get(v, v).lower() for v in pattern.findall(prompt)}
        if len(matches) > 1:
            return {}
        if matches:
            values[key] = matches.pop()
    return values


def rule_shape(prompt):
    """A hash of the standing instruction in a prompt, the same for two wordings of one rule, or None.
    Only the hash is kept."""
    named = sorted(key for key, pattern in RULES.items() if re.search(pattern, prompt, re.IGNORECASE))
    values = preferences(prompt)
    named.extend(f"{key}={value}" for key, value in values.items())
    if (UNSAFE_TO_GROUP.search(prompt) or prompt.rstrip().endswith(("?", "？"))
            or ("부가세" in prompt and "vat" not in values)
            or (re.search(r"소수\s*점", prompt) and "digits" not in values)
            or (re.search(r"날짜\s*(형식|포맷)|yyyy", prompt, re.I) and "date" not in values)):
        return None
    if named:
        shape = "rule:" + ",".join(named)
    elif STANDING.search(prompt):
        shape = "say:" + " ".join(prompt.lower().split())
    else:
        return None
    return RULE_VERSION + hashlib.sha256(shape.encode()).hexdigest()[:16]


def routine_names(scope):
    folder = Path(scope) / "routines"
    try:
        return sorted(path.stem for path in folder.glob("*.md"))
    except OSError:
        return []
