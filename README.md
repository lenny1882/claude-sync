# claude-sync

Encrypted, watcher-driven sync of `~/.claude` (CLAUDE.md, rules, skills, agents, commands, hooks,
settings, plugin manifests, per-project auto-memory) across machines. Dependencies: `git`, `age`, Python 3 (stdlib only).

## How it works
- A user service polls the synced files (mtime/size, 5s debounce) and fetches the remote every 60s. No Claude hooks involved, so it also catches edits made outside Claude.
- The `data` branch of this repo holds only age-encrypted blobs. File names are HMAC'd (key in an encrypted `salt.age`) and the real path lives inside each blob, so the remote reveals neither content nor structure.
- Git never merges ciphertext. Each cycle: reset the local store to the remote → apply remote changes to the live tree (three-way merge on plaintext when both sides changed, base = the last synced commit) → re-encrypt local changes (only files whose plaintext hash changed) → push. A lost push race just repeats the cycle.
- Per-project memory is keyed by git remote of the project (else the directory name), not by the machine-specific path, so it follows the project between checkouts. Memory for a project not yet present on a machine is held back and applied once a session has run there.
- Never synced: credentials, transcripts (`projects/*/*.jsonl`), caches, `settings.local.json`, symlinks, `*.conflict-*`.

## Missing and locked files
A file that can't be seen is not treated as deleted when:
- **Its project dir is absent:** memory for that project is held back.
- **It is under an fscrypt directory whose key isn't loaded:** this covers an encrypted `projects/<dir>`, `memory/` or `rules/`, or `projects/` itself. Those subtrees are skipped. Remote changes and deletions aimed at them wait until the directory is unlocked. `status` lists them.

If `~/.claude` itself is locked, the cycle is skipped. Detection is Linux-only: a read-only `FS_IOC_GET_ENCRYPTION_POLICY_EX` check, then an `O_TMPFILE` probe on encrypted dirs only, which fails with ENOKEY when the dir is locked.

As a backstop, a cycle that would delete ≥3 synced files *and* more than half of them is refused, with a desktop notification. If that is really what you want, run `claude-sync sync --allow-mass-delete`.

**fscrypt is not revocation for synced data.** Memory is also written as plaintext into every approved machine's `~/.claude`, and it stays in the store's history, which any holder of `~/.config/claude-sync/key.txt` can decrypt. Locking one machine's memory dir does not revoke that machine's access to it. Options, including a KMS wrapper, are in [docs/revocation.md](docs/revocation.md).

## Conflicts
Markdown: line-wise merge; same-line edits keep both versions (no markers). JSON/binary: newer wins, loser saved as `<file>.conflict-<machine>` (never synced) and a desktop notification is sent where `notify-send` exists.

## Install
Needs `git` (any version), `age` and `age-keygen`, Python 3.8 or later, and `jq` for the installer. Install from the newest release into your tools directory:

    curl -fsSL https://github.com/lenny1882/claude-sync/releases/latest/download/claude-sync.tar.gz | tar -xz
    cd claude-sync && ./install.sh

This places `~/.local/bin/claude-sync` and the skill at `~/.claude/skills/claude-sync`, and writes the user service (systemd unit on Linux, launchd agent on macOS). The service is only started once the machine is configured with `init` or `join`; run `./install.sh` again after that. The installer is safe to re-run and is how you upgrade; `./install.sh --link` symlinks a checkout instead, so edits are live.

The extracted directory has to stay: `update.sh` re-runs the installer from it.

## Machines and keys
Each machine has its own age key (`~/.config/claude-sync/key.txt`); the store is encrypted to every approved machine.

    claude-sync init <remote> --name laptop       # first machine (creates the `data` branch)
    ./install.sh                                  # starts the service

    claude-sync join <remote> --name desktop      # new machine: requests access
    claude-sync approve desktop                   # on an approved machine: re-keys the store
    claude-sync trust --yes                       # on the new machine (and any other existing one)
    claude-sync sync && ./install.sh

Machines refuse to encrypt to recipients they have not locally trusted, so write access to the remote alone cannot add a reader. Revoking a machine means removing its `recipients/*.pub`, re-keying, and rotating anything it could already read (old commits stay decryptable by it).

## Commands
`init`, `join`, `approve`, `trust`, `sync`, `daemon`, `status`, `install`. `install` writes the service file without the package installer (`--enable` starts it); `./install.sh` calls it for you.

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
