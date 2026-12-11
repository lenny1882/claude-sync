#!/usr/bin/env bash
# multi-login-check: does Claude Code keep working when a login's
# config folder links to a shared folder holding the synced files?
#
# Answers the open questions in docs/multi-login.md before anything is built.
# Everything happens in a scratch folder laid out as in the note: a shared
# folder holding the synced files ("shared"), a login folder that links into
# it ("login"), and a project to run sessions in. Your real ~/.claude and its logins are never touched.
#
#   test/multi-login-check.sh [--dir DIR] [--keep] [--no-model] [--interactive]
#
#   --dir DIR      use DIR as the scratch folder and keep it, so a login made
#                  there is reused on the next run (default: a temp folder,
#                  removed at the end)
#   --keep         keep the temp folder to look at afterwards
#   --no-model     only the checks that need no signed-in Claude (settings
#                  writes through a link, via `claude plugin`)
#
# SKIP_PLUGINS=1 skips the `claude plugin` checks.
#   --interactive  also ask you to make a change with /config in a real session
#                  and check the settings link afterwards
#
# Sign-in: the model checks need the scratch login signed in. With
# ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`) set,
# that is used. Otherwise the script opens Claude in the scratch login for you
# to /login once; with --dir that login is kept for later runs. It never copies
# your own credentials: a refreshed copy could sign the original out.
#
# Exit status: 0 if nothing failed, 1 if a check failed, 2 on a setup error.
set -uo pipefail

DIR=""; KEEP=0; MODEL=1; INTERACTIVE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --keep) KEEP=1; shift ;;
    --no-model) MODEL=0; shift ;;
    --interactive) INTERACTIVE=1; shift ;;
    -h|--help) sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

command -v claude >/dev/null || { echo "claude is not on PATH" >&2; exit 2; }
command -v jq >/dev/null || { echo "jq is needed" >&2; exit 2; }

if [ -n "$DIR" ]; then
  mkdir -p "$DIR"; T="$(cd "$DIR" && pwd -P)"; KEEP=1
else
  T="$(cd "$(mktemp -d)" && pwd -P)"
fi
[ "$KEEP" = 1 ] || trap 'rm -rf "$T"' EXIT

SHARED="$T/shared"      # ~/.claude: the shared files, for real
LOGIN="$T/login"        # ~/.claude-<name>: CLAUDE_CONFIG_DIR for every run here
PROJ="$T/proj"          # the project sessions run in
MKT="$T/marketplace"    # an empty local plugin, for settings writes
# Caps: a session gets 300 s; a plugin command takes about a second, so 20 s.
TIMEOUT=""; PTIMEOUT=""
command -v timeout >/dev/null && { TIMEOUT="timeout 300"; PTIMEOUT="timeout 20"; }

pass=0; fail=0; info=0; RESULTS=()
ok()   { RESULTS+=("PASS  $1");          pass=$((pass+1)); echo "  PASS  $1"; }
no()   { RESULTS+=("FAIL  $1: $2");      fail=$((fail+1)); echo "  FAIL  $1: $2"; }
note() { RESULTS+=("INFO  $1: $2");      info=$((info+1)); echo "  INFO  $1: $2"; }

cl() { CLAUDE_CONFIG_DIR="$LOGIN" $TIMEOUT claude "$@"; }
ask() { (cd "$PROJ" && cl -p "$@" 2>&1); }

word() { printf '%s-%s%s' "$1" "$RANDOM" "$RANDOM"; }
CLAUDEMD_WORD=$(word HERON); EDIT_WORD=$(word MOSS); ASKED_WORD=$(word FERN); RULES_WORD=$(word LANTERN); SETTING_WORD=$(word QUARTZ)
SHARED_ENV=$(word OAK); LOGIN_ENV=$(word REED); BOTH_SHARED=$(word SLATE); BOTH_LOGIN=$(word TIDE)
WRITE_WORD=$(word BRAMBLE); MEMORY_WORD=$(word CINDER)

# ------------------------------------------------------------------ layout
echo "Scratch folder: $T"
rm -rf "$SHARED" "$PROJ" "$MKT"
mkdir -p "$SHARED/rules" "$SHARED/projects" "$LOGIN" "$PROJ"

cat > "$SHARED/CLAUDE.md" <<EOF
# Shared instructions (multi-login-check)
The instructions codeword is $CLAUDEMD_WORD. When asked for the instructions codeword, reply with it and nothing else.
EOF
cat > "$SHARED/rules/multi-login-check.md" <<EOF
The rules codeword is $RULES_WORD. When asked for the rules codeword, reply with it and nothing else.
EOF
jq -n --arg v "$SETTING_WORD" '{env: {MULTI_LOGIN_CHECK: $v}}' > "$SHARED/settings.json"

