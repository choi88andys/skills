"""Opt-in mechanical checks of project instructions and staged source."""
from itertools import islice
import os
import re
import subprocess
import unicodedata
from pathlib import Path

from protection import git

RULES = {
    "machine-english": "Consider an English version of machine-read instructions. Compare both versions before adopting it.",
    "owned-todos": "Give each TODO an owner and resolution condition, or an issue reference.",
    "commented-code": "Delete obsolete code instead of commenting it out. Remove commented-out code on lines you change.",
    "rule-references": ("Quote each project path in instructions (`path`) or link it ([name](path)). When a file "
                        "moves or goes, fix the instructions that name it in the same change; a reference the "
                        "change broke stops the end of the turn."),
    "reference-signatures": "Point rules to a public contract in source instead of copying the function signature.",
    "single-instruction-source": "Keep each repeated instruction in one place and refer to it from other files.",
    "qualified-issue-links": "Join a cross-repository issue number to its full owner/repository name.",
    "ascii-list-markers": "Use ASCII list markers in terminal-facing instructions.",
    "plain-terminal-diagrams": "Use indentation or plain ASCII connectors in terminal-facing instructions.",
}
# 0.1.0 shipped two entries the reference check replaced; a saved choice or offer moves to it.
RENAMED = {"quoted-rule-paths": "rule-references", "live-rule-paths": "rule-references"}
# Terminals in Korean, Japanese and Chinese locales draw enclosed numbers and box drawing at an
# ambiguous width, so these are offered there or after a complaint about broken characters only.
TERMINAL = ("ascii-list-markers", "plain-terminal-diagrams")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
SOURCE = {".py", ".sh", ".js", ".ts", ".jsx", ".tsx", ".swift", ".dart", ".go", ".rs", ".java", ".kt", ".rb"}
MAX_FILE_BYTES = 512 * 1024
FILE_LIMIT = 200
PROSE_WORDS = re.compile(r"[^\W\d_]+", re.UNICODE)
ENGLISH = set("a an the and are as at be before by can check do each file files for from if in into is it of on only or run should that the then this to use when with without write you your".split())
PATH = re.compile(r"(?<![\w:/.-])(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,9}\b")
CODE_COMMENT = re.compile(r"^\s*(?:#|//)\s*(?:return\s+\w+|(?:if|for|while)\s*\(.+\)\s*\{|(?:def|func|function)\s+\w+\(|\w+(?:\.\w+)*\([^)]*\)\s*;?\s*$)")
LIST = re.compile(r"^\s*[-*]?\s*[\u2460-\u24ff\u2776-\u2793\u3251-\u325f\u32b1-\u32bf]")
DIAGRAM = re.compile(r"[\u2500-\u257f\u2580-\u259f]")
CROSS_REF = re.compile(r"\b[\w.-]+/[\w.-]+\s+#\d+")
SIGNATURE = re.compile(r"^\s*(?:\x60+)?(?:async\s+)?(?:def|func|function|fn)\s+\w+\s*\(")


