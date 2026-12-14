"""Local checks for Claude's edit tools and Bash. Never execute the inspected command."""
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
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
OUTBOUND = re.compile(r"\b(?:curl|wget|scp|rsync)\s")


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


def danger(raw, surface, cwd):
    if DESTRUCTIVE.search(surface):
        if re.search(r"\bgit\s+branch\s+", surface) and recoverable_branches(raw, cwd):
            return
        if REMOVE.search(surface) and not DESTRUCTIVE.search(REMOVE.sub(" ", surface)):
            way = trash_command()
            reason = "Deleting with rm cannot be undone."
            if way:
                reason += " Move it to the Trash instead (%s), which can be undone." % way
            return reason + (" A temporary folder needs no deleting: create a new one with a unique name for each "
                             "try instead of clearing an old one.")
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
        for word in shlex.split(raw):
            if "@" in word and not word.startswith(("http:", "https:")):
                path = Path(cwd) / word.partition("@")[2]
                if not path.is_file() or path.stat().st_size > MAX_BYTES or credential(path.read_bytes()):
                    return "The outgoing file contains a possible credential or could not be checked."
        if re.search(r"(?:^|\s)(?:-T|--upload-file|--post-file|--body-file)(?:\s|=)", raw):
            return "Inspect the upload file separately before sending it."


def bash_check(piece, event):
    raw = event["tool_input"]["command"]
    cwd = event["cwd"]
    try:
        surface = shell_surface(raw).replace(chr(39), " ").replace(chr(34), " ")
        # Quoted directory arguments can disappear from the executable surface. Resolve targets from raw words.
        match = re.search(r"\bgit\b[^;&|\n]*?\b(switch|checkout)\b", surface)
        if piece == "secret-before-push" and re.search(r"\bgit\b[^;&|\n]*\bpush\b", surface):
            return push_check(raw, cwd)
        if piece == "main-checkout" and match:
            return checkout_check(raw, cwd, match[1])
        if piece == "dangerous-command":
            surface = re.sub(r"\bgit\s+(?:(?:-C|-c)\s+\S+\s+)+", "git ", surface)
            return danger(raw, surface, cwd)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "The enabled protection could not complete its local check. Inspect the operation separately."
