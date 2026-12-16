"""Read coverage declared by installed user hooks. Never run a hook to discover what it does."""
import json
from pathlib import Path
import shlex

import autonomy
import environment

MANIFEST = "self-improving-harness.json"
MAX_BYTES = 256_000


def _object(path):
    try:
        if path.is_file() and path.stat().st_size <= MAX_BYTES:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def already_autonomous(agent):
    """Only skip the prompt when this agent already has the requested defaults."""
    if agent == "claude":
        permissions = _object(autonomy.claude_settings()).get("permissions")
        return isinstance(permissions, dict) and permissions.get("defaultMode") == autonomy.BYPASS
    try:
        text = autonomy.codex_config().read_text(encoding="utf-8")
    except (ValueError, OSError):
        return False
    lines = text.splitlines()
    top = [line.strip() for line in lines[:autonomy._top(lines)]]
    return all(f"{key} = {value}" in top for key, value in autonomy.CODEX_KEYS.items()) and autonomy._codex_valid(
        text, {key: json.loads(value) for key, value in autonomy.CODEX_KEYS.items()})


def _applies(condition, scope):
    if condition is None:
        return True
    # A branch hook may be installed everywhere but idle outside a protected checkout.
    folder = Path(scope) / ".claude"
    if (folder / "policy.local.json").exists():
        return False
    strategy = _object(folder / "policy.json").get("branchStrategy")
    if not isinstance(strategy, dict) or strategy.get("type") in (None, "none"):
        return False
    branch, protected = strategy.get("defaultBranch"), strategy.get("protectedBranches")
    if not branch or not isinstance(protected, list) or branch not in protected:
        return False
    return condition == "protected-default" or (
        condition == "primary-worktree" and strategy.get("requireWorktree") is True)


def _command(hook):
    """Only a direct invocation with a fixed path can identify a companion manifest."""
    if not isinstance(hook, dict) or hook.get("type") != "command" or any(
            hook.get(key) for key in ("async", "asyncRewake", "once", "disabled", "if")):
        return
    raw = hook.get("command")
    if not isinstance(raw, str) or any(c in raw for c in ";&|<>\n`\0"):
        return
    try:
        words = shlex.split(raw)
        if words and words[0] in ("bash", "sh", "python3"):
            words = words[1:]
        if words:
            script = Path(words[0].replace("$HOME/", str(Path.home()) + "/", 1)).expanduser()
            if script.is_absolute() and script.is_file():
                return script, words[1:]
    except (ValueError, OSError, RuntimeError):
        pass


def pieces(scope, agent):
    """Piece IDs provided by synchronous PreToolUse hooks of this agent at this project.

    Match the script, arguments and tool filter exactly. Unrecognized configurations leave
    suggestions available. Nothing here changes consent or the protections that actually run.
    """
    settings = (environment.codex_home() / "hooks.json" if agent == "codex"
                else environment.claude_home() / "settings.json")
    config = _object(settings)
    hooks = config.get("hooks")
    if config.get("disableAllHooks") or not isinstance(hooks, dict):
        return set()
    groups = hooks.get("PreToolUse")
    found, manifests = set(), {}
    for group in groups if isinstance(groups, list) else ():
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            continue
        for hook in group["hooks"]:
            command = _command(hook)
            if not command:
                continue
            script, args = command
            folder = script.parent
            if folder not in manifests:
                manifests[folder] = _object(folder / MANIFEST)
            rules = manifests[folder].get(script.name)
            for rule in rules if isinstance(rules, list) else ():
                if not isinstance(rule, dict) or rule.get("args", []) != args:
                    continue
                if rule.get("matcher") != group.get("matcher") or not _applies(rule.get("requires"), scope):
                    continue
                target = rule.get("target")
                if target is not None and (not isinstance(target, str) or "\0" in target or target not in args
                                           or Path(target).name != target or not (folder / target).is_file()):
                    continue
                ids = rule.get("pieces")
                if isinstance(ids, list):
                    found.update(piece for piece in ids if isinstance(piece, str))
    return found
