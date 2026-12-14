"""wait-alerts: a desktop notification with what each system has built in, and Codex's own notice for
approval requests, which no Codex hook can see.

Claude Code shows desktop notifications by itself only in Ghostty, Kitty and iTerm2; Apple Terminal
gets at most a bell and other terminals nothing (code.claude.com/docs/en/terminal-config). So the
plugin shows its own: osascript on macOS, a toast through Windows PowerShell on Windows, notify-send
on a Linux desktop. Nothing waits for them: a hook that notifies must never hold the turn.
"""
import os
import re
import shutil
import subprocess
import sys

import about
import environment

try:
    import tomllib   # Python 3.11 and later: check a config before writing it
except ImportError:
    tomllib = None

# Windows: a toast through the Windows Runtime API that Windows PowerShell 5.1 loads, shown under
# PowerShell's own app id; the words come in through the environment, so nothing is quoted into the
# script. Not run on the maintainer's Macs: the first real check is a Windows PC.
TOAST = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]"
    " | Out-Null; "
    "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
    "$t = $x.GetElementsByTagName('text'); "
    "$t.Item(0).AppendChild($x.CreateTextNode($env:HARNESS_TRIALS_TITLE)) | Out-Null; "
    "$t.Item(1).AppendChild($x.CreateTextNode($env:HARNESS_TRIALS_MESSAGE)) | Out-Null; "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
    ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
APPROVALS = 'notifications = ["approval-requested"]'


def _applescript(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def send(title, message, sound=True):
    """Show a notification and return at once. Returns the command started, or None where the system
    has no way to show one."""
    env = None
    if sys.platform == "darwin":
        script = f"display notification {_applescript(message)} with title {_applescript(title)}"
        command = ["osascript", "-e", script + (' sound name "Glass"' if sound else "")]
    elif os.name == "nt":
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", TOAST]
        env = dict(os.environ, HARNESS_TRIALS_TITLE=title, HARNESS_TRIALS_MESSAGE=message)
    elif shutil.which("notify-send"):
        command = ["notify-send", title, message]
    else:
        return None
    detach = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}   # no console window
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=env, **detach)
    except OSError:
        return None
    return command


def codex_approvals():
    """Turn on Codex's notice for approval requests ([tui] notifications) in its config.toml, which a
    Codex hook cannot see. Left alone when Codex is not here, when notifications are already set, or
    when another tool keeps the file. Returns the file written, or None."""
    if not environment.codex_home().is_dir():
        return None
    path = environment.codex_home() / "config.toml"
    if about.managed(path):
        return None
    text = ""
    if path.exists():
        with path.open(encoding="utf-8", newline="") as stream:
            text = stream.read()
    # tui set another way (an inline table, a dotted key): adding a [tui] table would define it twice and
    # stop Codex from reading its config, so it is left as it is.
    if re.search(r"(?m)^[ \t]*tui[ \t]*(?:=|\.)", text):
        return None
    header = re.search(r"(?m)^[ \t]*\[[ \t]*tui[ \t]*\][ \t]*(?:#[^\n]*)?(?:\r?\n|$)", text)
    if header:
        rest = text[header.end():]
        table = rest[:next((m.start() for m in re.finditer(r"(?m)^\s*\[", rest)), len(rest))]
        if re.search(r"(?m)^\s*notifications\s*=", table):
            return None
        text = text[:header.end()] + ("" if text[:header.end()].endswith("\n") else "\n") + APPROVALS + "\n" + rest
    else:
        text = (text.rstrip("\r\n") + "\n\n" if text.strip() else "") + "[tui]\n" + APPROVALS + "\n"
    if tomllib:
        try:
            if tomllib.loads(text).get("tui", {}).get("notifications") != ["approval-requested"]:
                return None
        except (tomllib.TOMLDecodeError, AttributeError):
            return None
    about.write(path, text)
    return str(path)
