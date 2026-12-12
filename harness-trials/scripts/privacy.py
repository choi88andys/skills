"""personal-id: keep resident registration and card numbers out of the conversation.

Whatever a tool shows Claude or Codex travels to the model provider with the conversation. Korea's
privacy law lets an office process 주민등록번호 only where a law asks for it (개인정보 보호법
제24조의2), and the regulator's guide for AI users asks people not to type those numbers into AI
services. A tax or payroll office can still let Claude work on such files: a script can read the
file and write its output on this computer while printing only counts, totals and masked values.
This module counts the numbers in files and tool output; it never prints one."""
import json
import re
import shlex
import zipfile
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
ZIPPED = {".xlsx", ".xlsm", ".docx", ".pptx", ".hwpx"}
# YYMMDD, then the digit for century and sex (5-8 for registered foreigners), then six digits.
RESIDENT = re.compile(r"(?<![0-9])(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))([- ]?)([1-8]\d{6})(?![0-9])")
CARD = re.compile(r"(?<![0-9])(\d{4})([- ])(\d{4})\2(\d{4})\2(\d{4})(?![0-9])")
WEIGHTS = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
# Programs that print a file as it is. A script that prints values is caught after it runs.
SHOW = re.compile(r"^(?:cat|head|tail|less|more|bat|nl|grep|egrep|rg|sed|awk|cut|sort|uniq|column|"
                  r"type|Get-Content|gc|Select-String|iconv|strings|xxd|od)$", re.IGNORECASE)


def _checksum(digits):
    """The check digit of a number issued before October 2020; later numbers carry none."""
    total = sum(int(d) * w for d, w in zip(digits[:12], WEIGHTS))
    return (11 - total % 11) % 10 == int(digits[12])


def _luhn(digits):
    total = 0
    for i, char in enumerate(reversed(digits)):
        value = int(char) * (2 if i % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def count(text):
    """{"resident": n, "card": m}: written with a separator, a resident number needs a valid date;
    as 13 bare digits it also needs a valid check digit, since many other numbers are 13 digits."""
    resident = 0
    for match in RESIDENT.finditer(text):
        if match.group(2) or _checksum(match.group(1) + match.group(3)):
            resident += 1
    card = sum(1 for m in CARD.finditer(text) if _luhn(m.group(1) + m.group(3) + m.group(4) + m.group(5)))
    return {"resident": resident, "card": card}


def mask(text):
    """The text with each recognized number masked: 900101-1******, ****-****-****-1234."""
    text = RESIDENT.sub(lambda m: m.group(1) + "-" + m.group(3)[0] + "******"
                        if m.group(2) or _checksum(m.group(1) + m.group(3)) else m.group(0), text)
    return CARD.sub(lambda m: "****-****-****-" + m.group(5)
                    if _luhn(m.group(1) + m.group(3) + m.group(4) + m.group(5)) else m.group(0), text)


def _decode(data):
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def in_file(path):
    """Counts for one file: the text of an office file's parts, or the decoded bytes of any other
    file. None when it cannot be read (too large, missing, locked)."""
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        if path.suffix.lower() in ZIPPED:
            totals = {"resident": 0, "card": 0}
            with zipfile.ZipFile(path) as archive:
                for member in archive.namelist():
                    if member.endswith(".xml"):
                        found = count(archive.read(member).decode("utf-8", "replace"))
                        totals = {key: totals[key] + found[key] for key in totals}
            return totals
        return count(_decode(path.read_bytes()))
    except (OSError, zipfile.BadZipFile, ValueError):
        return None


def total(counts):
    return sum(counts.values()) if counts else 0


def described(counts):
    parts = []
    for key, label in (("resident", "resident registration number"), ("card", "card number")):
        if counts.get(key):
            parts.append(f"{counts[key]} {label}" + ("" if counts[key] == 1 else "s"))
    return " and ".join(parts)


def shown_files(command, cwd):
    """Files a command prints as they are: arguments of a printing program, one pipeline stage at a time."""
    found = []
    for stage in re.split(r"\|\||&&|[|;\n]", command):
        try:
            words = shlex.split(stage, posix=True)
        except ValueError:
            words = stage.split()
        if not words or not SHOW.match(Path(words[0]).name):
            continue
        for word in words[1:]:
            if word.startswith("-"):
                continue
            candidate = Path(word) if Path(word).is_absolute() else Path(cwd) / word
            if candidate.is_file():
                found.append(candidate)
    return found[:5]


READ_REASON = ("This file holds {what}. Anything a tool shows you goes to the model provider with "
               "this conversation, and Korean law limits sharing resident registration numbers. Do not "
               "open it directly. Work on it with a script that reads the file and writes its result "
               "on this computer, and print only counts, totals, column names or masked values "
               "(900101-1******, ****-****-****-1234).")
SHOWN_HINT = ("The last tool output showed {what}; they went to the model provider with this "
              "conversation. From now on print only masked values (900101-1******, ****-****-****-1234), "
              "and keep the numbers out of replies, documents you show and messages.")


def output_text(event):
    response = event.get("tool_response")
    if response is None:
        return ""
    return response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