# The login: links to CLAUDE.md, whole folders and settings.json. Anything
# else in it (credentials, .claude.json) is the login's own and kept.
for f in CLAUDE.md rules projects settings.json; do rm -rf "${LOGIN:?}/$f"; ln -s "$SHARED/$f" "$LOGIN/$f"; done

mkdir -p "$MKT/.claude-plugin" "$MKT/check-plugin/.claude-plugin" "$MKT/check-plugin/commands"
jq -n '{name: "multi-login-check", owner: {name: "multi-login-check"},
        plugins: [{name: "check-plugin", source: "./check-plugin",
                   description: "Empty plugin used by multi-login-check"}]}' \
  > "$MKT/.claude-plugin/marketplace.json"
jq -n '{name: "check-plugin", version: "0.0.1", description: "Empty plugin used by multi-login-check"}' \
  > "$MKT/check-plugin/.claude-plugin/plugin.json"
printf -- '---\ndescription: does nothing\n---\nReply "ok".\n' > "$MKT/check-plugin/commands/noop.md"

# Claude Code names a project's folder after its path, every other character -> '-'.
ENC=$(printf '%s' "$PROJ" | sed 's/[^A-Za-z0-9]/-/g')

# Whether $LOGIN/$1 is still a link into $SHARED, and if it was replaced,
# whether the change reached the shared copy anyway.
check_link() {  # name, label, jq test on the shared file (optional)
  local name="$1" label="$2" test="${3:-}"
  if [ -L "$LOGIN/$name" ] && [ "$(readlink "$LOGIN/$name")" = "$SHARED/$name" ]; then
    if [ -n "$test" ] && ! jq -e "$test" "$SHARED/$name" >/dev/null 2>&1; then
      no "$label" "link kept, but the change is not in the shared file"
    else
      ok "$label: link kept, change written to the shared file"
    fi
  elif [ -e "$LOGIN/$name" ]; then
    no "$label" "the link was replaced by a plain file; the shared file did not get the change"
    rm -rf "${LOGIN:?}/$name"; ln -s "$SHARED/$name" "$LOGIN/$name"   # restore for later checks
  else
    no "$label" "$LOGIN/$name is gone"
  fi
}

# ---------------------------------------------- 1. settings.json through a link
# `claude plugin` writes settings.json with Claude Code's own settings writer,
# no model or sign-in needed. The env key put there first must survive each
# write: that shows the writer read the shared file through the link.
echo
echo "Settings written through a linked settings.json"
# Runs a claude plugin command, timing it; on failure, says whether it timed
# out and shows the end of its output, so a slow or failing step can be seen.
plug() {
  local t0=$SECONDS rc
  # </dev/null: a prompt would otherwise wait on the terminal, unseen, until the timeout
  out=$(CLAUDE_CONFIG_DIR="$LOGIN" $PTIMEOUT claude plugin "$@" 2>&1 </dev/null); rc=$?
  secs=$((SECONDS - t0))
  echo "  ($secs s) claude plugin $1 $2"
  if [ $rc -ne 0 ]; then
    [ $rc = 124 ] && why="timed out after $secs s" || why="exit $rc after $secs s"
    printf '%s\n' "$out" | tail -10 | sed 's/^/        | /'
    return 1
  fi
}
why=""
if [ "${SKIP_PLUGINS:-0}" = 1 ]; then
  note "settings writes by claude plugin" "skipped (SKIP_PLUGINS=1)"
elif ! plug marketplace add "$MKT"; then
  no "marketplace add" "$why (output above); skipping plugin install and disable"
else
  check_link settings.json "marketplace add"
  if plug install check-plugin@multi-login-check --scope user; then
    check_link settings.json "plugin install" '.enabledPlugins["check-plugin@multi-login-check"] == true'
  else
    no "plugin install" "$why (output above)"
  fi
  if plug disable check-plugin@multi-login-check; then
    check_link settings.json "plugin disable" '.enabledPlugins["check-plugin@multi-login-check"] == false'
  else
    no "plugin disable" "$why (output above)"
  fi
fi
if jq -e --arg v "$SETTING_WORD" '.env.MULTI_LOGIN_CHECK == $v' "$SHARED/settings.json" >/dev/null 2>&1; then
  ok "settings read through the link: existing keys survived every write"
else
  no "settings read through the link" "the env key set before the writes is missing from the shared file"
fi

if [ "$MODEL" = 0 ]; then
  echo; echo "Skipping the checks that need a signed-in Claude (--no-model)."
