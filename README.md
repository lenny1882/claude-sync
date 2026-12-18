# claude-sync

Encrypted, watcher-driven sync of `~/.claude` (CLAUDE.md, rules, agents, commands,
output styles, reference files, auth recipes, settings, per-project auto-memory) across machines. Dependencies: `git`, `age`, Python 3 (stdlib only).

## How it works
- A user service polls the synced files (mtime/size, 5s debounce) and fetches the remote every 60s. No Claude hooks involved, so it also catches edits made outside Claude.
- The store is the `data` branch of a private git repo of its own, the `<remote>` given to `init` and `join`; not this repo, which holds only the code. It holds only age-encrypted blobs. File names are HMAC'd (key in an encrypted `salt.age`) and the real path lives inside each blob, so the remote reveals neither content nor structure.
- Git never merges ciphertext. Each cycle: reset the local store to the remote → apply remote changes to the live tree (three-way merge on plaintext when both sides changed, base = the last synced commit) → re-encrypt local changes (only files whose plaintext hash changed) → push. A lost push race just repeats the cycle.
- Per-project memory is keyed by git remote of the project (else the directory name), not by the machine-specific path, so it follows the project between checkouts. Memory for a project not yet present on a machine is held back and applied once a session has run there.

## What syncs
| Synced | Not synced, and why |
|---|---|
| `CLAUDE.md`, `keybindings.json` | |
| `rules/`, `agents/`, `commands/`, `output-styles/` | `skills/` and `hooks/`: everything in them is put there by a package's `install.sh` (or, for `skills/synced/`, by Claude Code from the account). A copied file would arrive without the rest of its install and at another machine's version; each machine installs its own packages. |
| `settings.json`, except the keys in the next column, merged key by key | `hooks`, `statusLine`, `sandbox.excludedCommands` (written by package installers), `sandbox.network.allowedDomains` (written by maestro-drive's setup wizard, per network), `sandbox.filesystem.allowWrite` (a path only right on one machine), and the `extraKnownMarketplaces` and `enabledPlugins` entries of a marketplace read from a path on this machine (source `directory` or `file`: mods and plugins installed from the tools directory, or added with `/plugin marketplace add` from a local folder). Each machine keeps its own and installs its own mods, as with hooks and skills; values for them in incoming settings are ignored. |
| | `plugins/installed_plugins.json`, `plugins/known_marketplaces.json`: Claude Code's records of its own `plugins/cache/` and `plugins/marketplaces/` folders, which don't sync. The rest of `plugins/` doesn't sync either: `data/` (each plugin's data on this machine), `store/`, `synced/`, `plugin-catalog-cache.json`, `plugin-directory-cache-v2.json`, `.last_inuse_sweep`. `enabledPlugins` and `extraKnownMarketplaces` in `settings.json` make Claude Code on another machine clone the marketplaces and download the enabled plugins itself, for GitHub, git and URL marketplaces. |
| | `dev-mods/`: Claude Code's per-session folders where mods are built, one per session id. A finished mod is installed from the tools directory on each machine. |
| `login-settings/`: each login's own settings (`<name>.json`) and text (`<name>.md`), passed by its launcher |  |
| `reference/`, `auth-recipes/`: hand-written files `CLAUDE.md` tells Claude to read. They must hold nothing specific to one machine (paths, versions, addresses): `reference/this-machine.md` and `auth-recipes/bitbucket.md` are rewritten for that before the first sync. | `plans/`: plan-mode plans, read only by the session that wrote them. |
| `projects/*/memory/`, work projects included | Transcripts and session data in project folders (`*.jsonl`, `<session-id>/` with subagent logs and tool results, `bridge-pointer.json`) |
| | `bin/`: `claude-session`, from session-colour's installer, which also adds the shell alias that runs it |
| | Package state: `voice-decision-pipeline/`, `statusline-state/`, `handoff-gate/`, `session-colors/`, `inventory-guard/`, `claude-guard-hooks/`. Each package's record of this machine's sessions and data. |
| | Claude Code's working files: `history.jsonl` (prompt history, pasted text included), `sessions/`, `session-env/`, `shell-snapshots/`, `file-history/`, `jobs/`, `paste-cache/`, `uploads/`, `cache/`, `state/`, `stats-cache.json`, `mcp-needs-auth-cache.json`, `.last-cleanup`, `.last-update-result.json`, `telemetry/`, `downloads/`, `daemon*`, `ide/`, `bridge-spawn/`, `child-logs/`, `backups/`, `feedback/`, `debug/`, `.cc-writes/`, `seed-admin/`, `rm-guard/`, `ssh/`, `todos/` |
| | Per account: `remote/` (the desktop app's helper and a sign-in token), `policy-limits.json*`, `remote-settings.json*`, `statsig/`; and `~/.claude.json`, which is outside `~/.claude` |
| | Backups: `settings.json.bak-*` (written by installers, or by hand), `CLAUDE.md.bak`. Undo copies of this machine's own files. |
| | Credentials (`.credentials.json`), `settings.local.json`, symlinks, `*.conflict-*` |

Anything in `~/.claude` not in the left column is not synced: the list of synced paths is fixed in `INCLUDE_FILES` and `INCLUDE_DIRS` in `bin/claude-sync`.

Paths an older version synced and this one doesn't (`skills/`, `hooks/`, the two plugin records) stay in the store untouched: they are neither applied nor deleted, so machines still on the older version are not affected.

A project's memory folder is matched to its clone through a transcript's working directory. When the folder has no transcripts left, the clone is found from the folder name: Claude Code turns `/`, `_`, `.` and other characters into `-`, so each `-` is tried as each of them, and a reading is used only if it is a directory on this machine and the only one. Each machine does this against its own disk, so clone locations need not match between machines. If no reading exists (the clone was deleted), memory is keyed by the folder name and is applied only where that folder name exists.

Memory for work projects syncs to the same store as everything else: it is age-encrypted before it leaves the machine, the store's remote is private, and only approved machines can decrypt it.

## Missing and locked files
A file that can't be seen is not treated as deleted when:
- **Its project dir is absent:** memory for that project is held back.
- **It is under an fscrypt directory whose key isn't loaded:** this covers an encrypted `projects/<dir>`, `memory/` or `rules/`, or `projects/` itself. Those subtrees are skipped. Remote changes and deletions aimed at them wait until the directory is unlocked. `status` lists them.

If `~/.claude` itself is locked, the cycle is skipped. Detection is Linux-only: a read-only `FS_IOC_GET_ENCRYPTION_POLICY_EX` check, then an `O_TMPFILE` probe on encrypted dirs only, which fails with ENOKEY when the dir is locked.

As a backstop, a cycle that would delete ≥3 synced files *and* more than half of them is refused, with a desktop notification. If that is really what you want, run `claude-sync sync --allow-mass-delete`.

**fscrypt is not revocation for synced data.** Memory is also written as plaintext into every approved machine's `~/.claude`, and it stays in the store's history, which any holder of `~/.config/claude-sync/key.txt` can decrypt. Locking one machine's memory dir does not revoke that machine's access to it. The access-control design, including a KMS wrapper, is in the design note https://github.com/lenny1882/claude-sync/blob/main/docs/revocation.md.

**Several logins on one machine:** `~/.claude` holds the shared files and is what syncs; nobody signs in there. Each login is `~/.claude-<name>`, holding its own sign-in and working files and a link to everything else in `~/.claude`, and is started with its launcher `claude-<name>`. `claude-sync login add <name>` makes one; `login migrate <name>` turns a machine's existing single login into one. The commands and which entries are shared are under "Several logins on one machine" below; the design and the reasons for it are in https://github.com/lenny1882/claude-sync/blob/main/docs/multi-login.md.

## Conflicts
Markdown: line-wise merge; same-line edits keep both versions (no markers). JSON objects (`settings.json`, `keybindings.json`): merged key by key against the last synced version, so different keys changed on two machines both survive; a key changed differently on both takes the newer file's value, and the other file is saved as `<file>.conflict-<machine>` (never synced), with a desktop notification where `notify-send` exists. A new machine's first sync merges its own settings with the synced ones the same way. Other binary or unparseable files: newer wins, loser saved the same way.

## Install
Needs `git` (any version), `age` and `age-keygen`, Python 3.8 or later, and `jq` for the installer. Install from the newest release into your tools directory:

    curl -fsSL https://github.com/lenny1882/claude-sync/releases/latest/download/claude-sync.tar.gz | tar -xz
    cd claude-sync && ./install.sh

This places `~/.local/bin/claude-sync` and the skill at `~/.claude/skills/claude-sync`, and writes the user service (systemd unit on Linux, launchd agent on macOS). The service is only started once the machine is configured with `init` or `join`; run `./install.sh` again after that. The installer is safe to re-run and is how you upgrade; `./install.sh --link` symlinks a checkout instead, so edits are live.

The extracted directory has to stay: `update.sh` re-runs the installer from it.

## Machines and keys
Each machine has its own age key (`~/.config/claude-sync/key.txt`); the store is encrypted to every approved machine.

    claude-sync init <remote> --name laptop       # first machine; <remote> is an empty private repo (creates the `data` branch)
    ./install.sh                                  # starts the service

    claude-sync join <remote> --name desktop      # new machine: requests access
    claude-sync approve desktop                   # on an approved machine: re-keys the store
    claude-sync trust --yes                       # on the new machine (and any other existing one)
    claude-sync sync && ./install.sh

Machines refuse to encrypt to recipients they have not locally trusted, so write access to the remote alone cannot add a reader. Revoking a machine means removing its `recipients/*.pub`, re-keying, and rotating anything it could already read (old commits stay decryptable by it).

`key.txt` is the only way to decrypt the store, and it never leaves its machine. While only one machine is approved, losing that machine or its `key.txt` makes the store unreadable, and no machine is left to approve a replacement. Keep a copy of `key.txt` off the machine, or approve a second machine.

Revoking does not cut a machine off at once. Re-keying only stops it reading changes made after the re-key: it keeps the plaintext already in its `~/.claude` and can still decrypt every older commit. Removing its access to the remote (its SSH key, or its account's access to the repo) stops it fetching anything new immediately.

There is no `revoke` command yet, and a machine revoked by hand stays in every other machine's trusted list, so one that can still push can put its key back. claude-sync is moving to AWS KMS for access control, with a `revoke` that cuts a machine off from elsewhere: see https://github.com/lenny1882/claude-sync/blob/main/docs/backlog.md and the design https://github.com/lenny1882/claude-sync/blob/main/docs/revocation.md.

## Commands
`init`, `join`, `approve`, `trust`, `sync`, `daemon`, `status`, `install`, `login`.

`sync --dry-run` lists what one cycle would pull (new, update, merge, restore, delete, held back) and push (new, update, delete), with sizes, the local path of each memory file, the locked directories it skips, and whether the mass-deletion backstop would stop it. It changes nothing: the remote is fetched into a throwaway clone of the store, merges are not run, and the state file is not written. On a machine not yet configured it shows what a first sync of `~/.claude` would push. Run it before the first sync on a new machine.

`login add <name> [--env KEY=VALUE ...]`, `login migrate <name> [--dry-run]`, `login check [--dry-run]`, `login list`, `login remove <name> [--yes]`: several logins on one machine, each `~/.claude-<name>` linking into `~/.claude`, started with `claude-<name>`. A `claude` with no login chosen is refused in the terminal. See "Several logins on one machine".

`install` writes the service file without the package installer (`--enable` starts it); `./install.sh` calls it for you.

A user service does not get the login shell's `PATH`: systemd's default and launchd's `/usr/bin:/bin:/usr/sbin:/sbin` miss `~/.local/bin` and Homebrew. `install` writes a `PATH` into the service: the folders on its own `PATH` that hold `git`, `age` or `age-keygen`, in the same order, then the system folders. It warns if any of the three is missing. Every command also looks for a missing one in `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. A program still not found fails the sync with `<name> not found on PATH (...)`.

`status` shows whether the service is running, when the last successful sync was, and the error and start time of a failure still going on. It warns when a running service has not tried to sync for more than three intervals, which means it is stuck and needs a restart. These come from `~/.local/state/claude-sync/health.json`, which the daemon and `sync` write after every attempt.

The daemon is built not to stop silently:

- It logs `daemon started` when it starts, and each distinct failure once, with a traceback for an unexpected error.
- After an hour with no successful sync (`stale_after` in `config.json`, in seconds), it logs and notifies once: `notify-send` on Linux, Notification Centre on macOS.
- A fetch, push or clone that takes longer than `net_timeout` (120 s) fails the cycle. Unless you set `GIT_SSH_COMMAND`, `GIT_SSH` or `core.sshCommand`, ssh runs with `BatchMode=yes`, `ConnectTimeout=30` and `ServerAliveInterval=15`, so it fails instead of prompting or waiting on a dead connection.
- If another claude-sync run holds the lock for longer than `lock_timeout` (600 s), the cycle fails, naming that run's pid. A command run by hand still waits, and says which pid it is waiting for.
- After each cycle it runs `login check` on a machine with logins and logs what it repaired. A failed repair is logged and does not stop syncing.

An optional `SessionStart` hook running `claude-sync sync` is only useful on ephemeral machines without a service manager; it is deliberately not installed.

## Several logins on one machine
**`login add <name> [--env KEY=VALUE ...] [--no-login]`**: a new login, on a new machine or an existing one.
1. Make `~/.claude` if it is missing (a new machine), with the shared folders empty (the synced folders, `projects/`, `plugins/`, `skills/`, `hooks/`, `plans/`, `bin/`, `dev-mods/`), and `~/.claude-<name>/`, private to you (mode 700), encrypted like `~/.claude`.
2. Link every shared entry of `~/.claude` into it (see "Which entries are shared"), and the synced files even before they exist (Claude Code creates the shared file through the link). A correct link already there is left alone, so re-running is safe; anything else at that path stops the command, which says what is there and changes nothing.
3. Write the login's launcher, `~/.local/bin/claude-<name>`, with any `--env` (added to the login's earlier ones; `~` is expanded). Record the login in `~/.config/claude-sync/logins.json`. Write the `claude` guard function to `~/.config/claude-sync/logins.sh`, and add one line sourcing it to `~/.bashrc` and `~/.zshrc` (whichever exist).
4. Sign in: runs `claude-<name> auth login`. With `--no-login`, or with no terminal, it prints that command instead.
5. Check the links, as `login check` does. If `~/.claude` is still signed in as a login of its own, it says so and names `login migrate`.

The name is lower-case letters, digits, `-` and `_`, and not `sync`. A file at `~/.local/bin/claude-<name>` not written by claude-sync stops the command.

On a new machine: install claude-sync, `init` or `join` (which fills `~/.claude` from the store), then `login add` for each login. The order does not matter: a login made first sees the files through its links once they arrive.

**`login migrate <name> [--dry-run]`**: a machine whose `~/.claude` is a login today.
1. Refuse while Claude Code is running with `~/.claude` (Linux: found from each process's command line and environment; elsewhere, any `claude` process), while `~/.claude` or a folder in it is locked, when `~/.claude` holds no login (nothing to move), or when the login folder already holds one of the entries to move. Stop the claude-sync service.
2. Back up `~/.claude` and `~/.claude.json` to one archive, `~/.local/state/claude-sync/backups/migrate-<name>-<time>.tar.gz` (mode 600).
3. Make `~/.claude-<name>/` and move the login's own entries into it from `~/.claude`, and `~/.claude.json` from `$HOME`. The login keeps its credentials, history and sessions.
4. Link everything else, as `login add` does, and write the launcher and guard.
5. Start the service again if it was running. claude-sync's folder is still `~/.claude` and no synced file moved, so the next sync has nothing to do.
6. `--dry-run` lists each move and link, and each entry on no list that it would not link, and does none. Claude Code running with `~/.claude` does not stop it: it prints a warning naming the PIDs as the first line, since the real run would refuse.

**`login check [--dry-run]`**: for every login, link any shared entry added to `~/.claude` since; report each entry of `~/.claude` on no list (linked into no login); re-link a plain file Claude Code left where a link was, when its content is the shared file's; report anything else in the way, a missing or locked login folder, and a login folder less protected than `~/.claude`, and exit 1 if there is any. Rewrite launchers and the guard if they changed, and plugin paths recorded through a login (`~/.claude-<name>/plugins/...` in `installed_plugins.json` and `known_marketplaces.json`) to `~/.claude/plugins/`. The service runs it after every sync cycle and logs each repair and each new set of problems, so a link Claude Code replaces is put back within a cycle. `status` runs it as `--dry-run`: it reports what would change and changes nothing. `--dry-run` reports only.

**`login list`**: each login, its folder, its launcher and its `--env`.

**`login remove <name> [--yes]`**: refuse while Claude Code is running as that login. Run `login check`, so plugin paths through this login are fixed first. Remove the launcher and the links; nothing in `~/.claude` is touched. The login's own files (credentials, `.claude.json`, history) are deleted with `--yes` or when confirmed at the prompt; otherwise the folder is kept with only them in it. The guard is rewritten without it, and with no logins left it no longer refuses anything.

### Which entries are shared
Every top-level entry of `~/.claude` is on one of three lists, or on none:

- **A login's own entries**, `OWN_ENTRIES` in `bin/claude-sync`: `.credentials.json`, `.claude.json`, `remote/`, `policy-limits.json*`, `remote-settings.json*` (per account: seen in a fresh login), `statsig/`, and Claude Code's working files as listed under "What syncs". Moved by `migrate`, never linked. This list wins over the others.
- **Never linked**, `_SKIP_LINK` in `bin/claude-sync`: claude-sync's own `.cs-*` temporary files, `*.tmp`, `.DS_Store`, backups (`*.bak*`: `settings.json.bak-*`, which installers write on every run, and `CLAUDE.md.bak`), and `.claude/`, an empty folder the Claude Code sandbox makes in `~/.claude` when a sandboxed command runs. Not reported either, so an install does not leave `login check` failing.
- **Shared**, linked into every login: the synced files and folders and the shared folders (`projects/`, `plugins/`, `skills/`, `hooks/`, `plans/`, `bin/`, `dev-mods/`), built in; and every name or `fnmatch` pattern in `~/.claude/login-settings/shared.txt`, one per line, `#` starting a comment. That file is in `login-settings/`, so it syncs: a name classified on one machine is classified on every machine. Package folders go there. `bin/` is built in because installers write to it, as to `skills/` and `hooks/`, so every login on a machine uses the same installs. `dev-mods/` is built in because Claude Code keys it by session id, like the session data in `projects/`: a session resumed from another login finds its mod build folders.

An entry on no list is linked into no login, and `login check` and `status` report it, and `login check` exits 1, until it is added to `shared.txt` or deleted. A new entry from a Claude Code update or a new package is therefore never shared across accounts without a decision; the cost is that a new package's folder is missing from every login until its name is added. An entry that is per account belongs in `OWN_ENTRIES`, which is a change to claude-sync. A link a login already has is left alone when its name leaves the list.

## Update

    ./update.sh            check, ask, upgrade, reinstall
    ./update.sh --check    report what is available and stop

Reads the newest GitHub Release, so drafts and pre-releases are skipped. Stops the service before unpacking and starts it again from the reinstall. A notice at Claude Code session start says when a newer release is waiting.

## Uninstall

    ./uninstall.sh                 ask before editing settings.json
    ./uninstall.sh --keep-settings leave settings.json alone

Stops and removes the service, the executable and the skill. The age key (`~/.config/claude-sync`) and the store (`~/.local/state/claude-sync`) are kept, so a reinstall resumes without a new `join`. Logins are kept too: their launchers (`~/.local/bin/claude-<name>`), folders (`~/.claude-<name>`), `~/.config/claude-sync/logins.json` and the `claude` guard (`~/.config/claude-sync/logins.sh`, sourced from `~/.bashrc` and `~/.zshrc`) stay, and work without claude-sync, so a plain `claude` is still refused in the terminal. Nothing runs `login check` while it is uninstalled, so a link Claude Code replaces is not repaired until it is reinstalled. To take a login apart, run `claude-sync login remove <name>` before uninstalling.

## Tests

    ./test/run-tests.sh

Runs the installer tests and `test/test_sync.py` (two simulated machines), with `HOME` and `CLAUDE_DIR` redirected into a temp directory. When `test_sync.py` runs as root on Linux, it also re-runs everything on a loop-mounted ext4 with real fscrypt and adds lock/unlock tests. Otherwise those are skipped.

## Releasing

`/release` in this repo: bump `VERSION` on `main`, merge into `release/vX.x`, tag there. The tag is what publishes it. See `.claude/skills/release/SKILL.md`.
