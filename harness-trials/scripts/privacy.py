"""personal-id: keep resident registration and card numbers out of the conversation.

Whatever a tool shows Claude or Codex travels to the model provider with the conversation. Korea's
privacy law lets an office process 주민등록번호 only where a law asks for it (개인정보 보호법
제24조의2), and the regulator's guide for AI users asks people not to type those numbers into AI
services. A tax or payroll office can still let Claude work on such files: a script can read the
file and write its output on this computer while printing only counts, totals and masked values.
This module counts the numbers in files and tool output; it never prints one."""
import fnmatch
import glob
import io
import json
import os
import re
import shlex
import zipfile
import zlib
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
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if len(data) > 8 and data[1::2].count(0) > len(data) // 4:   # UTF-16 without a byte order mark
        return data.decode("utf-16-le", "replace")
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


PDF_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)


def _pdf_text(data):
    """The raw bytes plus every Flate stream inflated: page text in a PDF is usually compressed.
    Text a PDF draws through a font's own glyph numbers, as some Korean forms do, stays unreadable."""
    parts, budget = [data], MAX_BYTES
    for match in PDF_STREAM.finditer(data):
        try:
            inflated = zlib.decompressobj().decompress(match.group(1), budget)
        except zlib.error:
            continue
        parts.append(inflated)
        budget -= len(inflated)
        if budget <= 0:
            break
    return b"\n".join(parts).decode("latin-1")


def in_file(path):
    """Counts for one file: the text of an office file's parts, a PDF's inflated streams, or the
    decoded bytes of any other file. None when it cannot be read (too large, missing, locked). A
    damaged or encrypted office file is read as raw bytes rather than raising."""
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    suffix = path.suffix.lower()
    try:
        if suffix in ZIPPED:
            totals = {"resident": 0, "card": 0}
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for member in archive.namelist():
                    if member.endswith(".xml"):
                        found = count(archive.read(member).decode("utf-8", "replace"))
                        totals = {key: totals[key] + found[key] for key in totals}
            return totals
        if suffix == ".pdf" or data[:5] == b"%PDF-":
            return count(_pdf_text(data))
        return count(_decode(data))
    except Exception:   # a damaged zip raises zlib.error, EOFError or RuntimeError, among others
        return count(data.decode("latin-1"))


def total(counts):
    return sum(counts.values()) if counts else 0


def described(counts):
    parts = []
    for key, label in (("resident", "resident registration number"), ("card", "card number")):
        if counts.get(key):
            parts.append(f"{counts[key]} {label}" + ("" if counts[key] == 1 else "s"))
    return " and ".join(parts)


MAX_CHECKED = 200
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".git"}
# Long options, and letters of short ones, that make grep or rg print names or counts, not lines.
QUIET_LONG = {"--count", "--files-with-matches", "--files-without-match", "--files", "--quiet", "--count-matches"}
QUIET_LETTERS = set("lLcq")
# Words that run the next word as the command.
PREFIXES = {"sudo", "env", "command", "nohup", "time", "exec", "builtin", "nice", "ionice", "stdbuf", "caffeinate",
            "{", "}", "!", "then", "do", "else"}
# Programs whose output says nothing of the lines they read.
COUNTERS = {"wc", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "cksum"}
GLOB = re.compile(r"[*?\[]")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
LOOP = re.compile(r"\bfor\s+(\w+)\s+in\s+([^;]+?)\s*;\s*do\b(.*?)\bdone\b", re.DOTALL)
OUT = {">", ">>", "&>", ">|", "&>>"}


def _is_file(path):
    try:
        return path.is_file()
    except OSError:   # a name longer than the system allows is an argument, not a file
        return False


def _is_dir(path):
    try:
        return path.is_dir()
    except OSError:
        return False


def _patterns(pattern):
    """Glob patterns of the Grep tool as name patterns: "**/" dropped, "{a,b}" spelled out."""
    if not pattern:
        return []
    pattern = pattern.replace("**/", "")
    braces = re.search(r"\{([^{}]*)\}", pattern)
    if not braces:
        return [pattern]
    return [p for part in braces.group(1).split(",")
            for p in _patterns(pattern[:braces.start()] + part + pattern[braces.end():])]


def files_under(path, pattern=None, limit=MAX_CHECKED):
    """The files a recursive search reads under `path` (one file: itself), or None when there are
    more than `limit`: the check would not finish, so the search must be narrowed."""
    path = Path(path)
    if _is_file(path):
        return [path]
    patterns = _patterns(pattern)
    found = []
    for folder, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        for name in names:
            relative = (Path(folder) / name).relative_to(path).as_posix()
            if patterns and not any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(relative, p) for p in patterns):
                continue
            found.append(Path(folder) / name)
            if len(found) > limit:
                return None
    return found


def _lines(command):
    """The command lines of a script: continued lines joined, here-document bodies (data, not
    commands) left out."""
    lines, delimiter = [], None
    for line in command.replace("\\\n", " ").split("\n"):
        if delimiter is not None:
            if line.strip() == delimiter:
                delimiter = None
            continue
        lines.append(line)
        heredoc = HEREDOC.search(line)
        if heredoc:
            delimiter = heredoc.group(2)
    return lines


