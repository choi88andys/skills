"""Local checks for Claude's edit tools and shell commands. Never execute the inspected command."""
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# Where the PowerShell tool is on (Windows with a claude.ai account, even with Git Bash installed),
# Claude Code routes shell commands through it, so a check that knows only Bash never sees them.
SHELL_TOOLS = {"Bash", "PowerShell"}
MAX_BYTES = 64 * 1024 * 1024
RULES = {
    "private key": rb"-----BEGIN[ A-Z]*PRIVATE KEY-----",
    "access key": rb"\bAKIA[0-9A-Z]{16}\b",
    "repository token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b",
    "API credential": rb"\bsk-(?:[A-Za-z0-9]{32,}|[a-z]{2,12}-[A-Za-z0-9_-]{40,})\b",
    "messaging credential": rb"\b(?:xox[abeprs]-[0-9]+-[A-Za-z0-9-]{8,}|xapp-[0-9]-[A-Za-z0-9-]{20,})",
    "webhook": rb"https://hooks\.slack\.com/services/[A-Za-z0-9]{8,}/[A-Za-z0-9]{8,}/[A-Za-z0-9]{16,}",
    "Google API credential": rb"\bAIza[0-9A-Za-z_-]{35}\b",
    "context API credential": rb"\bctx7sk-[A-Za-z0-9_-]{16,}\b",
}
PATTERNS = [(label, re.compile(pattern)) for label, pattern in RULES.items()]


def credential(data):
    for label, pattern in PATTERNS:
        for match in pattern.finditer(data):
            value = match.group()
            if value.startswith(b"AKIA") and value.endswith(b"EXAMPLE"):
                continue
            if not re.search(rb"(.)\1{7}", value):
                return label


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=check, timeout=10).stdout


def default_branch(root):
    remote = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    return remote.decode().strip().partition("/")[2]


def protected_write(event, scope):
    data = event.get("tool_input", {})
    target = data.get("file_path") or data.get("notebook_path")
    if not target:
        return
    path = (Path(event["cwd"]) / target).resolve()
    root = next((p for p in path.parents if (p / ".git").exists()), None)
    if root is None or root != Path(scope):
        return
    branch = git(root, "symbolic-ref", "--short", "HEAD", check=False).decode().strip()
    if branch and branch in {"main", "master", "develop", default_branch(root)}:
        return "This file belongs to a protected branch. Make the edit in a feature worktree."


def shell_surface(raw):
    return subprocess.run(["bash", str(SCRIPTS / "exec-surface.sh")], input=raw, text=True,
                          capture_output=True, check=True, timeout=3).stdout


# PowerShell takes typographic quotes as quotes too; a lexer that did not would read the text after
# one as live code or, worse, hide live code inside what it thinks is a string.
SINGLE_QUOTES = "'‘’‚‛"
DOUBLE_QUOTES = '"“”„'
PS_START = r"(?:^|[\s;&|({}])"
# A command name may carry its module: Microsoft.PowerShell.Management\Remove-Item.
PS_NAME = PS_START + r"(?:[\w.]+\\)?"
# The call operator runs a command named by a string (& 'Remove-Item' x), so its name is read raw.
PS_REENTRY = re.compile(PS_NAME + r"(?:(?:cmd|bash|sh|wsl|powershell|pwsh)(?:\.exe)?\s|"
                        r"(?:iex|invoke-expression|invoke-command|icm|start-process|saps|start)(?=[\s(]|$))"
                        r"|&\s*(?:''|\"\")", re.I)
DASHES = re.compile("[–—―]")   # PowerShell reads these as the hyphen in names and parameters


