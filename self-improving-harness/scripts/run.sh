#!/bin/sh
# Start app.py with Python 3.9 or later, for every Claude Code hook of this plugin.
#
# macOS and Linux run python3 at once, as before. On Windows Claude Code runs hooks in Git Bash,
# where `python3` is usually the Microsoft Store shortcut: it prints an install hint and fails,
# even with Python installed from python.org (anthropics/claude-code#57946, #113812). There the
# `py` launcher and `python` are tried first and the first that runs is remembered, so the probe
# costs one start per machine. `-X utf8` keeps Korean text intact: Windows Python otherwise reads
# hook input in the ANSI code page (anthropics/claude-code#96285).
#
# This file must keep LF line endings (the repository's .gitattributes): with CRLF sh cannot parse it
# and exits with code 2, which Claude Code reads as a block of the prompt or tool call.
here=$(dirname "$0")
if [ "${OS:-}" != "Windows_NT" ]; then
    exec python3 -X utf8 -B "$here/app.py" "$@"
fi
# The data folder keeps the plugin's name before 0.12.0 (scripts/environment.py, data_dir).
cache="${HARNESS_TRIALS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/harness-trials}/python"
choice=""
if [ -r "$cache" ]; then
    IFS= read -r choice <"$cache" || true
fi
case "$choice" in py|python|python3) ;; *) choice="" ;; esac
probe() {
    if [ "$1" = py ]; then set -- py -3; fi
    "$@" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1 </dev/null
}
if [ -z "$choice" ]; then
    for candidate in py python python3; do
        if probe "$candidate"; then
            choice=$candidate
            mkdir -p "$(dirname "$cache")" && printf '%s\n' "$choice" >"$cache"
            break
        fi
    done
fi
if [ -z "$choice" ]; then
    cat >/dev/null
    if [ "${1:-}" = hook ] && [ "${2:-}" = start ]; then
        printf '%s\n' '{"systemMessage": "self-improving-harness needs Python 3.9 or later. Install it from python.org, then restart. 이 플러그인을 쓰려면 Python 3.9 이상이 필요해요. python.org에서 설치한 뒤 다시 시작해 주세요."}'
    fi
    exit 0
fi
if [ "$choice" = py ]; then
    exec py -3 -X utf8 -B "$here/app.py" "$@"
fi
exec "$choice" -X utf8 -B "$here/app.py" "$@"
