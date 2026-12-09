#!/usr/bin/env bash
# Prove that the remote refs preserve each commit or an equivalent patch and merge tree.
set -u

MAX_COMMITS="${BRANCH_RECREATABLE_MAX:-200}"
PATCH_REF_WINDOW=25
USAGE="usage: branch-recreatable.sh [-C dir] <branch> --remotes|--onto <ref>"

DIR="."
if [ "${1:-}" = -C ]; then DIR="${2:-}"; shift 2; fi
BR="${1:-}"; MODE="${2:-}"; ONTO="${3:-}"
case "$MODE" in
  --remotes) ;;
  --onto) [ -n "$ONTO" ] || { echo "$USAGE" >&2; exit 2; } ;;
  *) echo "$USAGE" >&2; exit 2 ;;
esac
[ -n "$BR" ] || { echo "$USAGE" >&2; exit 2; }
g() { git -C "$DIR" "$@"; }
TIP=$(g rev-parse --verify --quiet "${BR}^{commit}" 2>/dev/null) \
  || { echo "branch-recreatable: '$BR' does not resolve" >&2; exit 2; }

if [ "$MODE" = --remotes ]; then
  BASE=(--remotes)
  PATCH_REFS=$(g for-each-ref --sort=-committerdate --count="$PATCH_REF_WINDOW" \
                 --format='%(refname)' refs/remotes/ 2>/dev/null)
  WHERE="any of the $PATCH_REF_WINDOW newest remote refs"
else
  ONTO_SHA=$(g rev-parse --verify --quiet "${ONTO}^{commit}" 2>/dev/null) \
    || { printf 'UNPROVEN\t-\tbase %s does not resolve\n' "$ONTO"; exit 1; }
  BASE=("$ONTO_SHA")
  PATCH_REFS="$ONTO_SHA"
  WHERE="$ONTO"
fi

OFF=$(g rev-list --topo-order --reverse "$TIP" --not "${BASE[@]}" 2>/dev/null) \
  || { printf 'UNPROVEN\t-\tgit could not list the commits outside the base set\n'; exit 1; }
N=0; [ -n "$OFF" ] && N=$(printf '%s\n' "$OFF" | awk 'END{print NR}')
if [ "$N" -eq 0 ]; then
  printf 'PROVEN\t0\tevery commit is already in the base set\n'
  exit 0
fi
if [ "$N" -gt "$MAX_COMMITS" ]; then
  printf 'UNPROVEN\t-\t%s commits outside the base set, more than the %s this proof reads\n' "$N" "$MAX_COMMITS"
  exit 1
fi

PLAIN=""; MERGES=0
while IFS= read -r C; do
  [ -n "$C" ] || continue
  read -r -a PARENTS <<<"$(g rev-list --parents -n 1 "$C" 2>/dev/null)"
  NP=$(( ${#PARENTS[@]} - 1 ))
  if [ "$NP" -ge 3 ]; then
    printf 'UNPROVEN\t%s\tan octopus merge (%s parents), which this proof does not rebuild\n' "$C" "$NP"
    exit 1
  fi
  if [ "$NP" -eq 2 ]; then
    REMERGED=$(g merge-tree --write-tree "${PARENTS[1]}" "${PARENTS[2]}" 2>/dev/null)
    RC=$?
    if [ "$RC" -eq 1 ]; then
      printf 'UNPROVEN\t%s\ta merge whose conflicts were resolved by hand\n' "$C"
      exit 1
    elif [ "$RC" -ne 0 ]; then
      printf 'UNPROVEN\t%s\ta merge this git could not rebuild (merge-tree exit %s)\n' "$C" "$RC"
      exit 1
    fi
    REMERGED=${REMERGED%%$'\n'*}
    if [ "$REMERGED" != "$(g rev-parse "${C}^{tree}" 2>/dev/null)" ]; then
      printf 'UNPROVEN\t%s\ta merge holding changes its parents do not (edited during the merge, or a non-default strategy)\n' "$C"
      exit 1
    fi
    MERGES=$((MERGES + 1))
  else
    PLAIN="${PLAIN}${C}"$'\n'
  fi
done <<<"$OFF"

HOMES=""
LEFT="$PLAIN"
while IFS= read -r UP; do
  [ -n "$UP" ] && [ -n "$LEFT" ] || continue
  CHERRY=$(g cherry "$UP" "$TIP" 2>/dev/null) || continue
  STILL=""
  while IFS= read -r C; do
    [ -n "$C" ] || continue
    if [[ $'\n'"$CHERRY"$'\n' == *$'\n'"- $C"$'\n'* ]]; then
      NAME=${UP#refs/remotes/}
      case " $HOMES " in *" $NAME "*) ;; *) HOMES="${HOMES:+$HOMES }$NAME" ;; esac
    else
      STILL="${STILL}${C}"$'\n'
    fi
  done <<<"$LEFT"
  LEFT="$STILL"
done <<<"$PATCH_REFS"
if [ -n "$LEFT" ]; then
  printf 'UNPROVEN\t%s\ta commit whose patch is not on %s\n' "${LEFT%%$'\n'*}" "$WHERE"
  exit 1
fi

[ "$MODE" = --onto ] && HOMES="$ONTO"
NPLAIN=$((N - MERGES))
HOW=""
[ "$NPLAIN" -gt 0 ] && HOW="$NPLAIN patch-present on $HOMES"
[ "$MERGES" -gt 0 ] && HOW="${HOW:+$HOW, }$MERGES clean merge(s) git rebuilds from their parents"
printf 'PROVEN\t%s\t%s\n' "$N" "$HOW"
exit 0