def _ps_code(s, i, close=False):
    """PowerShell code from `i` to the end, or to the `)` that closes a `$(`: comments and string
    literals drop out; `$( )` inside a double-quoted string stays, because PowerShell runs it."""
    out, depth, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "`":   # PowerShell's escape character; a backslash is a path separator here
            # Outside a string the escaped character stands for itself (Re`move-Item is Remove-Item),
            # and an escaped line break continues the line.
            out.append(" " if s[i + 1:i + 2] in ("\r", "\n") else s[i + 1:i + 2])
            i += 2
            continue
        if close and c == "(":
            depth += 1
        elif close and c == ")":
            if not depth:
                return "".join(out), i + 1
            depth -= 1
        # A comment starts only where a token can; anywhere else the text stays live.
        at_token = i == 0 or s[i - 1] in " \t\r\n;|&(){}"
        if at_token and s.startswith("<#", i):
            end = s.find("#>", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            continue
        if at_token and c == "#":
            end = s.find("\n", i)
            i = n if end < 0 else end
            continue
        if c == "@" and i + 2 < n and s[i + 1] in SINGLE_QUOTES + DOUBLE_QUOTES and s[i + 2] in "\r\n":
            quotes = SINGLE_QUOTES if s[i + 1] in SINGLE_QUOTES else DOUBLE_QUOTES
            end = re.compile("[\r\n][" + quotes + "]@").search(s, i + 2)
            if not end:   # unterminated: keep the rest, which can only find more
                out.append(s[i:])
                break
            out.append(" '' " if quotes == SINGLE_QUOTES else _ps_live(s[i + 2:end.start()]))
            i = end.end()
            continue
        if c in SINGLE_QUOTES:
            j = i + 1
            while j < n:
                if s[j] not in SINGLE_QUOTES:
                    j += 1
                elif j + 1 < n and s[j + 1] in SINGLE_QUOTES:
                    j += 2   # a doubled quote is one literal quote
                else:
                    break
            if j >= n:   # unterminated: keep the rest, which can only find more
                out.append(s[i:])
                break
            out.append(" '' ")
            i = j + 1
            continue
        if c in DOUBLE_QUOTES:
            part, i = _ps_double(s, i + 1)
            out.append(part)
            continue
        if c == "$" and s[i + 1:i + 2] == "(":
            inner, i = _ps_code(s, i + 2, close=True)
            out.append("$(" + inner + ")")
            continue
        out.append(c)
        i += 1
    return "".join(out), n


def _ps_double(s, i):
    """A double-quoted string from just after its opening quote: only its `$( )` parts run."""
    start, live, n = i - 1, [], len(s)
    while i < n:
        c = s[i]
        if c == "`":
            i += 2
        elif c in DOUBLE_QUOTES and i + 1 < n and s[i + 1] in DOUBLE_QUOTES:
            i += 2   # a doubled quote is one literal quote
        elif c in DOUBLE_QUOTES:
            return ('"' + " ".join(live) + '"' if live else ' "" '), i + 1
        elif c == "$" and s[i + 1:i + 2] == "(":
            inner, i = _ps_code(s, i + 2, close=True)
            live.append("$(" + inner + ")")
        else:
            i += 1
    return s[start:], n   # unterminated: keep the rest, which can only find more


def _ps_live(body):
    live, i = [], 0
    while True:
        i = body.find("$(", i)
        if i < 0:
            return '"' + " ".join(live) + '"' if live else ' "" '
        inner, i = _ps_code(body, i + 2, close=True)
        live.append("$(" + inner + ")")


def powershell_surface(raw):
    """The executable text of a PowerShell command, computed here so no Bash is needed. A command
    that hands text to another shell or to Invoke-Expression is judged on its raw text, as Bash's
    reentry rule does."""
    raw = DASHES.sub("-", raw)
    surface = _ps_code(raw, 0)[0]
    return raw if PS_REENTRY.search(surface) else surface


def command_surface(raw, tool):
    return powershell_surface(raw) if tool == "PowerShell" else shell_surface(raw)


def git_call(raw, cwd, verb):
    """Resolve a single literal git command. An ambiguous target requires a separate tool call."""
    if re.search(r"[;&|$()\n<>*\x60]", raw):
        return
    words = shlex.split(raw)
    while words and words[0] in ("command", "exec"):
        words.pop(0)
    if not words or Path(words.pop(0)).name != "git":
        return
    while words[:1] == ["-C"] and len(words) >= 2:
        cwd = Path(cwd) / words[1]
        words = words[2:]
    if words[:1] == [verb]:
        return Path(cwd).resolve(), words[1:]


def push_check(raw, cwd):
    call = git_call(raw, cwd, "push")
    if not call:
        return "Run the push as one literal Git command so its outgoing history can be checked."
    directory, args = call
    # Inspect every locally reachable ref, plus explicitly named source objects. Subtract only
    # the selected destination's tracking refs. Earlier commits may contain data deleted later.
    options = {"-u", "--set-upstream", "--tags", "--all", "--force", "-f", "--force-with-lease",
               "--atomic", "--follow-tags", "--delete", "-d", "--dry-run", "-n", "--verbose", "-v"}
    if any(a.startswith("-") and a not in options for a in args):
        return "Use a push with an explicit remote and refspec so the outgoing objects can be checked."
    positional = [a for a in args if a not in options]
    if "--delete" in args or "-d" in args:
        return
    refs = ["--all", "HEAD"]
    for spec in positional[1:]:
        src = spec.lstrip("+").partition(":")[0]
        if src:
            refs.append(git(directory, "rev-parse", "--verify", "--end-of-options", src + "^{object}").decode().strip())
    # A push URL can differ from the fetch URL. Avoid using another server's refs as evidence.
    if positional and re.fullmatch(r"[\w.-]+", positional[0]):
        remote = positional[0]
        fetch_url = git(directory, "remote", "get-url", remote, check=False)
        push_urls = git(directory, "remote", "get-url", "--push", "--all", remote, check=False)
        if fetch_url and fetch_url == push_urls:
            refs.extend(["--not", "--remotes=" + remote])
    if not credential(b"AKIA" + b"B23C45D67E89F12G"):
        return "The credential check failed its self-test."
    objects = git(directory, "rev-list", "--objects", "--no-object-names", *refs, "--").splitlines()
    if not objects:
        return
    ids = b"\n".join(objects) + b"\n"
    def batch(option):
        return subprocess.run(["git", "-C", str(directory), "cat-file", option], input=ids,
                              capture_output=True, timeout=15, check=True).stdout
    sizes = batch("--batch-check=%(objectsize)").splitlines()
    if len(sizes) != len(objects) or sum(map(int, sizes)) > MAX_BYTES:
        return "The outgoing objects exceed the local scan limit. Review and push a smaller range."
    label = credential(batch("--batch"))
    if label:
        return f"The outgoing history contains a possible {label}. Inspect it before pushing."


def checkout_check(raw, cwd, verb):
    call = git_call(raw, cwd, verb)
    if not call:
        return "Run the branch switch separately so its checkout can be identified."
    directory, args = call
    if verb == "checkout" and "--" in args:
        return
    top = git(directory, "rev-parse", "--show-toplevel", check=False).decode().strip()
    if not top:
        return
    main = git(directory, "worktree", "list", "--porcelain", "-z").split(b"\0", 1)[0]
    if main != b"worktree " + os.fsencode(top):
        return
    branch = git(directory, "symbolic-ref", "--short", "HEAD", check=False).decode().strip()
    if branch and branch in {"main", "master", "develop", default_branch(directory)} and args != [branch]:
        return "Keep the primary checkout on its protected branch. Use a linked worktree for the switch."


DESTRUCTIVE = re.compile(
    r"(?:^|[\s;&|(/])(?:rm\s|shred\s|mkfs(?:\.\w+)?\s|diskutil\s+(?:erase|partition|zero|secure)|"
    r"dd\s+[^;&|]*of=/dev/|find\s+[^;&|]*-(?:delete|exec\s+rm)|kubectl\s+[^;&|]*\bdelete\b|"
    r"docker\s+(?:system|volume)\s+prune|git\s+(?:reset\s+[^;&|]*--hard|clean\s+[^;&|]*-[\w]*f|"
    r"stash\s+(?:clear|drop)|branch\s+[^;&|]*-[\w]*D|reflog\s+expire|gc\s+[^;&|]*--prune|"
    r"(?:checkout|restore)\s+(?:--\s+)?\.(?:\s|$)|worktree\s+remove\s+[^;&|]*(?:-f|--force)|"
    r"push\s+[^;&|]*(?:--force\b|-[\w]*f\b))|gh\s+(?:repo|release|secret|variable)\s+delete)"
    r"|(?:curl|wget)\b[^;&|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b")
# rm and find's delete forms. When nothing else in the command is destructive, the block names the
# ways out: a stop without one sends the agent to ask the person to run the delete by hand, and such
# asks tend to be approved unread.
REMOVE = re.compile(r"(?:^|[\s;&|(/])(?:rm\s|find\s+[^;&|]*-(?:delete|exec\s+rm))")
SQL_CLIENT = re.compile(r"\b(?:psql|mysql|mariadb|sqlite3?|sqlcmd|duckdb|pgcli|sqlplus|mongosh)\b")
OUTBOUND = re.compile(r"\b(?:curl|wget|scp|rsync)(?:\.exe)?\s")
# PowerShell resolves command names in any case. Remove-Item's aliases and cmd's delete built-ins
# delete for good; the rest wipe content or disks, or run what a download returns.
PS_REMOVE = re.compile(PS_NAME + r"(?:remove-item|ri|rm|del|erase|rd|rmdir)(?=\s|$)", re.I)
PS_DESTRUCTIVE = re.compile(PS_NAME + r"(?:clear-content|clc|clear-recyclebin|format-volume|clear-disk|initialize-disk|"
                            r"remove-partition|format(?:\.com)?)(?=\s|$)", re.I)
# Fetching and running in one command, in any order or statement: iwr | iex, $s = irm ...; iex $s.
PS_WEB = re.compile(r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod|downloadstring|downloadfile|downloaddata|"
                    r"curl|wget|start-bitstransfer)\b", re.I)
PS_RUN = re.compile(r"\b(?:iex|invoke-expression)\b|\[scriptblock\]::create", re.I)
PS_OUTBOUND = re.compile(PS_NAME + r"(?:invoke-webrequest|invoke-restmethod|iwr|irm|curl|wget|send-mailmessage|"
                         r"start-bitstransfer)(?:\.exe)?(?=\s|$)", re.I)
# .NET sends that name no cmdlet: WebClient's Upload* methods and SmtpClient.
PS_SEND_API = re.compile(r"\.upload(?:file|string|data|values)\w*\s*\(|smtpclient\b", re.I)
# -e, -ec, -en, -enc ... -EncodedCommand, with - or /: base64 text no local check can read.
PS_ENCODED = re.compile(r"\b(?:powershell|pwsh)(?:\.exe)?\b[^;|]*\s[-/]e(?:c|n\w*)?(?=\s)", re.I)
# A Bash command that starts PowerShell or cmd gets the PowerShell checks on its raw text.
PS_LAUNCH = re.compile(r"(?:^|[\s;&|(])(?:powershell|pwsh|cmd)(?:\.exe)?\s", re.I)


def recoverable_branches(raw, cwd):
    call = git_call(raw, cwd, "branch")
    if not call:
        return False
    directory, args = call
    if not args or args[0] != "-D" or len(args) < 2:
        return False
    for name in args[1:]:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", name):
            return False
        result = subprocess.run(["bash", str(SCRIPTS / "branch-recreatable.sh"), "-C", str(directory),
                                 name, "--remotes"], capture_output=True, timeout=5)
        if result.returncode or not result.stdout.startswith(b"PROVEN"):
            return False
    return True


def trash_command():
    """How this computer moves a file to the Trash, or None. macOS ships `trash` in /usr/bin on
    recent releases; desktop Linux has `gio trash`. Named only where it exists, so the way out
    the block gives always runs."""
    if shutil.which("trash"):
        return "trash <path>"
    if shutil.which("gio"):
        return "gio trash <path>"
    return None


def windows():
    return os.name == "nt"


def recycle_command():
    """How PowerShell on Windows moves a path to the Recycle Bin, which can be undone; None elsewhere."""
    if not windows():
        return None
    return ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
            "'<file>', 'OnlyErrorDialogs', 'SendToRecycleBin'), or ::DeleteDirectory for a folder")


