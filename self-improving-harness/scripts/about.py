"""about-me: what the person told Claude about their work, kept in the user-level instruction file of
each agent this computer has, so every session in every folder answers for them.

The note sits between two markers, so it can be found, replaced and never written twice. Anthropic's
product designers wrote theirs by hand ("Create specific instructions telling Claude you're a designer
with little coding experience", How Anthropic teams use Claude Code, p.18); nothing judged them from
their setup, which engineers had made. Offer an interview when no work profile is already supplied;
whether the person writes code is still their answer, not a guess from Git or instruction files.
"""
import os
import re
import shutil
import tempfile
from pathlib import Path

import environment

# The markers keep the plugin's name before 0.12.0 (harness-trials), so a block written then is still found.
START = "<!-- harness-trials:about-me -->"
END = "<!-- /harness-trials:about-me -->"
BLOCK = re.compile(re.escape(START) + r".*?" + re.escape(END) + r"\n?", re.DOTALL)
MAX_NOTE = 2000
# Explicit global profiles and an opt-out declaration for externally managed instructions. Do not
# treat a long instructions file, a Git checkout, or developer vocabulary as a work profile.
PROFILE = re.compile(
    r"(?im)^(?:<!--\s*self-improving-harness:about-me provided\s*-->|"
    r"#{1,6}[ \t]+(?:about me|my work|work profile|user profile|work context|내 업무|나의 업무|"
    r"업무 소개|업무 맥락|사용자 프로필)[ \t]*#*[ \t]*\n(?:[ \t]*\n)*"
    r"[ \t]*(?![#<\s])[^\n]+)"
)


def targets():
    """The user-level instruction file of each agent installed here: Claude Code reads CLAUDE.md in
    its config folder and Codex reads AGENTS.md in its home, in every session and every folder."""
    found = []
    if environment.claude_home().is_dir():
        found.append(environment.claude_home() / "CLAUDE.md")
    if environment.codex_home().is_dir():
        found.append(environment.codex_home() / "AGENTS.md")
    return found


def written():
    """Whether a note from this piece is in an agent's user-level instruction file."""
    for path in targets():
        try:
            if START in path.read_text(encoding="utf-8", errors="replace"):
                return True
        except OSError:
            continue
    return False


def managed(path):
    """A file another tool keeps: a link, such as one into a dotfiles repository, or a file inside a
    Git work tree. Writing it would change that repository behind its owner's back."""
    if path.is_symlink():
        return True
    folder = path.parent.resolve()
    return any((parent / ".git").exists() for parent in (folder, *folder.parents))


def managed_only():
    """An automatic interview has nowhere to save when every target belongs to another manager."""
    files = targets()
    return bool(files) and all(managed(path) for path in files)


def block(note):
    return f"{START}\n## About me\n{note.strip()}\n{END}\n"


def write(path, text):
    """Replace the file in one step, so a reader never sees half a file; keep its permissions."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".about-me-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def save(note):
    """Put the note in each target, replacing an earlier one. Returns (written, managed) paths; a
    managed file is left alone for the person to add the note to themselves. The rest of a file stays
    byte for byte, its line endings too."""
    if START in note or END in note:
        raise ValueError("Leave the about-me markers out of the note: the plugin writes them")
    done, skipped = [], []
    for path in targets():
        if managed(path):
            skipped.append(str(path))
            continue
        text = ""
        if path.exists():
            with path.open(encoding="utf-8", newline="") as stream:
                text = stream.read()
        if BLOCK.search(text):
            text = BLOCK.sub(lambda _: block(note), text, count=1)
        else:
            text = (text.rstrip("\r\n") + "\n\n" if text.strip() else "") + block(note)
        write(path, text)
        done.append(str(path))
    return done, skipped


def interview(command):
    """What Claude does once the person says yes: read first, ask only what is missing, save."""
    files = " and ".join(str(path) for path in targets()) or "the user-level instruction file"
    return ("Help the user tell you once what they do, so every later conversation answers for them. First read "
            f"what is already known: {files}, and what you remember about them. Tell them in a few plain lines what "
            "is already written. Then ask only for what is missing, in one message, with short choices where you "
            "can: their job or role; whether they write code; the programs they use for work; the units and formats "
            "they work in (currency, dates, decimal places, rounding); and what they can check themselves. Write the "
            "answers as 3 to 8 short lines in their language and save them with "
            f"{command} --text \"LINES\", adding --not-developer when they do not write code. Do not edit those "
            "files yourself. Then show what you saved and say they can ask you to change it any time. When the "
            "output lists a managed file, show its block and that file: another tool keeps it, so the user pastes "
            "the block there. When the output has an offer, end your reply with the offer, word for word."
            + (" In PowerShell, start the command with & ." if os.name == "nt" else ""))
