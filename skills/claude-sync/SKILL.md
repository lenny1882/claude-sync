---
name: claude-sync
description: Check or drive the claude-sync daemon that keeps ~/.claude (CLAUDE.md, rules, agents, commands, output-styles, reference, auth-recipes, settings, per-project memory; not skills, hooks, mods installed from a local folder, bin, plans, package state, prompt history or backups, which stay per machine) in sync across machines. Use when the user asks about sync status, a sync conflict, adding a new machine, or why settings/memory differ between machines.
---

# claude-sync

Syncing is done by a background watcher, not by hooks. This skill is only for inspecting and steering it.
All commands are `claude-sync <cmd>` (installed at `~/.local/bin/claude-sync` by the package's `install.sh`).

- **Status / why is X stale?** Run `claude-sync status`. It shows pending local changes, whether the service is running, the time of the last successful sync, any failure still going on and when it started, a warning if the service has stopped attempting syncs, `.conflict-*` files and the last log lines. The daemon logs each distinct failure only once, so a failure that repeats for days leaves one old log line: read `failing since` in `status`, not the log's last line. `<name> not found on PATH` means the service can't see `age` or `git`: re-run `./install.sh` from a shell that has them, so the service gets that PATH. If the daemon is down: `systemctl --user status claude-sync` (Linux) or `launchctl list | grep claude-sync` (macOS).
- **What would sync?** `claude-sync sync --dry-run` lists every file one cycle would pull and push, and changes nothing. Works before `init`/`join` too, showing what a first sync would push. Run it before a first sync on a new machine.
- **Several logins:** each login is `~/.claude-<name>`, started with `claude-<name>`, linking into the shared `~/.claude`. `claude-sync login list` shows them; `login check` repairs links and plugin paths, and reports any entry of `~/.claude` on no list, which no login links until its name is added to `~/.claude/login-settings/shared.txt` (the service runs it after every sync cycle and logs its repairs; `status` only reports what it would change); `login add <name>` and `login migrate <name>` set one up. Run `migrate` only when the user asks: it moves their sign-in. Never copy `.credentials.json` between logins.
- **Force a cycle:** `claude-sync sync` (safe any time; takes a lock shared with the daemon).
- **Conflicts:** markdown is merged line-wise, and where both sides edited the same lines both versions are kept (no conflict markers). JSON (e.g. `settings.json`) is merged key by key; a key changed differently on two machines takes the newer value, and the other file is saved as `<file>.conflict-<machine>` next to it. Review the `.conflict-*` file, merge by hand, delete it. Never sync-delete these files for the user without asking.
- **New machine:** `claude-sync join <remote> --name <n>` there; on an approved machine `claude-sync approve <n>` (confirm the printed key matches); then on the new machine `claude-sync trust --yes && claude-sync sync && claude-sync install --enable`.
- **Other machines see an unknown recipient:** sync refuses until the user verifies the key and runs `claude-sync trust`. Do not pass `--yes` on the user's behalf.
- Everything in the remote is age-encrypted, including file names. Do not try to read the `data` branch directly.
- **Locked (fscrypt) dirs / "refusing to propagate deletion":** `status` lists locked dirs. They sync again once unlocked, and nothing in them is deleted remotely while they are locked. A mass-deletion refusal means many synced files vanished locally. Find out why before suggesting `claude-sync sync --allow-mass-delete`, and only run it if the user confirms the deletion is intended.