TEMPORARY = (" A temporary folder needs no deleting: create a new one with a unique name for each "
             "try instead of clearing an old one.")


def powershell_danger(raw, surface):
    raw = DASHES.sub("-", raw)
    if PS_ENCODED.search(raw):
        return "An encoded PowerShell command cannot be checked. Run the command as plain text."
    rest = PS_REMOVE.sub(" ", surface)
    if (PS_DESTRUCTIVE.search(surface) or (PS_WEB.search(surface) and PS_RUN.search(surface))
            or (rest != surface and DESTRUCTIVE.search(rest))):
        return "This command can discard data or run a download. Preview it and use a recoverable operation."
    if rest != surface:
        way = recycle_command() or trash_command()
        reason = "Deleting with Remove-Item, del or rd cannot be undone."
        if way:
            reason += " Move it to the %s instead (%s), which can be undone." % (
                "Recycle Bin" if windows() else "Trash", way)
        return reason + TEMPORARY
    if PS_SEND_API.search(surface):
        return "Inspect this transfer separately. Its complete payload cannot be checked locally."
    if PS_OUTBOUND.search(surface):
        if credential(raw.encode()):
            return "The outgoing command contains a possible credential."
        if (re.search(r"send-mailmessage|start-bitstransfer", surface, re.I)
                or re.search(r"\|\s*(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b", surface, re.I)
                or re.search(r"(?:^|\s)-body[\s:]+[$(@]", raw, re.I)):
            return "Inspect this transfer separately. Its complete payload cannot be checked locally."
        if re.search(r"(?:^|\s)-(?:infile|form)(?:[\s:]|$)", raw, re.I):
            return "Inspect the upload file separately before sending it."


