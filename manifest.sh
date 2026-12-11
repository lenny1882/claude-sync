# What this package installs. Sourced by install.sh and uninstall.sh.
#
# claude-sync is a command (the CLI and the daemon it runs as a user service)
# plus a skill that tells Claude how to inspect and steer it.

PKG="claude-sync"
OWNS="claude-sync"

FILES=(
  "bin/claude-sync:$HOME/.local/bin/claude-sync"
)
DIRS=(
  "skills/claude-sync:$CLAUDE_DIR/skills/claude-sync"
)
# The age key (~/.config/claude-sync) and the encrypted store
# (~/.local/state/claude-sync) are deliberately not listed: uninstalling must
# not destroy the only copy of this machine's key, and a reinstall picks both
# up again without a fresh `join`/`approve`/`trust` round.
STATE_DIRS=()

# No settings entries of its own. Syncing is done by the service, not by
# Claude Code hooks, so it also catches edits made outside Claude. The only
# settings entry is the kit's update notice, which install.sh adds itself.

REGISTRATIONS=(
  "skills/claude-sync (no settings entry needed)"
  "claude-sync user service (systemd on Linux, launchd on macOS), enabled once init or join has run"
)

# The service is only worth running once this machine has a config; before
# that, `claude-sync daemon` exits at once with "not configured" and systemd
# would restart it every 10 s.
configured() { [ -f "$HOME/.config/claude-sync/config.json" ]; }

service_stop() {
  case "$(uname -s)" in
    Darwin) launchctl unload "$HOME/Library/LaunchAgents/com.claude-sync.plist" 2>/dev/null ;;
    *)      systemctl --user stop "$PKG.service" 2>/dev/null ;;
  esac
  return 0
}

verify_probe() {
  local bin="$HOME/.local/bin/$PKG" skill="$CLAUDE_DIR/skills/$PKG/SKILL.md" dep
  # The script must actually run on this Python, not just exist.
  "$bin" --help 2>/dev/null | grep -q 'init,join,approve,trust,install,sync,login,daemon,status' || return 1
  [ -f "$skill" ] && head -1 "$skill" | grep -q '^---$' && grep -q '^name: claude-sync' "$skill" || return 1
  for dep in git age age-keygen; do
    command -v "$dep" >/dev/null 2>&1 || printf '  warn  %s is not on PATH; claude-sync needs it\n' "$dep"
  done
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) printf '  warn  %s is not on PATH\n' "$HOME/.local/bin" ;;
  esac
  configured || printf '  note  not configured yet: run `claude-sync init <remote> --name <n>` or `join`, then ./install.sh again to start the service\n'
  return 0
}

# A reinstall replaces the script the service runs, so stop it first.
pre_install() {
  [ "$1" = reinstall ] && service_stop
  return 0
}

# Writes the unit (or launch agent) pointing at the installed script, and
# starts it once this machine is configured. `claude-sync install` is safe to
# run again: it rewrites the same file.
post_install() {
  if configured; then
    "$HOME/.local/bin/$PKG" install --enable
  else
    "$HOME/.local/bin/$PKG" install
  fi
}

install_failed() {
  configured && "$HOME/.local/bin/$PKG" install --enable >/dev/null 2>&1
  return 0
}

pre_update() {
  service_stop
}

# Stop and remove the service while the script it runs still exists.
pre_uninstall() {
  case "$(uname -s)" in
    Darwin)
      service_stop
      rm -f "$HOME/Library/LaunchAgents/com.claude-sync.plist" ;;
    *)
      systemctl --user disable --now "$PKG.service" 2>/dev/null
      rm -f "$HOME/.config/systemd/user/$PKG.service"
      systemctl --user daemon-reload 2>/dev/null ;;
  esac
  return 0
}