def paths(root):
    """Read project-authored instructions and staged source within a bounded, local scope."""
    root = Path(root)
    options = [root / "CLAUDE.md", root / "AGENTS.md", root / ".claude/CLAUDE.md"]
    for folder in (".claude/rules", ".claude/skills", ".agents/skills", "skills"):
        base = root / folder
        if base.is_symlink():
            continue
        options.extend(islice(base.glob("**/*.md" if folder.endswith("rules") else "**/SKILL.md"), FILE_LIMIT))
    if (root / ".git").exists():
        names = git(root, "ls-files", "-z", "--", ":(glob)**/CLAUDE.md", ":(glob)**/AGENTS.md",
                    ":(glob)**/SKILL.md", ":(glob)**/.claude/rules/**/*.md").split(b"\0")
        options.extend(root / name.decode("utf-8", "surrogateescape") for name in names if name)
    instruction_paths = set(options)
    if (root / ".git").exists():
        staged = git(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").split(b"\0")
        options.extend(root / item.decode("utf-8", "surrogateescape") for item in staged if item)
    seen = set()
    for path in options:
        if path in seen or len(seen) >= FILE_LIMIT:
            continue
        if path not in instruction_paths and path.suffix not in SOURCE:
            continue
        if path.resolve() != path or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            continue
        seen.add(path)
        yield path, path in instruction_paths


def references(root, path, text):
    """(written, repo path) of each file reference in one instruction file's text: a backtick path
    and a relative markdown link, resolved as markdown does (from the file's folder, or from the
    project root for a leading /). URLs, anchors and paths that leave the project are skipped."""
    root, folder = Path(root), Path(path).parent
    for line in text.splitlines():
        for ref in re.findall(r"\x60([^\x60]+)\x60", line):
            if PATH.fullmatch(ref) and ".." not in Path(ref).parts:
                yield ref, ref
        for link in LINK.findall(line):
            if "://" in link or link.startswith(("#", "mailto:")):
                continue
            target = link.strip("<>").split("#", 1)[0]
            if not target:
                continue
            full = (root / target.lstrip("/")) if target.startswith("/") else (folder / target)
            try:
                rel = Path(os.path.normpath(full)).relative_to(root)
            except ValueError:
                continue
            yield link, str(rel)


def broken_references(root, base=None):
    """References that point at nothing now and did not already at `base` (a commit): the ones this
    change broke. Without a base, every broken reference."""
    root = Path(root)
    broken = set()
    for path, instructions in paths(root):
        if not instructions:
            continue
        relative = str(path.relative_to(root))
        for written, target in references(root, path, path.read_text(errors="replace")):
            if (root / target).exists():
                continue
            if base:
                old = git(root, "show", f"{base}:{relative}", check=False).decode("utf-8", "replace")
                old_path = root / relative
                if any(w == written for w, _ in references(root, old_path, old)) and subprocess.run(
                        ["git", "-C", str(root), "cat-file", "-e", f"{base}:{target}"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode != 0:
                    continue
            broken.add((relative, written))
    return sorted(broken)


def language(line):
    words = PROSE_WORDS.findall(re.sub(r"\x60[^\x60]*\x60", "", line.casefold()))
    if not words:
        return None
    text = " ".join(words)
    if any(any(ch.isalpha() and "LATIN" not in unicodedata.name(ch, "") for ch in word) for word in words):
        return "non-English candidate"
    if len(words) < 4:
        return None
    if set(words) & ENGLISH and sum(word in ENGLISH for word in words) >= len(words) / 5:
        return "en"
    # ASCII-only prose can be French, Indonesian, Swahili or another language.
    # An unavailable language model leaves a candidate for human inspection.
    try:
        import langid
    except ImportError:
        return "unclassified"
    return langid.classify(text)[0]


def inspect(scope, selected=None):
    root = Path(scope)
    findings = {key: [] for key in (RULES if selected is None else selected)}
    seen = set()
    inspected = {"instructions": 0, "source": 0}
    linguistic = {"prose_letters": 0, "candidate_letters": 0, "unclassified_letters": 0}
    for path, instructions in paths(root):
        inspected["instructions" if instructions else "source"] += 1
        relative = str(path.relative_to(root))
        fenced = False
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            def flag(rule):
                if rule in findings:
                    findings[rule].append({"file": relative, "line": number})
            if not instructions:
                if re.search(r"(?:#|//|/\*|\*)\s*TODO\b", line) and not re.search(
                        r"TODO(?:\([-\w.]+\):\s*\S|[^\n]*#\d+)", line):
                    flag("owned-todos")
                if CODE_COMMENT.match(line):
                    flag("commented-code")
                continue
            if line.lstrip().startswith(("\x60\x60\x60", "~~~")):
                fenced = not fenced
                continue
            if SIGNATURE.match(line):
                flag("reference-signatures")
            if fenced:
                continue
            if LIST.match(line):
                flag("ascii-list-markers")
            if DIAGRAM.search(line):
                flag("plain-terminal-diagrams")
            if CROSS_REF.search(line):
                flag("qualified-issue-links")
            for _, target in references(root, path, line):
                if not (root / target).exists():
                    flag("rule-references")
            plain = re.sub(r"\x60[^\x60]*\x60|https?://\S+|\[[^]]*\]\([^)]*\)", "", line)
            sentence = " ".join(plain.lstrip("-* ").casefold().split())
            if len(sentence) >= 45 and line.lstrip().startswith(("- ", "* ")):
                if sentence in seen:
                    flag("single-instruction-source")
                seen.add(sentence)
            if "machine-english" in findings:
                lang = language(plain)
                letters = sum(ch.isalpha() for ch in plain)
                if lang:
                    linguistic["prose_letters"] += letters
                    if lang != "en":
                        key = "unclassified_letters" if lang == "unclassified" else "candidate_letters"
                        linguistic[key] += letters
                        flag("machine-english")
    result = {key: {"matches": len(items), "locations": items[:20]} for key, items in findings.items()}
    for key, detail in result.items():
        detail["files_checked"] = inspected["source" if key in ("owned-todos", "commented-code") else "instructions"]
    if "machine-english" in result:
        total = linguistic["prose_letters"]
        linguistic["candidate_share"] = linguistic["candidate_letters"] / total if total else None
        linguistic["unclassified_share"] = linguistic["unclassified_letters"] / total if total else None
        result["machine-english"].update(linguistic)
    return result


def compare(before, after, source_language):
    """Compare user-supplied equivalent texts using one named reference encoding."""
    if not before or not after or not source_language:
        raise ValueError("Supply --before, --after and --language for the original text")
    try:
        import tiktoken
    except ImportError as exc:
        raise ValueError("Token comparison needs the optional tiktoken package in this Python environment") from exc
    encoding = tiktoken.get_encoding("cl100k_base")
    sizes = [len(encoding.encode_ordinary(Path(p).read_text(encoding="utf-8"))) for p in (before, after)]
    return {"language": source_language, "encoding": encoding.name, "before_tokens": sizes[0],
            "after_tokens": sizes[1], "tokens_saved": sizes[0] - sizes[1]}