def unquoted(text):
    return re.sub("[" + SINGLE_QUOTES + DOUBLE_QUOTES + "]", " ", text)


def danger(raw, surface, cwd, dialect="bash"):
    if dialect == "powershell" or PS_LAUNCH.search(surface):
        # Bash blanks the quoted command it hands to PowerShell or cmd, so that one is judged raw.
        reason = powershell_danger(raw, surface if dialect == "powershell" else unquoted(raw))
        if reason:
            return reason
    if DESTRUCTIVE.search(surface):
        if re.search(r"\bgit\s+branch\s+", surface) and recoverable_branches(raw, cwd):
            return
        if REMOVE.search(surface) and not DESTRUCTIVE.search(REMOVE.sub(" ", surface)):
            way = trash_command()
            reason = "Deleting with rm cannot be undone."
            if way:
                reason += " Move it to the Trash instead (%s), which can be undone." % way
            return reason + TEMPORARY
        return "This command can discard data or run a download. Preview it and use a recoverable operation."
    if SQL_CLIENT.search(surface):
        statements = re.split(r";", raw.lower())
        if any(re.search(r"\b(?:drop\s+(?:table|database)|truncate\b)", s) or
               (re.search(r"\b(?:delete\s+from|update\s+\S+\s+set)\b", s) and not re.search(r"\bwhere\b", s))
               for s in statements):
            return "Review the affected database objects and rows before running this write."
    if OUTBOUND.search(surface):
        if credential(raw.encode()):
            return "The outgoing command contains a possible credential."
        if re.search(r"\b(?:scp|rsync)\s", surface) or re.search(r"(?:@-|<|\||\$\()", raw):
            return "Inspect this transfer separately. Its complete payload cannot be checked locally."
        # PowerShell keeps backslashes in paths, which POSIX splitting would read as escapes.
        for word in shlex.split(raw, posix=dialect != "powershell"):
            if "@" in word and not word.startswith(("http:", "https:")):
                path = Path(cwd) / unquoted(word.partition("@")[2]).strip()
                if not path.is_file() or path.stat().st_size > MAX_BYTES or credential(path.read_bytes()):
                    return "The outgoing file contains a possible credential or could not be checked."
        if re.search(r"(?:^|\s)(?:-T|--upload-file|--post-file|--body-file)(?:\s|=)", raw):
            return "Inspect the upload file separately before sending it."


def shell_check(piece, event):
    raw = event["tool_input"]["command"]
    cwd = event["cwd"]
    dialect = "powershell" if event.get("tool_name") == "PowerShell" else "bash"
    try:
        surface = unquoted(command_surface(raw, event.get("tool_name")))
        # Quoted directory arguments can disappear from the executable surface. Resolve targets from raw words.
        match = re.search(r"\bgit\b[^;&|\n]*?\b(switch|checkout)\b", surface)
        if piece == "secret-before-push" and re.search(r"\bgit\b[^;&|\n]*\bpush\b", surface):
            return push_check(raw, cwd)
        if piece == "main-checkout" and match:
            return checkout_check(raw, cwd, match[1])
        if piece == "dangerous-command":
            surface = re.sub(r"\bgit\s+(?:(?:-C|-c)\s+\S+\s+)+", "git ", surface)
            return danger(raw, surface, cwd, dialect)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):   # deep $( ) nesting: RecursionError
        return "The enabled protection could not complete its local check. Inspect the operation separately."
