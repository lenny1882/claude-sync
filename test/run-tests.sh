#!/usr/bin/env bash
# Tests for claude-sync.
#
# Redirects HOME and CLAUDE_DIR into a temp directory, so the real config is
# never touched. The installer tests come free, from installer-tests.sh, which
# claude-package-kit keeps up to date. This file is the package's own: add the
# behaviour tests below — they are the point.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home"; mkdir -p "$HOME"
export CLAUDE_DIR="$TMP/claude"; mkdir -p "$CLAUDE_DIR"
export KIT_SKIP_MACHINE_HOOKS=1   # pre_install and post_install change the real machine, not $HOME

pass=0; fail=0
ok(){ printf '  ok    %s\n' "$1"; pass=$((pass+1)); }
no(){ printf '  FAIL  %s\n    %s\n' "$1" "$2"; fail=$((fail+1)); }

. "$REPO/test/installer-tests.sh"

echo "behaviour"
# The sync engine: two simulated machines sharing a bare remote, in
# test_sync.py. Each test makes its own homes, so it does not use this HOME.
PYTHONDONTWRITEBYTECODE=1 python3 "$REPO/test/test_sync.py" >"$TMP/sync.log" 2>&1 \
  && ok "sync engine ($(grep -o 'Ran [0-9]* tests' "$TMP/sync.log"), $(grep -o 'skipped=[0-9]*' "$TMP/sync.log" || echo 'skipped=0'))" \
  || no "sync engine" "$(tail -20 "$TMP/sync.log")"

# The service file post_install writes, against this throwaway HOME. Not
# enabled: KIT_SKIP_MACHINE_HOOKS keeps the real post_install from running.
"$REPO/install.sh" --link --yes >/dev/null 2>&1
HOME="$HOME" "$HOME/.local/bin/claude-sync" install >"$TMP/svc.out" 2>&1
case "$(uname -s)" in
  Darwin) unit="$HOME/Library/LaunchAgents/com.claude-sync.plist" ;;
  *)      unit="$HOME/.config/systemd/user/claude-sync.service" ;;
esac
grep -q "$(readlink -f "$HOME/.local/bin/claude-sync")" "$unit" 2>/dev/null && grep -q 'daemon' "$unit" \
  && ok "service runs the installed script's daemon" || no "service runs the installed script's daemon" "$(cat "$TMP/svc.out")"
"$REPO/uninstall.sh" --yes >/dev/null 2>&1

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" = 0 ]
