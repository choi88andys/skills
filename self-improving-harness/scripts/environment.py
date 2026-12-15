"""Which coding agents this machine actually uses, and where their instructions live.

Measurement and delivery follow this profile: an agent with no local sessions is neither measured
nor offered pieces, so a Claude-only user never sees Codex wording and the reverse. Read-only and
local; nothing here leaves the machine.
"""
import os
from pathlib import Path

CJK_LANGS = ("ko", "ja", "zh")


def data_dir():
    """The plugin's private folder on this computer: its database and the copies file-history keeps.

    The folder and HARNESS_TRIALS_HOME keep the name the plugin had before 0.12.0 (harness-trials), so a
    machine that ran it keeps its registry, measurements and kept copies after the rename."""
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return Path(os.environ.get("HARNESS_TRIALS_HOME") or base / "harness-trials").expanduser().resolve()


def claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def agents():
    """{agent: sessions folder} for each agent with a local session folder."""
    found = {}
    if (claude_home() / "projects").is_dir():
        found["claude"] = claude_home() / "projects"
    if (codex_home() / "sessions").is_dir():
        found["codex"] = codex_home() / "sessions"
    return found


def instructions(project=None):
    """Instruction files that exist: each agent's global file, then the project's."""
    candidates = [claude_home() / "CLAUDE.md", codex_home() / "AGENTS.md"]
    if project:
        root = Path(project)
        candidates += [root / "CLAUDE.md", root / ".claude/CLAUDE.md", root / "AGENTS.md", root / ".claude/rules"]
    return [str(path) for path in candidates if path.exists()]


def cjk_locale():
    """Whether the user's locale is Korean, Japanese or Chinese: terminals there render enclosed
    numbers and box drawing at ambiguous width, so the terminal rules are offered by default."""
    for key in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = os.environ.get(key, "")
        if value:
            return value.split("_")[0].split(".")[0].casefold() in CJK_LANGS
    return False


def profile(project=None):
    return {"agents": sorted(agents()), "instructions": instructions(project), "cjk_locale": cjk_locale()}
