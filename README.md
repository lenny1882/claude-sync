# claude-sync

Encrypted, watcher-driven sync of `~/.claude` (CLAUDE.md, rules, skills, agents, commands, hooks,
settings, plugin manifests, per-project auto-memory) across machines. Dependencies: `git`, `age`, Python 3 (stdlib only).

## How it works
- A user service polls the synced files (mtime/size, 5s debounce) and fetches the remote every 60s. No Claude hooks involved, so it also catches edits made outside Claude.
- The `data` branch of this repo holds only age-encrypted blobs. File names are HMAC'd (key in an encrypted `salt.age`) and the real path lives inside each blob, so the remote reveals neither content nor structure.
- Git never merges ciphertext. Each cycle: reset the local store to the remote → apply remote changes to the live tree (three-way merge on plaintext when both sides changed, base = the last synced commit) → re-encrypt local changes (only files whose plaintext hash changed) → push. A lost push race just repeats the cycle.
- Per-project memory is keyed by git remote of the project (else the directory name), not by the machine-specific path, so it follows the project between checkouts. Memory for a project not yet present on a machine is held back and applied once a session has run there.
- Never synced: credentials, transcripts (`projects/*/*.jsonl`), caches, `settings.local.json`, symlinks, `*.conflict-*`.

## Conflicts
Markdown: line-wise merge; same-line edits keep both versions (no markers). JSON/binary: newer wins, loser saved as `<file>.conflict-<machine>` (never synced) and a desktop notification is sent where `notify-send` exists.

## Machines and keys
Each machine has its own age key (`~/.config/claude-sync/key.txt`); the store is encrypted to every approved machine.

    claude-sync init <remote> --name laptop       # first machine (creates the `data` branch)
    claude-sync install --enable                  # systemd user unit / launchd agent + skill link

    claude-sync join <remote> --name desktop      # new machine: requests access
    claude-sync approve desktop                   # on an approved machine: re-keys the store
    claude-sync trust --yes                       # on the new machine (and any other existing one)
    claude-sync sync && claude-sync install --enable

Machines refuse to encrypt to recipients they have not locally trusted, so write access to the remote alone cannot add a reader. Revoking a machine means removing its `recipients/*.pub`, re-keying, and rotating anything it could already read (old commits stay decryptable by it).

## Commands
`init`, `join`, `approve`, `trust`, `sync`, `daemon`, `status`, `install`. Run `python3 tests/test_sync.py` for the test suite (two simulated machines).

An optional `SessionStart` hook running `claude-sync sync` is only useful on ephemeral machines without a service manager; it is deliberately not installed.
