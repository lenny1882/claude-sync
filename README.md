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
| | Claude Code's working files: `history.jsonl` (prompt history, pasted text included), `sessions/`, `session-env/`, `shell-snapshots/`, `file-history/`, `jobs/`, `paste-cache/`, `uploads/`, `cache/`, `state/`, `stats-cache.json`, `mcp-needs-auth-cache.json`, `.last-cleanup`, `.last-update-result.json`, `telemetry/`, `downloads/`, `daemon*`, `ide/`, `bridge-spawn/`, `child-logs/`, `backups/`, `feedback/`, `debug/`, `.cc-writes/`, `seed-admin/`, `rm-guard/`, `ssh/` |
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

**fscrypt is not revocation for synced data.** Memory is also written as plaintext into every approved machine's `~/.claude`, and it stays in the store's history, which any holder of `~/.config/claude-sync/key.txt` can decrypt. Locking one machine's memory dir does not revoke that machine's access to it. Options, including a KMS wrapper, are in [docs/revocation.md](docs/revocation.md).

**Several logins on one machine:** `~/.claude` holds the shared files and is what syncs; nobody signs in there. Each login is `~/.claude-<name>`, holding its own sign-in and working files and a link to everything else in `~/.claude`, and is started with its launcher `claude-<name>`. `claude-sync login add <name>` makes one; `login migrate <name>` turns a machine's existing single login into one. The design and its decisions are in [docs/multi-login.md](docs/multi-login.md).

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

## Commands
`init`, `join`, `approve`, `trust`, `sync`, `daemon`, `status`, `install`, `login`.

`sync --dry-run` lists what one cycle would pull (new, update, merge, restore, delete, held back) and push (new, update, delete), with sizes, the local path of each memory file, the locked directories it skips, and whether the mass-deletion backstop would stop it. It changes nothing: the remote is fetched into a throwaway clone of the store, merges are not run, and the state file is not written. On a machine not yet configured it shows what a first sync of `~/.claude` would push. Run it before the first sync on a new machine.

`login add <name> [--env KEY=VALUE ...]`, `login migrate <name> [--dry-run]`, `login check [--dry-run]`, `login list`, `login remove <name> [--yes]`: several logins on one machine, each `~/.claude-<name>` linking into `~/.claude`, started with `claude-<name>`. A `claude` with no login chosen is refused in the terminal. See [docs/multi-login.md](docs/multi-login.md).

`install` writes the service file without the package installer (`--enable` starts it); `./install.sh` calls it for you.

An optional `SessionStart` hook running `claude-sync sync` is only useful on ephemeral machines without a service manager; it is deliberately not installed.

## Update

    ./update.sh            check, ask, upgrade, reinstall
    ./update.sh --check    report what is available and stop

Reads the newest GitHub Release, so drafts and pre-releases are skipped. Stops the service before unpacking and starts it again from the reinstall. A notice at Claude Code session start says when a newer release is waiting.

## Uninstall

    ./uninstall.sh                 ask before editing settings.json
    ./uninstall.sh --keep-settings leave settings.json alone

Stops and removes the service, the executable and the skill. The age key (`~/.config/claude-sync`) and the store (`~/.local/state/claude-sync`) are kept, so a reinstall resumes without a new `join`.

## Tests

    ./test/run-tests.sh

Runs the installer tests and `test/test_sync.py` (two simulated machines), with `HOME` and `CLAUDE_DIR` redirected into a temp directory. When `test_sync.py` runs as root on Linux, it also re-runs everything on a loop-mounted ext4 with real fscrypt and adds lock/unlock tests. Otherwise those are skipped.

## Releasing

`/release` in this repo: bump `VERSION` on `main`, merge into `release/vX.x`, tag there. The tag is what publishes it. See `.claude/skills/release/SKILL.md`.