else
  # ---------------------------------------------------------------- sign-in
  echo
  echo "Signing in the scratch login"
  signed_in() { ask "Reply with the word ready and nothing else." | grep -qi ready; }
  if ! signed_in; then
    if [ -n "${ANTHROPIC_API_KEY:-}${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
      echo "A key is set but a test prompt failed:"; ask "Reply with the word ready." | tail -5; exit 2
    fi
    echo "  The scratch login is not signed in. Claude will open in it now:"
    echo "  run /login, then /exit. (Run with --dir next time to keep this login.)"
    read -r -p "  Press Enter to open Claude... " _ </dev/tty
    (cd "$PROJ" && CLAUDE_CONFIG_DIR="$LOGIN" claude) </dev/tty
    signed_in || { echo "Still not signed in; stopping." >&2; exit 2; }
  fi
  check_link settings.json "settings link after sign-in"

  # ------------------------------------------------------ 2. linked CLAUDE.md
  echo
  echo "CLAUDE.md as a link"
  out=$(ask "What is the instructions codeword? Reply with the codeword only.")
  if printf '%s' "$out" | grep -q "$CLAUDEMD_WORD"; then ok "the linked CLAUDE.md is loaded"
  else no "linked CLAUDE.md" "codeword not in the reply: $(printf '%s' "$out" | tail -1)"; fi

  # An edit made from this login must reach the shared file and keep the link.
  # Claude may decline to edit its own config folder; that is reported, since
  # it says nothing about the link.
  claude_md_edit() {  # label, word
    if [ -L "$LOGIN/CLAUDE.md" ] && [ "$(readlink "$LOGIN/CLAUDE.md")" = "$SHARED/CLAUDE.md" ]; then
      if grep -q "$2" "$SHARED/CLAUDE.md"; then ok "$1: link kept, edit written to the shared CLAUDE.md"
      else note "$1" "no edit was made (refused or not attempted); nothing to conclude"; fi
    elif [ -e "$LOGIN/CLAUDE.md" ]; then
      no "$1" "the link was replaced by a plain file; the shared CLAUDE.md did not get the edit"
      rm -f "$LOGIN/CLAUDE.md"; ln -s "$SHARED/CLAUDE.md" "$LOGIN/CLAUDE.md"
    else
      no "$1" "$LOGIN/CLAUDE.md is gone"
    fi
  }
  ask "Append this line to the end of $LOGIN/CLAUDE.md: Edit check: $EDIT_WORD" \
      --allowedTools "Read" "Edit" "Write" --permission-mode acceptEdits >/dev/null
  claude_md_edit "CLAUDE.md edited by path" "$EDIT_WORD"
  # The way it happens in practice: no path given, Claude finds the file.
  ask "Add this line to the end of my user-level CLAUDE.md, the global one in your config folder, not a project one: Asked check: $ASKED_WORD" \
      --allowedTools "Read" "Edit" "Write" --permission-mode acceptEdits >/dev/null
  claude_md_edit "CLAUDE.md edited when asked" "$ASKED_WORD"

  # ---------------------------------------------------- 3. linked rules/ folder
  echo
  echo "rules/ as a linked folder"
  out=$(ask "What is the rules codeword? Reply with the codeword only.")
  if printf '%s' "$out" | grep -q "$RULES_WORD"; then ok "rules are read through the linked folder"
  else no "linked rules/" "codeword not in the reply: $(printf '%s' "$out" | tail -1)"; fi

  # ------------------------------------------------------- 4. settings are read
  echo
  echo "settings.json read through the link by a session"
  out=$(ask "Run this shell command and reply with its output only: printenv MULTI_LOGIN_CHECK" \
            --allowedTools "Bash(printenv:*)")
  if printf '%s' "$out" | grep -q "$SETTING_WORD"; then ok "a session gets env from the linked settings.json"
  else no "settings read by a session" "value not in the reply: $(printf '%s' "$out" | tail -1)"; fi

  # ------------------------------------ 4b. env from a per-login --settings file
  # The shared settings.json sets two variables; the login's own file, passed
  # with --settings as its alias would, sets one of the same name and one new
  # one. Whether env merges key by key or is replaced whole is not documented.
  echo
  echo "env from a per-login --settings file"
  mkdir -p "$SHARED/login-settings"
  jq --arg s "$SHARED_ENV" --arg b "$BOTH_SHARED" \
     '.env.MLC_SHARED_ONLY = $s | .env.MLC_BOTH = $b' "$SHARED/settings.json" > "$SHARED/settings.json.tmp" \
    && cat "$SHARED/settings.json.tmp" > "$SHARED/settings.json" && rm -f "$SHARED/settings.json.tmp"
  jq -n --arg l "$LOGIN_ENV" --arg b "$BOTH_LOGIN" '{env: {MLC_LOGIN_ONLY: $l, MLC_BOTH: $b}}' \
    > "$SHARED/login-settings/check.json"
  out=$(ask "Run this shell command and reply with its output only: printenv MLC_SHARED_ONLY MLC_LOGIN_ONLY MLC_BOTH" \
            --allowedTools "Bash(printenv:*)" --settings "$SHARED/login-settings/check.json")
  has() { printf '%s' "$out" | grep -q "$1"; }
  if has "$LOGIN_ENV"; then ok "env: a variable only in the login's file reaches the session"
  else no "env from --settings" "the login's variable is missing: --settings env not applied? ($(printf '%s' "$out" | tail -1))"; fi
  if has "$SHARED_ENV" && has "$LOGIN_ENV"; then
    ok "env: merged key by key (shared-only and login-only variables both set)"
  elif has "$LOGIN_ENV"; then
    note "env" "replaced whole: the login's env hides every shared variable; a login's file must repeat the shared env it needs"
  fi
  if has "$BOTH_LOGIN"; then ok "env: for a variable in both, the login's value wins"
  elif has "$BOTH_SHARED"; then no "env precedence" "for a variable in both, the shared value won over --settings"
  else no "env precedence" "the variable set in both is missing"; fi
  [ -L "$LOGIN/settings.json" ] || no "settings.json link" "replaced during the env check"

  # ------------------------------------------- 5. linked projects/: transcripts
  echo
  echo "projects/ as a linked folder"
  if ls "$SHARED/projects/$ENC"/*.jsonl >/dev/null 2>&1; then
    ok "transcripts land in the shared projects/ folder"
  else
    no "transcripts through the link" "no transcript in $SHARED/projects/$ENC"
  fi
  [ -L "$LOGIN/projects" ] && ok "projects/ is still a link" || no "projects/ link" "replaced"

  # ---------------------------------------------- 6. writing a memory file
  mem="$LOGIN/projects/$ENC/memory/multi-login-check.md"
  ask "Create the file $mem containing exactly this line: $WRITE_WORD" \
      --allowedTools "Write" --permission-mode acceptEdits >/dev/null
  if grep -qs "$WRITE_WORD" "$SHARED/projects/$ENC/memory/multi-login-check.md"; then
    ok "a file written in the login's memory folder lands in the shared one"
  else
    no "memory write through the link" "not found under $SHARED/projects/$ENC/memory"
  fi

  # ------------------------------------- 7. auto-memory, end to end (informational)
  # Whether Claude chooses to save a memory depends on its settings and the
  # prompt, so a miss here is reported, not counted as a failure.
  ask "Save this to your auto memory for this project, so future sessions know it: the memory codeword is $MEMORY_WORD." \
      --permission-mode acceptEdits >/dev/null
  if grep -rqs "$MEMORY_WORD" "$SHARED/projects/$ENC/memory"; then
    ok "auto-memory saved into the shared folder"
    out=$(ask "What is the memory codeword? Reply with the codeword only.")
    if printf '%s' "$out" | grep -q "$MEMORY_WORD"; then ok "a new session reads that memory back"
    else no "auto-memory read back" "codeword not in the reply: $(printf '%s' "$out" | tail -1)"; fi
  else
    note "auto-memory" "Claude saved nothing with the codeword (auto-memory off, or it chose not to); nothing to conclude"
  fi

  # ------------------------------------------- 8. /config in a real session
  if [ "$INTERACTIVE" = 1 ]; then
    echo
    echo "/config in a real session"
    echo "  Claude opens in the scratch login. Change settings that are saved to"
    echo "  settings.json (many /config options go to .claude.json instead):"
    echo "    /model  - pick a different model and press Enter (not s), which saves it"
    echo "    /config - change Output style, or any option, too"
    echo "  then /exit."
    before=$(cksum < "$SHARED/settings.json")
    read -r -p "  Press Enter to open Claude... " _ </dev/tty
    (cd "$PROJ" && CLAUDE_CONFIG_DIR="$LOGIN" claude) </dev/tty
    if [ -L "$LOGIN/settings.json" ]; then
      if [ "$(cksum < "$SHARED/settings.json")" != "$before" ]; then ok "/config: link kept, change written to the shared file"
      else note "/config" "link kept, but the shared file did not change: the change went elsewhere (.claude.json), or none was saved"; fi
    else
      no "/config" "the link was replaced by a plain file"
    fi
  fi
fi

# ------------------------------------------------------------------- summary
echo
echo "Summary: $pass passed, $fail failed, $info to note"
printf '  %s\n' "${RESULTS[@]}"
[ "$KEEP" = 1 ] && echo "Scratch folder kept: $T"
[ "$fail" = 0 ]
