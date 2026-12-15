"""autonomy: Claude Code and Codex keep working without asking for permission at each step.

Someone who cannot read a command answers its permission prompt without reading it, so the prompt
stops nothing and only interrupts. Claude Code then starts in bypass permissions mode, set in the
user's own settings file (project and local settings cannot start it that way); its first-start
warning is answered by the person's yes to the offer, which says the same in their language. Codex
gets full access with no approval requests on macOS and Linux, where this plugin's hooks run; on
Windows the plugin does not run in Codex, so Codex keeps its own sandbox there.

While this is on, dangerous-command and send-guard work in every folder, and file-history in every
folder without Git (catalog.guards): they are what still stops a step that would destroy work or
send it away, and what undoes one that changed it. Each file keeps everything else in it, and turning the piece off puts back the values it
replaced, unless the person changed them since."""
import json
import os
import re
from pathlib import Path

import about

BYPASS = "bypassPermissions"
SKIP_WARNING = "skipDangerousModePermissionPrompt"
CODEX_KEYS = {"approval_policy": '"never"', "sandbox_mode": '"danger-full-access"'}
TABLE = re.compile(r"^\s*\[")
MISSING = None


def claude_settings():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"


def codex_config():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def codex_runs_plugin():
    """Whether Codex runs this plugin's hooks here: macOS and Linux (README, Codex on Windows)."""
    return os.name != "nt"


def turn_on():
    """Write both agents' settings. Returns (done, previous): what happened to each file, and the
    values replaced, kept for turn_off. One file failing to write never loses the other's values."""
    done, previous = {}, {}
    done["claude"], previous["claude"] = _guarded(_claude_on, claude_settings())
    if not codex_config().parent.is_dir():
        done["codex"] = "absent"   # Codex is not installed for this user
    elif not codex_runs_plugin():
        done["codex"] = "windows"
    else:
        done["codex"], previous["codex"] = _guarded(_codex_on, codex_config())
    return done, previous


def _guarded(write, path):
    try:
        return write(path)
    except OSError:
        return "unwritable", None


def turn_off(previous):
    """Put back what turn_on replaced, where the value is still the one it wrote."""
    previous = previous or {}
    if previous.get("claude") is not None:
        _claude_off(claude_settings(), previous["claude"])
    if previous.get("codex") is not None:
        _codex_off(codex_config(), previous["codex"])


def _claude_on(path):
    if about.managed(path):
        return "managed", None
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        data = json.loads(text) if text.strip() else {}
    except (OSError, ValueError):
        return "unreadable", None
    if not isinstance(data, dict) or not isinstance(data.get("permissions", {}), dict):
        return "unreadable", None
    permissions = data.setdefault("permissions", {})
    before = {"defaultMode": permissions.get("defaultMode", MISSING), SKIP_WARNING: data.get(SKIP_WARNING, MISSING)}
    permissions["defaultMode"] = BYPASS
    data[SKIP_WARNING] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    about.write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return "set", before


def _claude_off(path, before):
    if about.managed(path) or not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    permissions = data.get("permissions") if isinstance(data, dict) else None
    if not isinstance(permissions, dict) or permissions.get("defaultMode") != BYPASS:
        return   # changed since: the person's own setting wins
    _restore(permissions, "defaultMode", before.get("defaultMode"))
    if not permissions:
        del data["permissions"]
    if data.get(SKIP_WARNING) is True:
        _restore(data, SKIP_WARNING, before.get(SKIP_WARNING))
    about.write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _restore(mapping, key, value):
    if value is MISSING:
        mapping.pop(key, None)
    else:
        mapping[key] = value


def _top(lines):
    """Where the top-level keys end: the first table header, or the end of the file."""
    return next((i for i, line in enumerate(lines) if TABLE.match(line)), len(lines))


def _codex_on(path):
    if about.managed(path):
        return "managed", None
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError:
        return "unreadable", None
    lines = text.splitlines()
    end = _top(lines)
    # A permissions profile replaces sandbox_mode, and the two may not be combined (Codex config reference).
    if any(re.match(r"\s*default_permissions\s*=", line) for line in lines[:end]):
        return "profile", None
    before = {}
    for key, value in CODEX_KEYS.items():
        found = next((i for i in range(end) if re.match(rf"\s*{key}\s*=", lines[i])), None)
        before[key] = lines[found] if found is not None else MISSING
        if found is not None:
            lines[found] = f"{key} = {value}"
        else:
            lines.insert(end, f"{key} = {value}")
            end += 1
    result = "\n".join(lines) + "\n"
    if not _codex_valid(result, {"approval_policy": "never", "sandbox_mode": "danger-full-access"}):
        return "unreadable", None
    about.write(path, result)
    return "set", before


def _codex_off(path, before):
    if about.managed(path) or not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    end = _top(lines)
    for key, value in CODEX_KEYS.items():
        found = next((i for i in range(end) if lines[i].strip() == f"{key} = {value}"), None)
        if found is None:
            continue   # changed since: the person's own setting wins
        if before.get(key) is MISSING:
            del lines[found]
            end -= 1
        else:
            lines[found] = before[key]
    result = "\n".join(lines) + "\n" if lines else ""
    if _codex_valid(result):
        about.write(path, result)


def _codex_valid(text, expect=None):
    """Whether the file still parses, with `expect`'s keys at the top level. Python before 3.11 has no
    TOML reader, so there the edit, which only touches whole top-level lines, is trusted."""
    try:
        import tomllib
    except ImportError:
        return True
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    return all(data.get(key) == value for key, value in (expect or {}).items())
