#!/usr/bin/env bash
# Score the staged diff for a pre-commit review.
set -euo pipefail

readonly LOC_THRESHOLD=50
readonly CRITICAL_PATH_RE='(^|/)(auth|payment|billing|security|migrations?|api)(/|$)|(^|/)([^/]*[-_.])?(guard|gate)([-_.][^/]*)?\.(sh|ts|js|py)$|(^|/)(exec-surface|commit-review)\.sh$'
readonly RISKY_RE='child_process\.(exec|spawn)|subprocess\..*shell\s*=\s*True|\beval\s*\(|new\s+Function\s*\(|Process\.(run|start)|"SELECT.*\$\{|f"(SELECT|INSERT|UPDATE|DELETE).*\{'
readonly PUBLIC_API_RE='^[+-](export\s+(default\s+)?(function|class|const|let|var|interface|type|enum)|public\s+(class|interface|fun|func|def)|@Public)'

MODE=staged
REV=""
while [ $# -gt 0 ]; do
  case "$1" in
    --staged) MODE=staged ;;
    --rev)
      MODE=rev
      REV="${2:-}"
      [ -n "$REV" ] || { echo "--rev needs a commit-ish" >&2; exit 2; }
      shift
      ;;
    -h|--help)
      echo 'Usage: commit-review.sh [--staged | --rev COMMIT]'
      exit 0
      ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

_numstat() {
  if [ "$MODE" = rev ]; then git show --numstat --format='' "$REV"
  else git diff --no-ext-diff --no-textconv --cached --numstat; fi
}
_names() {
  if [ "$MODE" = rev ]; then git show --name-only --format='' "$REV"
  else git diff --no-ext-diff --no-textconv --cached --name-only; fi
}
_patch() {
  if [ "$MODE" = rev ]; then git show --no-ext-diff --no-textconv --format='' "$REV"
  else git diff --no-ext-diff --no-textconv --cached; fi
}

NUMSTAT=$(_numstat 2>/dev/null || true)
NAMES=$(_names 2>/dev/null || true)
PATCH=$(_patch 2>/dev/null || true)
ADDED=$(grep '^+' <<<"$PATCH" || true)

readonly CODE_EXT_RE='\.(dart|swift|ts|tsx|js|jsx|mjs|cjs|py|go|sh|bash|zsh|rs|java|kt|cpp|cc|c|h|hpp|rb|php|cs|scala|lua)$'
readonly CI_SHELL_PATH_RE='(^|/)\.github/(workflows|workflow-templates)/[^/]+\.ya?ml$'
readonly CI_ACTION_BASENAME_RE='^action\.ya?ml$'
readonly TEST_PATH_RE='(^|/)(test|tests|spec|specs|__tests__|fixtures?)/'
readonly RC_BASENAME_RE='^\.?(zshrc|zshenv|zprofile|zlogin|zlogout|bashrc|bash_profile|bash_login|bash_aliases|profile)$'

_first_line() {
  local path="$1" blob=""
  if [ "$MODE" = rev ]; then
    blob=$(git show "$REV:$path" 2>/dev/null || true)
    [ -n "$blob" ] || blob=$(git show "$REV^:$path" 2>/dev/null || true)
  else
    blob=$(git show ":$path" 2>/dev/null || true)
    [ -n "$blob" ] || blob=$(git show "HEAD:$path" 2>/dev/null || true)
  fi
  printf '%s' "${blob%%$'\n'*}"
}

_is_code() {
  local path="$1" base="${1##*/}"
  [[ $path =~ $TEST_PATH_RE ]] && return 1
  [[ $path =~ $CODE_EXT_RE ]] && return 0
  [[ $path =~ $CI_SHELL_PATH_RE ]] && return 0
  [[ $base =~ $CI_ACTION_BASENAME_RE ]] && return 0
  [[ $base =~ $RC_BASENAME_RE ]] && return 0
  case "$base" in *.*) return 1 ;; esac   # has an extension, just not a known one
  case "$(_first_line "$path")" in '#!'*) return 0 ;; esac
  return 1
}

CODE_LOC=0
while IFS=$'\t' read -r add del path; do
  [ -n "${path:-}" ] || continue
  if [ "$add$del" = "--" ]; then continue; fi
  case "$add" in -|'') add=0 ;; esac
  case "$del" in -|'') del=0 ;; esac
  if _is_code "$path"; then CODE_LOC=$(( CODE_LOC + add + del )); fi
done <<<"$NUMSTAT"

CRITICAL=$(grep -qE "$CRITICAL_PATH_RE" <<<"$NAMES" && echo 1 || echo 0)

RISKY=$(grep -qE "$RISKY_RE" <<<"$ADDED" && echo 1 || echo 0)

PUBLIC_API=$(grep -qE "$PUBLIC_API_RE" <<<"$PATCH" && echo 1 || echo 0)

echo "REVIEW_DECISION: code_loc=$CODE_LOC critical=$CRITICAL risky=$RISKY public_api=$PUBLIC_API"

if [ "$CODE_LOC" -ge "$LOC_THRESHOLD" ] || [ "$CRITICAL" = 1 ] || [ "$RISKY" = 1 ] || [ "$PUBLIC_API" = 1 ]; then
  echo "  → RUN review (criteria met)"
else
  echo "  → SKIP review (low-risk: code LOC < $LOC_THRESHOLD, no critical path, no risky pattern, no public API change)"
fi
exit 0