def _commands(line):
    """[(words, input files, writes its output to a file, piped into the next)] for one line,
    quotes respected: "홍길동|김철수" stays one word."""
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    result, words, inputs, writes, pending = [], [], [], False, None

    def close(piped):
        nonlocal words, inputs, writes
        if words or inputs:
            result.append((words, inputs, writes, piped))
        words, inputs, writes = [], [], False

    for token in lexer:
        if pending == "<":
            inputs.append(token)
            pending = None
            continue
        if pending:
            pending = None   # an output file, a heredoc word or a here-string: not shown input
            continue
        if token == "<":
            pending = "<"
        elif token in ("<<", "<<-", "<<<", ">&"):
            pending = "skip"
        elif token in OUT:
            if words and words[-1] == "2" and token in (">", ">>"):
                words.pop()   # 2> file: only errors go to the file; the output is still shown
            else:
                writes = True
            pending = "skip"
        elif token == "|":
            close(True)
        elif token and set(token) <= set(";&()|"):
            close(False)
        else:
            words.append(token)
    close(False)
    return result


def _program(words):
    """The words from the command itself on: prefixes and VAR=value assignments dropped, and
    `timeout DURATION` and `xargs` with their options."""
    words = list(words)
    while words:
        head = words[0]
        if head in PREFIXES or re.match(r"^\w+=", head):
            words = words[1:]
        elif Path(head).name == "timeout":
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^\d", words[0])):
                words = words[1:]
        else:
            break
    return words


def _quiet(program, options):
    for option in options:
        if option in QUIET_LONG:
            return True
        if option.startswith("-") and not option.startswith("--") and QUIET_LETTERS & set(option[1:]):
            return program != "sort"
    return False


def _shown_by(words, inputs, cwd, from_pipe=False):
    """Files one printing command shows, or None when a recursive search covers too many."""
    words = _program(words)
    if not words:
        return [Path(cwd) / p for p in inputs]
    program = Path(words[0]).name.lower()
    if program == "xargs":   # names come from the pipe: every file of the folder may be read
        rest = _program([w for w in words[1:] if not w.startswith("-")])
        if rest and SHOW.match(Path(rest[0]).name):
            return files_under(cwd)
        return []
    if not SHOW.match(program):
        return []
    options = [w for w in words[1:] if w.startswith("-")]
    if program in ("grep", "egrep", "rg") and _quiet(program, options):
        return []
    if program == "sed" and any(o == "-i" or o.startswith(("-i", "--in-place")) for o in options):
        return []   # edits the file in place and shows nothing
    recursive = program == "rg" or (program in ("grep", "egrep") and any(
        o in ("--recursive", "-r", "-R") or (not o.startswith("--") and ("r" in o[1:] or "R" in o[1:]))
        for o in options))
    paths = [Path(cwd) / p for p in inputs]
    for word in words[1:]:
        if word.startswith("-"):
            continue
        if GLOB.search(word):
            paths += [Path(p) for p in sorted(glob.glob(str(Path(cwd) / word)))[:MAX_CHECKED]]
        else:
            paths.append(Path(word) if Path(word).is_absolute() else Path(cwd) / word)
    if recursive and not from_pipe and not inputs and not any(_is_file(p) or _is_dir(p) for p in paths):
        paths.append(Path(cwd))   # grep -r and rg with no path, not reading a pipe, search the working folder
    found = []
    for candidate in paths:
        if _is_file(candidate):
            found.append(candidate)
        elif recursive and _is_dir(candidate):
            under = files_under(candidate)
            if under is None:
                return None
            found += under
    return found


def shown_files(command, cwd):
    """Files a command prints as they are: the files and globs a printing program reads, the files
    a recursive grep or rg reads, a loop's files, and `xargs` fed from a pipe, followed through
    `cd`. A pipeline that writes its output to a file or only counts shows nothing. None when a
    recursive search covers too many files."""
    cwd = Path(cwd)
    found = []
    for line in _lines(command):
        for loop in LOOP.finditer(line):
            body = loop.group(3)
            if re.search(r"\$\{?" + loop.group(1) + r"\b", body) and any(
                    SHOW.match(Path(w).name) for w in re.findall(r"[\w./-]+", body)):
                for word in shlex.split(loop.group(2)):
                    found += [Path(p) for p in sorted(glob.glob(str(cwd / word)))[:MAX_CHECKED] if _is_file(Path(p))]
        pipeline = []
        for words, inputs, writes, piped in _commands(line):
            words = _program(words)
            if words and words[0] == "cd" and not piped and not pipeline:
                target = Path(words[1]).expanduser() if len(words) > 1 else Path.home()
                target = target if target.is_absolute() else cwd / target
                if _is_dir(target):
                    cwd = target
                continue
            pipeline.append((words, inputs, writes))
            if piped:
                continue
            last_words, _, last_writes = pipeline[-1]
            last = _program(last_words)
            shown = not last_writes and not (last and Path(last[0]).name.lower() in COUNTERS)
            if shown:
                for index, (stage_words, stage_inputs, stage_writes) in enumerate(pipeline):
                    if stage_writes:
                        continue
                    files = _shown_by(stage_words, stage_inputs, cwd, from_pipe=index > 0)
                    if files is None:
                        return None
                    found += files
            pipeline = []
            if len(found) > MAX_CHECKED:
                return None
    return found


TOO_MANY = ("This command or search reads more files than the resident registration number check can "
            "read first. Name the files, or print only file names or counts (grep -l, grep -c).")
UNCHECKED = ("The resident registration number check could not read this command. Run it in simpler steps, "
             "one file per command.")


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
